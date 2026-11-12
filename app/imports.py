"""Statement imports: keep an uploaded table until it is mapped, then create entries from it.

Every row that is not an exact duplicate becomes a `pending_review` entry, so nothing from a
statement reaches the totals until the owner confirms it (one by one, or all clean rows at once).
Rows the duplicate rule cannot decide are flagged and offer the same "same payment?" buttons as
mail and receipts. An import can be undone while its entries are still waiting for review.
"""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import uuid
from datetime import date, datetime, timedelta, timezone

from . import categorize, dedupe, entries, statement

STALE_AFTER = timedelta(days=1)
MAX_PRESET_NAME = 60


def _now() -> str:
    return entries.now_iso()


def table_hash(table: list[list[str]]) -> str:
    return hashlib.sha256(json.dumps(table).encode("utf-8")).hexdigest()


def already_imported(conn: sqlite3.Connection, user_id: int, table: list[list[str]]) -> sqlite3.Row | None:
    """A finished import of exactly this file. Rows without a reference number cannot be told apart
    from new ones by the duplicate rule, so the same file is refused until the first import is undone."""
    return conn.execute(
        "SELECT id, created_at FROM import_batches WHERE user_id = ? AND content_hash = ? AND status = 'done'",
        (user_id, table_hash(table)),
    ).fetchone()


def create_batch(conn: sqlite3.Connection, user_id: int, filename: str, table: list[list[str]]) -> str:
    batch_id = uuid.uuid4().hex
    now = _now()
    conn.execute(
        "INSERT INTO import_batches (id, user_id, filename, content_hash, status, rows_json, created_at, "
        "updated_at) VALUES (?, ?, ?, ?, 'mapping', ?, ?, ?)",
        (batch_id, user_id, (filename or "")[:200], table_hash(table), json.dumps(table), now, now),
    )
    conn.commit()
    return batch_id


def get_batch(conn: sqlite3.Connection, user_id: int, batch_id: str) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT * FROM import_batches WHERE id = ? AND user_id = ?", (batch_id, user_id)
    ).fetchone()


def table_of(batch: sqlite3.Row) -> list[list[str]]:
    return json.loads(batch["rows_json"] or "[]")


def purge_stale(conn: sqlite3.Connection, user_id: int) -> None:
    """Uploads that were never mapped are removed after a day, with their raw rows."""
    cutoff = (datetime.now(timezone.utc) - STALE_AFTER).isoformat(timespec="seconds")
    conn.execute(
        "DELETE FROM import_batches WHERE user_id = ? AND status = 'mapping' AND created_at < ?",
        (user_id, cutoff),
    )
    conn.commit()


def recent_batches(conn: sqlite3.Connection, user_id: int, limit: int = 10) -> list[dict]:
    rows = conn.execute(
        "SELECT id, filename, status, result_json, created_at FROM import_batches "
        "WHERE user_id = ? ORDER BY created_at DESC LIMIT ?",
        (user_id, limit),
    ).fetchall()
    return [{**dict(r), "result": json.loads(r["result_json"]) if r["result_json"] else None} for r in rows]


# ---- presets ----------------------------------------------------------------------------------


def list_presets(conn: sqlite3.Connection, user_id: int) -> list[sqlite3.Row]:
    return conn.execute(
        "SELECT id, name FROM import_presets WHERE user_id = ? ORDER BY name", (user_id,)
    ).fetchall()


def get_preset(conn: sqlite3.Connection, user_id: int, preset_id: int) -> dict | None:
    row = conn.execute(
        "SELECT mapping_json FROM import_presets WHERE id = ? AND user_id = ?", (preset_id, user_id)
    ).fetchone()
    return json.loads(row["mapping_json"]) if row else None


def save_preset(conn: sqlite3.Connection, user_id: int, name: str, mapping: statement.Mapping) -> None:
    name = name.strip()
    if not name:
        raise ValueError("Give the preset a name.")
    if len(name) > MAX_PRESET_NAME:
        raise ValueError(f"A preset name must be at most {MAX_PRESET_NAME} characters.")
    conn.execute(
        "INSERT INTO import_presets (user_id, name, mapping_json, created_at) VALUES (?, ?, ?, ?) "
        "ON CONFLICT(user_id, name) DO UPDATE SET mapping_json = excluded.mapping_json",
        (user_id, name, json.dumps(mapping.as_dict()), _now()),
    )
    conn.commit()


# ---- running ----------------------------------------------------------------------------------

REFUND_WINDOW_DAYS = 45  # a card refund can arrive weeks after the payment (31 days seen)


_ACCOUNT_PREFIX = re.compile(r"^([A-Z]+\d{4})\d{8}")  # "KPLUS1234" in KPLUS123420260820...


