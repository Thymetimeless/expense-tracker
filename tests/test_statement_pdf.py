"""K PLUS and TrueMoney PDF statements. Pages are faked from word positions: no real statement is in git."""

import os
from datetime import date
from pathlib import Path

import pytest

from app import statement, statement_pdf as sp

LOCKED = Path(__file__).parent / "fixtures" / "locked_blank.pdf"  # blank page, password "secret"
TODAY = date(2026, 11, 9)


class FakePage:
    def __init__(self, words, text=""):
        self.words, self.text = words, text

    def extract_words(self):
        return self.words

    def extract_text(self):
        return self.text


class FakePdf:
    def __init__(self, *pages):
        self.pages = list(pages)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def word(text, x0, top):
    return {"text": text, "x0": x0, "x1": x0 + 5.5 * len(text), "top": top}


def right(text, x1, top):
    return {"text": text, "x0": x1 - 5.5 * len(text), "x1": x1, "top": top}


def spaced(text, x0, top):
    words, x = [], x0
    for part in text.split():
        words.append(word(part, x, top))
        x += 5.5 * len(part) + 4
    return words


# ---- K PLUS --------------------------------------------------------------------------------------

K_HEAD = "Account MR. SOMCHAI JAIDEE Reference Code 2611\nAccount Number 123-4-56789-0\nOutstanding Balance Descriptions"


def kline(top, day, clock, kind, amount, balance, channel="K PLUS", details=""):
    words = [word(day, 68, top)]
    if clock:
        words.append(word(clock, 101, top))
    words += spaced(kind, 123, top)
    if amount:
        words.append(right(amount, 267, top))
    words.append(right(balance, 329, top))
    words += spaced(channel, 333, top) + spaced(details, 404, top)
    return words


def kplus(*lines, head=K_HEAD):
    return FakePdf(FakePage([w for line in lines for w in line], head))


def basic(head=K_HEAD):
    return kplus(
        kline(100, "01-11-26", "", "Beginning Balance", "", "1,000.00", channel=""),
        kline(112, "02-11-26", "10:00", "Transfer Deposit", "200.00", "1,200.00", details="From X0485 MASTER ACHITAPHON ++"),
        kline(124, "02-11-26", "10:05", "Payment", "50.00", "1,150.00", details="Paid for Ref X5526 HOMEPRO"),
        head=head,
    )


def test_kplus_reads_rows_with_signs_payees_and_references():
    table = sp._read_kplus(basic())
    assert [r[:6] for r in table] == [
        ["2026-11-02", "10:00", "Transfer Deposit", "MASTER ACHITAPHON", "", "200.00"],
        ["2026-11-02", "10:05", "Payment", "HOMEPRO", "50.00", ""],
    ]
    assert [r[6] for r in table] == ["1200.00", "1150.00"]
    assert [r[7] for r in table] == ["KPLUS7890" "20261102" "1000" "120000", "KPLUS7890" "20261102" "1005" "115000"]
    assert [r[8] for r in table] == ["", ""]


def test_a_hold_its_reversal_and_the_same_hold_again_stay_three_transactions():
    pdf = kplus(
        kline(100, "01-11-26", "", "Beginning Balance", "", "1,000.00", channel=""),
        kline(112, "02-11-26", "10:00", "Debit Card Spending", "100.00", "900.00", channel="EDC/E-Commerce", details="Ref Code EDC1"),
        kline(124, "02-11-26", "10:00", "Error Correction", "100.00", "1,000.00", channel="EDC/E-Commerce", details="Ref Code EDC1"),
        kline(136, "02-11-26", "10:00", "Debit Card Spending", "100.00", "900.00", channel="EDC/E-Commerce", details="Ref Code EDC2"),
    )  # fmt: skip
    refs = [row[7] for row in sp._read_kplus(pdf)]
    assert len(set(refs)) == 3 and refs[2] == refs[0] + "X2"


def test_a_wrapped_line_belongs_to_the_row_above_but_a_distant_one_does_not():
    wrapped = [word("Branch", 333, 124), word("+", 404, 124)]
    far = [word("stray", 404, 160)]
    table = sp._read_kplus(
        kplus(
            kline(100, "01-11-26", "", "Beginning Balance", "", "500.00", channel=""),
            kline(112, "02-11-26", "10:00", "Transfer Deposit", "10.00", "510.00", channel="Other Bank", details="From KTB X9026 SANPET STIANKAJORN+"),
            [*wrapped, *far],
        )
    )
    assert table[0][3] == "SANPET STIANKAJORN"  # the "+" marks are dropped, the stray word is not added


