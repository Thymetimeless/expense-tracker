"""Recurring entries (rent, subscriptions, salary): rules that create an entry on each due date.

Idempotent: every (rule, date) is written to `recurring_runs` first, so running the generator twice,
or after an entry was rejected, never creates the same occurrence again. Generated entries wait in
Review unless the rule is set to confirm itself, and they go through the same similar-entry check as
every other source, so a receipt email for the same payment shows up as "same payment?".
"""

from __future__ import annotations

import calendar
import sqlite3
from datetime import date, timedelta
from typing import Iterator

from . import categories, dedupe, entries, expected
from .money import parse_amount_minor

FREQUENCIES = ("weekly", "monthly", "yearly")
MAX_BACKDATE_DAYS = 31
MAX_PER_RUN = 62  # entries one rule can create in a single run
MAX_TEXT = 200
MAX_NOTE = 1000


def _clamped(year: int, month: int, day: int) -> date:
    return date(year, month, min(day, calendar.monthrange(year, month)[1]))


def occurrences(start: date, frequency: str, end: date | None = None) -> Iterator[date]:
    """Due dates from `start` on, in order. A day that a month lacks (the 31st) falls on its last day."""
    step = 0
    while True:
        if frequency == "weekly":
            current = start + timedelta(days=7 * step)
        elif frequency == "monthly":
            index = start.year * 12 + (start.month - 1) + step
            current = _clamped(index // 12, index % 12 + 1, start.day)
        else:
            current = _clamped(start.year + step, start.month, start.day)
        if end is not None and current > end:
            return
        yield current
        step += 1


def validate(values: dict, today: date) -> tuple[dict | None, str | None]:
    """Check the add-rule form. Returns (clean values, None) or (None, message)."""
    direction = values.get("direction", "")
    if direction not in ("income", "expense"):
        return None, "Choose income or expense."
    try:
        amount = parse_amount_minor(values.get("amount", ""))
    except ValueError as exc:
        return None, str(exc)
    frequency = values.get("frequency", "")
    if frequency not in FREQUENCIES:
        return None, "Choose how often it repeats."
    try:
        start = date.fromisoformat(values.get("start_date", ""))
    except ValueError:
        return None, "The first date is not valid."
    if start < today - timedelta(days=MAX_BACKDATE_DAYS):
        return None, f"The first date can be at most {MAX_BACKDATE_DAYS} days in the past."
    if start > today + timedelta(days=366 * 5):
        return None, "The first date is too far ahead."
    end = None
    if values.get("end_date", "").strip():
        try:
            end = date.fromisoformat(values["end_date"])
        except ValueError:
            return None, "The last date is not valid."
        if end < start:
            return None, "The last date cannot be before the first date."
    counterparty = values.get("counterparty", "").strip()
    note = values.get("note", "").strip()
    if len(counterparty) > MAX_TEXT or len(values.get("category", "")) > MAX_TEXT:
        return None, f"Payee and category must be at most {MAX_TEXT} characters."
    if len(note) > MAX_NOTE:
        return None, f"Note must be at most {MAX_NOTE} characters."
    return {
        "direction": direction, "amount_minor": amount, "frequency": frequency, "start": start, "end": end,
        "counterparty": counterparty, "category": values.get("category", "").strip(), "note": note,
        "auto_confirm": bool(values.get("auto_confirm")), "wait_for_charge": bool(values.get("wait_for_charge")),
    }, None  # fmt: skip


def create_rule(conn: sqlite3.Connection, user_id: int, clean: dict) -> int:
    category_id, category = categories.resolve(conn, user_id, clean["direction"], clean["category"])
    cursor = conn.execute(
        "INSERT INTO recurring_rules (user_id, direction, amount_minor, counterparty, category, category_id, "
        "note, frequency, start_date, end_date, auto_confirm, wait_for_charge, active, created_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?)",
        (
            user_id, clean["direction"], clean["amount_minor"], clean["counterparty"] or None, category,
            category_id, clean["note"] or None, clean["frequency"], clean["start"].isoformat(),
            clean["end"].isoformat() if clean["end"] else None, 1 if clean["auto_confirm"] else 0,
            1 if clean.get("wait_for_charge") else 0, entries.now_iso(),
        ),
    )  # fmt: skip
    conn.commit()
    return int(cursor.lastrowid)


def get_rule(conn: sqlite3.Connection, user_id: int, rule_id: int) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT * FROM recurring_rules WHERE id = ? AND user_id = ?", (rule_id, user_id)
    ).fetchone()


