"""Creating entries. Shared by the web forms and the mail poller."""

from __future__ import annotations

import sqlite3
import uuid
from datetime import date, datetime, timezone

from . import categories
from .dedupe import normalize_txn_ref


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


# Entries that cancel out with a live partner (a refund and its payment) do not count in totals.
# Self-healing: if the partner is rejected or deleted the entry counts again.
# Own transfers (between the owner's accounts) never count either, nor does what the TrueMoney wallet pays: the
# owner counts the money when it goes into the wallet (the top-up from K PLUS), never takes it back out.
UNCOUNTED_ACCOUNT = "TrueMoney"
NOT_OFFSET = (
    f"(own_transfer = 0 AND expected = 0 AND COALESCE(account, '') != '{UNCOUNTED_ACCOUNT}' "
    "AND (offset_with IS NULL OR offset_with NOT IN (SELECT id FROM entries WHERE status != 'rejected')))"
)


PAYMENTS = ("card", "cash", "qr", "transfer")

# The day that places an entry in a month: its own date, or the 1st of the month the owner moved it to (counts_in).
BUDGET_DAY = "COALESCE(counts_in || '-01', occurred_on)"


def add_entry(
    conn: sqlite3.Connection,
    user_id: int,
    *,
    direction: str,
    amount_minor: int,
    occurred_on: date,
    counterparty: str | None = None,
    category: str | None = None,
    note: str | None = None,
    status: str = "confirmed",
    txn_ref_raw: str | None = None,
    receipt_upload_id: str | None = None,
    source_item_id: str | None = None,
    occurred_on_estimated: bool = False,
    dedupe_flag: str = "none",
    import_batch_id: str | None = None,
    category_source: str | None = None,
    payment: str | None = None,
) -> str:
    """Insert one entry and return its id. The caller commits."""
    entry_id = uuid.uuid4().hex
    now = now_iso()
    category_id, category = categories.resolve(conn, user_id, direction, category)
    conn.execute(
        "INSERT INTO entries (id, user_id, direction, amount_minor, occurred_on, "
        "occurred_on_estimated, counterparty, category, category_id, note, status, txn_ref, "
        "txn_ref_raw, dedupe_flag, receipt_upload_id, source_item_id, import_batch_id, "
        "created_at, updated_at, category_source, payment) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            entry_id,
            user_id,
            direction,
            amount_minor,
            occurred_on.isoformat(),
            1 if occurred_on_estimated else 0,
            counterparty or None,
            category,
            category_id,
            note or None,
            status,
            normalize_txn_ref(txn_ref_raw),
            txn_ref_raw or None,
            dedupe_flag,
            receipt_upload_id,
            source_item_id,
            import_batch_id,
            now,
            now,
            category_source if category else None,
            payment if payment in PAYMENTS else None,
        ),
    )
    return entry_id


def link_source(conn: sqlite3.Connection, entry_id: str, source_item_id: str, kind: str) -> None:
    conn.execute(
        "INSERT OR REPLACE INTO entry_sources (entry_id, source_item_id, link_kind, linked_at) "
        "VALUES (?, ?, ?, ?)",
        (entry_id, source_item_id, kind, now_iso()),
    )


def set_account(conn: sqlite3.Connection, entry_id: str, account: str | None) -> None:
    """Record which bank account the money moved through, unless the entry already knows."""
    if account:
        conn.execute("UPDATE entries SET account = ? WHERE id = ? AND account IS NULL", (account, entry_id))
