"""JSON API for the native Android app.

It sits next to the web pages and shares their logic (the module-level functions in `main.py`), so a rule such as
"what counts in the totals" lives in one place. Same session cookie (`et_session`) as the pages; every call that
changes data also needs the token from `/api/me` in an `X-CSRF` header. Money is always whole minor units (satang).
Errors are `{"detail": "..."}` with a normal status code (401 not signed in, 403 bad token, 404, 400 bad input, 429).
"""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

from fastapi import APIRouter, Depends, File, Form, Header, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel

from . import categories, categorize, config, db, entries, expected, extract, imports, notify, recurring, security, statement, status


class LoginBody(BaseModel):
    username: str = ""
    password: str = ""


class EntryBody(BaseModel):
    direction: str = ""
    amount: str = ""  # "245.50", parsed by the same rules as the web form
    occurred_on: str = ""  # YYYY-MM-DD
    counterparty: str = ""
    category: str = ""
    note: str = ""
    payment: str = ""  # card, cash, qr, transfer or empty
    counts_next_month: bool = False  # income only: count it in the month after its date
    remember_category: bool | None = None  # always use this category for this payee (None: an older app, leave rules alone)


class ModeBody(BaseModel):
    mode: str = ""


class MergeBody(BaseModel):
    target: str = ""


class JoinBody(BaseModel):
    child: str = ""


class CategoryBody(BaseModel):
    name: str = ""
    direction: str = "expense"
    parent_id: int | None = None
    color: str = ""


class HiddenBody(BaseModel):
    hidden: bool = True


class HeartbeatBody(BaseModel):
    source: str = ""


class ColorBody(BaseModel):
    color: str = ""


class RuleBody(BaseModel):
    direction: str = ""
    amount: str = ""
    counterparty: str = ""
    category: str = ""
    note: str = ""
    frequency: str = "monthly"
    start_date: str = ""
    end_date: str = ""
    auto_confirm: bool = False
    wait_for_charge: bool = False


class ActiveBody(BaseModel):
    active: bool = True


class AppBody(BaseModel):
    package: str = ""
    label: str = ""


class AlbumBody(BaseModel):
    album: str = ""


class MappingBody(BaseModel):
    has_header: bool = True
    date_col: int | None = None
    description_col: int | None = None
    ref_col: int | None = None
    amount_mode: str = "signed"
    amount_col: int | None = None
    debit_col: int | None = None
    credit_col: int | None = None
    negative_is_expense: bool = True
    date_order: str = "auto"
    preset_name: str = ""


def checked(action):
    """Run a change that reports a problem as ValueError; a problem is a 400 with the message."""
    try:
        return action()
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None


def warnings_of(extraction: dict) -> tuple[list[str], str]:
    try:
        parsed = extract.Extraction(**extraction) if extraction else None
    except TypeError:  # an extraction saved by an older version: show the form without warnings
        parsed = None
    return (parsed.warnings() if parsed else []), (parsed.reason if parsed else "")


def card_wait_until(row: sqlite3.Row) -> str | None:
    """While an expense from LINE or K PLUS waits for the bank's mail to say "transfer", when it gives up and
    calls it a card payment (ISO time with offset); None when it is not waiting."""
    if "card_check" not in row.keys() or row["card_check"] != "waiting" or not row["occurred_time"] or _owner_paid(row):
        return None
    start = datetime.combine(datetime.fromisoformat(row["occurred_on"]).date(), datetime.strptime(row["occurred_time"], "%H:%M").time(), tzinfo=config.TZ)
    return (start + timedelta(hours=config.card_hold_hours())).isoformat(timespec="minutes")


def account_name(digits: str) -> str:
    """The owner's name for a bank account (EXPENSE_KBANK_ACCOUNTS "number=name"), else its last digits."""
    if not digits.isdigit():
        return digits  # a named wallet such as TrueMoney
    return config.kbank_account_names().get(digits) or f"...{digits}"


def expected_state(row: sqlite3.Row) -> str | None:
    """"due" while a recurring charge waits for the real payment, "late" once its window has passed, else None."""
    if "expected" not in row.keys() or not row["expected"]:
        return None
    late = datetime.fromisoformat(row["occurred_on"]).date() + timedelta(days=expected.WINDOW_DAYS) < config.today()
    return "late" if late else "due"


def _owner_paid(row: sqlite3.Row) -> bool:
    return "payment_owner" in row.keys() and bool(row["payment_owner"])


