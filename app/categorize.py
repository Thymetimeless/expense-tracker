"""Suggest a category for a new pending entry.

Order: a remembered rule for this payee (the owner's switch, or an earlier AI answer), then the owner's
confirmed history, then `agy` (Gemini).
Only the payee name, the direction and the owner's category names ever leave the server:
never amounts, dates, references or mail text.
"""

from __future__ import annotations

import logging
import re
import sqlite3
from datetime import datetime, timedelta, timezone
from typing import Protocol

from . import categories, config, extract

log = logging.getLogger("expense.categorize")

NONE_RECHECK = timedelta(days=30)  # ask again later when the AI found no fitting category
MAX_PAYEE = 100
_BRANCH_SUFFIX = re.compile(r"\s*(#|no\.?|branch|br\.?|สาขา)\s*\d+\s*$")


class CategorizeError(Exception):
    pass


class Categorizer(Protocol):
    def categorize(self, payee: str, direction: str, names: list[str]) -> str | None:
        """Return one of `names`, or None when none fits. Raise CategorizeError on failure."""
        ...


def normalize_payee(name: str | None) -> str | None:
    """Same shop, same key: lower case, one-space gaps, no trailing branch number ("7-Eleven #1234")."""
    text = re.sub(r"\s+", " ", (name or "").lower()).strip()
    text = _BRANCH_SUFFIX.sub("", text).strip()[:MAX_PAYEE]
    return text or None


class AgyCategorizer:
    """Asks the Antigravity CLI for one category name: the same signed-in `agy` the receipt reader uses."""

    def __init__(self, runner: extract.AgyExtractor):
        self._runner = runner

    def categorize(self, payee: str, direction: str, names: list[str]) -> str | None:
        prompt = (
            f"A {direction} entry is from the payee below. Pick the one category that fits it best, "
            f'or "none" if nothing fits. Use no tools and no files.\nPayee: {payee}\nCategories: {", ".join(names)}'
        )
        schema = {
            "type": "object",
            "properties": {"category": {"type": "string", "enum": [*names, "none"]}},
            "required": ["category"],
        }
        try:
            answer = self._runner.run_json(prompt, schema)["category"]
        except (extract.ExtractionError, KeyError, TypeError) as exc:
            raise CategorizeError(str(exc) or type(exc).__name__) from None
        return None if answer == "none" else answer


def from_config() -> AgyCategorizer | None:
    """On whenever receipt reading is on (same `agy` sign-in); off otherwise."""
    if not config.reader_enabled():
        return None
    return AgyCategorizer(
        extract.AgyExtractor(
            command=config.reader_command(), model=config.reader_model(), timeout=config.reader_timeout(),
            state_path=config.db_path().parent / extract.STATE_FILE,
        )
    )


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def remember(
    conn: sqlite3.Connection, user_id: int, payee: str | None, direction: str, category_id: int | None, source: str
) -> None:
    """Store "this payee belongs in this category". The caller commits.

    The owner's choice always wins: an AI answer never overwrites a rule that came from the owner.
    """
    pattern = normalize_payee(payee)
    if pattern is None:
        return
    conn.execute(
        "INSERT INTO category_rules (user_id, direction, pattern, category_id, source, updated_at) "
        "VALUES (?, ?, ?, ?, ?, ?) "
        "ON CONFLICT (user_id, direction, pattern) DO UPDATE SET category_id = excluded.category_id, "
        "source = excluded.source, updated_at = excluded.updated_at "
        "WHERE excluded.source = 'owner' OR category_rules.source != 'owner'",
        (user_id, direction, pattern, category_id, source, _now()),
    )


def accept(conn: sqlite3.Connection, user_id: int, entry: sqlite3.Row) -> None:
    """The owner confirmed or edited this entry: its category is no longer a suggestion.

    Remembering the payee is the owner's explicit choice (`set_owner_rule`), never a side effect of confirming.
    """
    conn.execute("UPDATE entries SET category_source = NULL WHERE id = ?", (entry["id"],))


def _same_payee_entries(conn: sqlite3.Connection, user_id: int, pattern: str, direction: str) -> list[sqlite3.Row]:
    rows = conn.execute(
        "SELECT id, counterparty FROM entries WHERE user_id = ? AND direction = ? AND status != 'rejected' "
        "AND instr(lower(counterparty), ?) > 0",
        (user_id, direction, pattern),
    ).fetchall()
    return [r for r in rows if normalize_payee(r["counterparty"]) == pattern]


def owner_rule(conn: sqlite3.Connection, user_id: int, payee: str | None, direction: str) -> bool:
    """True when the owner asked to always use one category for this payee."""
    pattern = normalize_payee(payee)
    return pattern is not None and conn.execute(
        "SELECT 1 FROM category_rules WHERE user_id = ? AND direction = ? AND pattern = ? AND source = 'owner' "
        "AND category_id IS NOT NULL",
        (user_id, direction, pattern),
    ).fetchone() is not None


