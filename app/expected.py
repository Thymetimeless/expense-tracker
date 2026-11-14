"""Expected charges: a recurring rule set to "wait for the bank charge" makes an entry that waits (`expected = 1`,
never counted) until the real payment arrives from the bank, a mail or a statement.

The real payment then becomes that entry. When the real item names the same payee, that happens by itself; when only
the amount and the date fit (LINE and the K PLUS notification print no payee), the real entry waits in Review with
the expected one under "Might be the same payment as", and the owner decides.
"""

from __future__ import annotations

import re
import sqlite3
from datetime import date, timedelta

from . import entries

WINDOW_DAYS = 3  # a charge can come a few days before or after its due date
_WORD = re.compile(r"[^0-9a-z฀-๿]+")


def _key(text: str | None) -> str:
    return _WORD.sub("", (text or "").lower())


def same_payee(a: str | None, b: str | None) -> bool:
    """"Spotify" and "SPOTIFY AB STOCKHOLM" are one payee; names shorter than 3 letters never match."""
    x, y = _key(a), _key(b)
    return len(x) >= 3 and len(y) >= 3 and (x in y or y in x)


def candidates(conn: sqlite3.Connection, user_id: int, direction: str, amount_minor: int, day: date) -> list[sqlite3.Row]:
    """Expected entries the given payment could be: same direction and amount, due within WINDOW_DAYS."""
    return conn.execute(
        "SELECT * FROM entries WHERE user_id = ? AND expected = 1 AND status != 'rejected' AND direction = ? "
        "AND amount_minor = ? AND occurred_on BETWEEN ? AND ? ORDER BY occurred_on",
        (user_id, direction, amount_minor, (day - timedelta(days=WINDOW_DAYS)).isoformat(),
         (day + timedelta(days=WINDOW_DAYS)).isoformat()),
    ).fetchall()  # fmt: skip


def fulfil(conn: sqlite3.Connection, expected_id: str, real_id: str) -> None:
    """The real payment `real_id` is the charge `expected_id` waited for: the expected entry takes the real date,
    time, account, reference and sources, keeps the rule's payee and category, and counts from now on. The real
    entry is rejected (kept for the audit trail). Does not commit."""
    real = conn.execute("SELECT * FROM entries WHERE id = ?", (real_id,)).fetchone()
    conn.execute(
        "UPDATE entries SET expected = 0, status = 'confirmed', dedupe_flag = 'none', occurred_on = ?, "
        "occurred_on_estimated = ?, occurred_time = ?, account = ?, card_check = ?, payment = COALESCE(payment, ?), "
        "txn_ref = ?, txn_ref_raw = ?, counterparty = COALESCE(counterparty, ?), updated_at = ? WHERE id = ?",
        (real["occurred_on"], real["occurred_on_estimated"], real["occurred_time"], real["account"], real["card_check"],
         real["payment"], real["txn_ref"], real["txn_ref_raw"], real["counterparty"], entries.now_iso(), expected_id),
    )  # fmt: skip
    conn.execute("UPDATE OR IGNORE entry_sources SET entry_id = ? WHERE entry_id = ?", (expected_id, real_id))
    conn.execute("UPDATE source_items SET entry_id = ? WHERE entry_id = ?", (expected_id, real_id))
    conn.execute(
        "UPDATE entries SET status = 'rejected', dedupe_flag = 'none', updated_at = ? WHERE id = ?",
        (entries.now_iso(), real_id),
    )


def settle(conn: sqlite3.Connection, user_id: int) -> int:
    """Join waiting real payments to the charges they fulfil. A real entry that names the payee of exactly one
    expected charge becomes it; one that only fits by amount is flagged for the owner. Returns how many were joined.
    Does not commit."""
    joined = 0
    for real in conn.execute(
        "SELECT * FROM entries WHERE user_id = ? AND status = 'pending_review' AND expected = 0", (user_id,)
    ).fetchall():
        found = candidates(conn, user_id, real["direction"], real["amount_minor"], date.fromisoformat(real["occurred_on"]))
        if not found:
            continue
        named = [e for e in found if same_payee(e["counterparty"], real["counterparty"])]
        if len(named) == 1:
            fulfil(conn, named[0]["id"], real["id"])
            joined += 1
        elif real["dedupe_flag"] != "possible_duplicate":
            conn.execute("UPDATE entries SET dedupe_flag = 'possible_duplicate' WHERE id = ?", (real["id"],))
    return joined