def entry_json(row: sqlite3.Row, colors: dict | None = None) -> dict:
    keys = row.keys()
    return {
        "card_wait_until": card_wait_until(row),
        "time": row["occurred_time"] if "occurred_time" in keys else None,
        # Once the owner picked "Paid by" by hand the bank check no longer labels the entry.
        "card_check": row["card_check"] if "card_check" in keys and not _owner_paid(row) else None,
        "payment": row["payment"] if "payment" in keys else None,
        "account": account_name(row["account"]) if "account" in keys and row["account"] else None,
        "id": row["id"],
        "direction": row["direction"],
        "amount_minor": row["amount_minor"],
        "occurred_on": row["occurred_on"],
        "occurred_on_estimated": bool(row["occurred_on_estimated"]),
        "counterparty": row["counterparty"],
        "category": row["category"],
        "category_suggested": bool(row["category_source"]) if "category_source" in keys else False,
        "note": row["note"],
        "status": row["status"],
        "source": row["source"] if "source" in keys else None,
        "possible_duplicate": row["dedupe_flag"] == "possible_duplicate",
        "offset": bool(row["offset_with"]) if "offset_with" in keys else False,
        "own_transfer": bool(row["own_transfer"]) if "own_transfer" in keys else False,
        "counts_in": row["counts_in"] if "counts_in" in keys else None,
        "expected": expected_state(row),
        "uncounted": (
            "Own transfer" if "own_transfer" in keys and row["own_transfer"]
            else "Paid from TrueMoney" if "account" in keys and row["account"] == entries.UNCOUNTED_ACCOUNT else None
        ),  # why the entry is in no total
        "category_color": colors.get((row["category"] or "").lower()) if colors else None,
    }


def category_colors(conn: sqlite3.Connection, user_id: int) -> dict:
    """{lower-case category name: colour} for one user, so a list can draw each category's dot without more queries."""
    return {r["name"].lower(): r["color"] for r in conn.execute("SELECT name, color FROM categories WHERE user_id = ?", (user_id,))}


