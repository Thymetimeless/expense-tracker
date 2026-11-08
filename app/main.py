"""Expense tracker web app (Phase 1: login, manual entry, monthly list)."""

from __future__ import annotations

import json
import logging
import re
import sqlite3
import threading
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
    categories, config, db, entries, extract, imports, ingest, notify, recurring, releases, security, statement,
    stats,
)  # fmt: skip
from .money import format_minor, parse_amount_minor
from .routes import app_session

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
    return {"direction": direction, "minor": minor, "when": when}, None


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
    entries.add_entry(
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
    )
    conn.commit()
    return bool(same)


def create_app(
    db_file: str | Path | None = None,
    *,
    extractor: extract.Extractor | None = None,
    extract_users: set[str] | None = None,
    daily_limit: int | None = None,
    notification_limit: int | None = None,
) -> FastAPI:
    path = Path(db_file) if db_file else config.db_path()
    with closing(db.connect(path)) as conn:
        db.migrate(conn)
        secret = db.session_secret(conn)

    if extractor is None and config.claude_enabled():
        extractor = extract.ClaudeCliExtractor(
            command=config.claude_command(),
            timeout=config.claude_timeout(),
            keep_api_key=config.keep_api_key(),
        )
    allowed_users = config.extract_users() if extract_users is None else {u.lower() for u in extract_users}
    limit_per_day = config.receipt_daily_limit() if daily_limit is None else daily_limit
    notify_limit = config.notify_daily_limit() if notification_limit is None else notification_limit
    receipts_dir = path.parent / "receipts"

    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    app.state.db_path = path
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

    @app.middleware("http")
    async def security_headers(request: Request, call_next):
        response = await call_next(request)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("Referrer-Policy", "no-referrer")
        response.headers.setdefault("X-Frame-Options", "DENY")
        if not request.url.path.startswith("/static"):
            response.headers.setdefault("Cache-Control", "no-store")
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
        return templates.TemplateResponse(request, name, ctx, status_code=status)

    def category_choices(conn: sqlite3.Connection, user_id: int, current: str | None = None) -> list[dict]:
        return categories.picker(conn, user_id, current)

    # ---- public routes -------------------------------------------------------------------

    @app.get("/healthz")
    def healthz(conn: sqlite3.Connection = Depends(get_db)):
        conn.execute("SELECT 1").fetchone()
        return JSONResponse({"ok": True})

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
                {"configured": True, "error": f"Too many attempts. Try again in {wait}s."},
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
                {"configured": True, "error": "Wrong username or password."},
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

    @app.get("/", response_class=HTMLResponse)
    def index(
        request: Request,
        month: str | None = None,
        q: str = "",
        category: str = "",
        direction: str = "",
        min_amount: str = "",
        max_amount: str = "",
        conn: sqlite3.Connection = Depends(get_db),
        user: sqlite3.Row = Depends(current_user),
    ):
        today = config.today()
        current = today.strftime("%Y-%m")
        selected = month if month and MONTH_RE.match(month) else current
        start, end = _month_bounds(selected)

        filters = {
            "q": q.strip()[:MAX_TEXT],
            "category": category.strip()[:MAX_TEXT],
            "direction": direction if direction in ("income", "expense") else "",
            "min_amount": min_amount.strip()[:20],
            "max_amount": max_amount.strip()[:20],
        }
        where, args, filter_error = ["user_id = ?", "status != 'rejected'", "occurred_on >= ?", "occurred_on < ?"], [user["id"], start, end], None
        if filters["q"]:
            where.append(
                "(instr(lower(COALESCE(counterparty, '')), lower(?)) > 0 "
                "OR instr(lower(COALESCE(note, '')), lower(?)) > 0 "
                "OR instr(lower(COALESCE(category, '')), lower(?)) > 0)"
            )
            args += [filters["q"]] * 3
        if filters["category"]:
            found = categories.find(conn, user["id"], filters["category"])
            if found is None:
                where.append("0")
            else:
                ids = [found["id"]] + [
                    r["id"] for r in conn.execute("SELECT id FROM categories WHERE parent_id = ?", (found["id"],))
                ]
                where.append(f"category_id IN ({','.join('?' * len(ids))})")
                args += ids
        if filters["direction"]:
            where.append("direction = ?")
            args.append(filters["direction"])
        for key, op in (("min_amount", ">="), ("max_amount", "<=")):
            if filters[key]:
                try:
                    where.append(f"amount_minor {op} ?")
                    args.append(parse_amount_minor(filters[key]))
                except ValueError:
                    where.pop()
                    filter_error = "Amount filters must be numbers like 120 or 45.50."
        rows = conn.execute(
            f"SELECT * FROM entries WHERE {' AND '.join(where)} "
            "ORDER BY occurred_on DESC, created_at DESC",
            args,
        ).fetchall()
        active_filters = {k: v for k, v in filters.items() if v}
        # Only confirmed entries count in the totals; pending ones wait for the owner.
        confirmed = [r for r in rows if r["status"] == "confirmed"]
        income = sum(r["amount_minor"] for r in confirmed if r["direction"] == "income")
        expense = sum(r["amount_minor"] for r in confirmed if r["direction"] == "expense")
        spent_today = conn.execute(
            "SELECT COALESCE(SUM(amount_minor), 0) AS s FROM entries "
            "WHERE user_id = ? AND status = 'confirmed' AND direction = 'expense' "
            "AND occurred_on = ?",
            (user["id"], today.isoformat()),
        ).fetchone()["s"]
        pending_count = conn.execute(
            "SELECT (SELECT COUNT(*) FROM entries WHERE user_id = ? AND status = 'pending_review') "
            "+ (SELECT COUNT(*) FROM source_items WHERE user_id = ? AND decision = 'pending') AS n",
            (user["id"], user["id"]),
        ).fetchone()["n"]
        return render(
            request,
            "index.html",
            {
                "pending_count": pending_count,
                "mail_problems": mail_problems(conn, user["id"]),
                "entries": rows,
                "month": selected,
                "prev_month": _shift_month(selected, -1),
                "next_month": _shift_month(selected, 1) if selected < current else None,
                "income": income,
                "expense": expense,
                "net": income - expense,
                "spent_today": spent_today,
                "filters": filters,
                "filters_active": bool(active_filters),
                "filter_qs": urlencode(active_filters),
                "filter_error": filter_error,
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
        current = config.today().strftime("%Y-%m")
        selected = month if month and MONTH_RE.match(month) and month <= current else current
        span = span if span in (1, 3, 12) else 1
        start, end = stats.range_bounds(selected, span)
        expense = stats.category_breakdown(conn, user["id"], start, end, "expense")
        income = stats.category_breakdown(conn, user["id"], start, end, "income")
        return render(
            request,
            "stats.html",
            {
                "month": selected,
                "span": span,
                "range_start": start[:7],
                "prev_month": _shift_month(selected, -1),
                "next_month": _shift_month(selected, 1) if selected < current else None,
                "totals": stats.range_totals(conn, user["id"], start, end),
                "expense": expense,
                "income": income,
                "expense_gradient": stats.conic_gradient(expense["groups"]),
                "income_gradient": stats.conic_gradient(income["groups"]),
                "months": stats.monthly_totals(conn, user["id"], selected, 12),
                "payees": stats.top_counterparties(conn, user["id"], start, end),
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
        row = conn.execute(
            "SELECT * FROM entries WHERE id = ? AND user_id = ? AND status != 'rejected'",
            (entry_id, user["id"]),
        ).fetchone()
        if row is None:
            raise HTTPException(status_code=404, detail="Entry not found.")
        return row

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
        date_changed = clean["when"].isoformat() != row["occurred_on"]
        category_id, category_name = categories.resolve(
            conn, user["id"], clean["direction"], values["category"]
        )
        conn.execute(
            "UPDATE entries SET direction = ?, amount_minor = ?, occurred_on = ?, "
            "occurred_on_estimated = CASE WHEN ? THEN 0 ELSE occurred_on_estimated END, "
            "counterparty = ?, category = ?, category_id = ?, note = ?, updated_at = ? WHERE id = ?",
            (
                clean["direction"],
                clean["minor"],
                clean["when"].isoformat(),
                1 if date_changed else 0,
                values["counterparty"] or None,
                category_name,
                category_id,
                values["note"] or None,
                _now_iso(),
                entry_id,
            ),
        )
        conn.commit()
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
        cursor = conn.execute(
            "UPDATE entries SET status = 'rejected', updated_at = ? "
            "WHERE id = ? AND user_id = ? AND status != 'rejected'",
            (_now_iso(), entry_id, user["id"]),
        )
        conn.commit()
        if cursor.rowcount == 0:
            raise HTTPException(status_code=404, detail="Entry not found.")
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

    def parse_parent(raw: str) -> int | None:
        raw = raw.strip()
        if not raw:
            return None
        if not raw.isdigit():
            raise ValueError("No such category.")
        return int(raw)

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
                "parents": [g for g in groups if not g["hidden"]],
            },
        )

    @app.post("/categories/add")
    def categories_add(
        request: Request,
        name: str = Form(""),
        direction: str = Form(""),
        parent_id: str = Form(""),
        csrf: str = Form(""),
        conn: sqlite3.Connection = Depends(get_db),
        user: sqlite3.Row = Depends(current_user),
    ):
        return category_action(
            request,
            csrf,
            lambda: categories.create(conn, user["id"], name, direction, parse_parent(parent_id)),
            "Category added.",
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

    @app.post("/categories/{category_id}/move")
    def categories_move(
        request: Request,
        category_id: int,
        parent_id: str = Form(""),
        csrf: str = Form(""),
        conn: sqlite3.Connection = Depends(get_db),
        user: sqlite3.Row = Depends(current_user),
    ):
        return category_action(
            request,
            csrf,
            lambda: categories.move(conn, user["id"], category_id, parse_parent(parent_id)),
            "Category moved.",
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
                    **clean,
                )
        except Exception:
            logging.getLogger("expense.notify").exception("notification processing failed")

    @app.post("/api/notifications")
    async def api_notifications(request: Request, background: BackgroundTasks):
        header = request.headers.get("authorization", "")
        token = header[7:].strip() if header.lower().startswith("bearer ") else None
        declared = request.headers.get("content-length")
        if declared and declared.isdigit() and int(declared) > notify.MAX_BODY_BYTES:
            return JSONResponse({"error": "Body too large."}, status_code=413)
        body = await request.body()
        if len(body) > notify.MAX_BODY_BYTES:
            return JSONResponse({"error": "Body too large."}, status_code=413)
        with closing(db.connect(app.state.db_path)) as conn:
            user = notify.verify_token(conn, token)
            if user is None:
                return JSONResponse(
                    {"error": "Invalid or revoked token."}, status_code=401, headers={"WWW-Authenticate": "Bearer"}
                )
            try:
                data = json.loads(body)
            except ValueError:
                return JSONResponse({"error": "The body must be JSON."}, status_code=400)
            clean, error = notify.parse_payload(data)
            if error:
                return JSONResponse({"error": error}, status_code=422)
            if not notify.is_allowed(conn, user["id"], clean["package"]):
                return JSONResponse({"status": "ignored", "reason": "app is not on the allow-list"})
            disabled = disabled_reason(user)
            if disabled:
                return JSONResponse({"error": disabled}, status_code=503)
            user_id = int(user["id"])
        background.add_task(run_notification, user_id, clean)
        return JSONResponse({"status": "accepted"}, status_code=202)

    release_dir = config.app_release_dir(path)

    def device_user(request: Request):
        """The user of a valid device token from the Authorization header, or None."""
        header = request.headers.get("authorization", "")
        token = header[7:].strip() if header.lower().startswith("bearer ") else None
        with closing(db.connect(app.state.db_path)) as conn:
            return notify.verify_token(conn, token)

    def unauthorized():
        return JSONResponse(
            {"error": "Invalid or revoked token."}, status_code=401, headers={"WWW-Authenticate": "Bearer"}
        )

    @app.get("/api/app/latest")
    def api_app_latest(request: Request):
        if device_user(request) is None:
            return unauthorized()
        release = releases.latest(release_dir)
        if release is None:
            return JSONResponse({"error": "No release is published."}, status_code=404)
        return JSONResponse(release.as_json())

    @app.get("/api/app/download")
    def api_app_download(request: Request):
        if device_user(request) is None:
            return unauthorized()
        release = releases.latest(release_dir)
        if release is None:
            return JSONResponse({"error": "No release is published."}, status_code=404)
        return FileResponse(
            release.path,
            media_type="application/vnd.android.package-archive",
            filename=release.path.name,
        )

    def render_devices(request, conn, user, new_token=None, error=None, status=200):
        return render(
            request,
            "devices.html",
            {
                "tokens": notify.list_tokens(conn, user["id"]),
                "apps": notify.list_apps(conn, user["id"]),
                "new_token": new_token,
                "error": error,
                "endpoint": f"https://{request.headers.get('host', 'your-server')}/api/notifications",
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

    @app.post("/devices/add", response_class=HTMLResponse)
    def devices_add(
        request: Request,
        name: str = Form(""),
        csrf: str = Form(""),
        conn: sqlite3.Connection = Depends(get_db),
        user: sqlite3.Row = Depends(current_user),
    ):
        security.verify_csrf(request.session, csrf)
        try:
            token = notify.create_token(conn, user["id"], name)
        except ValueError as exc:
            return render_devices(request, conn, user, error=str(exc), status=400)
        # Shown in this response only: the token is never stored in clear text or in the session.
        return render_devices(request, conn, user, new_token=token)

    def devices_action(request: Request, csrf: str, action, message: str):
        security.verify_csrf(request.session, csrf)
        try:
            if not action():
                raise HTTPException(status_code=404, detail="Not found.")
            request.session["flash"] = message
        except ValueError as exc:
            request.session["flash"] = str(exc)
        return RedirectResponse("/devices", status_code=303)

    @app.post("/devices/{token_id}/revoke")
    def devices_revoke(
        request: Request,
        token_id: int,
        csrf: str = Form(""),
        conn: sqlite3.Connection = Depends(get_db),
        user: sqlite3.Row = Depends(current_user),
    ):
        return devices_action(
            request, csrf, lambda: notify.revoke_token(conn, user["id"], token_id), "Device revoked."
        )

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
        csrf: str = Form(""),
        conn: sqlite3.Connection = Depends(get_db),
        user: sqlite3.Row = Depends(current_user),
    ):
        security.verify_csrf(request.session, csrf)
        values = {
            "direction": direction, "amount": amount, "counterparty": counterparty.strip(),
            "category": category.strip(), "note": note.strip(), "frequency": frequency,
            "start_date": start_date, "end_date": end_date, "auto_confirm": auto_confirm,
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
        file: UploadFile = File(...),
        conn: sqlite3.Connection = Depends(get_db),
        user: sqlite3.Row = Depends(current_user),
    ):
        security.verify_csrf(request.session, csrf)
        data = file.file.read(statement.MAX_BYTES + 1)
        try:
            table = statement.read_table(file.filename or "", data)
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
        purge_stale(conn, user["id"])
        since = (datetime.now(timezone.utc) - timedelta(days=1)).isoformat(timespec="seconds")
        used = conn.execute(
            "SELECT COUNT(*) AS n FROM receipt_uploads WHERE user_id = ? AND created_at >= ?",
            (user["id"], since),
        ).fetchone()["n"]
        if used >= limit_per_day:
            return render_upload_page(
                request, conn, user, "Daily limit of receipt photos reached. Try tomorrow.", 429
            )
        raw = file.file.read(extract.MAX_UPLOAD_BYTES + 1)
        try:
            image, media_type = extract.sanitize_image(raw)
        except extract.ExtractionError as exc:
            return render_upload_page(request, conn, user, str(exc), 400)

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
            result = extract.validate_extraction(
                extractor.extract(image, media_type, config.today()), config.today()
            )
        except extract.ExtractionError as exc:
            close_upload(conn, row, "failed", str(exc))
            return render_upload_page(request, conn, user, str(exc), 502)
        except Exception:
            close_upload(conn, row, "failed", "unexpected error")
            return render_upload_page(request, conn, user, "Reading the image failed unexpectedly.", 502)
        conn.execute(
            "UPDATE receipt_uploads SET extraction_json = ?, updated_at = ? WHERE id = ?",
            (json.dumps(asdict(result)), _now_iso(), upload_id),
        )
        conn.commit()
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
        row = conn.execute(
            "SELECT * FROM entries WHERE id = ? AND user_id = ? AND status = 'pending_review'",
            (entry_id, user["id"]),
        ).fetchone()
        if row is None:
            raise HTTPException(status_code=404, detail="Not found.")
        return row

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
        pending = []
        for row in conn.execute(
            "SELECT e.*, s.subject AS src_subject, s.sender_domain AS src_domain "
            "FROM entries e LEFT JOIN source_items s ON s.id = e.source_item_id "
            "WHERE e.user_id = ? AND e.status = 'pending_review' "
            "ORDER BY e.occurred_on DESC, e.created_at DESC",
            (user["id"],),
        ).fetchall():
            similar = []
            if row["dedupe_flag"] == "possible_duplicate":
                when = date.fromisoformat(row["occurred_on"])
                similar = conn.execute(
                    "SELECT id, occurred_on, counterparty, status, txn_ref_raw FROM entries "
                    "WHERE user_id = ? AND id != ? AND direction = ? AND amount_minor = ? "
                    "AND status != 'rejected' AND occurred_on BETWEEN ? AND ?",
                    (
                        user["id"],
                        row["id"],
                        row["direction"],
                        row["amount_minor"],
                        (when - timedelta(days=1)).isoformat(),
                        (when + timedelta(days=1)).isoformat(),
                    ),
                ).fetchall()
            pending.append({"entry": row, "similar": similar})
        details = conn.execute(
            "SELECT id, subject, sender_domain, received_at FROM source_items "
            "WHERE user_id = ? AND decision = 'pending' ORDER BY created_at DESC",
            (user["id"],),
        ).fetchall()
        return render(request, "review.html", {"pending": pending, "details": details})

    def set_entry_status(request, conn, user, entry_id, status, message):
        row = get_pending_entry(conn, user, entry_id)
        conn.execute(
            "UPDATE entries SET status = ?, updated_at = ? WHERE id = ?", (status, _now_iso(), row["id"])
        )
        conn.commit()
        request.session["flash"] = message
        return RedirectResponse("/review", status_code=303)

    @app.post("/entries/{entry_id}/confirm")
    def confirm_entry(
        request: Request,
        entry_id: str,
        csrf: str = Form(""),
        conn: sqlite3.Connection = Depends(get_db),
        user: sqlite3.Row = Depends(current_user),
    ):
        security.verify_csrf(request.session, csrf)
        return set_entry_status(request, conn, user, entry_id, "confirmed", "Entry confirmed.")

    @app.post("/entries/{entry_id}/reject")
    def reject_entry(
        request: Request,
        entry_id: str,
        csrf: str = Form(""),
        conn: sqlite3.Connection = Depends(get_db),
        user: sqlite3.Row = Depends(current_user),
    ):
        security.verify_csrf(request.session, csrf)
        return set_entry_status(request, conn, user, entry_id, "rejected", "Entry rejected.")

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
        row = get_pending_entry(conn, user, entry_id)
        other = conn.execute(
            "SELECT id FROM entries WHERE id = ? AND user_id = ? AND id != ? AND status != 'rejected'",
            (target, user["id"], entry_id),
        ).fetchone()
        if other is None:
            raise HTTPException(status_code=404, detail="Entry to merge into was not found.")
        if row["source_item_id"]:
            entries.link_source(conn, other["id"], row["source_item_id"], "manual_matched")
            conn.execute(
                "UPDATE source_items SET decision = 'matched', entry_id = ? WHERE id = ?",
                (other["id"], row["source_item_id"]),
            )
        conn.execute(
            "UPDATE entries SET status = 'rejected', dedupe_flag = 'none', updated_at = ? WHERE id = ?",
            (_now_iso(), row["id"]),
        )
        conn.commit()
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
        entry_id = entries.add_entry(
            conn,
            user["id"],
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
        conn.execute(
            "UPDATE source_items SET decision = 'saved', entry_id = ? WHERE id = ?", (entry_id, source_id)
        )
        conn.commit()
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
        conn.execute("UPDATE source_items SET decision = 'discarded' WHERE id = ?", (source_id,))
        conn.commit()
        request.session["flash"] = "Item discarded."
        return RedirectResponse("/review", status_code=303)

    app.include_router(app_session.router)
    return app
