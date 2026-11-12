"""TrueMoney Wallet payment notifications, read locally without the reader.

The app's notification for a payment has a fixed shape ("Payment successful" / "You paid ฿ 19.00 to 7-Eleven. Your
balance is ฿ 111.75"). It prints no time, but it is posted the moment the payment happens, so the posting time is the
payment time. Anything else the app sends (coin offers, promotions, top-ups) does not match and goes the normal way.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime

from .config import TZ

PACKAGE = "th.co.truemoney.wallet"

_PAID = re.compile(
    r"You paid\s*฿?\s*([\d,]+\.\d{2})\s+to\s+(.+?)\s*(?:\.\s*Your balance is\s*฿?\s*([\d,]+\.\d{2}))?\.?\s*$",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class Payment:
    amount_minor: int
    payee: str
    balance_minor: int | None
    at: datetime  # the notification's posting time to the minute, Asia/Bangkok


def _minor(text: str) -> int:
    whole, _, cents = text.replace(",", "").partition(".")
    return int(whole) * 100 + int(cents)


def parse(package: str, title: str, text: str, posted_at: datetime) -> Payment | None:
    if package != PACKAGE or (title or "").strip().lower() != "payment successful":
        return None
    match = _PAID.search(re.sub(r"\s+", " ", text or "").strip())
    if not match:
        return None
    amount, payee, balance = match.groups()
    return Payment(
        _minor(amount), payee.strip()[:200], _minor(balance) if balance else None,
        posted_at.astimezone(TZ).replace(second=0, microsecond=0),
    )  # fmt: skip
