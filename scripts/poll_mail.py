"""Fetch new mail for every configured account and turn receipts into entries to review.

Run by a systemd timer every 15 minutes. Prints counts only, never mail content.

Secrets file (EXPENSE_MAIL_SECRETS, mode 600, outside the repo):
  {"accounts": [{"username": "owner", "address": "you@gmail.com", "app_password": "xxxx xxxx xxxx xxxx"}]}
"""

from __future__ import annotations

import json
import sqlite3
import sys
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path

from app import categorize, config, db, entries, extract, ingest, kbank, mail


def load_accounts(path: Path) -> list[dict]:
    data = json.loads(path.read_text(encoding="utf-8"))
    accounts = data.get("accounts", [])
    for spec in accounts:
        spec["app_password"] = str(spec.get("app_password", "")).replace(" ", "")
        if not (spec.get("username") and spec.get("address") and spec["app_password"]):
            raise ValueError("each account needs username, address and app_password")
    return accounts


def load_allowed_domains(path: Path) -> set[str]:
    if not path.is_file():
        return set()
    lines = (line.strip().lower() for line in path.read_text(encoding="utf-8").splitlines())
    return {line for line in lines if line and not line.startswith("#")}


def llm_budget_left(conn: sqlite3.Connection, user_id: int, daily_limit: int) -> int:
    since = (datetime.now(timezone.utc) - timedelta(days=1)).isoformat(timespec="seconds")
    used = conn.execute(
        "SELECT COUNT(*) AS n FROM source_items WHERE user_id = ? AND created_at >= ? "
        "AND prefilter_result = 'passed' AND decision != 'duplicate_content'",
        (user_id, since),
    ).fetchone()["n"]
    return max(0, daily_limit - used)


def sync_account(
    conn: sqlite3.Connection,
    extractor: extract.Extractor,
    spec: dict,
    source: mail.ImapSource,
    *,
    today,
    allowed_domains: set[str],
    daily_limit: int,
    categorizer: categorize.Categorizer | None = None,
) -> Counter:
    """Fetch and process one account. Returns decision counts."""
    user = db.get_user_by_name(conn, spec["username"])
    if user is None:
        raise ValueError(f"unknown user {spec['username']}")
    conn.execute(
        "INSERT OR IGNORE INTO mail_accounts (user_id, address, created_at) VALUES (?, ?, ?)",
        (user["id"], spec["address"], entries.now_iso()),
    )
    account = conn.execute(
        "SELECT * FROM mail_accounts WHERE user_id = ? AND address = ?", (user["id"], spec["address"])
    ).fetchone()
    conn.commit()

    counts: Counter = Counter()
    try:
        first_days = config.mail_first_days()
        validity, messages = source.fetch_new(
            account["last_uid"], account["uidvalidity"], first_days=first_days, limit=400 if first_days > 2 else 100
        )
    except mail.MailError as exc:
        conn.execute("UPDATE mail_accounts SET last_error = ? WHERE id = ?", (str(exc), account["id"]))
        conn.commit()
        counts["mail_error"] += 1
        return counts

    budget = llm_budget_left(conn, user["id"], daily_limit)
    renumbered = account["uidvalidity"] is not None and validity not in (None, account["uidvalidity"])
    last_uid = 0 if renumbered else account["last_uid"]
    for uid, raw in messages:
        try:
            parsed = mail.parse_message(raw)
        except Exception:
            counts["unreadable"] += 1
            last_uid = uid
            continue
        try:
            decision = ingest.process_message(
                conn,
                extractor,
                user_id=user["id"],
                account_id=account["id"],
                external_id=f"{validity}:{uid}",
                parsed=parsed,
                today=today,
                allowed_domains=allowed_domains,
                llm_budget=budget,
                categorizer=categorizer,
            )
        except ingest.LimitReached:
            counts["limit_reached"] += 1
            break
        if decision in ("created", "matched", "pending", "not_receipt", "error"):
            budget -= 1
        counts[decision] += 1
        last_uid = uid

    conn.execute(
        "UPDATE mail_accounts SET uidvalidity = ?, last_uid = ?, last_success_at = ?, last_error = NULL "
        "WHERE id = ?",
        (validity, last_uid, entries.now_iso(), account["id"]),
    )
    conn.commit()
    return counts


def sweep_card_payments() -> None:
    """Label expenses that waited long enough without a K PLUS mail. Needs no mail account, so it runs first."""
    if not config.db_path().is_file():
        return
    conn = db.connect(config.db_path())
    try:
        db.migrate(conn)
        done = kbank.settle_waiting(conn)
    finally:
        conn.close()
    if done:
        print(f"card payments labelled: {done}")


def main() -> int:
    sweep_card_payments()
    secrets_path = config.mail_secrets_path()
    if not secrets_path.is_file():
        print(f"No mail secrets file at {secrets_path}; nothing to do.", file=sys.stderr)
        return 0
    if not config.reader_enabled():
        print("Receipt reading is switched off (EXPENSE_READER_ENABLED), not fetching mail.", file=sys.stderr)
        return 0

    extractor = extract.AgyExtractor(
        command=config.reader_command(), model=config.reader_model(), timeout=config.reader_timeout(),
        state_path=config.db_path().parent / extract.STATE_FILE,
    )
    allowed = load_allowed_domains(config.senders_file())
    conn = db.connect(config.db_path())
    failures = 0
    try:
        db.migrate(conn)
        for spec in load_accounts(secrets_path):
            source = mail.ImapSource(spec.get("imap_host", "imap.gmail.com"), spec["address"], spec["app_password"])
            counts = sync_account(
                conn, extractor, spec, source,
                today=config.today(), allowed_domains=allowed, daily_limit=config.mail_daily_limit(),
                categorizer=categorize.from_config(),
            )  # fmt: skip
            summary = ", ".join(f"{k}={v}" for k, v in sorted(counts.items())) or "no new mail"
            print(f"{spec['address']}: {summary}")
            failures += counts.get("mail_error", 0)
        ingest.purge_old_subjects(conn)
    finally:
        conn.close()
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
