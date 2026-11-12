"""Duplicate detection between entries.

The owner's rule: an item is a duplicate when the transfer date, the amount and the transaction
number all match an existing entry. Anything that is close but cannot be decided by that rule
(a missing transaction number, an estimated date) goes to the review queue instead of being
silently created or silently dropped.
"""

from __future__ import annotations

import re
import sqlite3
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta

from . import config

_REF_CLEAN = re.compile(r"[^A-Z0-9]")

# Two sources of the same payment print times at most this far apart (LINE against a shop's email: 15 to 18 minutes).
LOOSE_MINUTES = 30


def moments_differ(day: date, hhmm: str | None, other_day: str, other_hhmm: str | None) -> bool:
    """True when both items carry an exact time and those moments are further apart than LOOSE_MINUTES: then they
    are two payments, whatever their amounts and references. A missing time says nothing, so it returns False."""
    if not hhmm or not other_hhmm:
        return False
    try:
        mine = datetime.combine(day, time.fromisoformat(hhmm), tzinfo=config.TZ)
        theirs = datetime.combine(date.fromisoformat(other_day), time.fromisoformat(other_hhmm), tzinfo=config.TZ)
    except ValueError:
        return False
    return abs(mine - theirs) > timedelta(minutes=LOOSE_MINUTES)


def normalize_txn_ref(raw) -> str | None:
    """Upper-case letters and digits only. Too short or too long means 'no reference'."""
    if not isinstance(raw, str):
        return None
    cleaned = _REF_CLEAN.sub("", raw.upper())
    return cleaned if 4 <= len(cleaned) <= 40 else None


@dataclass
class Candidate:
    direction: str
    amount_minor: int
    occurred_on: date
    date_estimated: bool = False
    txn_ref: str | None = None  # already normalized
    occurred_time: str | None = None  # HH:MM printed in the source; None when unknown or estimated


@dataclass
class Verdict:
    action: str  # "create", "duplicate" or "review"
    entry_id: str | None = None  # the entry a duplicate belongs to
    possible_duplicate: bool = False  # create, but flag it
    candidate_ids: list[str] = field(default_factory=list)


def classify(conn: sqlite3.Connection, user_id: int, new: Candidate, same_batch: str | None = None) -> Verdict:
    """`same_batch`: an import being run. Rows of that import that carry a different reference are
    other payments of the same amount (six 29.00 coffees in one day), so they are not "similar"."""
    rows = conn.execute(
        "SELECT id, occurred_on, occurred_on_estimated, occurred_time, txn_ref, import_batch_id FROM entries "
        "WHERE user_id = ? AND direction = ? AND amount_minor = ? AND status != 'rejected' "
        "AND occurred_on BETWEEN ? AND ? ORDER BY created_at",
        (
            user_id,
            new.direction,
            new.amount_minor,
            (new.occurred_on - timedelta(days=1)).isoformat(),
            (new.occurred_on + timedelta(days=1)).isoformat(),
        ),
    ).fetchall()

    review_ids: list[str] = []
    near_ids: list[str] = []
    for row in rows:
        exact_dates_for_time = not new.date_estimated and not row["occurred_on_estimated"]
        if exact_dates_for_time and moments_differ(new.occurred_on, new.occurred_time, row["occurred_on"], row["occurred_time"]):
            continue  # printed times far apart: another payment of the same amount (three rides on three days)
        same_day = row["occurred_on"] == new.occurred_on.isoformat()
        exact_dates = not new.date_estimated and not row["occurred_on_estimated"]
        both_refs = bool(new.txn_ref) and bool(row["txn_ref"])
        if same_day and exact_dates and both_refs and new.txn_ref == row["txn_ref"]:
            return Verdict("duplicate", entry_id=row["id"])
        undecidable = not both_refs or not exact_dates
        if not undecidable and same_batch and row["import_batch_id"] == same_batch:
            continue
        (review_ids if undecidable else near_ids).append(row["id"])

    if review_ids:
        return Verdict("review", candidate_ids=review_ids)
    if near_ids:
        return Verdict("create", possible_duplicate=True, candidate_ids=near_ids)
    return Verdict("create")
