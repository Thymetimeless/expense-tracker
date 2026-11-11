"""Phone notifications: the allow-list of apps, payload checks and local redaction.

The Android app posts each notification of an allow-listed app to `POST /api/notifications` with the
signed-in user's session cookie. Nothing is trusted: the payload is size limited, one-time codes never
leave the server, and card numbers are removed before the text is read by the model. What comes out is
an entry that waits in Review.
"""

from __future__ import annotations

import hashlib
import re
import sqlite3
from datetime import datetime, timezone

from . import entries, mail

MAX_BODY_BYTES = 16 * 1024
MAX_TITLE = 300
MAX_TEXT = 3000
MAX_MODEL_CHARS = 2000
MAX_APPS = 50
PACKAGE_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_]*(\.[A-Za-z0-9_]+)+$")
_CARD_RE = re.compile(r"(?<!\d)(?:\d[ -]?){12,18}\d(?!\d)")


# ---- text handling ----------------------------------------------------------------------------


def _luhn_ok(digits: str) -> bool:
    total = 0
    for index, char in enumerate(reversed(digits)):
        value = int(char)
        if index % 2 == 1:
            value *= 2
            if value > 9:
                value -= 9
        total += value
    return total % 10 == 0


def redact_cards(text: str) -> str:
    """Remove numbers that pass the Luhn check and are 13-19 digits long (payment card numbers).

    Long numbers that fail the check, such as transaction references, are left alone because the
    duplicate rule needs them.
    """

    def replace(match: re.Match) -> str:
        digits = re.sub(r"\D", "", match.group(0))
        return "[card number removed]" if 13 <= len(digits) <= 19 and _luhn_ok(digits) else match.group(0)

    return _CARD_RE.sub(replace, text)


def is_sensitive(title: str, text: str) -> bool:
    """A one-time code: the notification is dropped and never read by the model."""
    return mail.has_strong_otp(f"{title}\n{text}")


def model_text(title: str, text: str) -> str:
    """The only text that may leave the server: weak codes and card numbers removed."""
    combined = f"Title: {title}\n\n{text}" if title else text
    if mail.has_weak_otp(combined):
        combined = mail.redact_codes(combined)
    return redact_cards(combined)[:MAX_MODEL_CHARS]


def content_hash(package: str, title: str, text: str) -> str:
    normalized = re.sub(r"\s+", " ", f"{package}\n{title}\n{text}").strip().lower()
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def external_id(package: str, title: str, text: str, posted_at: datetime, key: str | None) -> str:
    """Stable id for one notification so a retry from the phone is recognised."""
    if key:
        return "key:" + hashlib.sha256(f"{package}\n{key}".encode("utf-8")).hexdigest()
    minute = posted_at.astimezone(timezone.utc).strftime("%Y%m%d%H%M")
    return "hash:" + hashlib.sha256(f"{package}\n{title}\n{text}\n{minute}".encode("utf-8")).hexdigest()


def parse_payload(data) -> tuple[dict | None, str | None]:
    """Validate the JSON body. Returns (clean, None) or (None, message)."""
    if not isinstance(data, dict):
        return None, "The body must be a JSON object."
    package = data.get("package")
    if not isinstance(package, str) or not PACKAGE_RE.match(package.strip()) or len(package) > 150:
        return None, "package must be an Android package name such as com.example.app."
    title, text, key = data.get("title", ""), data.get("text", ""), data.get("key")
    if title is None:
        title = ""
    if text is None:
        text = ""
    if not isinstance(title, str) or not isinstance(text, str):
        return None, "title and text must be strings."
    if key is not None and (not isinstance(key, str) or len(key) > 300):
        return None, "key must be a string of at most 300 characters."
    if len(title) > MAX_TITLE or len(text) > MAX_TEXT:
        return None, f"title may have {MAX_TITLE} characters and text {MAX_TEXT}."
    posted = data.get("posted_at")
    when = datetime.now(timezone.utc)
    if posted not in (None, ""):
        try:
            if isinstance(posted, (int, float)) and not isinstance(posted, bool):
                seconds = posted / 1000 if posted > 10**11 else posted  # Android sends milliseconds
                when = datetime.fromtimestamp(seconds, timezone.utc)
            elif isinstance(posted, str) and posted.strip().isdigit():
                number = int(posted.strip())
                when = datetime.fromtimestamp(number / 1000 if number > 10**11 else number, timezone.utc)
            elif isinstance(posted, str):
                when = datetime.fromisoformat(posted.strip().replace("Z", "+00:00"))
                if when.tzinfo is None:
                    when = when.replace(tzinfo=timezone.utc)
            else:
                return None, "posted_at must be an ISO time or a Unix time."
        except (ValueError, OverflowError, OSError):
            return None, "posted_at is not a valid time."
    now = datetime.now(timezone.utc)
    if when > now:
        when = now  # clock drift on the phone
    return {"package": package.strip(), "title": title.strip(), "text": text.strip(), "key": key, "posted_at": when}, None


