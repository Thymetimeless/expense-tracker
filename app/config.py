"""Runtime configuration read from environment variables."""

from __future__ import annotations

import os
import re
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


def category_daily_limit() -> int:
    """AI category suggestions per day (each one is a reader call)."""
    return int(os.environ.get("EXPENSE_CATEGORY_DAILY_LIMIT", "100"))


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


def mail_first_days() -> int:
    """EXPENSE_MAIL_FIRST_DAYS: how many days back a mailbox with no saved position is read (default 2). Raised for a
    one-time import of a whole month."""
    return max(1, int(os.environ.get("EXPENSE_MAIL_FIRST_DAYS", "2")))


def mail_daily_limit() -> int:
    return int(os.environ.get("EXPENSE_MAIL_DAILY_LIMIT", "60"))


def app_release_dir(db_file: Path | None = None) -> Path:
    """Where the Android app releases are kept (see app/releases.py). Defaults to next to the database."""
    configured = os.environ.get("EXPENSE_APP_DIR")
    return Path(configured) if configured else (db_file or db_path()).parent / "app-releases"


def notify_daily_limit() -> int:
    """Most phone notifications read by the model per user in 24 hours."""
    return int(os.environ.get("EXPENSE_NOTIFY_DAILY_LIMIT", "60"))


def kbank_mail_domains() -> set[str]:
    """Sender domains of the bank's own K PLUS mails. A mail from one of these proves a movement was not a card payment."""
    raw = os.environ.get("EXPENSE_KBANK_MAIL_DOMAINS", "kasikornbank.com")
    return {name.strip().lower() for name in raw.split(",") if name.strip()}


def card_hold_hours() -> float:
    """How long after the transaction time an expense waits for its K PLUS mail before it is called a card payment."""
    return float(os.environ.get("EXPENSE_CARD_HOLD_HOURS", "12"))


def notify_aliases() -> dict[str, str]:
    """EXPENSE_NOTIFY_ALIASES = "test.app.package=real.app.package", comma separated. For testing only (the demo
    server): notifications of the first package are handled as if the second app had sent them. Empty by default."""
    found = {}
    for pair in os.environ.get("EXPENSE_NOTIFY_ALIASES", "").split(","):
        fake, _, real = pair.strip().partition("=")
        if fake.strip() and real.strip():
            found[fake.strip()] = real.strip()
    return found


def kbank_accounts() -> dict[str, str]:
    """EXPENSE_KBANK_ACCOUNTS = your full account numbers, comma separated (set it in .env, never in the repo).

    K PLUS and LINE show the 4 digits before the check digit (x1234-x); the PDF statement uses the last 4 digits.
    Returns {shown digits: statement digits}, so a LINE row and the same row of a later statement get one reference."""
    found = {}
    for raw in os.environ.get("EXPENSE_KBANK_ACCOUNTS", "").split(","):
        digits = re.sub(r"\D", "", raw.partition("=")[0])
        if len(digits) >= 5:
            found[digits[-5:-1]] = digits[-4:]
    return found


def kbank_account_names() -> dict[str, str]:
    """{statement digits: name} from EXPENSE_KBANK_ACCOUNTS entries written as "number=name" (123-4-56789-0=Main)."""
    names = {}
    for raw in os.environ.get("EXPENSE_KBANK_ACCOUNTS", "").split(","):
        number, _, name = raw.partition("=")
        digits = re.sub(r"\D", "", number)
        if len(digits) >= 5 and name.strip():
            names[digits[-4:]] = name.strip()
    return names
