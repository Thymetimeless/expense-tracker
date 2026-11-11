"""Runtime configuration read from environment variables."""

from __future__ import annotations

import os
from datetime import date, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

TZ = ZoneInfo("Asia/Bangkok")


def db_path() -> Path:
    return Path(os.environ.get("EXPENSE_DB", "data/expense.db"))


def cookie_secure() -> bool:
    """Set EXPENSE_COOKIE_SECURE=1 when the app is served over HTTPS (tailscale serve)."""
    return os.environ.get("EXPENSE_COOKIE_SECURE", "0") == "1"


def today() -> date:
    return datetime.now(TZ).date()


def gemini_key() -> str:
    """Free-tier Gemini API key for category suggestions. Empty = suggestions off."""
    return os.environ.get("EXPENSE_GEMINI_KEY", "").strip()


def gemini_model() -> str:
    return os.environ.get("EXPENSE_GEMINI_MODEL", "gemini-flash-latest").strip()


def gemini_daily_limit() -> int:
    return int(os.environ.get("EXPENSE_GEMINI_DAILY_LIMIT", "100"))


def photo_daily_limit() -> int:
    """Slip photos read per user per day (each one is a reader call)."""
    return int(os.environ.get("EXPENSE_PHOTO_DAILY_LIMIT", "40"))


def reader_enabled() -> bool:
    """Receipt reading is off until EXPENSE_READER_ENABLED=1 (the owner has signed in to agy)."""
    return os.environ.get("EXPENSE_READER_ENABLED", "0") == "1"


def extract_users() -> set[str]:
    """Usernames allowed to use receipt reading (lower case).

    The reader runs on the owner's own Google sign-in, so the default is nobody and each person
    is listed on purpose.
    """
    raw = os.environ.get("EXPENSE_EXTRACT_USERS", "")
    return {name.strip().lower() for name in raw.split(",") if name.strip()}


def reader_command() -> list[str]:
    return os.environ.get("EXPENSE_AGY_BIN", "agy").split()


def reader_model() -> str:
    from .extract import MODEL

    return os.environ.get("EXPENSE_READER_MODEL", MODEL).strip()


def receipt_daily_limit() -> int:
    return int(os.environ.get("EXPENSE_RECEIPT_DAILY_LIMIT", "30"))


def reader_timeout() -> int:
    return int(os.environ.get("EXPENSE_READER_TIMEOUT", "90"))


def mail_secrets_path() -> Path:
    """JSON file with the mail accounts and their app passwords. Never inside the repo."""
    return Path(os.environ.get("EXPENSE_MAIL_SECRETS", "data/secrets/mail.json"))


def senders_file() -> Path:
    """Optional list of trusted sender domains, one per line (receipts are read even without keywords)."""
    return Path(os.environ.get("EXPENSE_SENDERS_FILE", "data/senders.txt"))


def mail_daily_limit() -> int:
    return int(os.environ.get("EXPENSE_MAIL_DAILY_LIMIT", "60"))


def app_release_dir(db_file: Path | None = None) -> Path:
    """Where the Android app releases are kept (see app/releases.py). Defaults to next to the database."""
    configured = os.environ.get("EXPENSE_APP_DIR")
    return Path(configured) if configured else (db_file or db_path()).parent / "app-releases"


def notify_daily_limit() -> int:
    """Most phone notifications read by the model per user in 24 hours."""
    return int(os.environ.get("EXPENSE_NOTIFY_DAILY_LIMIT", "60"))

