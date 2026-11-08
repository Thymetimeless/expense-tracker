"""Money helpers. Amounts are stored as integer minor units (satang), never floats."""

from __future__ import annotations

import re

_AMOUNT_RE = re.compile(r"^\d{1,12}(\.\d{1,2})?$")
MAX_MINOR = 10**12


def parse_amount_minor(text: str | None) -> int:
    """Parse a user-typed amount such as '1,234.50' into minor units (123450).

    Raises ValueError with a message that is safe to show to the user.
    """
    cleaned = (text or "").strip().replace(",", "").replace(" ", "")
    if not cleaned:
        raise ValueError("Amount is required.")
    if not _AMOUNT_RE.match(cleaned):
        raise ValueError("Amount must be a positive number with at most 2 decimals.")
    whole, _, frac = cleaned.partition(".")
    minor = int(whole) * 100 + int((frac + "00")[:2])
    if minor <= 0:
        raise ValueError("Amount must be greater than zero.")
    if minor > MAX_MINOR:
        raise ValueError("Amount is too large.")
    return minor


def format_minor(minor: int) -> str:
    """Format integer minor units as '1,234.50'."""
    sign = "-" if minor < 0 else ""
    minor = abs(int(minor))
    return f"{sign}{minor // 100:,}.{minor % 100:02d}"
