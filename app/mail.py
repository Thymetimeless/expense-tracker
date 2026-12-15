"""Reading mail: parsing, local filtering before anything reaches Claude, and IMAP access.

IMAP is opened with EXAMINE (read-only) and messages are fetched with BODY.PEEK, so the app
cannot change a mailbox through this connection, even though an app password could in principle.
"""

from __future__ import annotations

import email
import email.policy
import email.utils
import hashlib
import imaplib
import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from html.parser import HTMLParser
from typing import Callable

from . import config

MAX_BODY_CHARS = 20_000
MAX_MODEL_CHARS = 8_000

# ---- parsing -------------------------------------------------------------------------------


@dataclass
class ParsedMail:
    message_id: str | None
    sent_at: datetime  # UTC
    from_domain: str | None
    subject: str
    body: str
    has_list_unsubscribe: bool
    dmarc_pass: bool


class _TextExtractor(HTMLParser):
    _SKIP = {"script", "style", "head", "title"}
    _BREAK = {"br", "p", "div", "tr", "li", "table", "h1", "h2", "h3", "h4"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self._skip_depth = 0

    def handle_starttag(self, tag, attrs):
        if tag in self._SKIP:
            self._skip_depth += 1
        elif tag in self._BREAK:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag in self._SKIP and self._skip_depth:
            self._skip_depth -= 1
        elif tag in self._BREAK:
            self.parts.append("\n")

    def handle_data(self, data):
        if not self._skip_depth:
            self.parts.append(data)


def html_to_text(html: str) -> str:
    parser = _TextExtractor()
    try:
        parser.feed(html)
        parser.close()
    except Exception:
        return re.sub(r"<[^>]+>", " ", html)
    text = "".join(parser.parts)
    text = re.sub(r"[ \t\r\f\v ]+", " ", text)
    return re.sub(r"\n\s*\n+", "\n", text).strip()


def _visible_len(text: str) -> int:
    return len(re.sub(r"https?://\S+", "", text).strip())


def _best_body(msg: email.message.Message) -> str:
    """Pick the text that actually holds the content.

    Many receipts are multipart/alternative with an empty or stub text/plain part and the real
    receipt in text/html, so the plain part is only used when it is not much shorter than the HTML.
    Links are left out of the comparison: Steam's plain part is only a long receipt link.
    """
    plain_parts: list[str] = []
    html_parts: list[str] = []
    for part in msg.walk():
        if part.is_multipart() or part.get_content_disposition() == "attachment":
            continue
        kind = part.get_content_type()
        if kind not in ("text/plain", "text/html"):
            continue
        try:
            content = part.get_content()
        except Exception:
            continue
        (plain_parts if kind == "text/plain" else html_parts).append(content or "")
    plain = "\n".join(plain_parts).strip()
    html_text = html_to_text("\n".join(html_parts)) if html_parts else ""
    if not plain or _visible_len(html_text) > 1.5 * _visible_len(plain):
        return html_text or plain
    return plain


def parse_message(raw: bytes) -> ParsedMail:
    msg = email.message_from_bytes(raw, policy=email.policy.default)
    body = _best_body(msg)
    body = re.sub(r"[ \t]+\n", "\n", body or "").strip()[:MAX_BODY_CHARS]

    sent_at = datetime.now(timezone.utc)
    raw_date = msg.get("Date")
    if raw_date:
        try:
            parsed = email.utils.parsedate_to_datetime(str(raw_date))
            sent_at = parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)
            sent_at = sent_at.astimezone(timezone.utc)
        except (TypeError, ValueError):
            pass

    domain = None
    address = email.utils.parseaddr(str(msg.get("From", "")))[1]
    if "@" in address:
        domain = address.rsplit("@", 1)[1].lower().strip() or None

    auth = str(msg.get("Authentication-Results", "")).lower()
    return ParsedMail(
        message_id=(str(msg["Message-ID"]).strip() if msg["Message-ID"] else None),
        sent_at=sent_at,
        from_domain=domain,
        subject=str(msg.get("Subject", "")).strip()[:300],
        body=body,
        has_list_unsubscribe=msg.get("List-Unsubscribe") is not None,
        dmarc_pass="dmarc=pass" in auth,
    )


def content_hash(parsed: ParsedMail) -> str:
    """Same text from two accounts, or a forwarded copy, gives the same hash."""
    normalized = re.sub(r"\s+", " ", f"{parsed.subject}\n{parsed.body}").strip().lower()
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


# ---- filtering ------------------------------------------------------------------------------

_STRONG_OTP = re.compile(
    r"\b(otp|one[- ]?time|passcode|verification code|verify code|security code)\b"
    r"|รหัส\s*otp|รหัสยืนยัน|รหัสผ่านใช้ครั้งเดียว",
    re.IGNORECASE,
)
_WEAK_OTP = re.compile(r"รหัสผ่าน|password|ยืนยันตัวตน", re.IGNORECASE)
# A stand-alone 4-8 digit number. A full stop or comma that ends a sentence still counts
# ("Your OTP is 482913."), but one followed by a digit is a decimal amount ("1234.50").
_CODE = re.compile(r"(?<![\d.,฿])\d{4,8}(?!\d|[.,]\d)(?!\s*(?:บาท|thb|baht|฿))", re.IGNORECASE)
_REF_BEFORE = re.compile(r"(อ้างอิง|ref|reference|เลขที่|รายการ)\s*[:.#]?\s*$", re.IGNORECASE)

