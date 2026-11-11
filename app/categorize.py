"""Suggest a category for a new pending entry.

Order: a remembered rule for this payee, then the owner's confirmed history, then Gemini.
Only the payee name, the direction and the owner's category names ever leave the server:
never amounts, dates, references or mail text.
"""

from __future__ import annotations

import json
import logging
import re
import sqlite3
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from typing import Protocol

from . import categories, config

log = logging.getLogger("expense.categorize")

NONE_RECHECK = timedelta(days=30)  # ask again later when Gemini found no fitting category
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


class GeminiCategorizer:
    """Gemini over its REST API with a key from the environment (a free-tier key, no billing)."""

    def __init__(self, key: str, model: str, timeout: int = 20):
        self._key, self._model, self._timeout = key, model, timeout

    def categorize(self, payee: str, direction: str, names: list[str]) -> str | None:
        prompt = (
            f"A {direction} entry is from the payee below. Pick the one category that fits it best, "
            f'or "none" if nothing fits.\nPayee: {payee}\nCategories: {", ".join(names)}'
        )
        body = {
            "contents": [{"parts": [{"text": prompt}]}],
            "generationConfig": {
                "temperature": 0,
                "responseMimeType": "application/json",
                "responseSchema": {
                    "type": "OBJECT",
                    "properties": {"category": {"type": "STRING", "enum": [*names, "none"]}},
                    "required": ["category"],
                },
            },
        }
        request = urllib.request.Request(
            f"https://generativelanguage.googleapis.com/v1beta/models/{self._model}:generateContent",
            data=json.dumps(body).encode(),
            headers={"Content-Type": "application/json", "x-goog-api-key": self._key},
        )
        try:
            with urllib.request.urlopen(request, timeout=self._timeout) as response:
                reply = json.load(response)
            answer = json.loads(reply["candidates"][0]["content"]["parts"][0]["text"])["category"]
        except urllib.error.HTTPError as exc:  # status only: the body could echo the request
            raise CategorizeError(f"Gemini answered HTTP {exc.code}") from None
        except Exception as exc:
            raise CategorizeError(f"Gemini call failed: {type(exc).__name__}") from None
        return None if answer == "none" else answer


def from_config() -> GeminiCategorizer | None:
    key = config.gemini_key()
    return GeminiCategorizer(key, config.gemini_model()) if key else None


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
    """The owner confirmed or edited this entry: its category becomes the rule for the payee."""
    conn.execute("UPDATE entries SET category_source = NULL WHERE id = ?", (entry["id"],))
    if entry["category_id"]:
        remember(conn, user_id, entry["counterparty"], entry["direction"], entry["category_id"], "owner")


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
                return None, None  # Gemini already found nothing recently

        for row in conn.execute(
            "SELECT e.counterparty, e.category_id, c.name FROM entries e JOIN categories c ON c.id = e.category_id "
            "WHERE e.user_id = ? AND e.direction = ? AND e.status = 'confirmed' AND c.hidden = 0 "
            "AND instr(lower(e.counterparty), ?) > 0 ORDER BY e.occurred_on DESC, e.created_at DESC LIMIT 50",
            (user_id, direction, pattern),
        ):
            if normalize_payee(row["counterparty"]) == pattern:
                remember(conn, user_id, payee, direction, row["category_id"], "owner")
                return row["name"], "history"

        if categorizer is None:
            return None, None
        limit = config.gemini_daily_limit() if daily_limit is None else daily_limit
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
