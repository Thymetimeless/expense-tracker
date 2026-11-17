"""Statement imports: keep an uploaded table until it is mapped, then create entries from it.

Every row that is not an exact duplicate becomes a `pending_review` entry, so nothing from a
statement reaches the totals until the owner confirms it (one by one, or all clean rows at once).
Rows the duplicate rule cannot decide are flagged and offer the same "same payment?" buttons as
mail and receipts. An import can be undone while its entries are still waiting for review.

A K PLUS row whose movement is already an entry (from LINE, the K PLUS notification, a mail or a slip, at
most 30 minutes apart) is merged into that entry instead of making a second one; undo leaves merged rows alone.
"""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import uuid
from datetime import date, datetime, time, timedelta, timezone

from . import categorize, dedupe, entries, expected, statement

STALE_AFTER = timedelta(days=1)
# Statement references: "KPLUS" or "TMN" + account (4 digits) + YYYYMMDD + HHMM + balance (statement_pdf).
_KPLUS_REF = re.compile(r"^(KPLUS|TMN)(\d{4})(\d{8})(\d{2})(\d{2})")
_PINNED = ("KPLUS", "TMN")  # an entry with such a reference belongs to that one statement movement
TRANSFER_PAIR_MINUTES = 10  # both sides of a move between own accounts are printed this close together
MAX_PRESET_NAME = 60


def statement_money(minor: int) -> str:
    return f"{minor / 100:,.2f}"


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


def _merge_target(conn: sqlite3.Connection, user_id: int, row: statement.ParsedRow, hhmm: str, used: set[str]) -> str | None:
    """The entry another source already made for this movement: same direction and amount, a printed time at most
    30 minutes away (the nearest wins), not pinned to another K PLUS movement and not taken by another row."""
    at = datetime.combine(row.occurred_on, time.fromisoformat(hhmm))
    best: tuple[timedelta, str] | None = None
    for r in conn.execute(
        "SELECT id, occurred_on, occurred_time, txn_ref FROM entries WHERE user_id = ? AND direction = ? "
        "AND amount_minor = ? AND status != 'rejected' AND occurred_time IS NOT NULL AND import_batch_id IS NULL AND expected = 0 "
        "AND occurred_on BETWEEN ? AND ?",
        (user_id, row.direction, row.amount_minor, (row.occurred_on - timedelta(days=1)).isoformat(),
         (row.occurred_on + timedelta(days=1)).isoformat()),
    ):  # fmt: skip
        if r["id"] in used or (r["txn_ref"] or "").startswith(_PINNED):
            continue
        gap = abs(datetime.combine(date.fromisoformat(r["occurred_on"]), time.fromisoformat(r["occurred_time"])) - at)
        if gap <= timedelta(minutes=dedupe.LOOSE_MINUTES) and (best is None or gap < best[0]):
            best = (gap, r["id"])
    if best:
        return best[1]
    # An entry without a time (a hand entry, a shop mail): the same day and amount, only when exactly one fits.
    untimed = [
        r["id"] for r in conn.execute(
            "SELECT id, txn_ref FROM entries WHERE user_id = ? AND direction = ? AND amount_minor = ? "
            "AND status != 'rejected' AND occurred_time IS NULL AND occurred_on_estimated = 0 AND import_batch_id IS NULL AND expected = 0 "
            "AND occurred_on = ?",
            (user_id, row.direction, row.amount_minor, row.occurred_on.isoformat()),
        )
        if r["id"] not in used and not (r["txn_ref"] or "").startswith(_PINNED)
    ]  # fmt: skip
    return untimed[0] if len(untimed) == 1 else None


def _same_reference(conn: sqlite3.Connection, user_id: int, row: statement.ParsedRow, ref: str | None) -> sqlite3.Row | None:
    """An entry with this row's exact K PLUS reference: the same movement, even if the owner changed its amount."""
    if not ref or not ref.startswith(_PINNED):
        return None
    return conn.execute(
        "SELECT id, amount_minor FROM entries WHERE user_id = ? AND direction = ? AND txn_ref = ? AND status != 'rejected'",
        (user_id, row.direction, ref),
    ).fetchone()


