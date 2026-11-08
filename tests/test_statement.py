import io
from datetime import date

import pytest
from openpyxl import Workbook

from app import statement as st

TODAY = date(2026, 11, 8)


@pytest.mark.parametrize(
    "text, expected",
    [
        ("1,234.50", 123450), ("-45", -4500), ("(99.00)", -9900), ("200.00 CR", 20000), ("75.5 DR", -7550),
        ("THB 1,000", 100000), ("12.345", 1234), ("50-", -5000), ("+7.00", 700), ("0", 0),
        ("", None), ("abc", None), ("--", None),
    ],
)
def test_parse_amount(text, expected):
    assert st.parse_amount(text) == expected


@pytest.mark.parametrize(
    "text, order, expected",
    [
        ("05/11/2026", "auto", date(2026, 11, 5)),
        ("2026-11-05", "auto", date(2026, 11, 5)),
        ("05/11/2569", "auto", date(2026, 11, 5)),  # Buddhist era
        ("11/05/2026", "mdy", date(2026, 11, 5)),
        ("5 Nov 2026", "auto", date(2026, 11, 5)),
        ("05-11-26", "dmy", date(2026, 11, 5)),
        ("2026-11-05 14:32:10", "auto", date(2026, 11, 5)),
        ("31/02/2026", "auto", None),
        ("not a date", "auto", None),
        ("", "auto", None),
    ],
)
def test_parse_date(text, order, expected):
    assert st.parse_date(text, order) == expected


def test_read_csv_variants():
    comma = b"Date,Amount\n05/11/2026,100\n\n06/11/2026,200\n"
    assert st.read_table("a.csv", comma) == [["Date", "Amount"], ["05/11/2026", "100"], ["06/11/2026", "200"]]
    semicolon = "Date;Amount\n05/11/2026;1,5\n".encode("utf-8-sig")
    assert st.read_table("a.csv", semicolon)[1] == ["05/11/2026", "1,5"]
    thai = "date,memo\n05/11/2569,กาแฟ\n".encode("cp874")
    assert st.read_table("a.csv", thai)[1] == ["05/11/2569", "กาแฟ"]


def test_read_xlsx_with_dates_and_numbers():
    wb = Workbook()
    ws = wb.active
    ws.append(["Date", "Amount"])
    ws.append([date(2026, 11, 5), 100.0])
    ws.append([date(2026, 11, 6), 12.5])
    buffer = io.BytesIO()
    wb.save(buffer)
    table = st.read_table("a.xlsx", buffer.getvalue())
    assert table == [["Date", "Amount"], ["2026-11-05", "100"], ["2026-11-06", "12.5"]]


def test_read_table_rejects_bad_files():
    with pytest.raises(st.StatementError):
        st.read_table("a.pdf", b"%PDF")
    with pytest.raises(st.StatementError):
        st.read_table("a.csv", b"x" * (st.MAX_BYTES + 1))
    with pytest.raises(st.StatementError):
        st.read_table("a.xlsx", b"PK\x03\x04 not really a zip")
    with pytest.raises(st.StatementError):
        st.read_table("a.csv", b"\n\n")
    many = ("1,2\n" * (st.MAX_ROWS + 5)).encode()
    with pytest.raises(st.StatementError):
        st.read_table("a.csv", many)


def test_ragged_rows_are_padded():
    table = st.read_table("a.csv", b"a,b,c\n1\n1,2,3\n")
    assert [len(r) for r in table] == [3, 3, 3]


def test_guess_mapping_from_headers():
    one = st.guess_mapping([["Date", "Description", "Reference", "Amount"], ["05/11/2026", "x", "r1", "5"]])
    assert (one.has_header, one.date_col, one.description_col, one.ref_col, one.amount_col, one.amount_mode) == (
        True, 0, 1, 2, 3, "signed")
    split = st.guess_mapping([["Posted", "Details", "Withdrawals", "Deposits"], ["05/11/2026", "x", "5", ""]])
    assert (split.amount_mode, split.debit_col, split.credit_col, split.description_col) == ("split", 2, 3, 1)


def test_guess_mapping_without_header():
    guess = st.guess_mapping([["05/11/2026", "Shop", "-120.00"], ["06/11/2026", "Shop", "-5.00"]])
    assert (guess.has_header, guess.date_col, guess.amount_col) == (False, 0, 2)


def test_mapping_validation():
    ok = st.Mapping.from_dict({"has_header": "1", "date_col": "0", "amount_col": "2"}, 3)
    assert ok.amount_col == 2 and ok.has_header
    for bad in (
        {"date_col": "", "amount_col": "1"},
        {"date_col": "0", "amount_col": "9"},
        {"date_col": "0", "amount_col": "x"},
        {"date_col": "0", "amount_mode": "split"},
        {"date_col": "0", "amount_col": "1", "date_order": "zzz"},
        {"date_col": "0", "amount_col": "1", "amount_mode": "other"},
    ):
        with pytest.raises(ValueError):
            st.Mapping.from_dict(bad, 3)


def test_apply_mapping_signed_and_reasons():
    table = [
        ["Date", "Desc", "Ref", "Amount"],
        ["05/11/2026", "Grab", "R-0001", "-120.00"],
        ["06/11/2026", "Salary", "", "30,000.00"],
        ["bad date", "x", "", "5"],
        ["07/11/2026", "x", "", ""],
        ["08/11/2099", "x", "", "5"],
        ["09/11/2026", "x", "", "0"],
    ]
    mapping = st.Mapping(has_header=True, date_col=0, description_col=1, ref_col=2, amount_col=3)
    result = st.apply_mapping(table, mapping, TODAY)
    assert [(r.direction, r.amount_minor, r.description, r.ref) for r in result.rows] == [
        ("expense", 12000, "Grab", "R-0001"), ("income", 3000000, "Salary", None)]
    assert [reason for _, reason in result.skipped] == [
        "date not recognised", "no amount", "date out of range", "no amount"]
    assert result.skipped[0][0] == 4  # line numbers count the header


def test_apply_mapping_card_convention_and_split_columns():
    card = st.Mapping(has_header=False, date_col=0, amount_col=1, negative_is_expense=False)
    rows = st.apply_mapping([["05/11/2026", "50.00"], ["06/11/2026", "-20.00"]], card, TODAY).rows
    assert [(r.direction, r.amount_minor) for r in rows] == [("expense", 5000), ("income", 2000)]

    split = st.Mapping(has_header=False, date_col=0, amount_mode="split", debit_col=1, credit_col=2)
    result = st.apply_mapping(
        [["05/11/2026", "10", ""], ["06/11/2026", "", "25"], ["07/11/2026", "1", "2"], ["08/11/2026", "", ""]],
        split, TODAY)
    assert [(r.direction, r.amount_minor) for r in result.rows] == [("expense", 1000), ("income", 2500)]
    assert [reason for _, reason in result.skipped] == ["both debit and credit filled", "no amount"]
