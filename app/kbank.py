"""K PLUS movements as read from the bank's own fixed-format texts: no model call, nothing leaves the machine.

Two sources carry the same facts: the K PLUS app notification and the "KBank Live" LINE room. LINE is
read from the PC by the owner's line-cli (scripts/poll_line.py) and posted through /api/notifications
as if it were an app whose package is LINE_PACKAGE.
"""

from __future__ import annotations

import re
import sqlite3
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta

from . import config
from .config import TZ
from .dedupe import LOOSE_MINUTES, normalize_txn_ref
from .entries import now_iso

KPLUS_PACKAGE = "com.kasikorn.retail.mbanking.wap"
LINE_PACKAGE = "line.kbank"  # not a real Android package: the poller's name for the KBank Live room

_THAI_MONTHS = ["ม.ค.", "ก.พ.", "มี.ค.", "เม.ย.", "พ.ค.", "มิ.ย.", "ก.ค.", "ส.ค.", "ก.ย.", "ต.ค.", "พ.ย.", "ธ.ค."]
_EN_MONTHS = ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"]

_MONEY = r"([\d,]+\.\d{2})"
_ACCOUNT = r"x(\d{4})-x"
_NOTIFICATION = re.compile(
    rf"Account No\.\s*\S*?{_ACCOUNT}\s+Amount\s+{_MONEY}\s+Baht\s+Date\s+(\d{{1,2}})\s+([A-Za-z]{{3}})\s+(\d{{2}})\s+"
    r"(\d{1,2}):(\d{2})\s*([AP]M)",
    re.IGNORECASE,
)
_LINE = re.compile(
    r"(รายการเงินเข้า|รายการโอน/ถอน)\s+(\d{1,2})\s+(\S+)\s+(\d{2})\s+(\d{1,2}):(\d{2})\s*น\..*?"
    rf"บัญชี\s*\S*?{_ACCOUNT}\s*จำนวนเงิน\s*-?{_MONEY}\s*บาท\s*ยอดเงินคงเหลือ\s*{_MONEY}"
)


@dataclass(frozen=True)
class KbankItem:
    direction: str  # "income" or "expense"
    amount_minor: int
    at: datetime  # transaction time to the minute, Asia/Bangkok
    account: str  # the 4 digits the PDF statement uses when the account is known, else the 4 digits shown
    balance_minor: int | None

    @property
    def reference(self) -> str:
        """Same shape as the PDF statement import (app/statement_pdf.py:204), so a later statement import drops the
        row as a duplicate (needs EXPENSE_KBANK_ACCOUNTS, see config.kbank_accounts). A notification has no balance,
        so no reference."""
        if self.balance_minor is None:
            return ""
        return f"KPLUS{self.account}{self.at:%Y%m%d%H%M}{self.balance_minor}"


def _minor(text: str) -> int:
    whole, _, cents = text.replace(",", "").partition(".")
    return int(whole) * 100 + int(cents)


def parse_notification(title: str, text: str) -> KbankItem | None:
    """English K PLUS notification: title 'Transfer/Withdrawal' or 'Deposit', text 'Account No. ... Date ...'."""
    kind = (title or "").strip().lower()
    if kind not in ("transfer/withdrawal", "deposit"):
        return None
    match = _NOTIFICATION.search(text or "")
    if not match:
        return None
    account, amount, day, month, year, hour, minute, meridiem = match.groups()
    if month.lower() not in _EN_MONTHS:
        return None
    hour = int(hour) % 12 + (12 if meridiem.upper() == "PM" else 0)
    try:
        at = datetime(2000 + int(year), _EN_MONTHS.index(month.lower()) + 1, int(day), hour, int(minute), tzinfo=TZ)
    except ValueError:
        return None
    account = config.kbank_accounts().get(account, account)
    return KbankItem("income" if kind == "deposit" else "expense", _minor(amount), at, account, None)