_RECEIPT_WORDS = re.compile(
    r"ใบเสร็จ|ใบกำกับภาษี|โอนเงินสำเร็จ|ชำระเงินสำเร็จ|ชำระเงินเรียบร้อย|การโอนเงิน|ยืนยันคำสั่งซื้อ|"
    r"\breceipt\b|\binvoice\b|order confirm|payment confirm|payment received|payment successful|"
    r"thank you for your (?:\w+ )?(?:payment|purchase|order)|e-?tax|\btax invoice\b",
    re.IGNORECASE,
)


_BANK_RESULT = re.compile(r"result of .+\(success", re.IGNORECASE)


def has_strong_otp(text: str) -> bool:
    return bool(_STRONG_OTP.search(text)) and bool(_CODE.search(text))


def has_weak_otp(text: str) -> bool:
    """Words that suggest a code may be present even without an explicit OTP label."""
    return bool(_WEAK_OTP.search(text))


def redact_codes(text: str) -> str:
    """Remove stand-alone 4-8 digit numbers, except reference numbers and amounts."""

    def replace(match: re.Match) -> str:
        before = text[max(0, match.start() - 20) : match.start()]
        return match.group(0) if _REF_BEFORE.search(before) else "[code removed]"

    return _CODE.sub(replace, text)


def prefilter(
    parsed: ParsedMail, allowed_domains: set[str] | frozenset[str] = frozenset()
) -> tuple[str, str]:
    """Return (result, rule). result is passed, ignored or dropped_sensitive."""
    combined = f"{parsed.subject}\n{parsed.body}"
    if has_strong_otp(combined):
        return "dropped_sensitive", "otp-strong"
    domain = parsed.from_domain or ""
    if domain in config.kbank_mail_domains():
        # The bank's own mails: only "Result of ... (Success)" is a receipt. Failures move no money, and e-statements,
        # log-in notices and terms are not receipts. This comes before the sender list, so listing the bank cannot change it.
        if "(failure)" in parsed.subject.lower():
            return "ignored", "bank-failure"
        if _BANK_RESULT.match(parsed.subject.strip()):
            return "passed", "bank-result"
        return "ignored", "bank-other"
    if any(domain == d or domain.endswith("." + d) for d in allowed_domains):
        return "passed", "allowed-domain"
    if _RECEIPT_WORDS.search(combined):
        # Shop promotions mention "receipt" or a payment in their footer: with an unsubscribe header the word must be in the subject.
        if parsed.has_list_unsubscribe and not _RECEIPT_WORDS.search(parsed.subject):
            return "ignored", "marketing"
        return "passed", "receipt-keyword"
    if parsed.has_list_unsubscribe:
        return "ignored", "marketing"
    return "ignored", "no-receipt-signal"


def model_text(parsed: ParsedMail) -> str:
    """The text that is allowed to leave the server: subject and body, weak codes removed."""
    combined = f"Subject: {parsed.subject}\n\n{parsed.body}"
    if _WEAK_OTP.search(combined):
        combined = redact_codes(combined)
    return combined[:MAX_MODEL_CHARS]


# ---- IMAP -----------------------------------------------------------------------------------


class MailError(Exception):
    pass


class ImapSource:
    """Read-only IMAP access to the INBOX of one account."""

    def __init__(
        self,
        host: str,
        address: str,
        password: str,
        factory: Callable[[str], imaplib.IMAP4] = imaplib.IMAP4_SSL,
    ) -> None:
        self.host = host
        self.address = address
        self._password = password
        self._factory = factory

    def fetch_new(
        self, last_uid: int, uidvalidity: int | None, first_days: int = 2, limit: int = 100
    ) -> tuple[int | None, list[tuple[int, bytes]]]:
        """Return (uidvalidity, [(uid, raw message)]) for messages newer than `last_uid`."""
        try:
            client = self._factory(self.host)
        except OSError as exc:
            raise MailError(f"cannot connect to {self.host}: {exc}") from None
        try:
            try:
                client.login(self.address, self._password)
            except imaplib.IMAP4.error:
                raise MailError("login refused (wrong app password?)") from None
            status, _ = client.select("INBOX", readonly=True)  # EXAMINE: read-only
            if status != "OK":
                raise MailError("cannot open INBOX")
            current_validity = self._uidvalidity(client)
            if uidvalidity is not None and current_validity not in (None, uidvalidity):
                last_uid = 0  # the mailbox was renumbered: start again from recent mail
            if last_uid > 0:
                status, data = client.uid("SEARCH", None, f"UID {last_uid + 1}:*")
            else:
                since = (datetime.now(timezone.utc) - timedelta(days=first_days)).strftime("%d-%b-%Y")
                status, data = client.uid("SEARCH", None, f"SINCE {since}")
            if status != "OK":
                raise MailError("search failed")
            uids = sorted(int(u) for u in (data[0] or b"").split() if int(u) > last_uid)[:limit]
            messages: list[tuple[int, bytes]] = []
            for uid in uids:
                status, parts = client.uid("FETCH", str(uid), "(BODY.PEEK[])")
                raw = next((p[1] for p in parts or [] if isinstance(p, tuple)), None)
                if status != "OK" or not raw:
                    break  # stop here so this message is retried next run, never skipped
                messages.append((uid, raw))
            return current_validity, messages
        finally:
            try:
                client.logout()
            except Exception:
                pass

    @staticmethod
    def _uidvalidity(client: imaplib.IMAP4) -> int | None:
        try:
            _, data = client.response("UIDVALIDITY")
            return int(data[0]) if data and data[0] else None
        except Exception:
            return None
