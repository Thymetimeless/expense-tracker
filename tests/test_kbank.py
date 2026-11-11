from datetime import datetime

from app import kbank
from app.config import TZ

LINE_OUT = (
    "11:03 PM ‌ รายการโอน/ถอน 14 ธ.ค. 69 20:51 น. จากบัญชี xxx-x-x3456-x "
    "จำนวนเงิน -25.00 บาท ยอดเงินคงเหลือ 1,185.14 บาท ดูรายละเอียดที่ K PLUS"
)
LINE_IN = (
    "10:51 PM ‌ รายการเงินเข้า 14 ธ.ค. 69 20:37 น. เข้าบัญชี xxx-x-x3456-x "
    "จำนวนเงิน 500.00 บาท ยอดเงินคงเหลือ 2,260.14 บาท ดูรายละเอียดที่ K PLUS"
)


def test_notification_withdrawal_pm():
    item = kbank.parse_notification(
        "Transfer/Withdrawal", "Account No.  xxx-x-x3456-x Amount 25.00 Baht  Date 14 Dec 26  8:51 PM"
    )
    assert item == kbank.KbankItem("expense", 2500, datetime(2026, 12, 14, 20, 51, tzinfo=TZ), "3456", None)
    assert item.reference == ""


def test_notification_deposit_am_and_thousands():
    item = kbank.parse_notification("Deposit", "Account No. xxx-x-x3456-x Amount 1,041.00 Baht Date 15 Dec 26 3:17 AM")
    assert (item.direction, item.amount_minor, item.at.hour, item.at.minute) == ("income", 104100, 3, 17)


def test_notification_noon_and_midnight():
    noon = kbank.parse_notification("Deposit", "Account No. xxx-x-x3456-x Amount 1.00 Baht Date 1 Jan 26 12:05 PM")
    midnight = kbank.parse_notification("Deposit", "Account No. xxx-x-x3456-x Amount 1.00 Baht Date 1 Jan 26 12:05 AM")
    assert (noon.at.hour, midnight.at.hour) == (12, 0)


def test_notification_other_titles_and_garbage_are_not_movements():
    assert kbank.parse_notification("Login", "Account No. xxx-x-x3456-x Amount 1.00 Baht Date 1 Jan 26 1:00 AM") is None
    assert kbank.parse_notification("Deposit", "hello") is None
    assert kbank.parse_notification("Deposit", "Account No. xxx-x-x3456-x Amount 1.00 Baht Date 31 Feb 26 1:00 AM") is None


def test_line_withdrawal_uses_transaction_time_and_buddhist_year():
    item = kbank.parse_line(LINE_OUT)
    assert item.direction == "expense" and item.amount_minor == 2500 and item.balance_minor == 118514
    assert item.at == datetime(2026, 12, 14, 20, 51, tzinfo=TZ)  # not the 11:03 PM delivery time
    assert item.reference == "KPLUS3456202612142051118514"


def test_line_deposit():
    item = kbank.parse_line(LINE_IN)
    assert (item.direction, item.amount_minor, item.balance_minor) == ("income", 50000, 226014)


def test_line_other_text_is_not_a_movement():
    assert kbank.parse_line("สวัสดีครับ ยินดีต้อนรับ") is None
    assert kbank.parse_line("") is None


def test_parse_picks_the_parser_by_package():
    assert kbank.parse(kbank.LINE_PACKAGE, "KBank Live", LINE_OUT).amount_minor == 2500
    assert kbank.parse(kbank.KPLUS_PACKAGE, "Deposit", "Account No. xxx-x-x3456-x Amount 5.00 Baht Date 1 Jan 26 1:00 AM")
    assert kbank.parse("com.grab.app", "Deposit", LINE_OUT) is None