def make_router(get_db, ctx) -> APIRouter:
    from . import main as m  # imported here: main imports this module to include the router

    router = APIRouter(prefix="/api")

    def api_user(request: Request, conn: sqlite3.Connection = Depends(get_db)) -> sqlite3.Row:
        user_id = request.session.get("uid")
        user = db.get_user(conn, user_id) if user_id else None
        if user is None:
            request.session.clear()
            raise HTTPException(status_code=401, detail="Not signed in.")
        return user

    def writer(request: Request, user: sqlite3.Row = Depends(api_user), x_csrf: str | None = Header(None)) -> sqlite3.Row:
        security.verify_csrf(request.session, x_csrf)
        return user

    def entry_values(body: EntryBody) -> dict:
        return {
            "direction": body.direction,
            "amount": body.amount,
            "occurred_on": body.occurred_on,
            "counterparty": body.counterparty.strip(),
            "category": body.category.strip(),
            "note": body.note.strip(),
            "payment": body.payment.strip(),
            "counts_next_month": "1" if body.counts_next_month else "",
        } | ({} if body.remember_category is None else {"remember_category": "1" if body.remember_category else ""})

    # ---- session ---------------------------------------------------------------------------

    @router.post("/login")
    def login(body: LoginBody, request: Request, conn: sqlite3.Connection = Depends(get_db)):
        key = body.username.strip().lower()[:64]
        limiter: security.LoginLimiter = request.app.state.limiter
        wait = limiter.seconds_locked(key)
        if wait:
            raise HTTPException(status_code=429, detail=f"Too many attempts. Try again in {wait}s.")
        user = db.get_user_by_name(conn, body.username)
        # Always run one password check so timing does not reveal whether the user exists.
        valid = security.verify_password(body.password, user["password_hash"] if user else security.DUMMY_HASH)
        if user is None or not valid:
            limiter.record_failure(key)
            raise HTTPException(status_code=401, detail="Wrong username or password.")
        limiter.record_success(key)
        request.session.clear()
        request.session["uid"] = user["id"]
        request.session["username"] = user["username"]
        return {"username": user["username"], "csrf": security.csrf_token(request.session)}

    @router.get("/me")
    def me(request: Request, conn: sqlite3.Connection = Depends(get_db), user: sqlite3.Row = Depends(api_user)):
        return {
            "username": user["username"],
            "csrf": security.csrf_token(request.session),
            "pending_count": m.pending_count(conn, user["id"]),
            "mode": user["tracking"],
        }

    @router.post("/mode")
    def set_mode(body: ModeBody, conn: sqlite3.Connection = Depends(get_db), user: sqlite3.Row = Depends(writer)):
        """Switch this account between "both" (income and expenses) and "expense" (income kept but hidden)."""
        if body.mode not in ("both", "expense"):
            raise HTTPException(status_code=422, detail="The mode must be 'both' or 'expense'.")
        db.set_tracking(conn, user["id"], body.mode)
        return {"mode": body.mode}

    @router.post("/logout")
    def logout(request: Request, user: sqlite3.Row = Depends(writer)):
        request.session.clear()
        return {"ok": True}

    # ---- reading ---------------------------------------------------------------------------

    @router.get("/home")
    def home(request: Request, month: str | None = None, conn: sqlite3.Connection = Depends(get_db), user: sqlite3.Row = Depends(api_user)):
        data = m.home_data(conn, user["id"], month)
        colors = category_colors(conn, user["id"])
        data["recent"] = [entry_json(r, colors) for r in data["recent"]]
        data["pending_count"] = m.pending_count(conn, user["id"])
        data["mail_problems"] = m.mail_problems(conn, user["id"])
        # Slips, receipt mails and categories all go through agy: say so when it keeps failing.
        data["reader_problem"] = extract.failing(extract.read_state(Path(request.app.state.db_path).parent / extract.STATE_FILE))
        return data

    @router.get("/widget")
    def widget(conn: sqlite3.Connection = Depends(get_db), user: sqlite3.Row = Depends(api_user)):
        return m.widget_data(conn, user["id"])

    @router.get("/day")
    def day(date: str = "", conn: sqlite3.Connection = Depends(get_db), user: sqlite3.Row = Depends(api_user)):
        """One day opened from the widget: spending by category and every entry of that day."""
        try:
            when = datetime.strptime(date, "%Y-%m-%d").date()
        except ValueError:
            raise HTTPException(status_code=400, detail="The date must look like 2026-11-23.") from None
        data = m.day_detail(conn, user["id"], when)
        colors = category_colors(conn, user["id"])
        data["entries"] = [entry_json(r, colors) for r in data["entries"]]
        return data

    @router.get("/entries")
    def list_entries(
        month: str | None = None,
        q: str = "",
        category: str = "",
        direction: str = "",
        status: str = "",
        min_amount: str = "",
        max_amount: str = "",
        conn: sqlite3.Connection = Depends(get_db),
        user: sqlite3.Row = Depends(api_user),
    ):
        data = m.entries_listing(
            conn, user["id"], month, q=q, category=category, direction=direction, status=status,
            min_amount=min_amount, max_amount=max_amount,
        )
        colors = category_colors(conn, user["id"])
        data["days"] = [{**d, "rows": [entry_json(r, colors) for r in d["rows"]]} for d in data["days"]]
        return data

    @router.get("/entries/{entry_id}")
    def get_entry(entry_id: str, conn: sqlite3.Connection = Depends(get_db), user: sqlite3.Row = Depends(api_user)):
        row = m.editable_entry(conn, user["id"], entry_id)
        return {
            **entry_json(row, category_colors(conn, user["id"])),
            "ref": row["txn_ref_raw"],
            "time": row["occurred_time"],
            "sources": m.entry_sources(conn, user["id"], entry_id),
            "joined": m.joined_entries(conn, user["id"], entry_id),
            "remember_category": categorize.owner_rule(conn, user["id"], row["counterparty"], row["direction"]),
        }

    @router.get("/review")
    def review(conn: sqlite3.Connection = Depends(get_db), user: sqlite3.Row = Depends(api_user)):
        pending, details = m.review_items(conn, user["id"])
        colors = category_colors(conn, user["id"])
        return {
            "pending": [
                {
                    "entry": {**entry_json(p["entry"], colors), "src_subject": p["entry"]["src_subject"], "src_domain": p["entry"]["src_domain"],
                              "txn_ref": p["entry"]["txn_ref_raw"], "time": p["entry"]["occurred_time"],
                              # only needed to compare against the similar entries, so only listed for those
                              "sources": [x["label"] for x in m.entry_sources(conn, user["id"], p["entry"]["id"])] if p["similar"] else []},
                    "similar": [dict(s) for s in p["similar"]],
                }
                for p in pending
            ],
            "details": [dict(d) for d in details],
            "confirmable_count": sum(1 for p in pending if not p["entry"]["dedupe_flag"] == "possible_duplicate"),
        }

    # ---- status ---------------------------------------------------------------------------------------

    @router.get("/status")
    def status_report(conn: sqlite3.Connection = Depends(get_db), user: sqlite3.Row = Depends(api_user)):
        return ctx.status_data(conn, user)

    @router.post("/status/test-reader")
    def status_test_reader(user: sqlite3.Row = Depends(writer)):
        return ctx.run_reader_test(user)

    @router.post("/heartbeat")
    def heartbeat(body: HeartbeatBody, conn: sqlite3.Connection = Depends(get_db), user: sqlite3.Row = Depends(writer)):
        """A script on the PC says "I just ran fine" (only the LINE poller so far), so the Status page can tell a quiet
        day from a poller that stopped."""
        if body.source != "line":
            raise HTTPException(status_code=400, detail="Unknown source.")
        db.set_setting(conn, status.HEARTBEAT_LINE, datetime.now(timezone.utc).isoformat(timespec="seconds"))
        return {"ok": True}

    @router.get("/stats")
    def stats_screen(
        month: str | None = None, span: int = 1, conn: sqlite3.Connection = Depends(get_db),
        user: sqlite3.Row = Depends(api_user),
    ):
        return m.stats_data(conn, user["id"], month, span)

    @router.get("/categories")
    def category_tree(current: str = "", conn: sqlite3.Connection = Depends(get_db), user: sqlite3.Row = Depends(api_user)):
        groups = categories.picker(conn, user["id"], current)
        return {
            "groups": [
                {"id": g.get("id"), "name": g["name"], "direction": g["direction"], "color": g.get("color"), "children": []}
                for g in groups
            ]
        }

    # ---- changing data (each needs the X-CSRF header) -------------------------------------------

    @router.post("/entries")
    def add_entry(body: EntryBody, conn: sqlite3.Connection = Depends(get_db), user: sqlite3.Row = Depends(writer)):
        values = entry_values(body)
        clean, error = m.validate_entry_form(values)
        if error:
            raise HTTPException(status_code=400, detail=error)
        duplicate = m.insert_entry(conn, user["id"], clean, values)
        return {"saved": True, "duplicate": duplicate, "month": clean["when"].strftime("%Y-%m")}

    @router.put("/entries/{entry_id}")
    def edit_entry(
        entry_id: str, body: EntryBody, conn: sqlite3.Connection = Depends(get_db), user: sqlite3.Row = Depends(writer)
    ):
        row = m.editable_entry(conn, user["id"], entry_id)
        values = entry_values(body)
        clean, error = m.validate_entry_form(values)
        if error:
            raise HTTPException(status_code=400, detail=error)
        m.update_entry(conn, user["id"], entry_id, row, clean, values)
        return entry_json(m.editable_entry(conn, user["id"], entry_id))

    @router.delete("/entries/{entry_id}")
    def delete_entry(entry_id: str, conn: sqlite3.Connection = Depends(get_db), user: sqlite3.Row = Depends(writer)):
        m.delete_entry_row(conn, user["id"], entry_id)
        return {"ok": True}

    @router.post("/entries/{entry_id}/confirm")
    def confirm(entry_id: str, conn: sqlite3.Connection = Depends(get_db), user: sqlite3.Row = Depends(writer)):
        m.set_status(conn, user["id"], entry_id, "confirmed")
        return {"ok": True}

    @router.post("/entries/{entry_id}/reject")
    def reject(entry_id: str, conn: sqlite3.Connection = Depends(get_db), user: sqlite3.Row = Depends(writer)):
        m.set_status(conn, user["id"], entry_id, "rejected")
        return {"ok": True}

    @router.get("/entries/{entry_id}/join-candidates")
    def join_candidates(entry_id: str, conn: sqlite3.Connection = Depends(get_db), user: sqlite3.Row = Depends(api_user)):
        return {"candidates": m.join_candidates(conn, user["id"], entry_id)}

    @router.post("/entries/{entry_id}/join")
    def join(entry_id: str, body: JoinBody, conn: sqlite3.Connection = Depends(get_db), user: sqlite3.Row = Depends(writer)):
        m.join_entry(conn, user["id"], entry_id, body.child)
        return {"ok": True}

    @router.post("/entries/{entry_id}/unjoin")
    def unjoin(entry_id: str, body: JoinBody, conn: sqlite3.Connection = Depends(get_db), user: sqlite3.Row = Depends(writer)):
        m.unjoin_entry(conn, user["id"], entry_id, body.child)
        return {"ok": True}

    @router.post("/entries/{entry_id}/merge")
    def merge(
        entry_id: str, body: MergeBody, conn: sqlite3.Connection = Depends(get_db), user: sqlite3.Row = Depends(writer)
    ):
        m.merge_pending(conn, user["id"], entry_id, body.target)
        return {"ok": True}

    @router.post("/review/confirm-all")
    def confirm_all(conn: sqlite3.Connection = Depends(get_db), user: sqlite3.Row = Depends(writer)):
        return {"confirmed": m.confirm_all_pending(conn, user["id"])}

    # ---- categories (manage) -------------------------------------------------------------------

    @router.get("/categories/tree")
    def category_admin(conn: sqlite3.Connection = Depends(get_db), user: sqlite3.Row = Depends(api_user)):
        groups = categories.tree(conn, user["id"], include_hidden=True)
        if user["tracking"] == "expense":
            groups = [g for g in groups if g["direction"] != "income"]
        counts = {
            r["category_id"]: r["n"]
            for r in conn.execute(
                "SELECT category_id, COUNT(*) AS n FROM entries WHERE user_id = ? AND status != 'rejected' "
                "AND category_id IS NOT NULL GROUP BY category_id",
                (user["id"],),
            ).fetchall()
        }

        return {
            "palette": categories.PALETTE,
            "groups": [
                {
                    "id": g["id"], "name": g["name"], "hidden": bool(g["hidden"]), "count": counts.get(g["id"], 0),
                    "direction": g["direction"], "color": g["color"], "children": [],
                }
                for g in groups
            ],
        }

    @router.post("/categories")
    def category_add(body: CategoryBody, conn: sqlite3.Connection = Depends(get_db), user: sqlite3.Row = Depends(writer)):
        new_id = checked(lambda: categories.create(conn, user["id"], body.name, body.direction, body.parent_id))
        if body.color:
            checked(lambda: categories.set_color(conn, user["id"], new_id, body.color))
        return {"id": new_id}

    @router.put("/categories/{category_id}")
    def category_rename(
        category_id: int, body: CategoryBody, conn: sqlite3.Connection = Depends(get_db), user: sqlite3.Row = Depends(writer)
    ):
        checked(lambda: categories.rename(conn, user["id"], category_id, body.name))
        return {"ok": True}

    @router.post("/categories/{category_id}/hide")
    def category_hide(
        category_id: int, body: HiddenBody, conn: sqlite3.Connection = Depends(get_db), user: sqlite3.Row = Depends(writer)
    ):
        checked(lambda: categories.set_hidden(conn, user["id"], category_id, body.hidden))
        return {"ok": True}

    @router.post("/categories/{category_id}/color")
    def category_color(
        category_id: int, body: ColorBody, conn: sqlite3.Connection = Depends(get_db), user: sqlite3.Row = Depends(writer)
    ):
        checked(lambda: categories.set_color(conn, user["id"], category_id, body.color))
        return {"ok": True}

    @router.delete("/categories/{category_id}")
    def category_delete(category_id: int, conn: sqlite3.Connection = Depends(get_db), user: sqlite3.Row = Depends(writer)):
        checked(lambda: categories.delete(conn, user["id"], category_id))
        return {"ok": True}

    # ---- recurring entries -----------------------------------------------------------------------

    def rule_json(r: dict) -> dict:
        return {
            "id": r["id"], "direction": r["direction"], "amount_minor": r["amount_minor"], "counterparty": r["counterparty"],
            "category": r["category"], "note": r["note"], "frequency": r["frequency"], "start_date": r["start_date"],
            "end_date": r["end_date"], "auto_confirm": bool(r["auto_confirm"]), "active": bool(r["active"]),
            "wait_for_charge": bool(r["wait_for_charge"]),
            "next": r["next"].isoformat() if r["next"] else None,
        }  # fmt: skip

    @router.get("/recurring")
    def rules(conn: sqlite3.Connection = Depends(get_db), user: sqlite3.Row = Depends(api_user)):
        return {
            "rules": [
                rule_json(r)
                for r in recurring.list_rules(conn, user["id"], config.today())
                if not (user["tracking"] == "expense" and r["direction"] == "income")
            ],
            "today": config.today().isoformat(),
        }

    @router.post("/recurring")
    def rule_add(body: RuleBody, conn: sqlite3.Connection = Depends(get_db), user: sqlite3.Row = Depends(writer)):
        values = {
            "direction": body.direction, "amount": body.amount, "counterparty": body.counterparty.strip(),
            "category": body.category.strip(), "note": body.note.strip(), "frequency": body.frequency,
            "start_date": body.start_date, "end_date": body.end_date, "auto_confirm": "1" if body.auto_confirm else "",
            "wait_for_charge": "1" if body.wait_for_charge else "",
        }  # fmt: skip
        clean, error = recurring.validate(values, config.today())
        if error:
            raise HTTPException(status_code=400, detail=error)
        recurring.create_rule(conn, user["id"], clean)
        # A rule whose first date is today or earlier is due straight away.
        return {"created": recurring.generate_due(conn, config.today(), user["id"])}

    @router.post("/recurring/run")
    def rules_run(conn: sqlite3.Connection = Depends(get_db), user: sqlite3.Row = Depends(writer)):
        return {"created": recurring.generate_due(conn, config.today(), user["id"])}

    @router.post("/recurring/{rule_id}/pause")
    def rule_pause(rule_id: int, body: ActiveBody, conn: sqlite3.Connection = Depends(get_db), user: sqlite3.Row = Depends(writer)):
        if not recurring.set_active(conn, user["id"], rule_id, body.active):
            raise HTTPException(status_code=404, detail="Rule not found.")
        return {"ok": True}

    @router.delete("/recurring/{rule_id}")
    def rule_delete(rule_id: int, conn: sqlite3.Connection = Depends(get_db), user: sqlite3.Row = Depends(writer)):
        if not recurring.delete_rule(conn, user["id"], rule_id):
            raise HTTPException(status_code=404, detail="Rule not found.")
        return {"ok": True}

    # ---- phone notifications and photo albums ---------------------------------------------------------

    @router.get("/devices")
    def devices(conn: sqlite3.Connection = Depends(get_db), user: sqlite3.Row = Depends(api_user)):
        return {
            "apps": [{"package": a["package"], "label": a["label"]} for a in notify.list_apps(conn, user["id"])],
            "albums": [a["album"] for a in notify.list_albums(conn, user["id"])],
            "disabled": ctx.disabled_reason(user),
        }

    @router.post("/devices/apps")
    def device_app_add(body: AppBody, conn: sqlite3.Connection = Depends(get_db), user: sqlite3.Row = Depends(writer)):
        checked(lambda: notify.add_app(conn, user["id"], body.package, body.label))
        return {"ok": True}

    @router.post("/devices/apps/remove")
    def device_app_remove(body: AppBody, conn: sqlite3.Connection = Depends(get_db), user: sqlite3.Row = Depends(writer)):
        if not notify.remove_app(conn, user["id"], body.package.strip()):
            raise HTTPException(status_code=404, detail="Not found.")
        return {"ok": True}

    @router.post("/devices/albums")
    def device_album_add(body: AlbumBody, conn: sqlite3.Connection = Depends(get_db), user: sqlite3.Row = Depends(writer)):
        checked(lambda: notify.add_album(conn, user["id"], body.album))
        return {"ok": True}

    @router.post("/devices/albums/remove")
    def device_album_remove(body: AlbumBody, conn: sqlite3.Connection = Depends(get_db), user: sqlite3.Row = Depends(writer)):
        if not notify.remove_album(conn, user["id"], body.album.strip()):
            raise HTTPException(status_code=404, detail="Not found.")
        return {"ok": True}

    # ---- statement import -------------------------------------------------------------------------------

    def batch_of(conn: sqlite3.Connection, user: sqlite3.Row, batch_id: str) -> sqlite3.Row:
        batch = imports.get_batch(conn, user["id"], batch_id)
        if batch is None:
            raise HTTPException(status_code=404, detail="Import not found.")
        return batch

    @router.get("/imports")
    def import_list(conn: sqlite3.Connection = Depends(get_db), user: sqlite3.Row = Depends(api_user)):
        imports.purge_stale(conn, user["id"])
        return {
            "batches": [
                {"id": b["id"], "filename": b["filename"], "status": b["status"], "created_at": b["created_at"], "result": b["result"]}
                for b in imports.recent_batches(conn, user["id"])
            ]
        }

    @router.post("/imports")
    def import_upload(
        file: UploadFile = File(...),
        password: str = Form(""),  # only for PDF statements; used to open the file and never stored
        conn: sqlite3.Connection = Depends(get_db),
        user: sqlite3.Row = Depends(writer),
    ):
        data = file.file.read(statement.MAX_BYTES + 1)
        try:
            table = statement.read_table(file.filename or "", data, password)
        except statement.StatementError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from None
        previous = imports.already_imported(conn, user["id"], table)
        if previous:
            raise HTTPException(
                status_code=400,
                detail=f"This exact file was already imported on {previous['created_at'][:10]}. "
                "Undo that import first if you want to import it again.",
            )
        return {"batch_id": imports.create_batch(conn, user["id"], file.filename or "", table)}

    @router.get("/imports/{batch_id}")
    def import_show(
        batch_id: str, preset: int | None = None, conn: sqlite3.Connection = Depends(get_db), user: sqlite3.Row = Depends(api_user)
    ):
        batch = batch_of(conn, user, batch_id)
        if batch["status"] != "mapping":
            return {
                "status": batch["status"], "filename": batch["filename"],
                "result": json.loads(batch["result_json"] or "{}"),
                "counts": imports.waiting_counts(conn, user["id"], batch_id),
            }  # fmt: skip
        table = imports.table_of(batch)
        mapping = statement.guess_mapping(table)
        saved = imports.get_preset(conn, user["id"], preset) if preset else None
        if saved:
            try:
                mapping = statement.Mapping.from_dict(saved, len(table[0]))
            except ValueError:
                pass  # a preset for a file with fewer columns: keep the guess
        headers = table[0] if mapping.has_header and table else []
        columns = [
            {"index": i, "label": f"Column {i + 1}" + (f": {headers[i][:40]}" if i < len(headers) and headers[i] else "")}
            for i in range(len(table[0]) if table else 0)
        ]
        return {
            "status": "mapping", "filename": batch["filename"], "columns": columns,
            "preview": table[: 9 if mapping.has_header else 8],
            "total_rows": len(table) - (1 if mapping.has_header else 0),
            "mapping": mapping.as_dict(),
            "presets": [{"id": p["id"], "name": p["name"]} for p in imports.list_presets(conn, user["id"])],
        }  # fmt: skip

    @router.post("/imports/{batch_id}/run")
    def import_run(batch_id: str, body: MappingBody, conn: sqlite3.Connection = Depends(get_db), user: sqlite3.Row = Depends(writer)):
        batch = batch_of(conn, user, batch_id)
        if batch["status"] != "mapping":
            raise HTTPException(status_code=400, detail="This import was already run.")
        table = imports.table_of(batch)

        def col(value: int | None) -> str:
            return "" if value is None else str(value)

        raw = {
            "has_header": "1" if body.has_header else "", "date_col": col(body.date_col),
            "description_col": col(body.description_col), "ref_col": col(body.ref_col), "amount_mode": body.amount_mode,
            "amount_col": col(body.amount_col), "debit_col": col(body.debit_col), "credit_col": col(body.credit_col),
            "negative_is_expense": "1" if body.negative_is_expense else "0", "date_order": body.date_order,
        }  # fmt: skip

        def build() -> statement.Mapping:
            mapping = statement.Mapping.from_dict(raw, len(table[0]))
            if body.preset_name.strip():
                imports.save_preset(conn, user["id"], body.preset_name, mapping)
            return mapping

        mapping = checked(build)
        parsed = statement.apply_mapping(table, mapping, config.today())
        if not parsed.rows:
            reason = "; ".join(f"line {n}: {why}" for n, why in parsed.skipped[:3]) or "no data rows"
            raise HTTPException(
                status_code=400,
                detail=f"No rows could be read with these settings ({reason}). Check the columns and try again.",
            )
        result = imports.run_import(conn, user["id"], batch, mapping, config.today(), parsed=parsed)
        return {"result": result}

    @router.post("/imports/{batch_id}/confirm")
    def import_confirm(batch_id: str, conn: sqlite3.Connection = Depends(get_db), user: sqlite3.Row = Depends(writer)):
        batch_of(conn, user, batch_id)
        return {"confirmed": imports.confirm_clean(conn, user["id"], batch_id)}

    @router.post("/imports/{batch_id}/undo")
    def import_undo(batch_id: str, conn: sqlite3.Connection = Depends(get_db), user: sqlite3.Row = Depends(writer)):
        if batch_of(conn, user, batch_id)["status"] != "done":
            raise HTTPException(status_code=404, detail="Import not found.")
        return {"removed": imports.undo(conn, user["id"], batch_id)}

    # ---- receipt photos ----------------------------------------------------------------------------------

    @router.get("/receipts")
    def receipts(conn: sqlite3.Connection = Depends(get_db), user: sqlite3.Row = Depends(api_user)):
        pending = conn.execute(
            "SELECT id, created_at FROM receipt_uploads WHERE user_id = ? AND status = 'pending' "
            "ORDER BY created_at DESC LIMIT 5",
            (user["id"],),
        ).fetchall()
        return {
            "disabled": ctx.disabled_reason(user),
            "pending": [{"id": p["id"], "created_at": p["created_at"]} for p in pending],
        }

    @router.post("/receipts")
    def receipt_upload(file: UploadFile = File(...), conn: sqlite3.Connection = Depends(get_db), user: sqlite3.Row = Depends(writer)):
        reason = ctx.disabled_reason(user)
        if reason:
            raise HTTPException(status_code=403, detail=reason)
        upload_id, error, status = ctx.receive_receipt(conn, user, file.file.read(extract.MAX_UPLOAD_BYTES + 1))
        if error:
            raise HTTPException(status_code=status, detail=error)
        return {"id": upload_id}

    @router.get("/receipts/{upload_id}")
    def receipt_show(upload_id: str, conn: sqlite3.Connection = Depends(get_db), user: sqlite3.Row = Depends(api_user)):
        row = ctx.get_upload(conn, user, upload_id)
        extraction = json.loads(row["extraction_json"] or "{}")
        warnings, reason = warnings_of(extraction)
        return {
            "id": upload_id, "values": ctx.review_values(extraction), "warnings": warnings, "reason": reason,
            "has_image": bool(row["image_path"]) and Path(row["image_path"]).is_file(),
        }  # fmt: skip

    @router.get("/receipts/{upload_id}/image")
    def receipt_image(upload_id: str, conn: sqlite3.Connection = Depends(get_db), user: sqlite3.Row = Depends(api_user)):
        row = ctx.get_upload(conn, user, upload_id)
        if not row["image_path"] or not Path(row["image_path"]).is_file():
            raise HTTPException(status_code=404, detail="Not found.")
        return FileResponse(row["image_path"], media_type="image/jpeg")

    @router.post("/receipts/{upload_id}/save")
    def receipt_save(upload_id: str, body: EntryBody, conn: sqlite3.Connection = Depends(get_db), user: sqlite3.Row = Depends(writer)):
        row = ctx.get_upload(conn, user, upload_id)
        values = entry_values(body)
        clean, error = m.validate_entry_form(values)
        if error:
            raise HTTPException(status_code=400, detail=error)
        extraction = json.loads(row["extraction_json"] or "{}")
        duplicate = m.insert_entry(
            conn, user["id"], clean, values, receipt_upload_id=upload_id, txn_ref_raw=extraction.get("transaction_ref")
        )
        ctx.close_upload(conn, row, "saved")
        return {"saved": True, "duplicate": duplicate, "month": clean["when"].strftime("%Y-%m")}

    @router.post("/receipts/{upload_id}/discard")
    def receipt_discard(upload_id: str, conn: sqlite3.Connection = Depends(get_db), user: sqlite3.Row = Depends(writer)):
        ctx.close_upload(conn, ctx.get_upload(conn, user, upload_id), "discarded")
        return {"ok": True}

    # ---- mails that need details ---------------------------------------------------------------------------

    @router.get("/inbox/{source_id}")
    def inbox_show(source_id: str, conn: sqlite3.Connection = Depends(get_db), user: sqlite3.Row = Depends(api_user)):
        row = ctx.get_pending_source(conn, user, source_id)
        extraction = json.loads(row["extraction_json"] or "{}")
        values = ctx.review_values(extraction)
        if not values["occurred_on"]:
            values["occurred_on"] = row["received_at"][:10]
        warnings, reason = warnings_of(extraction)
        return {
            "id": source_id, "subject": row["subject"], "sender_domain": row["sender_domain"],
            "received_at": row["received_at"], "values": values, "warnings": warnings, "reason": reason,
        }  # fmt: skip

    @router.post("/inbox/{source_id}/save")
    def inbox_save(source_id: str, body: EntryBody, conn: sqlite3.Connection = Depends(get_db), user: sqlite3.Row = Depends(writer)):
        row = ctx.get_pending_source(conn, user, source_id)
        values = entry_values(body)
        clean, error = m.validate_entry_form(values)
        if error:
            raise HTTPException(status_code=400, detail=error)
        m.save_source_entry(conn, user["id"], source_id, json.loads(row["extraction_json"] or "{}"), clean, values)
        return {"ok": True}

    @router.post("/inbox/{source_id}/discard")
    def inbox_discard(source_id: str, conn: sqlite3.Connection = Depends(get_db), user: sqlite3.Row = Depends(writer)):
        ctx.get_pending_source(conn, user, source_id)
        m.discard_source(conn, source_id)
        return {"ok": True}

    return router