def parse_line(text: str) -> KbankItem | None:
    """One 'KBank Live' message. The year is Buddhist Era with two digits (69 = 2026)."""
    match = _LINE.search(re.sub(r"\s+", " ", text or ""))
    if not match:
        return None
    kind, day, month, year, hour, minute, account, amount, balance = match.groups()
    if month not in _THAI_MONTHS:
        return None
    try:
        at = datetime(2500 + int(year) - 543, _THAI_MONTHS.index(month) + 1, int(day), int(hour), int(minute), tzinfo=TZ)
    except ValueError:
        return None
    account = config.kbank_accounts().get(account, account)
    return KbankItem("income" if kind == "รายการเงินเข้า" else "expense", _minor(amount), at, account, _minor(balance))


def parse(package: str, title: str, text: str) -> KbankItem | None:
    if package == KPLUS_PACKAGE:
        return parse_notification(title, text)
    if package == LINE_PACKAGE:
        return parse_line(text)
    return None


# ---- one entry per movement, whichever source arrives first --------------------------------------
#
# Every source can be hours late and in any order, so nothing here looks at arrival time: each item is
# placed by the transaction time printed in its own content, and the first source to arrive creates the entry.

CARD_NOTE = "Card payment"
EXACT_MINUTES = 2  # two bank sources of the same minute
# LOOSE_MINUTES (dedupe.py): a shop receipt against a bank row, or a time that had to be guessed


def is_bank_source(kind: str) -> bool:
    return kind in (KPLUS_PACKAGE, LINE_PACKAGE) or kind in config.kbank_mail_domains()


def initial_card_check(kind: str, direction: str) -> str | None:
    """What a NEW entry starts with. Only an expense known from a notification or LINE waits for the bank mail."""
    if kind in config.kbank_mail_domains() or (is_bank_source(kind) and direction == "income"):
        return "transfer"
    return "waiting" if is_bank_source(kind) else None


def _at(day: date, hhmm: str | None, fallback: datetime | None) -> tuple[datetime | None, bool]:
    """The moment an item happened, and whether it is exact (printed in the item) or a guess."""
    if hhmm:
        try:
            return datetime.combine(day, time.fromisoformat(hhmm), tzinfo=config.TZ), True
        except ValueError:
            pass
    return (fallback.astimezone(config.TZ) if fallback else None), False


def find_movement(
    conn: sqlite3.Connection, user_id: int, *, direction: str, amount_minor: int, day: date,
    hhmm: str | None, fallback: datetime | None, kind: str,
) -> sqlite3.Row | None:
    """The entry this item belongs to, if another source already created it. The nearest in time wins,
    and an entry takes at most one item from each source (two 25.00 in one minute stay two entries)."""
    at, exact = _at(day, hhmm, fallback)
    if at is None:
        return None
    rows = conn.execute(
        "SELECT payment, payment_owner, id, occurred_on, occurred_time, card_check, counterparty, note, txn_ref FROM entries "
        "WHERE user_id = ? AND direction = ? AND amount_minor = ? AND status != 'rejected' "
        "AND occurred_time IS NOT NULL AND occurred_on BETWEEN ? AND ? ORDER BY created_at",
        (user_id, direction, amount_minor, (at.date() - timedelta(days=1)).isoformat(),
         (at.date() + timedelta(days=1)).isoformat()),
    ).fetchall()  # fmt: skip
    best, best_gap = None, None
    for row in rows:
        theirs = datetime.combine(date.fromisoformat(row["occurred_on"]), time.fromisoformat(row["occurred_time"]), tzinfo=config.TZ)
        limit = EXACT_MINUTES if (exact and is_bank_source(kind) and row["card_check"] is not None) else LOOSE_MINUTES
        gap = abs(theirs - at)
        if gap > timedelta(minutes=limit) or (best_gap is not None and gap >= best_gap):
            continue
        if conn.execute(
            "SELECT 1 FROM entry_sources es JOIN source_items s ON s.id = es.source_item_id "
            "WHERE es.entry_id = ? AND COALESCE(s.sender_domain, s.source_type) = ?",
            (row["id"], kind),
        ).fetchone():
            continue
        best, best_gap = row, gap
    return best