def pair_own_transfers(conn: sqlite3.Connection, user_id: int) -> int:
    """Link each unpaired own-transfer expense to the income on another account it became (same amount, printed
    times at most TRANSFER_PAIR_MINUTES apart, the nearest wins), so both sides show where the money went."""
    def moment(r: sqlite3.Row) -> datetime:
        return datetime.combine(date.fromisoformat(r["occurred_on"]), time.fromisoformat(r["occurred_time"]))

    open_rows = conn.execute(
        "SELECT id, direction, amount_minor, occurred_on, occurred_time, account FROM entries WHERE user_id = ? "
        "AND own_transfer = 1 AND offset_with IS NULL AND status != 'rejected' AND occurred_time IS NOT NULL",
        (user_id,),
    ).fetchall()
    incomes = [r for r in open_rows if r["direction"] == "income"]
    paired = 0
    for out in (r for r in open_rows if r["direction"] == "expense"):
        near = [
            (abs(moment(r) - moment(out)), r) for r in incomes
            if r["amount_minor"] == out["amount_minor"] and r["account"] != out["account"]
            and abs(moment(r) - moment(out)) <= timedelta(minutes=TRANSFER_PAIR_MINUTES)
        ]  # fmt: skip
        if not near:
            continue
        _, inn = min(near, key=lambda pair: pair[0])
        incomes.remove(inn)
        conn.execute("UPDATE entries SET offset_with = ? WHERE id = ?", (inn["id"], out["id"]))
        conn.execute("UPDATE entries SET offset_with = ? WHERE id = ?", (out["id"], inn["id"]))
        paired += 1
    return paired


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
    created = flagged = duplicates = offset = merged = 0
    used: set[str] = set()
    amount_differs: list[str] = []
    for row in parsed.rows:
        kplus = _KPLUS_REF.match(row.ref or "")
        account = ("TrueMoney" if kplus.group(1) == "TMN" else kplus.group(2)) if kplus else None
        hhmm = f"{kplus.group(4)}:{kplus.group(5)}" if kplus else None
        candidate = dedupe.Candidate(
            direction=row.direction,
            amount_minor=row.amount_minor,
            occurred_on=row.occurred_on,
            txn_ref=dedupe.normalize_txn_ref(row.ref),
            occurred_time=hhmm,
        )
        same = _same_reference(conn, user_id, row, candidate.txn_ref)
        if same is not None and same["amount_minor"] != row.amount_minor:
            # The owner edited the amount (a shared bill split): keep theirs, never add the movement a second time.
            amount_differs.append(
                f"{row.occurred_on} {hhmm or ''}: statement {statement_money(row.amount_minor)}, "
                f"entry {statement_money(same['amount_minor'])}"
            )
            verdict = dedupe.Verdict("duplicate", entry_id=same["id"])
        else:
            verdict = dedupe.classify(conn, user_id, candidate, same_batch=batch["id"])
        target = verdict.entry_id if verdict.action == "duplicate" else None
        if target is None and hhmm:
            target = _merge_target(conn, user_id, row, hhmm, used)
        if target:
            # Add what the statement knows and the entry lacks (a LINE entry has no payee); the entry keeps its status.
            conn.execute(
                "UPDATE entries SET account = COALESCE(account, ?), counterparty = COALESCE(counterparty, ?), "
                "txn_ref = COALESCE(txn_ref, ?), txn_ref_raw = COALESCE(txn_ref_raw, ?), "
                "occurred_time = COALESCE(occurred_time, ?), own_transfer = MAX(own_transfer, ?), updated_at = ? WHERE id = ?",
                (account, row.description or None, candidate.txn_ref, row.ref, hhmm, int(row.own_transfer), _now(), target),
            )
            categorize.fill_missing(conn, user_id, target)  # rule or history only
            used.add(target)
            if verdict.action == "duplicate":
                duplicates += 1
            else:
                merged += 1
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
            status="confirmed" if row.own_transfer else "pending_review",  # never counted, so nothing to review
            txn_ref_raw=row.ref,
            dedupe_flag="possible_duplicate" if flag else "none",
            import_batch_id=batch["id"],
        )
        conn.execute(
            "UPDATE entries SET occurred_time = ?, account = ?, own_transfer = ? WHERE id = ?",
            (hhmm, account, int(row.own_transfer), entry_id),
        )
        created += 1
        flagged += 1 if flag else 0
        if row.refund_of is not None and (original := _original_of(conn, user_id, row)):
            conn.execute("UPDATE entries SET offset_with = ? WHERE id = ?", (original, entry_id))
            conn.execute("UPDATE entries SET offset_with = ? WHERE id = ?", (entry_id, original))
            offset += 1

    pair_own_transfers(conn, user_id)
    expected.settle(conn, user_id)  # statement rows name the payee, so expected charges join by themselves
    result = {
        "created": created,
        "flagged": flagged,
        "duplicates": duplicates,
        "merged": merged,
        "amount_differs": amount_differs,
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
