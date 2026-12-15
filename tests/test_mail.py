import imaplib
from datetime import timezone
from email.message import EmailMessage

import pytest

from app import mail


def make_raw(subject="Receipt", body="Total 245.00 THB", sender="Shop <noreply@shop.example.com>",
             date="Sat, 07 Nov 2026 13:42:00 +0700", html=None, extra=None):  # fmt: skip
    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = sender
    msg["To"] = "me@example.com"
    msg["Date"] = date
    msg["Message-ID"] = "<abc@example.com>"
    for key, value in (extra or {}).items():
        msg[key] = value
    if html is not None and body is not None:
        msg.set_content(body)
        msg.add_alternative(html, subtype="html")
    elif html is not None:
        msg.set_content(html, subtype="html")
    else:
        msg.set_content(body)
    return msg.as_bytes()


# ---- parsing ----------------------------------------------------------------------------------


def test_parse_plain_message():
    parsed = mail.parse_message(make_raw(extra={"List-Unsubscribe": "<mailto:x@y>",
                                                "Authentication-Results": "mx; dmarc=pass header.from=shop"}))  # fmt: skip
    assert parsed.subject == "Receipt" and "245.00" in parsed.body
    assert parsed.from_domain == "shop.example.com"
    assert parsed.message_id == "<abc@example.com>"
    assert parsed.has_list_unsubscribe and parsed.dmarc_pass
    assert parsed.sent_at.tzinfo == timezone.utc and parsed.sent_at.hour == 6  # 13:42 +0700 -> 06:42 UTC


def test_parse_html_only_message_strips_markup():
    html = "<html><head><style>p{color:red}</style></head><body><p>Total</p><p>245.00 THB</p><script>x()</script></body></html>"
    parsed = mail.parse_message(make_raw(body=None, html=html))
    assert "Total" in parsed.body and "245.00 THB" in parsed.body
    assert "color:red" not in parsed.body and "x()" not in parsed.body and "<p>" not in parsed.body


def test_parse_prefers_plain_part():
    parsed = mail.parse_message(make_raw(body="plain version", html="<p>html version</p>"))
    assert "plain version" in parsed.body and "html version" not in parsed.body


def alternative(plain, html):
    msg = EmailMessage()
    msg["Subject"], msg["From"], msg["Date"] = "Your E-Receipt", "Grab <no-reply@grab.com>", "Fri, 06 Nov 2026 09:25:00 +0700"
    msg.set_content(plain)
    msg.add_alternative(html, subtype="html")
    return msg.as_bytes()


def test_an_empty_plain_part_falls_back_to_the_html_part():
    # Real case: a Grab receipt with a 0-byte text/plain and the receipt in text/html.
    html = "<html><body><table><tr><td>Total</td><td>THB 245.00</td></tr></table></body></html>"
    parsed = mail.parse_message(alternative("", html))
    assert "245.00" in parsed.body and "Total" in parsed.body


def test_a_stub_plain_part_does_not_hide_the_html_receipt():
    html = "<html><body>" + "<p>Item 1 THB 95.00</p>" * 20 + "<p>Total THB 245.00</p></body></html>"
    parsed = mail.parse_message(alternative("View this email in your browser", html))
    assert "245.00" in parsed.body


def test_a_plain_part_that_is_mostly_a_link_does_not_hide_the_html_receipt():
    # Real case: Steam's plain part is a greeting plus a ~1,000-character receipt link, twice.
    link = "https://store.steampowered.com/email/VATPurchaseReceipt?sparams=" + "x" * 1000
    plain = f"Hello\n\nThank you for your recent transaction on Steam. To view the details, please visit\n{link}\n\nCheers\n{link}"
    rows = "".join(f"<p>{label}: ฿{amount}</p>" for label, amount in [("Subtotal (excl. VAT)", "88.79"), ("VAT at 7%", "6.21")])
    html = f"<p>Thank you for your recent transaction on Steam.</p><p>Hunting Simulator 2</p>{rows}<p>Total: ฿95.00</p>"
    html += "<p>Payment method: Online Banking</p><p>This email message will serve as your receipt.</p>"
    parsed = mail.parse_message(alternative(plain, html))
    assert "Total: ฿95.00" in parsed.body