def set_owner_rule(conn: sqlite3.Connection, user_id: int, entry: sqlite3.Row, on: bool) -> int:
    """The owner's switch "always use this category for this payee". The caller commits.

    On: remember the entry's category and give it to every entry with the same payee and direction (any status
    except rejected, any month). Off: forget the rule; entries keep the categories they have. Returns how many
    other entries changed.
    """
    pattern = normalize_payee(entry["counterparty"])
    if pattern is None:
        return 0
    if not on or not entry["category_id"]:
        conn.execute(
            "DELETE FROM category_rules WHERE user_id = ? AND direction = ? AND pattern = ? AND source = 'owner'",
            (user_id, entry["direction"], pattern),
        )
        return 0
    remember(conn, user_id, entry["counterparty"], entry["direction"], entry["category_id"], "owner")
    changed = 0
    for row in _same_payee_entries(conn, user_id, pattern, entry["direction"]):
        changed += conn.execute(
            "UPDATE entries SET category = ?, category_id = ?, category_source = NULL, updated_at = ? "
            "WHERE id = ? AND id != ? AND (category_id IS NOT ? OR category_source IS NOT NULL)",
            (entry["category"], entry["category_id"], _now(), row["id"], entry["id"], entry["category_id"]),
        ).rowcount
    return changed


def fill_missing(
    conn: sqlite3.Connection, user_id: int, entry_id: str, categorizer: Categorizer | None = None
) -> None:
    """A later source gave this entry its payee (a LINE movement has none): suggest a category now. The caller commits."""
    row = conn.execute(
        "SELECT counterparty, direction, category_id FROM entries WHERE id = ? AND user_id = ? AND status != 'rejected'",
        (entry_id, user_id),
    ).fetchone()
    if row is None or row["category_id"] or not row["counterparty"]:
        return
    name, source = suggest(conn, user_id, row["counterparty"], row["direction"], categorizer)
    if name is None:
        return
    category_id, name = categories.resolve(conn, user_id, row["direction"], name)
    conn.execute(
        "UPDATE entries SET category = ?, category_id = ?, category_source = ? WHERE id = ?",
        (name, category_id, source, entry_id),
    )


def _ai_calls_today(conn: sqlite3.Connection) -> int:
    start = datetime.now(timezone.utc).strftime("%Y-%m-%dT00:00:00")
    return conn.execute(
        "SELECT COUNT(*) FROM category_rules WHERE source = 'ai' AND updated_at >= ?", (start,)
    ).fetchone()[0]


def suggest(
    conn: sqlite3.Connection,
    user_id: int,
    payee: str | None,
    direction: str,
    categorizer: Categorizer | None = None,
    daily_limit: int | None = None,
) -> tuple[str | None, str | None]:
    """Return (category name, where it came from: rule, history or ai), or (None, None). Never raises."""
    pattern = normalize_payee(payee)
    if pattern is None:
        return None, None
    try:
        rule = conn.execute(
            "SELECT r.category_id, r.source, r.updated_at, c.name, c.hidden FROM category_rules r "
            "LEFT JOIN categories c ON c.id = r.category_id "
            "WHERE r.user_id = ? AND r.direction = ? AND r.pattern = ?",
            (user_id, direction, pattern),
        ).fetchone()
        if rule is not None:
            if rule["category_id"] and not rule["hidden"]:
                return rule["name"], "rule"
            if rule["source"] == "owner":
                return None, None
            if rule["category_id"] is None and rule["updated_at"] > (datetime.now(timezone.utc) - NONE_RECHECK).isoformat(timespec="seconds"):
                return None, None  # the AI already found nothing recently

        for row in conn.execute(
            "SELECT e.counterparty, e.category_id, c.name FROM entries e JOIN categories c ON c.id = e.category_id "
            "WHERE e.user_id = ? AND e.direction = ? AND e.status = 'confirmed' AND c.hidden = 0 "
            "AND instr(lower(e.counterparty), ?) > 0 ORDER BY e.occurred_on DESC, e.created_at DESC LIMIT 50",
            (user_id, direction, pattern),
        ):
            if normalize_payee(row["counterparty"]) == pattern:
                return row["name"], "history"

        if categorizer is None:
            return None, None
        limit = config.category_daily_limit() if daily_limit is None else daily_limit
        if _ai_calls_today(conn) >= limit:
            return None, None
        categories.ensure_defaults(conn, user_id)  # a user who never opened the pickers has none yet
        names = [
            r["name"]
            for r in conn.execute(
                "SELECT name FROM categories WHERE user_id = ? AND direction = ? AND hidden = 0 ORDER BY sort, id",
                (user_id, direction),
            )
        ]
        if not names:
            return None, None
        answer = categorizer.categorize(pattern, direction, names)
        if answer is None:
            remember(conn, user_id, payee, direction, None, "ai")
            return None, None
        chosen = conn.execute(
            "SELECT id, name FROM categories WHERE user_id = ? AND direction = ? AND hidden = 0 AND name = ? COLLATE NOCASE",
            (user_id, direction, answer.strip()),
        ).fetchone()
        if chosen is None:  # not one of the owner's categories: ignore it and try again next time
            return None, None
        remember(conn, user_id, payee, direction, chosen["id"], "ai")
        return chosen["name"], "ai"
    except Exception as exc:  # a failed suggestion must never stop an entry from being recorded
        log.warning("category suggestion failed: %s", exc)
        return None, None