def test_margin_text_before_a_date_does_not_hide_the_row():
    margin = [word(")52-30(", 53, 112)]
    table = sp._read_kplus(
        kplus(
            kline(100, "01-11-26", "", "Beginning Balance", "", "500.00", channel=""),
            [*margin, *kline(112, "02-11-26", "10:00", "Payment", "5.00", "495.00", details="Paid for Ref X1111 CAFE")],
        )
    )
    assert [row[3] for row in table] == ["CAFE"]


def test_a_row_that_does_not_add_up_refuses_the_whole_statement():
    pdf = kplus(
        kline(100, "01-11-26", "", "Beginning Balance", "", "1,000.00", channel=""),
        kline(112, "02-11-26", "10:00", "Payment", "50.00", "900.00", details="Paid for Ref X1111 CAFE"),
    )
    with pytest.raises(statement.StatementError, match="does not add up"):
        sp._read_kplus(pdf)


def test_balances_must_carry_over_between_pages():
    first = FakePage(
        [*kline(100, "01-11-26", "", "Beginning Balance", "", "1,000.00", channel=""),
         *kline(112, "02-11-26", "10:00", "Payment", "50.00", "950.00", details="Paid for Ref X1111 CAFE")],
        K_HEAD,
    )  # fmt: skip
    second = FakePage(kline(100, "03-11-26", "", "Beginning Balance", "", "940.00", channel=""), K_HEAD)
    with pytest.raises(statement.StatementError, match="carry over"):
        sp._read_kplus(FakePdf(first, second))


def test_rows_that_move_no_money_are_dropped():
    pdf = kplus(
        kline(100, "01-11-26", "", "Beginning Balance", "", "0.00", channel=""),
        kline(112, "02-11-26", "10:00", "Open Account", "", "0.00", channel="Chamchuri Square", details="Ref Code K0643167"),
        kline(124, "02-11-26", "10:05", "Transfer Deposit", "300.00", "300.00", details="From X0485 MASTER ACHITAPHON ++"),
    )
    assert [row[2] for row in sp._read_kplus(pdf)] == ["Transfer Deposit"]


def test_printed_totals_must_match():
    good = K_HEAD + "\nTotal Withdrawal 1 Items 50.00\nTotal Deposit 1 Items 200.00"
    assert len(sp._read_kplus(basic(head=good))) == 2
    bad = K_HEAD + "\nTotal Withdrawal 2 Items 50.00\nTotal Deposit 1 Items 200.00"
    with pytest.raises(statement.StatementError, match="totals"):
        sp._read_kplus(basic(head=bad))


@pytest.mark.parametrize(
    ("kind", "channel", "details", "expected"),
    [
        ("Payment", "K PLUS", "Paid for Ref X5526 HOMEPRO", "HOMEPRO"),
        ("Payment", "K PLUS", "Paid for Ref X24PC ถุงเงิน (นางวันทนา แซ", "ถุงเงิน (นางวันทนา แซ"),  # the code can hold letters
        ("Payment", "K PLUS", "Paid for Ref X0DNa LINE MAN", "LINE MAN"),
        ("Payment", "K PLUS", "Paid for Ref X6658 BIGC MARKET SAMYAN MITRTOWN (A/C Name: BIG C", "BIGC MARKET SAMYAN MITRTOWN"),
        ("Payment", "K PLUS", "Paid for Ref X2019 SCB มณี SHOP (รัานบัว)", "SCB มณี SHOP (รัานบัว)"),
        ("Transfer Deposit", "K PLUS", "From X0485 MASTER ACHITAPHON ++", "MASTER ACHITAPHON"),
        ("Transfer Deposit", "Other Bank", "From KTB X5595 SARANPONG NOOYIMS+ +", "SARANPONG NOOYIMS"),
        ("Transfer Withdrawal", "K PLUS", "To PromptPay X8424 Mr. Nartnatee Nuan++", "Mr. Nartnatee Nuan"),
        ("Direct Debit", "Online Direct Debit", "To X3589 TRUE MONEY CO.,LTD++ Ref X9936 TRUE MONEY CO., LTD (ODD)", "TRUE MONEY CO.,LTD"),
        ("Debit Card Spending", "EDC/E-Commerce", "Ref Code EDC29445", "Debit Card Spending (EDC/E-Commerce)"),
        ("Cash Deposit", "", "", "Cash Deposit"),
    ],
)
def test_payee_cleaning(kind, channel, details, expected):
    row = sp._Row(page=1, when=TODAY, kind=kind, channel=channel, details=details)
    assert sp._k_payee(row) == expected


