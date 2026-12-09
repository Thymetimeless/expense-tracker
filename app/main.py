"""Expense tracker web app (Phase 1: login, manual entry, monthly list)."""

from __future__ import annotations

import json
import logging
import re
import sqlite3
import threading
import unicodedata
from types import SimpleNamespace
import uuid
from contextlib import closing
from dataclasses import asdict
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlencode

from fastapi import BackgroundTasks, Depends, FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from starlette.middleware.sessions import SessionMiddleware

from . import (
    api, categories, categorize, config, db, dedupe, entries, expected, extract, imports, ingest, kbank, notify, recurring, releases, security, statement,
    stats,
    status,
    truemoney,
)  # fmt: skip
from .money import format_minor, parse_amount_minor

BASE_DIR = Path(__file__).resolve().parent
MONTH_RE = re.compile(r"^\d{4}-(0[1-9]|1[0-2])$")
MAX_TEXT = 200
MAX_NOTE = 1000


class NotAuthenticated(Exception):
    pass


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


_month_bounds = stats.month_bounds
_shift_month = stats.shift_month

MAIL_STALE_AFTER = timedelta(hours=2)


def mail_problems(conn: sqlite3.Connection, user_id: int) -> list[str]:
    """One line per mail account that is failing or has not synced for a while."""
    problems = []
    for row in conn.execute("SELECT * FROM mail_accounts WHERE user_id = ?", (user_id,)).fetchall():
        if row["last_error"]:
            problems.append(f"{row['address']}: {row['last_error']}")
            continue
        if row["last_success_at"]:
            last = datetime.fromisoformat(row["last_success_at"])
            if datetime.now(timezone.utc) - last > MAIL_STALE_AFTER:
                problems.append(f"{row['address']}: last successful sync {row['last_success_at'][:16]} UTC")
        else:
            problems.append(f"{row['address']}: not synced yet")
    return problems


# Where an entry came from, for the small badge next to it.
SOURCE_SQL = (
    "CASE WHEN entries.import_batch_id IS NOT NULL THEN 'Import' "
    "WHEN entries.receipt_upload_id IS NOT NULL THEN 'Receipt photo' "
    "WHEN (SELECT source_type FROM source_items s WHERE s.id = entries.source_item_id) = 'email' THEN 'Email' "
    "WHEN (SELECT source_type FROM source_items s WHERE s.id = entries.source_item_id) = 'notification' THEN 'Phone' "
    "WHEN (SELECT source_type FROM source_items s WHERE s.id = entries.source_item_id) = 'photo' THEN 'Slip photo' "
    "WHEN EXISTS (SELECT 1 FROM recurring_runs r WHERE r.entry_id = entries.id) THEN 'Recurring' "
    "END AS source"
)


def expense_only(conn: sqlite3.Connection, user_id: int) -> bool:
    """True when the account tracks expenses only: income is still recorded but hidden, and counts in nothing."""
    row = conn.execute("SELECT tracking FROM users WHERE id = ?", (user_id,)).fetchone()
    return row is not None and row["tracking"] == "expense"


def hide_income_months(months: list[dict]) -> list[dict]:
    peak = max([m["expense"] for m in months] + [0])
    return [
        {**m, "income": 0, "income_pct": 0, "expense_pct": round(m["expense"] * 100 / peak, 1) if peak else 0}
        for m in months
    ]


def hide_income(totals: dict) -> dict:
    """The same totals with the income side blanked, for an expense-only account."""
    return {**totals, "income": 0, "net": -totals["expense"]}


def pending_count(conn: sqlite3.Connection, user_id: int) -> int:
    only = " AND direction = 'expense'" if expense_only(conn, user_id) else ""
    return conn.execute(
        f"SELECT (SELECT COUNT(*) FROM entries WHERE user_id = ? AND status = 'pending_review'{only}) "
        "+ (SELECT COUNT(*) FROM source_items WHERE user_id = ? AND decision = 'pending') AS n",
        (user_id, user_id),
    ).fetchone()["n"]


NO_CATEGORY_COLOR = "#94A3B8"  # grey, as on the Home donut
UNCOLORED = "#64748B"  # a category without a colour of its own


def day_parts(conn: sqlite3.Connection, user_id: int, first: date, last: date) -> dict[str, list[dict]]:
    """Spending per day from [first] to [last], split by category: {"YYYY-MM-DD": [{name, color, total, count}]}.

    Pending entries count too, because most entries wait for review and today would otherwise read 0. Own transfers,
    TrueMoney wallet payments and expected charges are left out, as everywhere else. Biggest first, "No category" last.
    """
    rows = conn.execute(
        "SELECT e.occurred_on AS day, c.name AS name, c.color AS color, SUM(e.amount_minor) AS total, COUNT(*) AS n "
        "FROM entries e LEFT JOIN categories c ON c.id = e.category_id "
        f"WHERE e.user_id = ? AND e.direction = 'expense' AND e.status IN ('confirmed', 'pending_review') AND {entries.NOT_OFFSET} "
        "AND e.occurred_on BETWEEN ? AND ? GROUP BY e.occurred_on, e.category_id",
        (user_id, first.isoformat(), last.isoformat()),
    ).fetchall()
    days: dict[str, list[dict]] = {}
    for r in rows:
        days.setdefault(r["day"], []).append({
            "name": r["name"] or "No category",
            "color": (r["color"] or UNCOLORED) if r["name"] else NO_CATEGORY_COLOR,
            "total": r["total"],
            "count": r["n"],
        })
    for parts in days.values():
        parts.sort(key=lambda p: (p["name"] == "No category", -p["total"]))
    return days


def widget_data(conn: sqlite3.Connection, user_id: int) -> dict:
    """The home-screen widget: what was spent on each of the last 7 days (oldest first, today last), by category."""
    today = config.today()
    first = today - timedelta(days=6)
    by_day = day_parts(conn, user_id, first, today)
    days = []
    for i in range(7):
        day = (first + timedelta(days=i)).isoformat()
        parts = by_day.get(day, [])
        days.append({"date": day, "total": sum(p["total"] for p in parts), "parts": parts})
    return {"today": today.isoformat(), "pending_count": pending_count(conn, user_id), "days": days}


def day_detail(conn: sqlite3.Connection, user_id: int, day: date) -> dict:
    """One day for the app, opened from the widget: its spending by category (widget rules) and all its entries."""
    parts = day_parts(conn, user_id, day, day).get(day.isoformat(), [])
    only = " AND direction = 'expense'" if expense_only(conn, user_id) else ""
    rows = conn.execute(
        f"SELECT *, {SOURCE_SQL} FROM entries WHERE user_id = ? AND status != 'rejected'{only} AND occurred_on = ? "
        "ORDER BY COALESCE(occurred_time, '00:00') DESC, created_at DESC",
        (user_id, day.isoformat()),
    ).fetchall()
    return {"date": day.isoformat(), "total": sum(p["total"] for p in parts), "parts": parts, "entries": rows}


def validate_entry_form(values: dict[str, str]) -> tuple[dict | None, str | None]:
    """Check the add/review form. Returns (clean values, None) or (None, message)."""
    direction = values["direction"]
    if direction not in ("income", "expense"):
        return None, "Choose income or expense."
    try:
        minor = parse_amount_minor(values["amount"])
    except ValueError as exc:
        return None, str(exc)
    try:
        when = date.fromisoformat(values["occurred_on"])
    except ValueError:
        return None, "Date is not valid."
    if when > config.today() + timedelta(days=1):
        return None, "Date cannot be in the future."
    if len(values["counterparty"]) > MAX_TEXT or len(values["category"]) > MAX_TEXT:
        return None, f"Payee and category must be at most {MAX_TEXT} characters."
    if len(values["note"]) > MAX_NOTE:
        return None, f"Note must be at most {MAX_NOTE} characters."
    payment = {"qr": "transfer"}.get(values.get("payment") or "", values.get("payment") or None)  # scan-to-pay is a transfer
    if payment is not None and payment not in entries.PAYMENTS:
        return None, "Choose card, cash or transfer."
    next_month = direction == "income" and bool(values.get("counts_next_month"))
    counts_in = _shift_month(when.strftime("%Y-%m"), 1) if next_month else None
    return {"direction": direction, "minor": minor, "when": when, "payment": payment, "counts_in": counts_in}, None


def insert_entry(
    conn: sqlite3.Connection,
    user_id: int,
    clean: dict,
    values: dict[str, str],
    receipt_upload_id: str | None = None,
    txn_ref_raw: str | None = None,
) -> bool:
    """Insert a confirmed entry. Returns True when a same-type, same-amount, same-day entry exists."""
    same = conn.execute(
        "SELECT COUNT(*) AS n FROM entries WHERE user_id = ? AND status != 'rejected' "
        "AND direction = ? AND amount_minor = ? AND occurred_on = ?",
        (user_id, clean["direction"], clean["minor"], clean["when"].isoformat()),
    ).fetchone()["n"]
    entry_id = entries.add_entry(
        conn,
        user_id,
        direction=clean["direction"],
        amount_minor=clean["minor"],
        occurred_on=clean["when"],
        counterparty=values["counterparty"],
        category=values["category"],
        note=values["note"],
        txn_ref_raw=txn_ref_raw,
        receipt_upload_id=receipt_upload_id,
        payment=clean.get("payment"),
    )
    if clean.get("counts_in"):
        conn.execute("UPDATE entries SET counts_in = ? WHERE id = ?", (clean["counts_in"], entry_id))
    apply_remember_switch(conn, user_id, entry_id, values)
    conn.commit()
    return bool(same)


def apply_remember_switch(conn: sqlite3.Connection, user_id: int, entry_id: str, values: dict) -> None:
    """The app's "always use this category for this payee" switch. The website's form has no such switch."""
    if "remember_category" in values:
        row = conn.execute("SELECT * FROM entries WHERE id = ?", (entry_id,)).fetchone()
        categorize.set_owner_rule(conn, user_id, row, bool(values["remember_category"]))


def search_entries(conn: sqlite3.Connection, user_id: int, start: str, end: str, filters: dict):
    """Entries of one month matching the search filters. Returns (rows, error message)."""
    where = ["user_id = ?", "status != 'rejected'", f"{entries.BUDGET_DAY} >= ?", f"{entries.BUDGET_DAY} < ?"]
    args: list = [user_id, start, end]
    error = None
    if expense_only(conn, user_id):
        where.append("direction = 'expense'")
    if filters["q"]:
        where.append(
            "(instr(lower(COALESCE(counterparty, '')), lower(?)) > 0 "
            "OR instr(lower(COALESCE(note, '')), lower(?)) > 0 "
            "OR instr(lower(COALESCE(category, '')), lower(?)) > 0)"
        )
        args += [filters["q"]] * 3
    if filters["category"]:
        found = categories.find(conn, user_id, filters["category"])
        if found is None:
            where.append("0")
        else:
            where.append("category_id = ?")
            args.append(found["id"])
    if filters["direction"]:
        where.append("direction = ?")
        args.append(filters["direction"])
    if filters["status"]:
        where.append("status = ?")
        args.append(filters["status"])
    for key, op in (("min_amount", ">="), ("max_amount", "<=")):
        if filters[key]:
            try:
                where.append(f"amount_minor {op} ?")
                args.append(parse_amount_minor(filters[key]))
            except ValueError:
                where.pop()
                error = "Amount filters must be numbers like 120 or 45.50."
    rows = conn.execute(
        f"SELECT *, {SOURCE_SQL}, {entries.NOT_OFFSET} AS counts FROM entries WHERE {' AND '.join(where)} "
        "ORDER BY occurred_on DESC, COALESCE(occurred_time, '00:00') DESC, created_at DESC",
        args,
    ).fetchall()
    return rows, error