MAX_ALBUMS = 20
MAX_ALBUM_NAME = 100


def parse_time(value) -> datetime:
    """A phone time as ISO text, or Unix seconds or milliseconds. Anything else, or the future, is now."""
    now = datetime.now(timezone.utc)
    text = str(value or "").strip()
    try:
        if text.isdigit():
            number = int(text)
            when = datetime.fromtimestamp(number / 1000 if number > 10**11 else number, timezone.utc)
        else:
            when = datetime.fromisoformat(text.replace("Z", "+00:00"))
            if when.tzinfo is None:
                when = when.replace(tzinfo=timezone.utc)
    except (ValueError, OverflowError, OSError):
        return now
    return min(when, now)


# ---- allow-list -------------------------------------------------------------------------------


def list_apps(conn: sqlite3.Connection, user_id: int) -> list[sqlite3.Row]:
    return conn.execute(
        "SELECT package, label FROM notification_apps WHERE user_id = ? ORDER BY package", (user_id,)
    ).fetchall()


def add_app(conn: sqlite3.Connection, user_id: int, package: str, label: str = "") -> None:
    package = package.strip()
    if not PACKAGE_RE.match(package) or len(package) > 150:
        raise ValueError("Enter an Android package name such as com.example.app.")
    if len(label.strip()) > 60:
        raise ValueError("A label must be at most 60 characters.")
    if conn.execute("SELECT COUNT(*) FROM notification_apps WHERE user_id = ?", (user_id,)).fetchone()[0] >= MAX_APPS:
        raise ValueError(f"At most {MAX_APPS} apps.")
    conn.execute(
        "INSERT INTO notification_apps (user_id, package, label, created_at) VALUES (?, ?, ?, ?) "
        "ON CONFLICT(user_id, package) DO UPDATE SET label = excluded.label",
        (user_id, package, label.strip() or None, entries.now_iso()),
    )
    conn.commit()


def remove_app(conn: sqlite3.Connection, user_id: int, package: str) -> bool:
    cursor = conn.execute("DELETE FROM notification_apps WHERE user_id = ? AND package = ?", (user_id, package))
    conn.commit()
    return cursor.rowcount > 0


def is_allowed(conn: sqlite3.Connection, user_id: int, package: str) -> bool:
    return (
        conn.execute(
            "SELECT 1 FROM notification_apps WHERE user_id = ? AND package = ?", (user_id, package)
        ).fetchone()
        is not None
    )


def list_albums(conn: sqlite3.Connection, user_id: int) -> list[sqlite3.Row]:
    return conn.execute("SELECT album FROM photo_albums WHERE user_id = ? ORDER BY album", (user_id,)).fetchall()


def add_album(conn: sqlite3.Connection, user_id: int, album: str) -> None:
    album = " ".join(album.split())
    if not album or len(album) > MAX_ALBUM_NAME:
        raise ValueError(f"An album name must be 1 to {MAX_ALBUM_NAME} characters.")
    if conn.execute("SELECT COUNT(*) FROM photo_albums WHERE user_id = ?", (user_id,)).fetchone()[0] >= MAX_ALBUMS:
        raise ValueError(f"At most {MAX_ALBUMS} albums.")
    conn.execute(
        "INSERT OR IGNORE INTO photo_albums (user_id, album, created_at) VALUES (?, ?, ?)",
        (user_id, album, entries.now_iso()),
    )
    conn.commit()


def remove_album(conn: sqlite3.Connection, user_id: int, album: str) -> bool:
    cursor = conn.execute("DELETE FROM photo_albums WHERE user_id = ? AND album = ?", (user_id, album))
    conn.commit()
    return cursor.rowcount > 0


def album_allowed(conn: sqlite3.Connection, user_id: int, album: str) -> bool:
    return conn.execute("SELECT 1 FROM photo_albums WHERE user_id = ? AND album = ?", (user_id, album)).fetchone() is not None