@pytest.mark.parametrize(
    ("kind", "details", "own"),
    [
        ("Direct Debit", "To X3589 TRUE MONEY CO.,LTD++ Ref X9936 TRUE MONEY CO., LTD (ODD)", False),
        ("Payment", "Paid for Ref X2815 TrueMoney Wallet", False),  # a top-up counts as spending
        ("Payment", "Paid for Ref X1111 TrueMoney Shop (Joy)", False),  # a real shop that takes TrueMoney
        ("Transfer Withdrawal", "To X5678 MR. Somchai Jaid++", True),  # the holder's own other account
        ("Transfer Withdrawal", "To X5678 MS. SOMCHAI JAIDEE", True),
        ("Transfer Deposit", "From X0485 MASTER ACHITAPHON ++", False),
        ("Transfer Withdrawal", "To X1111 MR. SOM", False),  # too short to be sure it is the same person
        ("Payment", "Paid for Ref X5526 HOMEPRO", False),
    ],
)
def test_own_transfer_rules(kind, details, own):
    row = sp._Row(page=1, when=TODAY, kind=kind, details=details)
    assert sp._k_is_own(row, "somchai jaidee", sp._k_payee(row)) is own


def test_own_transfers_keep_their_amount_and_are_marked():
    pdf = kplus(
        kline(100, "01-11-26", "", "Beginning Balance", "", "1,000.00", channel=""),
        kline(112, "02-11-26", "10:00", "Transfer Withdrawal", "100.00", "900.00", details="To X5678 MR. Somchai Jaid++"),
        kline(124, "02-11-26", "10:05", "Payment", "50.00", "850.00", details="Paid for Ref X5526 HOMEPRO"),
    )
    table = [sp.HEADERS, *sp._read_kplus(pdf)]
    assert table[1][4:6] == ["100.00", ""] and table[1][8] == statement.OWN_TRANSFER
    mapping = statement.guess_mapping(table)  # the fixed header maps without any help
    assert (mapping.amount_mode, mapping.debit_col, mapping.credit_col, mapping.description_col, mapping.ref_col) == (
        "split", 4, 5, 3, 7,
    )
    parsed = statement.apply_mapping(table, mapping, TODAY)
    assert [(r.direction, r.amount_minor, r.own_transfer) for r in parsed.rows] == [("expense", 10000, True), ("expense", 5000, False)]
    assert parsed.left_out == 1 and parsed.skipped == []


# ---- TrueMoney -----------------------------------------------------------------------------------

T_HEAD = "Statement of Account\nชื่อบัญชี คุณทดสอบ เลขที่บัญชี 0987022815\nเงินเข้า"


def tline(top, day, clock, kind, amount, details, before, after):
    negative = amount.startswith("-")
    return [
        word(day, 20, top), word(clock, 74, top), word(kind, 130, top),
        right(amount, 232 if negative else 292, top), word(details, 300, top),
        right(before, 515, top), right(after, 575, top),
    ]  # fmt: skip


def truemoney(*lines):
    return FakePdf(FakePage([w for line in lines for w in line], T_HEAD))


def test_truemoney_rows_signs_references_and_own_top_ups():
    table = sp._read_truemoney(
        truemoney(
            tline(100, "01/11/2026", "12:34:57", "เงินเข้า", "59.00", "debit_kbank", "80.75", "139.75"),
            tline(112, "01/11/2026", "12:34:59", "เงินออก", "-59.00", "im_disablesettle_0100", "139.75", "80.75"),
            [word("5204282", 300, 124)],
            tline(136, "05/11/2026", "19:55:09", "เงินออก", "-3.00", "0812345678", "80.75", "77.75"),
        )
    )
    assert [(r[4], r[5], r[8]) for r in table] == [("", "59.00", statement.OWN_TRANSFER), ("59.00", "", ""), ("3.00", "", "")]
    assert table[1][3] == "im_disablesettle_0100 5204282"  # the wrapped second line is joined
    assert table[2][3] == "0812345678"  # a number in the details column is not mistaken for an amount
    assert table[1][7] == "TMN2815" "20261101" "123459" "8075"