def entries_listing(
    conn: sqlite3.Connection,
    user_id: int,
    month: str | None,
    *,
    q: str = "",
    category: str = "",
    direction: str = "",
    status: str = "",
    min_amount: str = "",
    max_amount: str = "",
) -> dict:
    """One month of entries (filtered), grouped by day, with the totals. Shared by the page and the JSON API."""
    current = config.today().strftime("%Y-%m")
    selected = month if month and MONTH_RE.match(month) else current
    start, end = _month_bounds(selected)
    filters = {
        "q": q.strip()[:MAX_TEXT],
        "category": category.strip()[:MAX_TEXT],
        "direction": direction if direction in ("income", "expense") else "",
        "status": "pending_review" if status == "pending_review" else "",
        "min_amount": min_amount.strip()[:20],
        "max_amount": max_amount.strip()[:20],
    }
    rows, filter_error = search_entries(conn, user_id, start, end, filters)
    # Only confirmed entries count in the totals; pending ones wait for the owner.
    confirmed = [r for r in rows if r["status"] == "confirmed" and r["counts"]]  # a refund pair counts as nothing
    income = sum(r["amount_minor"] for r in confirmed if r["direction"] == "income")
    expense = sum(r["amount_minor"] for r in confirmed if r["direction"] == "expense")
    days: list[dict] = []
    for r in rows:
        if not days or days[-1]["date"] != r["occurred_on"]:
            days.append({"date": r["occurred_on"], "rows": [], "spent": 0})
        days[-1]["rows"].append(r)
        if r["status"] == "confirmed" and r["counts"] and r["direction"] == "expense":
            days[-1]["spent"] += r["amount_minor"]
    only = " AND direction = 'expense'" if expense_only(conn, user_id) else ""
    months = [r[0] for r in conn.execute(
        f"SELECT DISTINCT substr({entries.BUDGET_DAY}, 1, 7) FROM entries WHERE user_id = ? AND status != 'rejected'" + only + " ORDER BY 1 DESC",
        (user_id,),
    )]  # fmt: skip
    return {
        "days": days,
        "count": len(rows),
        "month": selected,
        "months": months,  # months that hold entries, newest first: the app's Period list
        "prev_month": _shift_month(selected, -1),
        "next_month": _shift_month(selected, 1) if selected < current else None,
        "income": income,
        "expense": expense,
        "net": income - expense,
        "filters": filters,
        "filter_error": filter_error,
    }


def home_data(conn: sqlite3.Connection, user_id: int, month: str | None) -> dict:
    """Everything the Home screen shows for one month. Shared by the page and the JSON API."""
    today = config.today()
    current = today.strftime("%Y-%m")
    selected = month if month and MONTH_RE.match(month) else current
    start, end = _month_bounds(selected)
    prev_start, prev_end = _month_bounds(_shift_month(selected, -1))
    only = expense_only(conn, user_id)
    totals = stats.range_totals(conn, user_id, start, end)
    prev_expense = stats.range_totals(conn, user_id, prev_start, prev_end)["expense"]
    income_count = 0 if only else conn.execute(
        f"SELECT COUNT(*) AS n FROM entries WHERE user_id = ? AND status = 'confirmed' AND {entries.NOT_OFFSET} "
        f"AND direction = 'income' AND {entries.BUDGET_DAY} >= ? AND {entries.BUDGET_DAY} < ?",
        (user_id, start, end),
    ).fetchone()["n"]
    if only:
        totals = hide_income(totals)
    direction_sql = " AND direction = 'expense'" if only else ""
    spent_today = conn.execute(
        "SELECT COALESCE(SUM(amount_minor), 0) AS s, COUNT(*) AS n FROM entries "
        f"WHERE user_id = ? AND status = 'confirmed' AND {entries.NOT_OFFSET} AND direction = 'expense' "
        "AND occurred_on = ?",
        (user_id, today.isoformat()),
    ).fetchone()
    recent = conn.execute(
        f"SELECT *, {SOURCE_SQL} FROM entries WHERE user_id = ? AND status != 'rejected'{direction_sql} "
        f"AND {entries.BUDGET_DAY} >= ? AND {entries.BUDGET_DAY} < ? "
        "ORDER BY occurred_on DESC, COALESCE(occurred_time, '00:00') DESC, created_at DESC LIMIT 6",
        (user_id, start, end),
    ).fetchall()
    expense_change = round((totals["expense"] - prev_expense) * 100 / prev_expense, 1) if prev_expense else None
    kept = round(totals["net"] * 100 / totals["income"]) if totals["income"] else None
    confirmable = conn.execute(
        f"SELECT COUNT(*) AS n FROM entries WHERE user_id = ? AND status = 'pending_review'{direction_sql} "
        "AND dedupe_flag = 'none'",
        (user_id,),
    ).fetchone()["n"]
    months = stats.monthly_totals(conn, user_id, selected, 6)
    if only:
        months = hide_income_months(months)
    return {
        "confirmable_count": confirmable,
        "recent": recent,
        "month": selected,
        "prev_month": _shift_month(selected, -1),
        "next_month": _shift_month(selected, 1) if selected < current else None,
        "income": totals["income"],
        "expense": totals["expense"],
        "net": totals["net"],
        "income_count": income_count,
        "expense_change": expense_change,
        "kept": kept,
        "spent_today": spent_today["s"],
        "spent_today_count": spent_today["n"],
        "breakdown": stats.category_breakdown(conn, user_id, start, end, "expense"),
        "months": months,
    }


def stats_data(conn: sqlite3.Connection, user_id: int, month: str | None, span: int) -> dict:
    """The Stats screen for a month and a span of 1, 3 or 12 months. Shared by the page and the JSON API."""
    current = config.today().strftime("%Y-%m")
    selected = month if month and MONTH_RE.match(month) and month <= current else current
    span = span if span in (1, 3, 12) else 1
    start, end = stats.range_bounds(selected, span)
    only = expense_only(conn, user_id)
    totals = stats.range_totals(conn, user_id, start, end)
    months = stats.monthly_totals(conn, user_id, selected, 12)
    income = {"total": 0, "groups": []} if only else stats.category_breakdown(conn, user_id, start, end, "income")
    if only:
        totals, months = hide_income(totals), hide_income_months(months)
    return {
        "month": selected,
        "span": span,
        "range_start": start[:7],
        "prev_month": _shift_month(selected, -1),
        "next_month": _shift_month(selected, 1) if selected < current else None,
        "totals": totals,
        "expense": stats.category_breakdown(conn, user_id, start, end, "expense"),
        "income": income,
        "months": months,
        "payees": stats.top_counterparties(conn, user_id, start, end),
    }


def editable_entry(conn: sqlite3.Connection, user_id: int, entry_id: str) -> sqlite3.Row:
    row = conn.execute(
        "SELECT * FROM entries WHERE id = ? AND user_id = ? AND status != 'rejected'", (entry_id, user_id)
    ).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="Entry not found.")
    return row


def shown_payment(row: sqlite3.Row) -> str | None:
    """How the app labels an entry's payment: what the receipt or the owner says, else the bank check's card or transfer.
    Once the owner picked it by hand, only their pick counts (so "Not set" shows nothing)."""
    payment = row["payment"] if row["payment_owner"] else row["payment"] or row["card_check"]
    return {"qr": "transfer"}.get(payment, payment) if payment in entries.PAYMENTS else None


def update_entry(conn: sqlite3.Connection, user_id: int, entry_id: str, row: sqlite3.Row, clean: dict, values: dict) -> None:
    """Save an edited entry (already validated). Commits."""
    date_changed = clean["when"].isoformat() != row["occurred_on"]
    category_id, category_name = categories.resolve(conn, user_id, clean["direction"], values["category"])
    payment, payment_owner = row["payment"], row["payment_owner"]
    # The website's form has no "Paid by" field, so only a form that sends one can change it.
    if "payment" in values and clean.get("payment") != shown_payment(row):
        payment, payment_owner = clean.get("payment"), 1  # the owner's pick wins over the bank check from now on
    # The website's form has no "counts in next month" box either: only the app's form changes it.
    counts_in = clean.get("counts_in") if "counts_next_month" in values else row["counts_in"]
    if clean["direction"] != "income":
        counts_in = None
    conn.execute(
        "UPDATE entries SET direction = ?, amount_minor = ?, occurred_on = ?, "
        "occurred_on_estimated = CASE WHEN ? THEN 0 ELSE occurred_on_estimated END, "
        "counterparty = ?, category = ?, category_id = ?, note = ?, payment = ?, payment_owner = ?, counts_in = ?, "
        "updated_at = ? WHERE id = ?",
        (
            clean["direction"],
            clean["minor"],
            clean["when"].isoformat(),
            1 if date_changed else 0,
            values["counterparty"] or None,
            category_name,
            category_id,
            values["note"] or None,
            payment,
            payment_owner,
            counts_in,
            _now_iso(),
            entry_id,
        ),
    )
    categorize.accept(conn, user_id, conn.execute("SELECT * FROM entries WHERE id = ?", (entry_id,)).fetchone())
    apply_remember_switch(conn, user_id, entry_id, values)
    conn.commit()


def delete_entry_row(conn: sqlite3.Connection, user_id: int, entry_id: str) -> None:
    """Delete means status 'rejected': the row stays for the audit trail. 404 when there is nothing to delete."""
    cursor = conn.execute(
        "UPDATE entries SET status = 'rejected', updated_at = ? "
        "WHERE id = ? AND user_id = ? AND status != 'rejected'",
        (_now_iso(), entry_id, user_id),
    )
    conn.commit()
    if cursor.rowcount == 0:
        raise HTTPException(status_code=404, detail="Entry not found.")


def save_source_entry(conn: sqlite3.Connection, user_id: int, source_id: str, extraction: dict, clean: dict, values: dict) -> str:
    """The owner completed the details of a mail: create the entry and mark the mail saved. Commits."""
    entry_id = entries.add_entry(
        conn,
        user_id,
        direction=clean["direction"],
        amount_minor=clean["minor"],
        occurred_on=clean["when"],
        counterparty=values["counterparty"],
        category=values["category"],
        note=values["note"],
        txn_ref_raw=extraction.get("transaction_ref"),
        source_item_id=source_id,
    )
    entries.link_source(conn, entry_id, source_id, "created")
    conn.execute("UPDATE source_items SET decision = 'saved', entry_id = ? WHERE id = ?", (entry_id, source_id))
    conn.commit()
    return entry_id


def discard_source(conn: sqlite3.Connection, source_id: str) -> None:
    conn.execute("UPDATE source_items SET decision = 'discarded' WHERE id = ?", (source_id,))
    conn.commit()


def pending_entry(conn: sqlite3.Connection, user_id: int, entry_id: str) -> sqlite3.Row:
    row = conn.execute(
        "SELECT * FROM entries WHERE id = ? AND user_id = ? AND status = 'pending_review'", (entry_id, user_id)
    ).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="Not found.")
    return row


_EMAIL_SUFFIXES = ("co.th", "com", "net", "org", "eu", "io", "th")


def source_label(source_type: str | None, domain: str | None) -> str:
    """A person-readable name for one source of an entry ("KBank Live (LINE)", "K PLUS app notification", "Grab email")."""
    if source_type == "notification":
        known = {
            kbank.LINE_PACKAGE: "KBank Live (LINE)",
            kbank.KPLUS_PACKAGE: "K PLUS app notification",
            "th.co.truemoney.wallet": "TrueMoney notification",
        }
        return known.get(domain or "", f"{domain or 'Phone'} notification")
    if source_type == "photo":
        return "Slip photo"
    if source_type == "email":
        host = (domain or "").lower()
        if host in config.kbank_mail_domains() or host.endswith(".kasikornbank.com"):
            return "K PLUS email"
        for suffix in _EMAIL_SUFFIXES:
            if host.endswith("." + suffix):
                host = host[: -len(suffix) - 1]
                break
        name = host.split(".")[-1] if host else ""
        return f"{name.capitalize()} email" if name else "Email"
    return "Other source"