def test_a_normal_plain_part_is_still_preferred():
    parsed = mail.parse_message(alternative("Total 245.00 THB, thank you for your order", "<p>Total 245.00 THB, thank you for your order</p>"))
    assert parsed.body.startswith("Total 245.00 THB")


def test_attachments_are_not_used_as_the_body():
    msg = EmailMessage()
    msg["Subject"], msg["From"] = "x", "a@b.com"
    msg.set_content("")
    msg.add_attachment("secret attachment text", subtype="plain", filename="a.txt")
    assert "secret attachment" not in mail.parse_message(msg.as_bytes()).body


def test_parse_thai_subject_and_body():
    parsed = mail.parse_message(make_raw(subject="ใบเสร็จรับเงิน", body="ยอดรวม 245.00 บาท"))
    assert parsed.subject == "ใบเสร็จรับเงิน" and "ยอดรวม" in parsed.body


def test_parse_survives_missing_and_bad_headers():
    raw = b"From: nobody\r\nSubject: x\r\nDate: not a date\r\n\r\nhello"
    parsed = mail.parse_message(raw)
    assert parsed.from_domain is None and parsed.body == "hello" and parsed.message_id is None
    assert mail.parse_message(b"").body == ""


def test_body_is_capped():
    parsed = mail.parse_message(make_raw(body="x" * 100_000))
    assert len(parsed.body) <= mail.MAX_BODY_CHARS


def test_content_hash_ignores_ids_and_whitespace():
    a = mail.parse_message(make_raw(body="Total   245.00 THB"))
    b = mail.parse_message(make_raw(body="Total 245.00 thb\n", extra={"X-Other": "1"}))
    c = mail.parse_message(make_raw(body="Total 999.00 THB"))
    assert mail.content_hash(a) == mail.content_hash(b) != mail.content_hash(c)


# ---- filtering --------------------------------------------------------------------------------


def parsed_of(subject="", body="", sender="x@shop.example.com", unsub=False):
    return mail.parse_message(make_raw(subject=subject, body=body, sender=sender,
                                       extra={"List-Unsubscribe": "<mailto:u@x>"} if unsub else None))  # fmt: skip


@pytest.mark.parametrize(
    "subject, body",
    [
        ("Your code", "Your OTP is 482913. Do not share it."),
        ("Verification", "Your verification code: 123456"),
        ("Bank", "รหัส OTP 482913 สำหรับยืนยันการโอนเงินสำเร็จ 1,200.00 บาท"),
        ("One-time passcode", "Use 7788 to sign in"),
    ],
)
def test_strong_otp_is_dropped_before_anything_leaves(subject, body):
    assert mail.prefilter(parsed_of(subject, body)) == ("dropped_sensitive", "otp-strong")


@pytest.mark.parametrize(
    "body",
    ["Your OTP is 482913.", "Your OTP is 482913,", "OTP: 482913\nThanks", "(OTP 482913)", "OTP=482913!"],
)
def test_otp_is_caught_at_the_end_of_a_sentence_or_line(body):
    assert mail.prefilter(parsed_of("Code", body))[0] == "dropped_sensitive"


def test_decimal_amounts_are_not_mistaken_for_codes():
    for body in ("OTP help: total 1234.50", "one-time fee 12,345.67 THB", "passcode price 1,200.00"):
        assert not mail.has_strong_otp(body), body


def test_otp_in_the_subject_alone_is_caught():
    assert mail.prefilter(parsed_of("OTP 112233", "see app"))[0] == "dropped_sensitive"


def test_otp_words_without_a_code_do_not_drop():
    result, _ = mail.prefilter(parsed_of("Receipt", "Your receipt. We never ask for your OTP by email."))
    assert result == "passed"