def _original_of(conn: sqlite3.Connection, user_id: int, row: statement.ParsedRow) -> str | None:
    """The latest unmatched expense of the same amount, up to REFUND_WINDOW_DAYS before the refund.
    A reference that names its account (PDF statements) limits the match to payments of that account."""
    account = _ACCOUNT_PREFIX.match(dedupe.normalize_txn_ref(row.ref) or "")
    prefix = (row.refund_of or "").replace("!", "!!").replace("%", "!%").replace("_", "!_")
    found = conn.execute(
        "SELECT id FROM entries WHERE user_id = ? AND direction = 'expense' AND amount_minor = ? "
        "AND status != 'rejected' AND offset_with IS NULL AND occurred_on BETWEEN ? AND ? "
        "AND counterparty LIKE ? ESCAPE '!' AND txn_ref LIKE ? ORDER BY occurred_on DESC, created_at DESC LIMIT 1",
        (
            user_id,
            row.amount_minor,
            (row.occurred_on - timedelta(days=REFUND_WINDOW_DAYS)).isoformat(),
            row.occurred_on.isoformat(),
            prefix + "%",
            (account.group(1) if account else "") + "%",
        ),
    ).fetchone()
    return found["id"] if found else None


def run_import(
    conn: sqlite3.Connection,
    user_id: int,
    batch: sqlite3.Row,
    mapping: statement.Mapping,
    today: date,
    parsed: statement.ParseResult | None = None,
) -> dict:
    """Create entries from the batch's table. Commits, drops the raw rows and returns the counts."""
    if parsed is None:
        parsed = statement.apply_mapping(table_of(batch), mapping, today)
    created = flagged = duplicates = offset = 0
    for row in parsed.rows:
        candidate = dedupe.Candidate(
            direction=row.direction,
            amount_minor=row.amount_minor,
            occurred_on=row.occurred_on,
            txn_ref=dedupe.normalize_txn_ref(row.ref),
        )
        verdict = dedupe.classify(conn, user_id, candidate, same_batch=batch["id"])
        if verdict.action == "duplicate":
            duplicates += 1
            continue
        flag = verdict.action == "review" or verdict.possible_duplicate
        category, category_source = categorize.suggest(conn, user_id, row.description, row.direction)  # rule or history only
        entry_id = entries.add_entry(
            conn,
            user_id,
            direction=row.direction,
            amount_minor=row.amount_minor,
            occurred_on=row.occurred_on,
            counterparty=row.description,
            category=category,
            category_source=category_source,
            status="pending_review",
            txn_ref_raw=row.ref,
            dedupe_flag="possible_duplicate" if flag else "none",
            import_batch_id=batch["id"],
        )
        created += 1
        flagged += 1 if flag else 0
        if row.refund_of is not None and (original := _original_of(conn, user_id, row)):
            conn.execute("UPDATE entries SET offset_with = ? WHERE id = ?", (original, entry_id))
            conn.execute("UPDATE entries SET offset_with = ? WHERE id = ?", (entry_id, original))
            offset += 1

    result = {
        "created": created,
        "flagged": flagged,
        "duplicates": duplicates,
        "skipped": len(parsed.skipped),
        "left_out": parsed.left_out,
        "offset": offset,
        "skipped_examples": [f"line {line}: {reason}" for line, reason in parsed.skipped[:10]],
    }
    conn.execute(
        "UPDATE import_batches SET status = 'done', rows_json = NULL, mapping_json = ?, result_json = ?, "
        "updated_at = ? WHERE id = ?",
        (json.dumps(mapping.as_dict()), json.dumps(result), _now(), batch["id"]),
    )
    conn.commit()
    return result


def waiting_counts(conn: sqlite3.Connection, user_id: int, batch_id: str) -> dict:
    row = conn.execute(
        "SELECT COUNT(*) AS waiting, COALESCE(SUM(dedupe_flag = 'none'), 0) AS clean FROM entries "
        "WHERE user_id = ? AND import_batch_id = ? AND status = 'pending_review'",
        (user_id, batch_id),
    ).fetchone()
    return {"waiting": row["waiting"], "clean": row["clean"]}


def confirm_clean(conn: sqlite3.Connection, user_id: int, batch_id: str) -> int:
    """Confirm every waiting row of this import that the duplicate rule did not flag."""
    cursor = conn.execute(
        "UPDATE entries SET status = 'confirmed', updated_at = ? WHERE user_id = ? AND import_batch_id = ? "
        "AND status = 'pending_review' AND dedupe_flag = 'none'",
        (_now(), user_id, batch_id),
    )
    conn.commit()
    return cursor.rowcount


def undo(conn: sqlite3.Connection, user_id: int, batch_id: str) -> int:
    """Reject the rows of this import that are still waiting. Confirmed rows are left alone."""
    cursor = conn.execute(
        "UPDATE entries SET status = 'rejected', updated_at = ? WHERE user_id = ? AND import_batch_id = ? "
        "AND status = 'pending_review'",
        (_now(), user_id, batch_id),
    )
    conn.execute(
        "UPDATE import_batches SET status = 'undone', updated_at = ? WHERE id = ? AND user_id = ?",
        (_now(), batch_id, user_id),
    )
    conn.commit()
    return cursor.rowcount