def entry_sources(conn: sqlite3.Connection, user_id: int, entry_id: str) -> list[dict]:
    """Every source an entry was built from, oldest first: [{label, kind, at}]. `kind` is created, matched or
    manual_matched. An entry with no linked source says how it was made (statement, receipt photo, rule, by hand)."""
    rows = conn.execute(
        "SELECT s.source_type, s.sender_domain, s.received_at, l.link_kind FROM entry_sources l "
        "JOIN source_items s ON s.id = l.source_item_id JOIN entries e ON e.id = l.entry_id "
        "WHERE l.entry_id = ? AND e.user_id = ? ORDER BY s.received_at, l.linked_at",
        (entry_id, user_id),
    ).fetchall()
    found = [
        {"label": source_label(r["source_type"], r["sender_domain"]), "kind": r["link_kind"], "at": r["received_at"]}
        for r in rows
    ]
    entry = conn.execute("SELECT * FROM entries WHERE id = ? AND user_id = ?", (entry_id, user_id)).fetchone()
    if entry is None:
        return found
    if entry["import_batch_id"]:
        found.append({"label": "Statement import", "kind": "created", "at": entry["created_at"]})
    if entry["receipt_upload_id"]:
        found.append({"label": "Receipt photo", "kind": "created", "at": entry["created_at"]})
    if not found:
        ran = conn.execute("SELECT 1 FROM recurring_runs WHERE entry_id = ?", (entry_id,)).fetchone()
        found.append({"label": "Recurring rule" if ran else "Entered by hand", "kind": "created", "at": entry["created_at"]})
    return found


def review_items(conn: sqlite3.Connection, user_id: int):
    """The review queue: pending entries (each with possible duplicates) and mails that still need details."""
    pending = []
    for row in conn.execute(
        "SELECT e.*, s.subject AS src_subject, s.sender_domain AS src_domain, "
        + SOURCE_SQL.replace("entries.", "e.") + " "
        "FROM entries e LEFT JOIN source_items s ON s.id = e.source_item_id "
        "WHERE e.user_id = ? AND e.status = 'pending_review'"
        + (" AND e.direction = 'expense' " if expense_only(conn, user_id) else " ")
        + "ORDER BY e.occurred_on DESC, COALESCE(e.occurred_time, '00:00') DESC, e.created_at DESC",
        (user_id,),
    ).fetchall():
        similar = []
        if row["dedupe_flag"] == "possible_duplicate":
            when = date.fromisoformat(row["occurred_on"])
            similar_rows = conn.execute(
                "SELECT id, occurred_on, occurred_on_estimated, occurred_time, card_check, counterparty, amount_minor, direction, status, txn_ref_raw "
                "FROM entries "
                "WHERE user_id = ? AND id != ? AND direction = ? AND amount_minor = ? AND status != 'rejected' "
                "AND (occurred_on BETWEEN ? AND ? OR (expected = 1 AND occurred_on BETWEEN ? AND ?))",
                (
                    user_id,
                    row["id"],
                    row["direction"],
                    row["amount_minor"],
                    (when - timedelta(days=1)).isoformat(),
                    (when + timedelta(days=1)).isoformat(),
                    (when - timedelta(days=expected.WINDOW_DAYS)).isoformat(),  # an expected charge can be days off
                    (when + timedelta(days=expected.WINDOW_DAYS)).isoformat(),
                ),
            ).fetchall()
            similar = [
                {**dict(s), "sources": [x["label"] for x in entry_sources(conn, user_id, s["id"])]}
                for s in similar_rows
                if not dedupe.came_from_same_source(conn, row["id"], s["id"]) and not (  # same rule as dedupe.classify: printed times far apart are two payments
                    not row["occurred_on_estimated"] and not s["occurred_on_estimated"]
                    and dedupe.moments_differ(when, row["occurred_time"], s["occurred_on"], s["occurred_time"])
                )
            ]
        if row["dedupe_flag"] == "possible_duplicate" and not similar:
            # Sources linked after the flag was set (a merge, a late bank text) can leave no candidate: heal it here, so
            # the entry is not stuck outside "Confirm all" with an empty "might be the same payment" box.
            conn.execute("UPDATE entries SET dedupe_flag = 'none' WHERE id = ?", (row["id"],))
            row = {**dict(row), "dedupe_flag": "none"}
        pending.append({"entry": row, "similar": similar})
    conn.commit()
    details = conn.execute(
        "SELECT id, subject, sender_domain, received_at FROM source_items "
        "WHERE user_id = ? AND decision = 'pending' ORDER BY created_at DESC",
        (user_id,),
    ).fetchall()
    return pending, details


def set_status(conn: sqlite3.Connection, user_id: int, entry_id: str, status: str) -> None:
    """Confirm or reject a pending entry. Commits."""
    row = pending_entry(conn, user_id, entry_id)
    conn.execute("UPDATE entries SET status = ?, updated_at = ? WHERE id = ?", (status, _now_iso(), row["id"]))
    if status == "confirmed":
        categorize.accept(conn, user_id, row)
    conn.commit()


def merge_pending(conn: sqlite3.Connection, user_id: int, entry_id: str, target: str) -> None:
    """The owner says this pending entry is the same payment as `target`. Commits."""
    row = pending_entry(conn, user_id, entry_id)
    other = conn.execute(
        "SELECT id FROM entries WHERE id = ? AND user_id = ? AND id != ? AND status != 'rejected'",
        (target, user_id, entry_id),
    ).fetchone()
    if other is None:
        raise HTTPException(status_code=404, detail="Entry to merge into was not found.")
    if conn.execute("SELECT expected FROM entries WHERE id = ?", (other["id"],)).fetchone()["expected"]:
        expected.fulfil(conn, other["id"], row["id"])  # the charge a recurring rule waited for
        conn.commit()
        return
    if row["source_item_id"]:
        entries.link_source(conn, other["id"], row["source_item_id"], "manual_matched")
        conn.execute(
            "UPDATE source_items SET decision = 'matched', entry_id = ? WHERE id = ?",
            (other["id"], row["source_item_id"]),
        )
    conn.execute(
        "UPDATE entries SET status = 'rejected', dedupe_flag = 'none', merged_into = ?, updated_at = ? WHERE id = ?",
        (other["id"], _now_iso(), row["id"]),
    )
    conn.commit()


JOIN_WINDOW_DAYS = 2
_SIMILAR_COLUMNS = "id, occurred_on, occurred_on_estimated, occurred_time, card_check, counterparty, amount_minor, direction, status, txn_ref_raw"


def _with_sources(conn: sqlite3.Connection, user_id: int, rows) -> list[dict]:
    return [{**dict(s), "sources": [x["label"] for x in entry_sources(conn, user_id, s["id"])]} for s in rows]


def joined_entries(conn: sqlite3.Connection, user_id: int, parent_id: str) -> list[dict]:
    """Entries the owner joined into this one as the same payment (kept rejected, so they never count)."""
    rows = conn.execute(
        f"SELECT {_SIMILAR_COLUMNS} FROM entries WHERE user_id = ? AND merged_into = ? ORDER BY occurred_on, occurred_time",
        (user_id, parent_id),
    ).fetchall()
    return _with_sources(conn, user_id, rows)


def join_candidates(conn: sqlite3.Connection, user_id: int, parent_id: str) -> list[dict]:
    """Entries the owner may join into `parent_id` as the same payment, whatever their amount (a shop that charged
    one discounted total for several receipt mails). Same direction, within JOIN_WINDOW_DAYS, nearest first.
    Expected charges are left out: they have their own join (expected.fulfil) that keeps the rule's amount."""
    parent = editable_entry(conn, user_id, parent_id)
    when = date.fromisoformat(parent["occurred_on"])
    rows = conn.execute(
        f"SELECT {_SIMILAR_COLUMNS} FROM entries WHERE user_id = ? AND id != ? AND direction = ? "
        "AND status IN ('pending_review', 'confirmed') AND expected = 0 AND occurred_on BETWEEN ? AND ? "
        "ORDER BY ABS(julianday(occurred_on) - julianday(?)), COALESCE(occurred_time, '00:00') DESC LIMIT 30",
        (user_id, parent["id"], parent["direction"], (when - timedelta(days=JOIN_WINDOW_DAYS)).isoformat(),
         (when + timedelta(days=JOIN_WINDOW_DAYS)).isoformat(), parent["occurred_on"]),
    ).fetchall()  # fmt: skip
    return _with_sources(conn, user_id, rows)


def _child_source_ids(conn: sqlite3.Connection, child) -> set[str]:
    ids = {r[0] for r in conn.execute("SELECT source_item_id FROM entry_sources WHERE entry_id = ?", (child["id"],))}
    if child["source_item_id"]:
        ids.add(child["source_item_id"])
    return ids


def join_entry(conn: sqlite3.Connection, user_id: int, parent_id: str, child_id: str) -> None:
    """The owner says `child_id` is part of the payment `parent_id`. The parent keeps its amount, takes the child's
    payee and category when it has none and the child's note; the child is rejected and remembers its parent so
    it can be unlinked. Commits."""
    parent = editable_entry(conn, user_id, parent_id)
    child = conn.execute(
        "SELECT * FROM entries WHERE id = ? AND user_id = ? AND id != ? AND status IN ('pending_review', 'confirmed') "
        "AND expected = 0",
        (child_id, user_id, parent["id"]),
    ).fetchone()
    if child is None:
        raise HTTPException(status_code=404, detail="Entry to join was not found.")
    for source_id in _child_source_ids(conn, child):
        entries.link_source(conn, parent["id"], source_id, "manual_matched")
        conn.execute("UPDATE source_items SET decision = 'matched', entry_id = ? WHERE id = ?", (parent["id"], source_id))
    note = "; ".join(n for n in ((parent["note"] or "").strip(), (child["note"] or "").strip()) if n)
    take_category = parent["category_id"] is None and child["category_id"] is not None
    conn.execute(
        "UPDATE entries SET counterparty = COALESCE(counterparty, ?), note = ?, updated_at = ? WHERE id = ?",
        (child["counterparty"], note, _now_iso(), parent["id"]),
    )
    if take_category:
        conn.execute(
            "UPDATE entries SET category = ?, category_id = ?, category_source = ? WHERE id = ?",
            (child["category"], child["category_id"], child["category_source"], parent["id"]),
        )
    conn.execute(
        "UPDATE entries SET status = 'rejected', dedupe_flag = 'none', merged_into = ?, updated_at = ? WHERE id = ?",
        (parent["id"], _now_iso(), child["id"]),
    )
    conn.commit()


def unjoin_entry(conn: sqlite3.Connection, user_id: int, parent_id: str, child_id: str) -> None:
    """Undo a join: the child goes back to Review with its own sources. The parent keeps any payee, category or
    note it took. Commits."""
    child = conn.execute(
        "SELECT * FROM entries WHERE id = ? AND user_id = ? AND merged_into = ?", (child_id, user_id, parent_id)
    ).fetchone()
    if child is None:
        raise HTTPException(status_code=404, detail="Joined entry was not found.")
    for source_id in _child_source_ids(conn, child):
        conn.execute(
            "DELETE FROM entry_sources WHERE entry_id = ? AND source_item_id = ? AND link_kind = 'manual_matched'",
            (parent_id, source_id),
        )
        own = conn.execute(
            "SELECT link_kind FROM entry_sources WHERE entry_id = ? AND source_item_id = ?", (child["id"], source_id)
        ).fetchone()
        decision = "matched" if own and own["link_kind"] != "created" else "created"
        conn.execute(
            "UPDATE source_items SET decision = ?, entry_id = ? WHERE id = ? AND entry_id = ?",
            (decision, child["id"], source_id, parent_id),
        )
    conn.execute(
        "UPDATE entries SET status = 'pending_review', merged_into = NULL, updated_at = ? WHERE id = ?",
        (_now_iso(), child["id"]),
    )
    conn.commit()