def test_truemoney_income_from_a_person_is_kept():
    table = sp._read_truemoney(
        truemoney(tline(100, "01/11/2026", "10:00:00", "เงินเข้า", "100.00", "transfer_from_friend", "0.00", "100.00"))
    )
    assert (table[0][4], table[0][5], table[0][8]) == ("", "100.00", "")


def test_truemoney_balance_problems_refuse_the_statement():
    with pytest.raises(statement.StatementError, match="does not add up"):
        sp._read_truemoney(truemoney(tline(100, "01/11/2026", "10:00:00", "เงินเข้า", "10.00", "x", "0.00", "11.00")))
    with pytest.raises(statement.StatementError, match="carry over"):
        sp._read_truemoney(
            truemoney(
                tline(100, "01/11/2026", "10:00:00", "เงินเข้า", "10.00", "x", "0.00", "10.00"),
                tline(112, "01/11/2026", "10:01:00", "เงินเข้า", "10.00", "x", "50.00", "60.00"),
            )
        )


# ---- opening the file ---------------------------------------------------------------------------


def test_password_problems_have_clear_messages():
    data = LOCKED.read_bytes()
    with pytest.raises(statement.StatementError, match="needs its password"):
        sp.read_pdf(data)
    with pytest.raises(statement.StatementError, match="Wrong password"):
        sp.read_pdf(data, "nope")
    with pytest.raises(statement.StatementError, match="not a K PLUS or TrueMoney"):
        sp.read_pdf(data, "secret")  # opens, but a blank page is not a statement


def test_a_file_that_is_not_a_pdf_is_refused():
    with pytest.raises(statement.StatementError, match="not a readable PDF"):
        sp.read_pdf(b"definitely not a pdf")


def test_read_table_sends_pdfs_to_the_pdf_reader(monkeypatch):
    seen = {}

    def fake(data, password):
        seen["args"] = (data, password)
        return [sp.HEADERS, ["2026-11-02", "", "Payment", "X", "5.00", "", "", "", ""]]

    monkeypatch.setattr(sp, "read_pdf", fake)
    assert statement.read_table("a.PDF", b"%PDF-1.4 ...", "pw")[1][3] == "X"
    assert seen["args"] == (b"%PDF-1.4 ...", "pw")


# ---- real files (opt in: paths and passwords only from the environment) --------------------------


@pytest.mark.skipif(not os.environ.get("EXPENSE_REAL_PDFS"), reason="set EXPENSE_REAL_PDFS=path|password;path|password")
def test_real_statements_pass_the_balance_checks():
    for item in os.environ["EXPENSE_REAL_PDFS"].split(";"):
        path, password = item.rsplit("|", 1)
        table = statement.read_table(os.path.basename(path), Path(path).read_bytes(), password)
        assert len(table) > 1 and table[0] == sp.HEADERS


def test_card_refunds_are_flagged_so_import_can_match_them_to_a_payment():
    pdf = kplus(
        kline(100, "01-11-26", "", "Beginning Balance", "", "1,000.00", channel=""),
        kline(112, "02-11-26", "10:00", "Debit Card Spending", "55.00", "945.00", channel="EDC/E-Commerce", details="Ref Code EDC1"),
        kline(124, "02-11-26", "10:00", "Error Correction", "55.00", "1,000.00", channel="EDC/E-Commerce", details="Ref Code EDC1"),
        kline(136, "03-11-26", "10:00", "Automatic Deposit", "5.00", "1,005.00", channel="Direct Credit", details="DEBIT CARD REFUND"),
        kline(148, "04-11-26", "10:00", "Transfer Deposit", "9.00", "1,014.00", details="From X0485 MASTER ACHITAPHON ++"),
    )  # fmt: skip
    flags = [row[8] for row in sp._read_kplus(pdf)]
    assert flags == ["", statement.REFUND_OF + "Debit Card Spending", statement.REFUND_OF + "Debit Card Spending", ""]
    table = [sp.HEADERS, *sp._read_kplus(pdf)]
    parsed = statement.apply_mapping(table, statement.guess_mapping(table), TODAY)
    assert [(r.direction, r.refund_of) for r in parsed.rows] == [
        ("expense", None), ("income", "Debit Card Spending"), ("income", "Debit Card Spending"), ("income", None),
    ]  # fmt: skip