@pytest.mark.parametrize(
    "subject, body",
    [
        ("ใบเสร็จรับเงิน", "ขอบคุณ"),
        ("Your receipt from Shop", "thanks"),
        ("Order confirmation", "thanks"),
        ("x", "โอนเงินสำเร็จ 500.00 บาท"),
        ("Tax invoice", "x"),
    ],
)
def test_receipt_keywords_pass(subject, body):
    assert mail.prefilter(parsed_of(subject, body))[0] == "passed"


def test_allowed_domains_pass_including_subdomains():
    allowed = {"shop.example"}
    assert mail.prefilter(parsed_of("Hi", "hello", "a@shop.example"), allowed) == ("passed", "allowed-domain")
    assert mail.prefilter(parsed_of("Hi", "hello", "a@alerts.shop.example"), allowed)[0] == "passed"
    assert mail.prefilter(parsed_of("Hi", "hello", "a@evilshop.example"), allowed)[0] == "ignored"


def test_bank_mails_pass_only_as_a_success_result_even_when_the_bank_is_listed():
    bank, allowed = "a@kasikornbank.com", {"kasikornbank.com"}
    assert mail.prefilter(parsed_of("Result of Bill Payment (Success)", "hello", bank), allowed) == ("passed", "bank-result")
    assert mail.prefilter(parsed_of("Result of QR Payment (Failure)", "hello", bank), allowed) == ("ignored", "bank-failure")
    for subject in ("E-statement for saving account no. XXX-X-XX123-4", "Notice Of Log In", "New Terms and Conditions"):
        assert mail.prefilter(parsed_of(subject, "ใบเสร็จ", bank), allowed) == ("ignored", "bank-other")


def test_a_receipt_word_only_in_the_body_of_a_mail_with_an_unsubscribe_header_is_marketing():
    promo = parsed_of("Get a $25 Reward", "see your receipt, spend more", unsub=True)
    assert mail.prefilter(promo) == ("ignored", "marketing")
    assert mail.prefilter(parsed_of("Your Shop E-Receipt", "thanks", unsub=True))[0] == "passed"
    assert mail.prefilter(parsed_of("Your Grab E-Receipt", "thanks")) == ("passed", "receipt-keyword")


def test_a_store_name_between_thank_you_and_purchase_still_passes():
    steam = "noreply@steampowered.com"
    receipt = parsed_of("Thank you for your Steam purchase!", "Thank you for your recent transaction on Steam.", steam, unsub=True)
    assert mail.prefilter(receipt) == ("passed", "receipt-keyword")
    wishlist = parsed_of("Dead as Disco from your Steam wishlist is now on sale!", "-20%", steam, unsub=True)
    assert mail.prefilter(wishlist) == ("ignored", "marketing")


def test_marketing_and_plain_mail_are_ignored():
    assert mail.prefilter(parsed_of("Big sale!", "50% off", unsub=True)) == ("ignored", "marketing")
    assert mail.prefilter(parsed_of("Lunch?", "see you at 12")) == ("ignored", "no-receipt-signal")


def test_otp_check_beats_the_allowed_domain():
    parsed = parsed_of("OTP", "Your OTP is 123456", "a@kasikornbank.com")
    assert mail.prefilter(parsed, {"kasikornbank.com"})[0] == "dropped_sensitive"


def test_weak_keywords_redact_codes_but_keep_amounts_and_references():
    parsed = parsed_of("Receipt", "ยืนยันตัวตนแล้ว รหัส 482913 โอนเงินสำเร็จ 500.00 บาท 1200 บาท เลขที่ 0123456789 ref: 9988776")
    text = mail.model_text(parsed)
    assert "482913" not in text and "[code removed]" in text
    assert "500.00" in text and "1200 บาท" in text
    assert "0123456789" in text and "9988776" in text


def test_text_without_weak_keywords_is_not_changed():
    parsed = parsed_of("Receipt", "Order 12345678 total 245.00")
    assert "12345678" in mail.model_text(parsed)