def next_due(rule: sqlite3.Row, today: date) -> date | None:
    """The next date on or after today that is still to come (or due and not yet created)."""
    end = date.fromisoformat(rule["end_date"]) if rule["end_date"] else None
    for when in occurrences(date.fromisoformat(rule["start_date"]), rule["frequency"], end):
        if when >= today:
            return when
    return None


def list_rules(conn: sqlite3.Connection, user_id: int, today: date) -> list[dict]:
    rows = conn.execute(
        "SELECT * FROM recurring_rules WHERE user_id = ? ORDER BY active DESC, start_date", (user_id,)
    ).fetchall()
    return [{**dict(r), "next": next_due(r, today)} for r in rows]


def set_active(conn: sqlite3.Connection, user_id: int, rule_id: int, active: bool) -> bool:
    cursor = conn.execute(
        "UPDATE recurring_rules SET active = ? WHERE id = ? AND user_id = ?",
        (1 if active else 0, rule_id, user_id),
    )
    conn.commit()
    return cursor.rowcount > 0


def delete_rule(conn: sqlite3.Connection, user_id: int, rule_id: int) -> bool:
    """Remove the rule. Entries it already created stay."""
    if get_rule(conn, user_id, rule_id) is None:
        return False
    conn.execute("DELETE FROM recurring_runs WHERE rule_id = ?", (rule_id,))
    conn.execute("DELETE FROM recurring_rules WHERE id = ? AND user_id = ?", (rule_id, user_id))
    conn.commit()
    return True


def generate_due(conn: sqlite3.Connection, today: date, user_id: int | None = None) -> int:
    """Create the entries that are due on or before `today`. Returns how many were created."""
    where, args = "active = 1", []
    if user_id is not None:
        where += " AND user_id = ?"
        args.append(user_id)
    created = 0
    for rule in conn.execute(f"SELECT * FROM recurring_rules WHERE {where}", args).fetchall():
        end = date.fromisoformat(rule["end_date"]) if rule["end_date"] else None
        waits = bool(rule["wait_for_charge"])
        # A charge can come a few days early, so its expected entry is made that much ahead.
        horizon = today + timedelta(days=expected.WINDOW_DAYS) if waits else today
        made = 0
        for when in occurrences(date.fromisoformat(rule["start_date"]), rule["frequency"], end):
            if when > horizon or made >= MAX_PER_RUN:
                break
            claimed = conn.execute(
                "INSERT OR IGNORE INTO recurring_runs (rule_id, occurs_on, created_at) VALUES (?, ?, ?)",
                (rule["id"], when.isoformat(), entries.now_iso()),
            ).rowcount
            if not claimed:
                continue  # this occurrence was handled before
            verdict = None if waits else dedupe.classify(
                conn,
                rule["user_id"],
                dedupe.Candidate(direction=rule["direction"], amount_minor=rule["amount_minor"], occurred_on=when),
            )
            flagged = verdict is not None and (verdict.action == "review" or verdict.possible_duplicate)
            entry_id = entries.add_entry(
                conn,
                rule["user_id"],
                direction=rule["direction"],
                amount_minor=rule["amount_minor"],
                occurred_on=when,
                counterparty=rule["counterparty"],
                category=rule["category"],
                note=rule["note"],
                status="confirmed" if waits or (rule["auto_confirm"] and not flagged) else "pending_review",
                dedupe_flag="possible_duplicate" if flagged else "none",
            )
            if waits:
                conn.execute("UPDATE entries SET expected = 1 WHERE id = ?", (entry_id,))
            conn.execute(
                "UPDATE recurring_runs SET entry_id = ? WHERE rule_id = ? AND occurs_on = ?",
                (entry_id, rule["id"], when.isoformat()),
            )
            made += 1
            created += 1
        expected.settle(conn, rule["user_id"])  # a charge that came before its expected entry
        conn.commit()
    return created