def has_slip(conn: sqlite3.Connection, entry_id: str) -> bool:
    return conn.execute(
        "SELECT 1 FROM entry_sources es JOIN source_items s ON s.id = es.source_item_id "
        "WHERE es.entry_id = ? AND s.source_type = 'photo'",
        (entry_id,),
    ).fetchone() is not None


def absorb(conn: sqlite3.Connection, row: sqlite3.Row, found, hhmm: str | None, kind: str) -> None:
    """Add what a later source knows to the entry (never overwrite): payee, note, reference, exact minute, card check."""
    sets, values = [], []
    if not row["counterparty"] and found.counterparty:
        sets.append("counterparty = ?"), values.append(found.counterparty)
    if found.description:
        note = row["note"] or ""
        if not note:
            sets.append("note = ?"), values.append(found.description)
        elif note == CARD_NOTE:
            sets.append("note = ?"), values.append(f"{CARD_NOTE} - {found.description}")
    if getattr(found, "payment", None) and not row["payment"] and not row["payment_owner"]:
        sets.append("payment = ?"), values.append(found.payment)  # what the receipt prints wins over any guess
    ref = normalize_txn_ref(found.transaction_ref)
    if ref and not row["txn_ref"]:
        sets += ["txn_ref = ?", "txn_ref_raw = ?"]
        values += [ref, found.transaction_ref]
    if hhmm and is_bank_source(kind) and row["card_check"] is None:
        sets.append("occurred_time = ?"), values.append(hhmm)  # the bank's minute is the exact one
    check = row["card_check"]
    if kind in config.kbank_mail_domains():
        check = "transfer"  # the bank mailed it, so it was not a card payment
    elif check is None and is_bank_source(kind):
        check = initial_card_check(kind, found.direction)
    if check in ("waiting", "card") and (kind == "photo" or has_slip(conn, row["id"])):
        check = "transfer"  # a slip exists only for a transfer the owner made, never for a card payment
    if check != row["card_check"]:
        sets.append("card_check = ?"), values.append(check)
        note = row["note"] or ""
        if check == "transfer" and (note == CARD_NOTE or note.startswith(CARD_NOTE + " - ")):
            sets.append("note = ?"), values.append(note[len(CARD_NOTE) + 3 :] or None)  # a late bank mail removes the label
    if sets:
        conn.execute(f"UPDATE entries SET {', '.join(sets)}, updated_at = ? WHERE id = ?", (*values, now_iso(), row["id"]))


def settle_waiting(conn: sqlite3.Connection, now: datetime | None = None, hold_hours: float | None = None) -> int:
    """Expenses that waited long enough without a K PLUS mail are card payments. Counted from the transaction time."""
    now = now or datetime.now(config.TZ)
    limit = timedelta(hours=config.card_hold_hours() if hold_hours is None else hold_hours)
    done = 0
    for row in conn.execute("SELECT id, occurred_on, occurred_time, note FROM entries WHERE card_check = 'waiting' AND NOT payment_owner").fetchall():
        if has_slip(conn, row["id"]):
            conn.execute("UPDATE entries SET card_check = 'transfer', updated_at = ? WHERE id = ?", (now_iso(), row["id"]))
            continue
        theirs = datetime.combine(date.fromisoformat(row["occurred_on"]), time.fromisoformat(row["occurred_time"]), tzinfo=config.TZ)
        if now - theirs >= limit:
            note = CARD_NOTE + (f" - {row['note']}" if row["note"] else "")
            conn.execute("UPDATE entries SET card_check = 'card', note = ?, updated_at = ? WHERE id = ?", (note, now_iso(), row["id"]))
            done += 1
    if done:
        conn.commit()
    return done