def test_model_text_is_capped():
    assert len(mail.model_text(parsed_of("Receipt", "x" * 50_000))) <= mail.MAX_MODEL_CHARS


# ---- IMAP -------------------------------------------------------------------------------------


class FakeIMAP:
    def __init__(self, messages, validity=111, fail_login=False, fail_uid=None):
        self.messages = messages
        self.validity = validity
        self.fail_login = fail_login
        self.fail_uid = fail_uid
        self.calls = []
        self.logged_out = False

    def login(self, user, password):
        if self.fail_login:
            raise imaplib.IMAP4.error("AUTHENTICATIONFAILED")
        self.calls.append(("login", user))

    def select(self, mailbox, readonly=False):
        self.calls.append(("select", mailbox, readonly))
        return "OK", [b"1"]

    def response(self, name):
        return name, [str(self.validity).encode()]

    def uid(self, command, *args):
        self.calls.append((command, *args))
        if command == "SEARCH":
            criteria = args[1]
            uids = sorted(self.messages)
            if criteria.startswith("UID "):
                start = int(criteria.split()[1].split(":")[0])
                found = [u for u in uids if u >= start] or uids[-1:]  # Gmail returns the last one
            else:
                found = uids
            return "OK", [" ".join(str(u) for u in found).encode()]
        uid = int(args[0])
        if uid == self.fail_uid:
            return "NO", None
        raw = self.messages[uid]
        return "OK", [(f"{uid} (BODY[] {{{len(raw)}}}".encode(), raw), b")"]

    def logout(self):
        self.logged_out = True


def source_for(fake):
    return mail.ImapSource("imap.example.com", "me@example.com", "secret", factory=lambda host: fake)


def test_imap_is_read_only_and_uses_peek():
    fake = FakeIMAP({5: b"a", 6: b"b"})
    validity, messages = source_for(fake).fetch_new(0, None)
    assert validity == 111 and messages == [(5, b"a"), (6, b"b")]
    assert ("select", "INBOX", True) in fake.calls
    fetches = [c for c in fake.calls if c[0] == "FETCH"]
    assert fetches and all("BODY.PEEK" in c[2] for c in fetches)
    assert not any(c[0] in ("STORE", "COPY", "EXPUNGE", "APPEND") for c in fake.calls)
    assert fake.logged_out


def test_imap_only_returns_messages_newer_than_last_uid():
    fake = FakeIMAP({5: b"a", 6: b"b", 7: b"c"})
    _, messages = source_for(fake).fetch_new(6, 111)
    assert [uid for uid, _ in messages] == [7]
    _, none = source_for(FakeIMAP({5: b"a"})).fetch_new(5, 111)
    assert none == []  # the "last message" quirk must not return old mail


def test_imap_restarts_when_uidvalidity_changes():
    fake = FakeIMAP({1: b"a", 2: b"b"}, validity=222)
    validity, messages = source_for(fake).fetch_new(2, 111)
    assert validity == 222 and [u for u, _ in messages] == [1, 2]


def test_imap_stops_at_a_failed_fetch_so_nothing_is_skipped():
    fake = FakeIMAP({5: b"a", 6: b"b", 7: b"c"}, fail_uid=6)
    _, messages = source_for(fake).fetch_new(0, None)
    assert [u for u, _ in messages] == [5]


def test_imap_limit():
    fake = FakeIMAP({i: b"x" for i in range(1, 11)})
    _, messages = source_for(fake).fetch_new(0, None, limit=3)
    assert [u for u, _ in messages] == [1, 2, 3]


def test_imap_errors_are_reported_without_the_password():
    with pytest.raises(mail.MailError, match="login refused"):
        source_for(FakeIMAP({}, fail_login=True)).fetch_new(0, None)

    def refuse(host):
        raise OSError("network down")

    with pytest.raises(mail.MailError, match="cannot connect"):
        mail.ImapSource("h", "me@example.com", "secret", factory=refuse).fetch_new(0, None)
