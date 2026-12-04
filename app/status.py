"""Health checks for the Status page: what works, what is late, what is down.

Each check is {"name", "level", "detail", "at"}. Levels: ok, warn, fail, info (info never counts as a problem).
Pure reads of the database and the disk; the one active test, the reader, is run on demand by the caller.
"""

from __future__ import annotations

import shutil
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

from . import config, db, extract

LINE_OK = timedelta(minutes=45)  # the poller runs every 15 minutes
LINE_WARN = timedelta(hours=3)
MAIL_OK = timedelta(hours=1)
MAIL_WARN = timedelta(hours=6)
DISK_WARN = 1_000_000_000
DISK_FAIL = 200_000_000
HEARTBEAT_LINE = "heartbeat.line"


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _parse(text: str | None) -> datetime | None:
    if not text:
        return None
    try:
        value = datetime.fromisoformat(text)
    except ValueError:
        return None
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def _ago(then: datetime | None) -> str:
    if then is None:
        return "never"
    seconds = int((_now() - then).total_seconds())
    if seconds < 90:
        return "just now"
    if seconds < 5400:
        return f"{seconds // 60} min ago"
    if seconds < 172800:
        return f"{seconds // 3600} h ago"
    return f"{seconds // 86400} days ago"


def _check(name: str, level: str, detail: str, at: str | None = None) -> dict:
    return {"name": name, "level": level, "detail": detail, "at": at}


def _aged(name: str, last: datetime | None, ok: timedelta, warn: timedelta, what: str, missing: str) -> dict:
    if last is None:
        return _check(name, "warn", missing)
    age = _now() - last
    level = "ok" if age <= ok else "warn" if age <= warn else "fail"
    return _check(name, level, f"{what} {_ago(last)}", last.isoformat(timespec="seconds"))


def collect(
    conn: sqlite3.Connection, user: sqlite3.Row, *, started_at: str, db_path: Path,
    reader_ready: bool, reader_for_user: bool, reader_test: dict | None,
) -> dict:  # fmt: skip
    """All checks for one user. `reader_ready`: the reader is switched on; `reader_for_user`: this user may use it."""
    checks = []
    started = _parse(started_at)
    checks.append(_check("Server", "ok", f"Running since {_ago(started)}", started_at))

    try:
        conn.execute("SELECT 1").fetchone()
        version = conn.execute("SELECT MAX(version) FROM schema_version").fetchone()[0]
        level = "ok" if version == len(db.MIGRATIONS) else "warn"
        checks.append(_check("Database", level, f"Readable, schema version {version}"))
    except sqlite3.Error as exc:
        checks.append(_check("Database", "fail", f"Cannot read: {type(exc).__name__}"))

    # The reader (agy): switched on, allowed for this user, last real use, last on-demand test.
    if not reader_ready:
        checks.append(_check("Reader (agy)", "warn", "Switched off (EXPENSE_READER_ENABLED)"))
    elif not reader_for_user:
        checks.append(_check("Reader (agy)", "info", "Not enabled for this account"))
    else:
        last = conn.execute(
            "SELECT MAX(at) FROM (SELECT created_at AS at FROM source_items WHERE user_id = ? "
            "AND decision IN ('created', 'matched', 'pending', 'not_receipt', 'saved') "
            "UNION ALL SELECT created_at FROM receipt_uploads WHERE user_id = ?)",
            (user["id"], user["id"]),
        ).fetchone()[0]
        detail = f"Last read {_ago(_parse(last))}" if last else "Switched on, nothing read yet"
        level = "ok"
        if reader_test:
            detail += f". Test {reader_test['message']} ({reader_test['at'][:16].replace('T', ' ')} UTC)"
            level = "ok" if reader_test["ok"] else "fail"
        problem = extract.failing(extract.read_state(db_path.parent / extract.STATE_FILE))
        if problem:
            detail, level = problem, "fail"
        checks.append(_check("Reader (agy)", level, detail, last))

    accounts = conn.execute("SELECT * FROM mail_accounts WHERE user_id = ?", (user["id"],)).fetchall()
    if not accounts:
        checks.append(_check("Email", "info", "No mailbox has been read yet"))
    for row in accounts:
        name = "Email " + row["address"].split("@")[0][:3] + "***"
        if row["last_error"]:
            checks.append(_check(name, "fail", row["last_error"], row["last_success_at"]))
        else:
            checks.append(_aged(name, _parse(row["last_success_at"]), MAIL_OK, MAIL_WARN, "Read", "Not read yet"))

    beat = db.get_setting(conn, HEARTBEAT_LINE)
    checks.append(_aged("LINE (KBank Live)", _parse(beat), LINE_OK, LINE_WARN, "Checked", "The LINE poller has not reported yet"))

    for label, where in (
        ("Phone notifications", "source_type = 'notification' AND sender_domain != 'line.kbank'"),
        ("Slip photos", "source_type = 'photo'"),
    ):
        last = conn.execute(f"SELECT MAX(created_at) FROM source_items WHERE user_id = ? AND {where}", (user["id"],)).fetchone()[0]
        checks.append(_check(label, "info", f"Last received {_ago(_parse(last))}" if last else "Nothing received yet", last))

    free = shutil.disk_usage(db_path.parent).free
    level = "fail" if free < DISK_FAIL else "warn" if free < DISK_WARN else "ok"
    checks.append(_check("Disk", level, f"{free / 1_000_000_000:.1f} GB free"))

    only = " AND direction = 'expense'" if user["tracking"] == "expense" else ""
    waiting = conn.execute(f"SELECT COUNT(*) FROM entries WHERE user_id = ? AND status = 'pending_review'{only}", (user["id"],)).fetchone()[0]
    checks.append(_check("Review queue", "info", f"{waiting} waiting for a check"))

    problems = [c for c in checks if c["level"] in ("warn", "fail")]
    worst = "fail" if any(c["level"] == "fail" for c in checks) else "warn" if problems else "ok"
    return {"checked_at": _now().isoformat(timespec="seconds"), "started_at": started_at, "worst": worst, "problems": len(problems), "checks": checks}


def reader_selftest(extractor, today) -> dict:
    """One real call to the reader with a made-up receipt. Returns {at, ok, seconds, message}; never raises."""
    began = _now()
    text = "Payment successful. You paid 10.00 THB to Test Shop."
    try:
        found = extractor.extract_text(text, "notification", {"App": "status-test"}, today)
        ok = str(found.get("amount")) in ("10.00", "10") and bool(found.get("is_financial_record"))
        message = "passed" if ok else "ran but read the test receipt wrongly"
    except Exception as exc:  # the reader raises its own readable errors; anything else is still a failed test
        ok, message = False, f"failed: {str(exc)[:120] or type(exc).__name__}"
    seconds = round((_now() - began).total_seconds(), 1)
    return {"at": began.isoformat(timespec="seconds"), "ok": ok, "seconds": seconds, "message": f"{message} in {seconds} s"}