def confirm_all_pending(conn: sqlite3.Connection, user_id: int) -> int:
    """Confirm every pending entry that is not a possible duplicate (those wait for a person). Returns the count."""
    only = " AND direction = 'expense'" if expense_only(conn, user_id) else ""
    for row in conn.execute(
        f"SELECT * FROM entries WHERE user_id = ? AND status = 'pending_review' AND dedupe_flag = 'none'{only}",
        (user_id,),
    ).fetchall():
        categorize.accept(conn, user_id, row)
    done = conn.execute(
        "UPDATE entries SET status = 'confirmed', updated_at = ? "
        f"WHERE user_id = ? AND status = 'pending_review' AND dedupe_flag = 'none'{only}",
        (_now_iso(), user_id),
    ).rowcount
    conn.commit()
    return done


def create_app(
    db_file: str | Path | None = None,
    *,
    extractor: extract.Extractor | None = None,
    categorizer: categorize.Categorizer | None = None,
    extract_users: set[str] | None = None,
    daily_limit: int | None = None,
    notification_limit: int | None = None,
) -> FastAPI:
    path = Path(db_file) if db_file else config.db_path()
    with closing(db.connect(path)) as conn:
        db.migrate(conn)
        secret = db.session_secret(conn)

    if extractor is None and config.reader_enabled():
        extractor = extract.AgyExtractor(
            command=config.reader_command(), model=config.reader_model(), timeout=config.reader_timeout(),
            state_path=path.parent / extract.STATE_FILE,
        )
    if categorizer is None:
        categorizer = categorize.from_config()
    allowed_users = config.extract_users() if extract_users is None else {u.lower() for u in extract_users}
    limit_per_day = config.receipt_daily_limit() if daily_limit is None else daily_limit
    notify_limit = config.notify_daily_limit() if notification_limit is None else notification_limit
    receipts_dir = path.parent / "receipts"

    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    app.state.db_path = path
    app.state.started_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    app.state.reader_test = None
    app.state.limiter = security.LoginLimiter()
    app.add_middleware(
        SessionMiddleware,
        secret_key=secret,
        session_cookie="et_session",
        max_age=30 * 24 * 3600,
        same_site="strict",
        https_only=config.cookie_secure(),
    )
    app.mount("/static", StaticFiles(directory=str(BASE_DIR / "static")), name="static")

    templates = Jinja2Templates(directory=str(BASE_DIR / "templates"))
    templates.env.filters["money"] = format_minor

    def short_day(iso: str) -> str:
        when = date.fromisoformat(iso)
        return "Today" if when == config.today() else f"{when:%b} {when.day}"

    def long_day(iso: str) -> str:
        when = date.fromisoformat(iso)
        label = f"{when:%a} {when.day} {when:%b}"
        return f"Today · {label}" if when == config.today() else label

    def month_label(ym: str, short: bool = False) -> str:
        when = date.fromisoformat(ym + "-01")
        return f"{when:%b}" if short else f"{when:%b} {when.year}"

    def initial(text: str | None) -> str:
        """First letter for an avatar. Thai leading vowels and combining marks alone look broken."""
        for ch in text or "?":
            if ch in "เแโใไ" or unicodedata.category(ch).startswith("M"):
                continue
            return ch.upper()
        return "?"

    def cap(text: str | None) -> str:
        """Display-only capital first letter, so seeded lowercase and user-made names look alike."""
        return text[:1].upper() + text[1:] if text else ""

    templates.env.filters["short_day"] = short_day
    templates.env.filters["long_day"] = long_day
    templates.env.filters["month_label"] = month_label
    templates.env.filters["initial"] = initial
    templates.env.filters["cap"] = cap

    @app.middleware("http")
    async def security_headers(request: Request, call_next):
        response = await call_next(request)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("Referrer-Policy", "no-referrer")
        response.headers.setdefault("X-Frame-Options", "DENY")
        if not request.url.path.startswith("/static"):
            response.headers.setdefault("Cache-Control", "no-store")
        else:
            # Always revalidate (cheap, ETag) so a browser never keeps showing an old stylesheet.
            response.headers.setdefault("Cache-Control", "no-cache")
        return response

    @app.exception_handler(NotAuthenticated)
    async def _not_authenticated(request: Request, exc: NotAuthenticated):
        return RedirectResponse("/login", status_code=303)

    def get_db(request: Request):
        conn = db.connect(request.app.state.db_path)
        try:
            yield conn
        finally:
            conn.close()

    def current_user(request: Request, conn: sqlite3.Connection = Depends(get_db)) -> sqlite3.Row:
        user_id = request.session.get("uid")
        user = db.get_user(conn, user_id) if user_id else None
        if user is None:
            request.session.clear()
            raise NotAuthenticated()
        return user

    def render(request: Request, name: str, context: dict | None = None, status: int = 200):
        ctx = dict(context or {})
        ctx["csrf"] = security.csrf_token(request.session)
        ctx["flash"] = request.session.pop("flash", None)
        ctx["username"] = request.session.get("username")
        ctx["authed"] = bool(request.session.get("uid"))
        ctx["pending_count"] = 0
        if ctx["authed"]:
            with closing(db.connect(request.app.state.db_path)) as conn:
                ctx["pending_count"] = pending_count(conn, request.session["uid"])
        return templates.TemplateResponse(request, name, ctx, status_code=status)

    def category_choices(conn: sqlite3.Connection, user_id: int, current: str | None = None) -> list[dict]:
        return categories.picker(conn, user_id, current)

    # ---- public routes -------------------------------------------------------------------

    @app.get("/healthz")
    def healthz(request: Request, conn: sqlite3.Connection = Depends(get_db)):
        conn.execute("SELECT 1").fetchone()
        # started_at lets a client notice that the server restarted since it last looked
        return JSONResponse({"ok": True, "started_at": request.app.state.started_at})

    @app.get("/manifest.webmanifest")
    def manifest():
        return JSONResponse(
            {
                "name": "Expense Tracker",
                "short_name": "Expenses",
                "description": "Personal income and expense log",
                "start_url": "/",
                "scope": "/",
                "display": "standalone",
                "orientation": "portrait",
                "background_color": "#f6f7f9",
                "theme_color": "#1f6feb",
                "icons": [
                    {"src": "/static/icons/icon-192.png", "sizes": "192x192", "type": "image/png"},
                    {"src": "/static/icons/icon-512.png", "sizes": "512x512", "type": "image/png"},
                    {
                        "src": "/static/icons/icon-maskable-512.png",
                        "sizes": "512x512",
                        "type": "image/png",
                        "purpose": "maskable",
                    },
                ],
                "shortcuts": [
                    {"name": "Add entry", "url": "/add"},
                    {"name": "Review", "url": "/review"},
                    {"name": "Stats", "url": "/stats"},
                ],
            },
            media_type="application/manifest+json",
        )

    @app.get("/sw.js")
    def service_worker():
        # Served from the root so it can control the whole app.
        return FileResponse(
            BASE_DIR / "static" / "sw.js",
            media_type="text/javascript",
            headers={"Service-Worker-Allowed": "/", "Cache-Control": "no-cache"},
        )

    @app.get("/login", response_class=HTMLResponse)
    def login_form(request: Request, conn: sqlite3.Connection = Depends(get_db)):
        if request.session.get("uid"):  # already signed in: a stale login page would only fail its CSRF check
            return RedirectResponse("/", status_code=303)
        configured = bool(db.list_users(conn))
        return render(request, "login.html", {"configured": configured, "error": None})

    @app.post("/login", response_class=HTMLResponse)
    def login_submit(
        request: Request,
        username: str = Form(""),
        password: str = Form(""),
        csrf: str = Form(""),
        conn: sqlite3.Connection = Depends(get_db),
    ):
        security.verify_csrf(request.session, csrf)
        if not db.list_users(conn):
            return render(request, "login.html", {"configured": False, "error": None}, status=403)
        # The lock is per username, so one person failing does not lock out the other.
        key = username.strip().lower()[:64]
        limiter: security.LoginLimiter = request.app.state.limiter
        wait = limiter.seconds_locked(key)
        if wait:
            return render(
                request,
                "login.html",
                {"configured": True, "error": f"Too many attempts. Try again in {wait}s.", "typed_username": username},
                status=429,
            )
        user = db.get_user_by_name(conn, username)
        # Always run one password check so timing does not reveal whether the user exists.
        valid = security.verify_password(
            password, user["password_hash"] if user else security.DUMMY_HASH
        )
        if user is None or not valid:
            limiter.record_failure(key)
            return render(
                request,
                "login.html",
                {"configured": True, "error": "Wrong username or password.", "typed_username": username},
                status=401,
            )
        limiter.record_success(key)
        request.session.clear()
        request.session["uid"] = user["id"]
        request.session["username"] = user["username"]
        return RedirectResponse("/", status_code=303)

    @app.post("/logout")
    def logout(request: Request, csrf: str = Form("")):
        security.verify_csrf(request.session, csrf)
        request.session.clear()
        return RedirectResponse("/login", status_code=303)

    # ---- authenticated routes ------------------------------------------------------------

    def filtered_entries(conn, user, start, end, filters):
        return search_entries(conn, user["id"], start, end, filters)

    @app.get("/", response_class=HTMLResponse)
    def index(
        request: Request,
        month: str | None = None,
        conn: sqlite3.Connection = Depends(get_db),
        user: sqlite3.Row = Depends(current_user),
    ):
        data = home_data(conn, user["id"], month)
        return render(
            request,
            "index.html",
            {
                **data,
                "mail_problems": mail_problems(conn, user["id"]),
                "gradient": stats.conic_gradient(data["breakdown"]["groups"]),
            },
        )

    @app.get("/entries", response_class=HTMLResponse)
    def entries_page(
        request: Request,
        month: str | None = None,
        q: str = "",
        category: str = "",
        direction: str = "",
        status: str = "",
        min_amount: str = "",
        max_amount: str = "",
        conn: sqlite3.Connection = Depends(get_db),
        user: sqlite3.Row = Depends(current_user),
    ):
        data = entries_listing(
            conn, user["id"], month, q=q, category=category, direction=direction, status=status,
            min_amount=min_amount, max_amount=max_amount,
        )
        filters = data["filters"]
        active_filters = {k: v for k, v in filters.items() if v}
        return render(
            request,
            "entries.html",
            {
                **{k: data[k] for k in ("days", "count", "month", "prev_month", "next_month", "income", "expense", "net", "filters")},
                "filters_active": bool(active_filters),
                "other_filters_active": bool(
                    filters["q"] or filters["category"] or filters["min_amount"] or filters["max_amount"]
                ),
                "filter_qs": urlencode(active_filters),
                "filter_error": data["filter_error"],
                "categories": category_choices(conn, user["id"]),
            },
        )

    @app.get("/stats", response_class=HTMLResponse)
    def stats_page(
        request: Request,
        month: str | None = None,
        span: int = 1,
        conn: sqlite3.Connection = Depends(get_db),
        user: sqlite3.Row = Depends(current_user),
    ):
        data = stats_data(conn, user["id"], month, span)
        return render(
            request,
            "stats.html",
            {
                **data,
                "expense_gradient": stats.conic_gradient(data["expense"]["groups"]),
                "income_gradient": stats.conic_gradient(data["income"]["groups"]),
            },
        )

    @app.get("/more", response_class=HTMLResponse)
    def more_page(request: Request, user: sqlite3.Row = Depends(current_user)):
        return render(request, "more.html")

    @app.get("/add", response_class=HTMLResponse)
    def add_form(
        request: Request,
        conn: sqlite3.Connection = Depends(get_db),
        user: sqlite3.Row = Depends(current_user),
    ):
        values = {
            "direction": "expense",
            "amount": "",
            "occurred_on": config.today().isoformat(),
            "counterparty": "",
            "category": "",
            "note": "",
        }
        return render(
            request,
            "add.html",
            {"values": values, "error": None, "categories": category_choices(conn, user["id"])},
        )

    @app.post("/add", response_class=HTMLResponse)
    def add_submit(
        request: Request,
        direction: str = Form(""),
        amount: str = Form(""),
        occurred_on: str = Form(""),
        counterparty: str = Form(""),
        category: str = Form(""),
        note: str = Form(""),
        csrf: str = Form(""),
        conn: sqlite3.Connection = Depends(get_db),
        user: sqlite3.Row = Depends(current_user),
    ):
        security.verify_csrf(request.session, csrf)
        values = {
            "direction": direction,
            "amount": amount,
            "occurred_on": occurred_on,
            "counterparty": counterparty.strip(),
            "category": category.strip(),
            "note": note.strip(),
        }

        def fail(message: str):
            return render(
                request,
                "add.html",
                {
                    "values": values,
                    "error": message,
                    "categories": category_choices(conn, user["id"], values["category"]),
                },
                status=400,
            )

        clean, error = validate_entry_form(values)
        if error:
            return fail(error)
        duplicate = insert_entry(conn, user["id"], clean, values)
        message = "Saved."
        if duplicate:
            message += " Another entry with the same type, amount and date already exists."
        request.session["flash"] = message
        return RedirectResponse(f"/?month={clean['when'].strftime('%Y-%m')}", status_code=303)

    def get_editable_entry(conn: sqlite3.Connection, user: sqlite3.Row, entry_id: str) -> sqlite3.Row:
        return editable_entry(conn, user["id"], entry_id)

    @app.get("/entries/{entry_id}/edit", response_class=HTMLResponse)
    def edit_form(
        request: Request,
        entry_id: str,
        conn: sqlite3.Connection = Depends(get_db),
        user: sqlite3.Row = Depends(current_user),
    ):
        row = get_editable_entry(conn, user, entry_id)
        values = {
            "direction": row["direction"],
            "amount": f"{row['amount_minor'] // 100}.{row['amount_minor'] % 100:02d}",
            "occurred_on": row["occurred_on"],
            "counterparty": row["counterparty"] or "",
            "category": row["category"] or "",
            "note": row["note"] or "",
        }
        return render(
            request,
            "add.html",
            {
                "values": values,
                "error": None,
                "categories": category_choices(conn, user["id"], values["category"]),
                "title": "Edit entry",
                "form_action": f"/entries/{entry_id}/edit",
                "submit_label": "Save changes",
                "joined": joined_entries(conn, user["id"], entry_id),
            },
        )

    @app.post("/entries/{entry_id}/edit", response_class=HTMLResponse)
    def edit_submit(
        request: Request,
        entry_id: str,
        direction: str = Form(""),
        amount: str = Form(""),
        occurred_on: str = Form(""),
        counterparty: str = Form(""),
        category: str = Form(""),
        note: str = Form(""),
        csrf: str = Form(""),
        conn: sqlite3.Connection = Depends(get_db),
        user: sqlite3.Row = Depends(current_user),
    ):
        security.verify_csrf(request.session, csrf)
        row = get_editable_entry(conn, user, entry_id)
        values = {
            "direction": direction,
            "amount": amount,
            "occurred_on": occurred_on,
            "counterparty": counterparty.strip(),
            "category": category.strip(),
            "note": note.strip(),
        }
        clean, error = validate_entry_form(values)
        if error:
            return render(
                request,
                "add.html",
                {
                    "values": values,
                    "error": error,
                    "categories": category_choices(conn, user["id"], values["category"]),
                    "title": "Edit entry",
                    "form_action": f"/entries/{entry_id}/edit",
                    "submit_label": "Save changes",
                },
                status=400,
            )
        update_entry(conn, user["id"], entry_id, row, clean, values)
        request.session["flash"] = "Entry updated."
        return RedirectResponse(f"/?month={clean['when'].strftime('%Y-%m')}", status_code=303)

    @app.post("/entries/{entry_id}/delete")
    def delete_entry(
        request: Request,
        entry_id: str,
        csrf: str = Form(""),
        conn: sqlite3.Connection = Depends(get_db),
        user: sqlite3.Row = Depends(current_user),
    ):
        security.verify_csrf(request.session, csrf)
        delete_entry_row(conn, user["id"], entry_id)
        request.session["flash"] = "Entry deleted."
        return RedirectResponse("/", status_code=303)

    # ---- categories ----------------------------------------------------------------------

    def category_action(request: Request, csrf: str, action, success: str) -> RedirectResponse:
        security.verify_csrf(request.session, csrf)
        try:
            action()
            request.session["flash"] = success
        except ValueError as exc:
            request.session["flash"] = str(exc)
        return RedirectResponse("/categories", status_code=303)

    @app.get("/categories", response_class=HTMLResponse)
    def categories_page(
        request: Request,
        conn: sqlite3.Connection = Depends(get_db),
        user: sqlite3.Row = Depends(current_user),
    ):
        groups = categories.tree(conn, user["id"], include_hidden=True)
        counts = {
            row["category_id"]: row["n"]
            for row in conn.execute(
                "SELECT category_id, COUNT(*) AS n FROM entries WHERE user_id = ? AND status != 'rejected' "
                "AND category_id IS NOT NULL GROUP BY category_id",
                (user["id"],),
            ).fetchall()
        }
        return render(
            request,
            "categories.html",
            {
                "groups": groups,
                "counts": counts,
                "palette": categories.PALETTE,
            },
        )

    @app.post("/categories/add")
    def categories_add(
        request: Request,
        name: str = Form(""),
        direction: str = Form(""),
        csrf: str = Form(""),
        conn: sqlite3.Connection = Depends(get_db),
        user: sqlite3.Row = Depends(current_user),
    ):
        return category_action(
            request, csrf, lambda: categories.create(conn, user["id"], name, direction), "Category added."
        )

    @app.post("/categories/{category_id}/rename")
    def categories_rename(
        request: Request,
        category_id: int,
        name: str = Form(""),
        csrf: str = Form(""),
        conn: sqlite3.Connection = Depends(get_db),
        user: sqlite3.Row = Depends(current_user),
    ):
        return category_action(
            request, csrf, lambda: categories.rename(conn, user["id"], category_id, name), "Category renamed."
        )

    @app.post("/categories/{category_id}/hide")
    def categories_hide(
        request: Request,
        category_id: int,
        hidden: str = Form("1"),
        csrf: str = Form(""),
        conn: sqlite3.Connection = Depends(get_db),
        user: sqlite3.Row = Depends(current_user),
    ):
        hide = hidden == "1"
        return category_action(
            request,
            csrf,
            lambda: categories.set_hidden(conn, user["id"], category_id, hide),
            "Category hidden from the pickers." if hide else "Category shown again.",
        )

    @app.post("/categories/{category_id}/delete")
    def categories_delete(
        request: Request,
        category_id: int,
        csrf: str = Form(""),
        conn: sqlite3.Connection = Depends(get_db),
        user: sqlite3.Row = Depends(current_user),
    ):
        return category_action(
            request, csrf, lambda: categories.delete(conn, user["id"], category_id), "Category deleted."
        )

    @app.post("/categories/{category_id}/color")
    def categories_color(
        request: Request,
        category_id: int,
        color: str = Form(""),
        csrf: str = Form(""),
        conn: sqlite3.Connection = Depends(get_db),
        user: sqlite3.Row = Depends(current_user),
    ):
        return category_action(
            request, csrf, lambda: categories.set_color(conn, user["id"], category_id, color), "Colour changed."
        )

    # ---- phone notifications -------------------------------------------------------------

    notify_lock = threading.Lock()  # one notification at a time, so the reader is never "busy"

    def run_notification(user_id: int, clean: dict) -> None:
        """Read one notification in the background. Never raises: the phone already got its answer."""
        try:
            with closing(db.connect(app.state.db_path)) as conn, notify_lock:
                since = (datetime.now(timezone.utc) - timedelta(days=1)).isoformat(timespec="seconds")
                used = conn.execute(
                    "SELECT COUNT(*) FROM source_items WHERE user_id = ? AND source_type = 'notification' "
                    "AND prefilter_result = 'passed' AND decision NOT IN ('duplicate_content') AND created_at >= ?",
                    (user_id, since),
                ).fetchone()[0]
                ingest.process_notification(
                    conn,
                    extractor,
                    user_id=user_id,
                    today=config.today(),
                    llm_budget=max(0, notify_limit - used),
                    categorizer=categorizer,
                    **clean,
                )
        except Exception:
            logging.getLogger("expense.notify").exception("notification processing failed")

    @app.post("/api/notifications")
    async def api_notifications(request: Request, background: BackgroundTasks):
        declared = request.headers.get("content-length")
        if declared and declared.isdigit() and int(declared) > notify.MAX_BODY_BYTES:
            return JSONResponse({"error": "Body too large."}, status_code=413)
        body = await request.body()
        if len(body) > notify.MAX_BODY_BYTES:
            return JSONResponse({"error": "Body too large."}, status_code=413)
        with closing(db.connect(app.state.db_path)) as conn:
            user_id = request.session.get("uid")
            user = db.get_user(conn, user_id) if user_id else None
            if user is None:
                return unauthorized()
            # A page on another site cannot post JSON with our cookie, which is the second guard after SameSite=Strict.
            if not request.headers.get("content-type", "").lower().startswith("application/json"):
                return JSONResponse({"error": "Send the body as application/json."}, status_code=415)
            try:
                data = json.loads(body)
            except ValueError:
                return JSONResponse({"error": "The body must be JSON."}, status_code=400)
            clean, error = notify.parse_payload(data)
            if error:
                return JSONResponse({"error": error}, status_code=422)
            # The LINE poller (scripts/poll_line.py) is not an Android app, so it needs no allow-list entry.
            if clean["package"] != kbank.LINE_PACKAGE and not notify.is_allowed(conn, user["id"], clean["package"]):
                return JSONResponse({"status": "ignored", "reason": "app is not on the allow-list"})
            # Testing only: a stand-in app (EXPENSE_NOTIFY_ALIASES) is read as the real one, after its own allow check.
            clean["package"] = config.notify_aliases().get(clean["package"], clean["package"])
            # The bank's own texts are read locally, so they work even while the reader is switched off.
            bank_text = (
                kbank.parse(clean["package"], clean["title"], clean["text"]) is not None
                or truemoney.parse(clean["package"], clean["title"], clean["text"], clean["posted_at"]) is not None
            )
            disabled = None if bank_text else disabled_reason(user)
            if disabled:
                return JSONResponse({"error": disabled}, status_code=503)
            user_id = int(user["id"])
        background.add_task(run_notification, user_id, clean)
        return JSONResponse({"status": "accepted"}, status_code=202)

    release_dir = config.app_release_dir(path)

    def session_user(request: Request):
        """The signed-in user of the web session cookie, or None. The Android app sends the same cookie."""
        user_id = request.session.get("uid")
        if not user_id:
            return None
        with closing(db.connect(app.state.db_path)) as conn:
            return db.get_user(conn, user_id)

    def unauthorized():
        return JSONResponse({"error": "Not signed in."}, status_code=401)

    @app.get("/api/notifications/apps")
    def api_notification_apps(request: Request):
        """The apps whose notifications the phone should forward. The phone forwards nothing else."""
        user = session_user(request)
        if user is None:
            return unauthorized()
        with closing(db.connect(app.state.db_path)) as conn:
            return JSONResponse({"packages": [row["package"] for row in notify.list_apps(conn, user["id"])]})

    @app.get("/api/photos/albums")
    def api_photo_albums(request: Request):
        """The phone albums to watch for slips. The phone sends no photo from any other album."""
        user = session_user(request)
        if user is None:
            return unauthorized()
        with closing(db.connect(app.state.db_path)) as conn:
            return JSONResponse({"albums": [row["album"] for row in notify.list_albums(conn, user["id"])]})

    photo_lock = threading.Lock()  # the reader takes one photo at a time

    @app.post("/api/photos")
    def api_photos(
        request: Request,
        file: UploadFile = File(...),
        album: str = Form(""),
        taken_at: str = Form(""),
    ):
        """One photo from the phone. Answers after reading it, so the phone knows whether to retry."""
        user = session_user(request)
        if user is None:
            return unauthorized()
        # A custom header cannot be sent by another site's form, the second guard after SameSite=Strict.
        if request.headers.get("x-expense-app") != "1":
            return JSONResponse({"error": "Send this from the Expense app."}, status_code=415)
        album = " ".join(album.split())[: notify.MAX_ALBUM_NAME]
        with closing(db.connect(app.state.db_path)) as conn:
            if not notify.album_allowed(conn, user["id"], album):
                return JSONResponse({"status": "ignored", "reason": "album is not on the allow-list"})
            disabled = disabled_reason(user)
            if disabled:
                return JSONResponse({"error": disabled}, status_code=503)
            since = (datetime.now(timezone.utc) - timedelta(days=1)).isoformat(timespec="seconds")
            used = conn.execute(
                "SELECT COUNT(*) FROM source_items WHERE user_id = ? AND source_type = 'photo' AND created_at >= ?",
                (user["id"], since),
            ).fetchone()[0]
            if used >= config.photo_daily_limit():
                return JSONResponse({"error": "Daily limit of slip photos reached."}, status_code=429)
            raw = file.file.read(extract.MAX_UPLOAD_BYTES + 1)
            if len(raw) > extract.MAX_UPLOAD_BYTES:
                return JSONResponse({"error": "The photo is larger than 10 MB."}, status_code=413)
            try:
                image, _ = extract.sanitize_image(raw)
            except extract.ExtractionError as exc:
                return JSONResponse({"error": str(exc)}, status_code=422)
            if not photo_lock.acquire(timeout=120):
                return JSONResponse({"error": "The reader is busy."}, status_code=503)
            try:
                result = ingest.process_photo(
                    conn, extractor, user_id=int(user["id"]), image=image, album=album,
                    taken_at=notify.parse_time(taken_at), today=config.today(), categorizer=categorizer,
                )  # fmt: skip
            except extract.ExtractionError as exc:
                logging.getLogger("expense.photos").warning("photo not read: %s", exc)  # the message is safe to show
                return JSONResponse({"error": str(exc)}, status_code=502)
            except Exception:
                logging.getLogger("expense.photos").exception("photo processing failed")
                return JSONResponse({"error": "Reading the photo failed."}, status_code=502)
            finally:
                photo_lock.release()
        return JSONResponse({"status": result})

    @app.get("/api/app/latest")
    def api_app_latest(request: Request):
        if session_user(request) is None:
            return unauthorized()
        release = releases.latest(release_dir)
        if release is None:
            return JSONResponse({"error": "No release is published."}, status_code=404)
        return JSONResponse(release.as_json())

    @app.get("/api/app/download")
    def api_app_download(request: Request):
        if session_user(request) is None:
            return unauthorized()
        release = releases.latest(release_dir)
        if release is None:
            return JSONResponse({"error": "No release is published."}, status_code=404)
        return FileResponse(
            release.path,
            media_type="application/vnd.android.package-archive",
            filename=release.path.name,
        )

    def render_devices(request, conn, user, error=None, status=200):
        return render(
            request,
            "devices.html",
            {
                "apps": notify.list_apps(conn, user["id"]),
                "albums": notify.list_albums(conn, user["id"]),
                "error": error,
                "disabled": disabled_reason(user),
            },
            status=status,
        )

    @app.get("/devices", response_class=HTMLResponse)
    def devices_page(
        request: Request,
        conn: sqlite3.Connection = Depends(get_db),
        user: sqlite3.Row = Depends(current_user),
    ):
        return render_devices(request, conn, user)

    def devices_action(request: Request, csrf: str, action, message: str):
        security.verify_csrf(request.session, csrf)
        try:
            if not action():
                raise HTTPException(status_code=404, detail="Not found.")
            request.session["flash"] = message
        except ValueError as exc:
            request.session["flash"] = str(exc)
        return RedirectResponse("/devices", status_code=303)

    @app.post("/devices/apps/add")
    def devices_app_add(
        request: Request,
        package: str = Form(""),
        label: str = Form(""),
        csrf: str = Form(""),
        conn: sqlite3.Connection = Depends(get_db),
        user: sqlite3.Row = Depends(current_user),
    ):
        return devices_action(
            request, csrf, lambda: notify.add_app(conn, user["id"], package, label) or True, "App added."
        )

    @app.post("/devices/apps/remove")
    def devices_app_remove(
        request: Request,
        package: str = Form(""),
        csrf: str = Form(""),
        conn: sqlite3.Connection = Depends(get_db),
        user: sqlite3.Row = Depends(current_user),
    ):
        return devices_action(
            request, csrf, lambda: notify.remove_app(conn, user["id"], package.strip()), "App removed."
        )

    @app.post("/devices/albums/add")
    def devices_album_add(
        request: Request,
        album: str = Form(""),
        csrf: str = Form(""),
        conn: sqlite3.Connection = Depends(get_db),
        user: sqlite3.Row = Depends(current_user),
    ):
        return devices_action(
            request, csrf, lambda: notify.add_album(conn, user["id"], album) or True, "Album added."
        )

    @app.post("/devices/albums/remove")
    def devices_album_remove(
        request: Request,
        album: str = Form(""),
        csrf: str = Form(""),
        conn: sqlite3.Connection = Depends(get_db),
        user: sqlite3.Row = Depends(current_user),
    ):
        return devices_action(
            request, csrf, lambda: notify.remove_album(conn, user["id"], album.strip()), "Album removed."
        )

    # ---- recurring entries ---------------------------------------------------------------

    def render_recurring(request, conn, user, values, error=None, status=200):
        return render(
            request,
            "recurring.html",
            {
                "rules": recurring.list_rules(conn, user["id"], config.today()),
                "values": values,
                "error": error,
                "categories": category_choices(conn, user["id"], values.get("category")),
            },
            status=status,
        )

    def blank_recurring_values() -> dict:
        return {
            "direction": "expense", "amount": "", "counterparty": "", "category": "", "note": "",
            "frequency": "monthly", "start_date": config.today().isoformat(), "end_date": "",
            "auto_confirm": "",
        }  # fmt: skip

    @app.get("/recurring", response_class=HTMLResponse)
    def recurring_page(
        request: Request,
        conn: sqlite3.Connection = Depends(get_db),
        user: sqlite3.Row = Depends(current_user),
    ):
        return render_recurring(request, conn, user, blank_recurring_values())

    @app.post("/recurring/add", response_class=HTMLResponse)
    def recurring_add(
        request: Request,
        direction: str = Form(""),
        amount: str = Form(""),
        counterparty: str = Form(""),
        category: str = Form(""),
        note: str = Form(""),
        frequency: str = Form(""),
        start_date: str = Form(""),
        end_date: str = Form(""),
        auto_confirm: str = Form(""),
        wait_for_charge: str = Form(""),
        csrf: str = Form(""),
        conn: sqlite3.Connection = Depends(get_db),
        user: sqlite3.Row = Depends(current_user),
    ):
        security.verify_csrf(request.session, csrf)
        values = {
            "direction": direction, "amount": amount, "counterparty": counterparty.strip(),
            "category": category.strip(), "note": note.strip(), "frequency": frequency,
            "start_date": start_date, "end_date": end_date, "auto_confirm": auto_confirm,
            "wait_for_charge": wait_for_charge,
        }  # fmt: skip
        clean, error = recurring.validate(values, config.today())
        if error:
            return render_recurring(request, conn, user, values, error, status=400)
        recurring.create_rule(conn, user["id"], clean)
        # A rule whose first date is today or earlier is due straight away.
        created = recurring.generate_due(conn, config.today(), user["id"])
        request.session["flash"] = "Rule saved." + (f" {created} entr{'y' if created == 1 else 'ies'} created, see Review." if created else "")
        return RedirectResponse("/recurring", status_code=303)

    def rule_action(request: Request, conn, user, rule_id: int, csrf: str, action, message: str):
        security.verify_csrf(request.session, csrf)
        if not action():
            raise HTTPException(status_code=404, detail="Rule not found.")
        request.session["flash"] = message
        return RedirectResponse("/recurring", status_code=303)

    @app.post("/recurring/run")
    def recurring_run(
        request: Request,
        csrf: str = Form(""),
        conn: sqlite3.Connection = Depends(get_db),
        user: sqlite3.Row = Depends(current_user),
    ):
        security.verify_csrf(request.session, csrf)
        created = recurring.generate_due(conn, config.today(), user["id"])
        request.session["flash"] = (
            f"{created} entr{'y' if created == 1 else 'ies'} created, see Review." if created else "Nothing is due."
        )
        return RedirectResponse("/recurring", status_code=303)

    @app.post("/recurring/{rule_id}/pause")
    def recurring_pause(
        request: Request,
        rule_id: int,
        active: str = Form("0"),
        csrf: str = Form(""),
        conn: sqlite3.Connection = Depends(get_db),
        user: sqlite3.Row = Depends(current_user),
    ):
        on = active == "1"
        return rule_action(
            request, conn, user, rule_id, csrf,
            lambda: recurring.set_active(conn, user["id"], rule_id, on),
            "Rule resumed." if on else "Rule paused.",
        )  # fmt: skip

    @app.post("/recurring/{rule_id}/delete")
    def recurring_delete(
        request: Request,
        rule_id: int,
        csrf: str = Form(""),
        conn: sqlite3.Connection = Depends(get_db),
        user: sqlite3.Row = Depends(current_user),
    ):
        return rule_action(
            request, conn, user, rule_id, csrf,
            lambda: recurring.delete_rule(conn, user["id"], rule_id),
            "Rule deleted. Entries it already created were kept.",
        )  # fmt: skip

    # ---- statement import ----------------------------------------------------------------

    def render_import_upload(request, conn, user, error=None, status=200):
        imports.purge_stale(conn, user["id"])
        return render(
            request,
            "import_upload.html",
            {"error": error, "batches": imports.recent_batches(conn, user["id"])},
            status=status,
        )

    def get_batch(conn: sqlite3.Connection, user: sqlite3.Row, batch_id: str) -> sqlite3.Row:
        batch = imports.get_batch(conn, user["id"], batch_id)
        if batch is None:
            raise HTTPException(status_code=404, detail="Import not found.")
        return batch

    def render_mapping(request, conn, user, batch, mapping, error=None, status=200):
        table = imports.table_of(batch)
        headers = table[0] if mapping.has_header and table else []
        width = len(table[0]) if table else 0
        columns = [
            {"index": i, "label": f"Column {i + 1}" + (f": {headers[i][:40]}" if i < len(headers) and headers[i] else "")}
            for i in range(width)
        ]
        return render(
            request,
            "import_map.html",
            {
                "batch": batch,
                "m": mapping,
                "columns": columns,
                "preview": table[: 9 if mapping.has_header else 8],
                "total_rows": len(table) - (1 if mapping.has_header else 0),
                "presets": imports.list_presets(conn, user["id"]),
                "error": error,
            },
            status=status,
        )

    @app.get("/import", response_class=HTMLResponse)
    def import_form(
        request: Request,
        conn: sqlite3.Connection = Depends(get_db),
        user: sqlite3.Row = Depends(current_user),
    ):
        return render_import_upload(request, conn, user)

    @app.post("/import", response_class=HTMLResponse)
    def import_upload(
        request: Request,
        csrf: str = Form(""),
        password: str = Form(""),  # only for PDF statements; used to open the file and never stored
        file: UploadFile = File(...),
        conn: sqlite3.Connection = Depends(get_db),
        user: sqlite3.Row = Depends(current_user),
    ):
        security.verify_csrf(request.session, csrf)
        data = file.file.read(statement.MAX_BYTES + 1)
        try:
            table = statement.read_table(file.filename or "", data, password)
        except statement.StatementError as exc:
            return render_import_upload(request, conn, user, str(exc), status=400)
        previous = imports.already_imported(conn, user["id"], table)
        if previous:
            return render_import_upload(
                request,
                conn,
                user,
                f"This exact file was already imported on {previous['created_at'][:10]}. "
                "Undo that import first if you want to import it again.",
                status=400,
            )
        batch_id = imports.create_batch(conn, user["id"], file.filename or "", table)
        return RedirectResponse(f"/import/{batch_id}", status_code=303)

    @app.get("/import/{batch_id}", response_class=HTMLResponse)
    def import_map(
        request: Request,
        batch_id: str,
        preset: int | None = None,
        conn: sqlite3.Connection = Depends(get_db),
        user: sqlite3.Row = Depends(current_user),
    ):
        batch = get_batch(conn, user, batch_id)
        if batch["status"] != "mapping":
            return RedirectResponse(f"/import/{batch_id}/result", status_code=303)
        table = imports.table_of(batch)
        mapping = statement.guess_mapping(table)
        saved = imports.get_preset(conn, user["id"], preset) if preset else None
        if saved:
            try:
                mapping = statement.Mapping.from_dict(saved, len(table[0]))
            except ValueError:
                pass  # a preset for a file with fewer columns: keep the guess
        return render_mapping(request, conn, user, batch, mapping)

    @app.post("/import/{batch_id}/run", response_class=HTMLResponse)
    def import_run(
        request: Request,
        batch_id: str,
        has_header: str = Form(""),
        date_col: str = Form(""),
        description_col: str = Form(""),
        ref_col: str = Form(""),
        amount_mode: str = Form("signed"),
        amount_col: str = Form(""),
        debit_col: str = Form(""),
        credit_col: str = Form(""),
        negative_is_expense: str = Form("1"),
        date_order: str = Form("auto"),
        preset_name: str = Form(""),
        csrf: str = Form(""),
        conn: sqlite3.Connection = Depends(get_db),
        user: sqlite3.Row = Depends(current_user),
    ):
        security.verify_csrf(request.session, csrf)
        batch = get_batch(conn, user, batch_id)
        if batch["status"] != "mapping":
            return RedirectResponse(f"/import/{batch_id}/result", status_code=303)
        table = imports.table_of(batch)
        raw = {
            "has_header": has_header, "date_col": date_col, "description_col": description_col,
            "ref_col": ref_col, "amount_mode": amount_mode, "amount_col": amount_col,
            "debit_col": debit_col, "credit_col": credit_col, "negative_is_expense": negative_is_expense,
            "date_order": date_order,
        }  # fmt: skip
        try:
            mapping = statement.Mapping.from_dict(raw, len(table[0]))
            if preset_name.strip():
                imports.save_preset(conn, user["id"], preset_name, mapping)
        except ValueError as exc:
            fallback = statement.guess_mapping(table)
            fallback.has_header = has_header.lower() in ("1", "true", "on", "yes")
            return render_mapping(request, conn, user, batch, fallback, str(exc), status=400)
        parsed = statement.apply_mapping(table, mapping, config.today())
        if not parsed.rows:
            reason = "; ".join(f"line {n}: {why}" for n, why in parsed.skipped[:3]) or "no data rows"
            return render_mapping(
                request, conn, user, batch, mapping,
                f"No rows could be read with these settings ({reason}). Check the columns and try again.",
                status=400,
            )  # fmt: skip
        imports.run_import(conn, user["id"], batch, mapping, config.today(), parsed=parsed)
        return RedirectResponse(f"/import/{batch_id}/result", status_code=303)

    @app.get("/import/{batch_id}/result", response_class=HTMLResponse)
    def import_result(
        request: Request,
        batch_id: str,
        conn: sqlite3.Connection = Depends(get_db),
        user: sqlite3.Row = Depends(current_user),
    ):
        batch = get_batch(conn, user, batch_id)
        if batch["status"] == "mapping":
            return RedirectResponse(f"/import/{batch_id}", status_code=303)
        return render(
            request,
            "import_result.html",
            {
                "batch": batch,
                "result": json.loads(batch["result_json"] or "{}"),
                "counts": imports.waiting_counts(conn, user["id"], batch_id),
            },
        )

    @app.post("/import/{batch_id}/confirm")
    def import_confirm(
        request: Request,
        batch_id: str,
        csrf: str = Form(""),
        conn: sqlite3.Connection = Depends(get_db),
        user: sqlite3.Row = Depends(current_user),
    ):
        security.verify_csrf(request.session, csrf)
        get_batch(conn, user, batch_id)
        count = imports.confirm_clean(conn, user["id"], batch_id)
        request.session["flash"] = f"Confirmed {count} entr{'y' if count == 1 else 'ies'}."
        return RedirectResponse(f"/import/{batch_id}/result", status_code=303)

    @app.post("/import/{batch_id}/undo")
    def import_undo(
        request: Request,
        batch_id: str,
        csrf: str = Form(""),
        conn: sqlite3.Connection = Depends(get_db),
        user: sqlite3.Row = Depends(current_user),
    ):
        security.verify_csrf(request.session, csrf)
        batch = get_batch(conn, user, batch_id)
        if batch["status"] != "done":
            raise HTTPException(status_code=404, detail="Import not found.")
        count = imports.undo(conn, user["id"], batch_id)
        request.session["flash"] = f"Import undone: {count} waiting entr{'y' if count == 1 else 'ies'} removed."
        return RedirectResponse(f"/import/{batch_id}/result", status_code=303)

    # ---- receipt photos (Phase 2) --------------------------------------------------------

    def disabled_reason(user: sqlite3.Row) -> str | None:
        if extractor is None:
            return "Receipt reading is not switched on yet."
        if user["username"].lower() not in allowed_users:
            return "Receipt reading is not enabled for your account."
        return None

    def get_upload(conn: sqlite3.Connection, user: sqlite3.Row, upload_id: str) -> sqlite3.Row:
        row = conn.execute(
            "SELECT * FROM receipt_uploads WHERE id = ? AND user_id = ? AND status = 'pending'",
            (upload_id, user["id"]),
        ).fetchone()
        if row is None:
            raise HTTPException(status_code=404, detail="Not found.")
        return row

    def close_upload(conn: sqlite3.Connection, row: sqlite3.Row, status: str, error: str | None = None):
        if row["image_path"]:
            try:
                Path(row["image_path"]).unlink(missing_ok=True)
            except OSError:
                pass
        conn.execute(
            "UPDATE receipt_uploads SET status = ?, error = ?, image_path = NULL, updated_at = ? "
            "WHERE id = ?",
            (status, error, _now_iso(), row["id"]),
        )
        conn.commit()

    def purge_stale(conn: sqlite3.Connection, user_id: int) -> None:
        cutoff = (datetime.now(timezone.utc) - timedelta(days=7)).isoformat(timespec="seconds")
        stale = conn.execute(
            "SELECT * FROM receipt_uploads WHERE user_id = ? AND status = 'pending' AND created_at < ?",
            (user_id, cutoff),
        ).fetchall()
        for row in stale:
            close_upload(conn, row, "discarded", "expired")

    def review_values(extraction: dict) -> dict[str, str]:
        minor = extraction.get("amount_minor")
        return {
            "direction": extraction.get("direction") or "",
            "amount": f"{minor // 100}.{minor % 100:02d}" if isinstance(minor, int) else "",
            "occurred_on": extraction.get("occurred_on") or "",
            "counterparty": extraction.get("counterparty") or "",
            "category": "",
            "note": extraction.get("description") or "",
        }

    def render_form(request, conn, user, *, extraction, values, save_url, discard_url, title,
                    image_url=None, error=None, status=200):  # fmt: skip
        parsed = extract.Extraction(**extraction) if extraction else None
        return render(
            request,
            "receipt_review.html",
            {
                "title": title,
                "save_url": save_url,
                "discard_url": discard_url,
                "image_url": image_url,
                "values": values,
                "error": error,
                "warnings": parsed.warnings() if parsed else [],
                "reason": parsed.reason if parsed else "",
                "categories": category_choices(conn, user["id"], values["category"]),
            },
            status=status,
        )

    def render_review(request, conn, user, row, values, error=None, status=200):
        has_image = bool(row["image_path"]) and Path(row["image_path"]).is_file()
        return render_form(
            request,
            conn,
            user,
            extraction=json.loads(row["extraction_json"] or "{}"),
            values=values,
            save_url=f"/receipt/{row['id']}/save",
            discard_url=f"/receipt/{row['id']}/discard",
            title="Check receipt",
            image_url=f"/receipt/{row['id']}/image" if has_image else None,
            error=error,
            status=status,
        )

    def render_upload_page(request, conn, user, error=None, status=200):
        pending = conn.execute(
            "SELECT id, created_at FROM receipt_uploads WHERE user_id = ? AND status = 'pending' "
            "ORDER BY created_at DESC LIMIT 5",
            (user["id"],),
        ).fetchall()
        return render(
            request,
            "receipt_upload.html",
            {"disabled": disabled_reason(user), "pending": pending, "error": error},
            status=status,
        )

    def receive_receipt(conn: sqlite3.Connection, user: sqlite3.Row, raw: bytes) -> tuple[str | None, str | None, int]:
        """Store and read one receipt photo. Returns (upload id, None, 200) or (None, message, HTTP status)."""
        purge_stale(conn, user["id"])
        since = (datetime.now(timezone.utc) - timedelta(days=1)).isoformat(timespec="seconds")
        used = conn.execute(
            "SELECT COUNT(*) AS n FROM receipt_uploads WHERE user_id = ? AND created_at >= ?",
            (user["id"], since),
        ).fetchone()["n"]
        if used >= limit_per_day:
            return None, "Daily limit of receipt photos reached. Try tomorrow.", 429
        try:
            image, media_type = extract.sanitize_image(raw)
        except extract.ExtractionError as exc:
            return None, str(exc), 400
        upload_id = uuid.uuid4().hex
        receipts_dir.mkdir(parents=True, exist_ok=True)
        image_path = receipts_dir / f"{upload_id}.jpg"
        image_path.write_bytes(image)
        now = _now_iso()
        conn.execute(
            "INSERT INTO receipt_uploads (id, user_id, status, image_path, created_at, updated_at) "
            "VALUES (?, ?, 'pending', ?, ?, ?)",
            (upload_id, user["id"], str(image_path), now, now),
        )
        conn.commit()
        row = conn.execute("SELECT * FROM receipt_uploads WHERE id = ?", (upload_id,)).fetchone()
        try:
            result = extract.validate_extraction(extractor.extract(image, media_type, config.today()), config.today())
        except extract.ExtractionError as exc:
            close_upload(conn, row, "failed", str(exc))
            return None, str(exc), 502
        except Exception:
            close_upload(conn, row, "failed", "unexpected error")
            return None, "Reading the image failed unexpectedly.", 502
        conn.execute(
            "UPDATE receipt_uploads SET extraction_json = ?, updated_at = ? WHERE id = ?",
            (json.dumps(asdict(result)), _now_iso(), upload_id),
        )
        conn.commit()
        return upload_id, None, 200

    @app.get("/receipt", response_class=HTMLResponse)
    def receipt_form(
        request: Request,
        conn: sqlite3.Connection = Depends(get_db),
        user: sqlite3.Row = Depends(current_user),
    ):
        return render_upload_page(request, conn, user)

    @app.post("/receipt", response_class=HTMLResponse)
    def receipt_upload(
        request: Request,
        file: UploadFile = File(...),
        csrf: str = Form(""),
        conn: sqlite3.Connection = Depends(get_db),
        user: sqlite3.Row = Depends(current_user),
    ):
        security.verify_csrf(request.session, csrf)
        if disabled_reason(user):
            return render_upload_page(request, conn, user, status=403)
        raw = file.file.read(extract.MAX_UPLOAD_BYTES + 1)
        upload_id, error, status = receive_receipt(conn, user, raw)
        if error:
            return render_upload_page(request, conn, user, error, status)
        return RedirectResponse(f"/receipt/{upload_id}", status_code=303)

    @app.get("/receipt/{upload_id}", response_class=HTMLResponse)
    def receipt_review(
        request: Request,
        upload_id: str,
        conn: sqlite3.Connection = Depends(get_db),
        user: sqlite3.Row = Depends(current_user),
    ):
        row = get_upload(conn, user, upload_id)
        extraction = json.loads(row["extraction_json"] or "{}")
        return render_review(request, conn, user, row, review_values(extraction))

    @app.get("/receipt/{upload_id}/image")
    def receipt_image(
        upload_id: str,
        conn: sqlite3.Connection = Depends(get_db),
        user: sqlite3.Row = Depends(current_user),
    ):
        row = get_upload(conn, user, upload_id)
        if not row["image_path"] or not Path(row["image_path"]).is_file():
            raise HTTPException(status_code=404, detail="Not found.")
        return FileResponse(row["image_path"], media_type="image/jpeg")

    @app.post("/receipt/{upload_id}/save", response_class=HTMLResponse)
    def receipt_save(
        request: Request,
        upload_id: str,
        direction: str = Form(""),
        amount: str = Form(""),
        occurred_on: str = Form(""),
        counterparty: str = Form(""),
        category: str = Form(""),
        note: str = Form(""),
        csrf: str = Form(""),
        conn: sqlite3.Connection = Depends(get_db),
        user: sqlite3.Row = Depends(current_user),
    ):
        security.verify_csrf(request.session, csrf)
        row = get_upload(conn, user, upload_id)
        values = {
            "direction": direction,
            "amount": amount,
            "occurred_on": occurred_on,
            "counterparty": counterparty.strip(),
            "category": category.strip(),
            "note": note.strip(),
        }
        clean, error = validate_entry_form(values)
        if error:
            return render_review(request, conn, user, row, values, error, status=400)
        extraction = json.loads(row["extraction_json"] or "{}")
        duplicate = insert_entry(
            conn,
            user["id"],
            clean,
            values,
            receipt_upload_id=upload_id,
            txn_ref_raw=extraction.get("transaction_ref"),
        )
        close_upload(conn, row, "saved")
        message = "Saved from receipt."
        if duplicate:
            message += " Another entry with the same type, amount and date already exists."
        request.session["flash"] = message
        return RedirectResponse(f"/?month={clean['when'].strftime('%Y-%m')}", status_code=303)

    @app.post("/receipt/{upload_id}/discard")
    def receipt_discard(
        request: Request,
        upload_id: str,
        csrf: str = Form(""),
        conn: sqlite3.Connection = Depends(get_db),
        user: sqlite3.Row = Depends(current_user),
    ):
        security.verify_csrf(request.session, csrf)
        close_upload(conn, get_upload(conn, user, upload_id), "discarded")
        request.session["flash"] = "Receipt discarded."
        return RedirectResponse("/receipt", status_code=303)

    # ---- review queue (mail, later notifications) ----------------------------------------

    def get_pending_entry(conn: sqlite3.Connection, user: sqlite3.Row, entry_id: str) -> sqlite3.Row:
        return pending_entry(conn, user["id"], entry_id)

    def get_pending_source(conn: sqlite3.Connection, user: sqlite3.Row, source_id: str) -> sqlite3.Row:
        row = conn.execute(
            "SELECT * FROM source_items WHERE id = ? AND user_id = ? AND decision = 'pending'",
            (source_id, user["id"]),
        ).fetchone()
        if row is None:
            raise HTTPException(status_code=404, detail="Not found.")
        return row

    @app.get("/review", response_class=HTMLResponse)
    def review_queue(
        request: Request,
        conn: sqlite3.Connection = Depends(get_db),
        user: sqlite3.Row = Depends(current_user),
    ):
        pending, details = review_items(conn, user["id"])
        return render(request, "review.html", {"pending": pending, "details": details})

    def set_entry_status(request, conn, user, entry_id, status, message, next_url=""):
        set_status(conn, user["id"], entry_id, status)
        request.session["flash"] = message
        # Only a path on this site is allowed as the place to go back to.
        local = next_url.startswith("/") and not next_url.startswith("//") and "\\" not in next_url
        return RedirectResponse(next_url if local else "/review", status_code=303)

    @app.post("/review/confirm-all")
    def confirm_all(
        request: Request,
        csrf: str = Form(""),
        conn: sqlite3.Connection = Depends(get_db),
        user: sqlite3.Row = Depends(current_user),
    ):
        security.verify_csrf(request.session, csrf)
        done = confirm_all_pending(conn, user["id"])
        request.session["flash"] = f"Confirmed {done} entr{'y' if done == 1 else 'ies'}."
        return RedirectResponse("/review", status_code=303)

    @app.post("/entries/{entry_id}/confirm")
    def confirm_entry(
        request: Request,
        entry_id: str,
        csrf: str = Form(""),
        next: str = Form(""),
        conn: sqlite3.Connection = Depends(get_db),
        user: sqlite3.Row = Depends(current_user),
    ):
        security.verify_csrf(request.session, csrf)
        return set_entry_status(request, conn, user, entry_id, "confirmed", "Entry confirmed.", next)

    @app.post("/entries/{entry_id}/reject")
    def reject_entry(
        request: Request,
        entry_id: str,
        csrf: str = Form(""),
        next: str = Form(""),
        conn: sqlite3.Connection = Depends(get_db),
        user: sqlite3.Row = Depends(current_user),
    ):
        security.verify_csrf(request.session, csrf)
        return set_entry_status(request, conn, user, entry_id, "rejected", "Entry rejected.", next)

    @app.get("/entries/{entry_id}/join", response_class=HTMLResponse)
    def join_page(
        request: Request,
        entry_id: str,
        conn: sqlite3.Connection = Depends(get_db),
        user: sqlite3.Row = Depends(current_user),
    ):
        entry = editable_entry(conn, user["id"], entry_id)
        return render(request, "same_payment.html", {"e": entry, "candidates": join_candidates(conn, user["id"], entry_id)})

    @app.post("/entries/{entry_id}/join")
    def join_post(
        request: Request,
        entry_id: str,
        child: str = Form(""),
        csrf: str = Form(""),
        conn: sqlite3.Connection = Depends(get_db),
        user: sqlite3.Row = Depends(current_user),
    ):
        security.verify_csrf(request.session, csrf)
        join_entry(conn, user["id"], entry_id, child)
        request.session["flash"] = "Joined as the same payment."
        return RedirectResponse(f"/entries/{entry_id}/edit", status_code=303)

    @app.post("/entries/{entry_id}/unjoin")
    def unjoin_post(
        request: Request,
        entry_id: str,
        child: str = Form(""),
        csrf: str = Form(""),
        conn: sqlite3.Connection = Depends(get_db),
        user: sqlite3.Row = Depends(current_user),
    ):
        security.verify_csrf(request.session, csrf)
        unjoin_entry(conn, user["id"], entry_id, child)
        request.session["flash"] = "Unlinked. The entry is back in Review."
        return RedirectResponse(f"/entries/{entry_id}/edit", status_code=303)

    @app.post("/entries/{entry_id}/merge")
    def merge_entry(
        request: Request,
        entry_id: str,
        target: str = Form(""),
        csrf: str = Form(""),
        conn: sqlite3.Connection = Depends(get_db),
        user: sqlite3.Row = Depends(current_user),
    ):
        """The owner says this pending entry is the same payment as `target`."""
        security.verify_csrf(request.session, csrf)
        merge_pending(conn, user["id"], entry_id, target)
        request.session["flash"] = "Merged into the existing entry."
        return RedirectResponse("/review", status_code=303)

    @app.get("/inbox/{source_id}", response_class=HTMLResponse)
    def inbox_item(
        request: Request,
        source_id: str,
        conn: sqlite3.Connection = Depends(get_db),
        user: sqlite3.Row = Depends(current_user),
    ):
        row = get_pending_source(conn, user, source_id)
        extraction = json.loads(row["extraction_json"] or "{}")
        values = review_values(extraction)
        if not values["occurred_on"]:
            values["occurred_on"] = row["received_at"][:10]
        return render_form(
            request,
            conn,
            user,
            extraction=extraction,
            values=values,
            save_url=f"/inbox/{source_id}/save",
            discard_url=f"/inbox/{source_id}/discard",
            title=f"Complete details: {row['subject'] or 'email'}",
        )

    @app.post("/inbox/{source_id}/save", response_class=HTMLResponse)
    def inbox_save(
        request: Request,
        source_id: str,
        direction: str = Form(""),
        amount: str = Form(""),
        occurred_on: str = Form(""),
        counterparty: str = Form(""),
        category: str = Form(""),
        note: str = Form(""),
        csrf: str = Form(""),
        conn: sqlite3.Connection = Depends(get_db),
        user: sqlite3.Row = Depends(current_user),
    ):
        security.verify_csrf(request.session, csrf)
        row = get_pending_source(conn, user, source_id)
        values = {
            "direction": direction,
            "amount": amount,
            "occurred_on": occurred_on,
            "counterparty": counterparty.strip(),
            "category": category.strip(),
            "note": note.strip(),
        }
        extraction = json.loads(row["extraction_json"] or "{}")
        clean, error = validate_entry_form(values)
        if error:
            return render_form(
                request, conn, user, extraction=extraction, values=values,
                save_url=f"/inbox/{source_id}/save", discard_url=f"/inbox/{source_id}/discard",
                title=f"Complete details: {row['subject'] or 'email'}", error=error, status=400,
            )  # fmt: skip
        save_source_entry(conn, user["id"], source_id, extraction, clean, values)
        request.session["flash"] = "Saved from email."
        return RedirectResponse("/review", status_code=303)

    @app.post("/inbox/{source_id}/discard")
    def inbox_discard(
        request: Request,
        source_id: str,
        csrf: str = Form(""),
        conn: sqlite3.Connection = Depends(get_db),
        user: sqlite3.Row = Depends(current_user),
    ):
        security.verify_csrf(request.session, csrf)
        get_pending_source(conn, user, source_id)
        discard_source(conn, source_id)
        request.session["flash"] = "Item discarded."
        return RedirectResponse("/review", status_code=303)

    # ---- status: what works and what does not ----------------------------------------------------------

    def status_data(conn: sqlite3.Connection, user: sqlite3.Row) -> dict:
        return status.collect(
            conn, user, started_at=app.state.started_at, db_path=path, reader_ready=extractor is not None,
            reader_for_user=extractor is not None and user["username"].lower() in allowed_users, reader_test=app.state.reader_test,
        )  # fmt: skip

    def run_reader_test(user: sqlite3.Row) -> dict:
        """One real call to the reader. Refused when the reader is off or not allowed for this user."""
        reason = disabled_reason(user)
        if reason:
            return {"at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "ok": False, "seconds": 0, "message": reason}
        app.state.reader_test = status.reader_selftest(extractor, config.today())
        return app.state.reader_test

    @app.get("/status", response_class=HTMLResponse)
    def status_page(request: Request, conn: sqlite3.Connection = Depends(get_db), user: sqlite3.Row = Depends(current_user)):
        return render(request, "status.html", {"report": status_data(conn, user)})

    @app.post("/status/test-reader")
    def status_test_reader(
        request: Request, csrf: str = Form(""), user: sqlite3.Row = Depends(current_user),
    ):
        security.verify_csrf(request.session, csrf)
        result = run_reader_test(user)
        request.session["flash"] = "Reader test " + result["message"] + "."
        return RedirectResponse("/status", status_code=303)

    # JSON API for the native Android app. It shares the logic above through these helpers.
    app.include_router(
        api.make_router(
            get_db,
            SimpleNamespace(
                disabled_reason=disabled_reason,
                get_upload=get_upload,
                close_upload=close_upload,
                purge_stale=purge_stale,
                review_values=review_values,
                receive_receipt=receive_receipt,
                get_pending_source=get_pending_source,
                status_data=status_data,
                run_reader_test=run_reader_test,
            ),
        )
    )
    return app
