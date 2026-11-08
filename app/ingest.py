"""Turning one email into a source item, and possibly an entry.

Order for every message: skip if seen, skip if the same text was seen, filter locally (OTP and
non-receipts never reach Claude), read it with Claude, check for duplicates, then create an entry
that waits for the owner's confirmation. Nothing is confirmed automatically.
"""

from __future__ import annotations

import json
import sqlite3
import uuid
from dataclasses import asdict
from datetime import date, datetime, timedelta, timezone

from . import config, dedupe, entries, extract, mail

SUBJECT_KEEP_DAYS = 14


class LimitReached(Exception):
    """The daily cap on Claude calls was hit; stop and try again later."""


def _insert_source(
    conn: sqlite3.Connection,
    *,
    user_id: int,
    account_id: int,
    external_id: str,
    parsed: mail.ParsedMail,
    chash: str,
    result: str,
    rule: str,
    decision: str,
    extraction: dict | None = None,
    entry_id: str | None = None,
    error: str | None = None,
) -> str:
    source_id = uuid.uuid4().hex
    keep_subject = decision in ("ignored", "dropped_sensitive", "not_receipt", "error")
    purge_after = (
        (datetime.now(timezone.utc) + timedelta(days=SUBJECT_KEEP_DAYS)).isoformat(timespec="seconds")
        if keep_subject
        else None
    )
    conn.execute(
        "INSERT INTO source_items (id, user_id, account_id, source_type, external_id, message_id, "
        "content_hash, sender_domain, subject, received_at, prefilter_result, prefilter_rule, "
        "decision, extraction_json, entry_id, error, created_at, purge_after) "
        "VALUES (?, ?, ?, 'email', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            source_id,
            user_id,
            account_id,
            external_id,
            parsed.message_id,
            chash,
            parsed.from_domain,
            parsed.subject,
            parsed.sent_at.isoformat(timespec="seconds"),
            result,
            rule,
            decision,
            json.dumps(extraction) if extraction is not None else None,
            entry_id,
            error,
            entries.now_iso(),
            purge_after,
        ),
    )
    return source_id


def purge_old_subjects(conn: sqlite3.Connection) -> int:
    """Subjects of ignored or dropped mail are only kept for a short while."""
    cursor = conn.execute(
        "UPDATE source_items SET subject = NULL, purge_after = NULL "
        "WHERE purge_after IS NOT NULL AND purge_after < ?",
        (entries.now_iso(),),
    )
    conn.commit()
    return cursor.rowcount


def process_message(
    conn: sqlite3.Connection,
    extractor: extract.Extractor,
    *,
    user_id: int,
    account_id: int,
    external_id: str,
    parsed: mail.ParsedMail,
    today: date,
    allowed_domains: set[str] | frozenset[str] = frozenset(),
    llm_budget: int = 1_000_000,
) -> str:
    """Handle one message and return what was decided. Commits its own work."""
    if conn.execute(
        "SELECT 1 FROM source_items WHERE account_id = ? AND external_id = ?",
        (account_id, external_id),
    ).fetchone():
        return "seen"

    chash = mail.content_hash(parsed)
    common = dict(user_id=user_id, account_id=account_id, external_id=external_id, parsed=parsed, chash=chash)

    same_text = conn.execute(
        "SELECT id FROM source_items WHERE user_id = ? AND content_hash = ? "
        "AND decision IN ('created', 'matched', 'pending', 'saved') LIMIT 1",
        (user_id, chash),
    ).fetchone()
    if same_text:
        _insert_source(conn, **common, result="passed", rule="same-text", decision="duplicate_content")
        conn.commit()
        return "duplicate_content"

    result, rule = mail.prefilter(parsed, allowed_domains)
    if result != "passed":
        _insert_source(conn, **common, result=result, rule=rule, decision=result)
        conn.commit()
        return result

    if llm_budget <= 0:
        raise LimitReached()

    try:
        raw = extractor.extract_text(
            mail.model_text(parsed),
            "email",
            {"Sender domain": parsed.from_domain, "Email sent": parsed.sent_at.date().isoformat()},
            today,
        )
        found = extract.validate_extraction(raw, today)
    except extract.ExtractionError as exc:
        _insert_source(conn, **common, result=result, rule=rule, decision="error", error=str(exc))
        conn.commit()
        return "error"
    except Exception:
        _insert_source(conn, **common, result=result, rule=rule, decision="error", error="unexpected error")
        conn.commit()
        return "error"

    payload = asdict(found)
    if not found.is_financial_record:
        _insert_source(conn, **common, result=result, rule=rule, decision="not_receipt", extraction=payload)
        conn.commit()
        return "not_receipt"

    if found.direction is None or found.amount_minor is None:
        _insert_source(conn, **common, result=result, rule=rule, decision="pending", extraction=payload)
        conn.commit()
        return "pending"

    estimated = found.occurred_on is None
    when = (
        date.fromisoformat(found.occurred_on)
        if found.occurred_on
        else parsed.sent_at.astimezone(config.TZ).date()
    )
    candidate = dedupe.Candidate(
        direction=found.direction,
        amount_minor=found.amount_minor,
        occurred_on=when,
        date_estimated=estimated,
        txn_ref=dedupe.normalize_txn_ref(found.transaction_ref),
    )
    verdict = dedupe.classify(conn, user_id, candidate)

    if verdict.action == "duplicate":
        source_id = _insert_source(
            conn, **common, result=result, rule=rule, decision="matched", extraction=payload,
            entry_id=verdict.entry_id,
        )
        entries.link_source(conn, verdict.entry_id, source_id, "matched")
        conn.commit()
        return "matched"

    entry_id = entries.add_entry(
        conn,
        user_id,
        direction=found.direction,
        amount_minor=found.amount_minor,
        occurred_on=when,
        counterparty=found.counterparty,
        note=found.description,
        status="pending_review",
        txn_ref_raw=found.transaction_ref,
        occurred_on_estimated=estimated,
        dedupe_flag="possible_duplicate" if (verdict.action == "review" or verdict.possible_duplicate) else "none",
        source_item_id=None,
    )
    real_source = _insert_source(
        conn, **common, result=result, rule=rule, decision="created", extraction=payload, entry_id=entry_id
    )
    conn.execute("UPDATE entries SET source_item_id = ? WHERE id = ?", (real_source, entry_id))
    entries.link_source(conn, entry_id, real_source, "created")
    conn.commit()
    return "created"
