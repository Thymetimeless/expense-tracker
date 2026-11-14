"""Reading bank or card statements (CSV and Excel) into rows, and applying a column mapping.

Pure functions with no database access. Everything that can go wrong with a row (bad date, bad
amount) turns into a skipped row with a short reason, never an exception, so one odd line cannot
sink a whole statement.
"""

from __future__ import annotations

import csv
import io
import re
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from decimal import Decimal, InvalidOperation

MAX_BYTES = 5 * 1024 * 1024
OWN_TRANSFER = "own transfer"  # cell value that makes apply_mapping mark a row as an own transfer (never counted)
REFUND_OF = "refund of:"  # cell prefix: this income reverses an earlier expense whose payee starts with the rest
MAX_ROWS = 5000
MAX_COLS = 30
MAX_CELL = 300
DELIMITERS = ",;\t|"
MONTHS = {
    name: index
    for index, names in enumerate(
        [
            ("jan", "january"), ("feb", "february"), ("mar", "march"), ("apr", "april"),
            ("may",), ("jun", "june"), ("jul", "july"), ("aug", "august"),
            ("sep", "sept", "september"), ("oct", "october"), ("nov", "november"), ("dec", "december"),
        ],
        start=1,
    )
    for name in names
}


class StatementError(Exception):
    """A problem with the uploaded file, with a message that is safe to show."""


def _clip(value) -> str:
    return str(value).strip()[:MAX_CELL] if value is not None else ""


def _decode(data: bytes) -> str:
    for encoding in ("utf-8-sig", "cp874"):  # cp874 is what Thai Windows exports use
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    return data.decode("latin-1")


def read_csv(data: bytes) -> list[list[str]]:
    text = _decode(data)
    sample = text[:4096]
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=DELIMITERS)
    except csv.Error:
        dialect = csv.excel
    rows: list[list[str]] = []
    for record in csv.reader(io.StringIO(text), dialect):
        if not any(cell.strip() for cell in record):
            continue
        rows.append([_clip(cell) for cell in record[:MAX_COLS]])
        if len(rows) > MAX_ROWS:
            raise StatementError(f"The file has more than {MAX_ROWS} rows. Split it by month and import each part.")
    return rows


def read_xlsx(data: bytes) -> list[list[str]]:
    try:
        from openpyxl import load_workbook

        workbook = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
    except Exception:
        raise StatementError("That Excel file could not be read. Save it as .xlsx or export it as CSV.") from None
    try:
        sheet = workbook.worksheets[0]
        rows: list[list[str]] = []
        for record in sheet.iter_rows(values_only=True):
            cells = []
            for value in record[:MAX_COLS]:
                if isinstance(value, datetime):
                    value = value.date().isoformat()
                elif isinstance(value, date):
                    value = value.isoformat()
                elif isinstance(value, float) and value.is_integer():
                    value = int(value)
                cells.append(_clip(value))
            if not any(cells):
                continue
            rows.append(cells)
            if len(rows) > MAX_ROWS:
                raise StatementError(
                    f"The file has more than {MAX_ROWS} rows. Split it by month and import each part."
                )
        return rows
    finally:
        workbook.close()


def read_table(filename: str, data: bytes, password: str = "") -> list[list[str]]:
    """Rows of cleaned text cells from a .csv, .xlsx or K PLUS / TrueMoney .pdf upload."""
    if len(data) > MAX_BYTES:
        raise StatementError("The file is larger than 5 MB.")
    name = (filename or "").lower()
    if name.endswith(".pdf") or data[:5] == b"%PDF-":
        from .statement_pdf import read_pdf

        rows = read_pdf(data, password)
    elif name.endswith(".xlsx") or data[:2] == b"PK":
        rows = read_xlsx(data)
    elif name.endswith((".csv", ".txt", ".tsv")):
        rows = read_csv(data)
    else:
        raise StatementError("Use a .csv, .xlsx or .pdf file.")
    if len(rows) < 1:
        raise StatementError("The file has no rows.")
    width = max(len(r) for r in rows)
    return [r + [""] * (width - len(r)) for r in rows]


# ---- cell parsing -----------------------------------------------------------------------------

_DATE_RE = re.compile(r"(\d{1,4})\D+(\d{1,2}|[A-Za-z]{3,9})\D+(\d{2,4})")


def parse_date(text: str, order: str = "auto") -> date | None:
    """Parse a date cell. `order` is 'auto', 'dmy', 'mdy' or 'ymd'. Buddhist-era years are converted."""
    match = _DATE_RE.search(text or "")
    if not match:
        return None
    first, second, third = match.groups()
    if second.isalpha():
        month = MONTHS.get(second.lower())
        if month is None:
            return None
        day, year = (int(first), int(third)) if len(first) <= 2 else (int(third), int(first))
    else:
        a, b, c = int(first), int(second), int(third)
        if order == "auto":
            order = "ymd" if len(first) == 4 else "dmy"
        if order == "ymd":
            year, month, day = a, b, c
        elif order == "mdy":
            month, day, year = a, b, c
        else:
            day, month, year = a, b, c
    if year < 100:
        year += 2000
    if year > 2400:  # Buddhist era
        year -= 543
    try:
        return date(year, month, day)
    except ValueError:
        return None


def parse_amount(text: str) -> int | None:
    """Signed minor units from a cell such as '1,234.50', '(99.00)', '-45', '200.00 CR'. None if not a number."""
    value = (text or "").strip()
    if not value:
        return None
    negative = False
    upper = value.upper()
    if upper.endswith("DR"):
        negative, value = True, value[:-2]
    elif upper.endswith("CR"):
        value = value[:-2]
    value = value.strip()
    if value.startswith("(") and value.endswith(")"):
        negative, value = True, value[1:-1]
    if value.endswith("-"):
        negative, value = True, value[:-1]
    value = re.sub(r"[^\d.,\-+]", "", value)  # currency symbols, spaces, THB
    if value.startswith("-"):
        negative, value = True, value[1:]
    value = value.lstrip("+").replace(",", "")
    try:
        number = Decimal(value)
    except InvalidOperation:
        return None
    if not number.is_finite():
        return None
    minor = int((abs(number) * 100).to_integral_value())
    if minor > 10**12:
        return None
    return -minor if negative else minor


# ---- mapping ----------------------------------------------------------------------------------


@dataclass
class Mapping:
    has_header: bool = True
    date_col: int = 0
    description_col: int | None = None
    ref_col: int | None = None
    amount_mode: str = "signed"  # 'signed': one amount column; 'split': debit and credit columns
    amount_col: int | None = None
    debit_col: int | None = None
    credit_col: int | None = None
    negative_is_expense: bool = True  # bank account: money out is negative. Credit card: usually positive.
    date_order: str = "auto"

    def as_dict(self) -> dict:
        return dict(self.__dict__)

    @classmethod
    def from_dict(cls, raw: dict, width: int) -> "Mapping":
        """Build and validate a mapping from posted or saved values. Raises ValueError for the user."""

        def col(name: str, required: bool = False) -> int | None:
            value = raw.get(name)
            if value in (None, "", "none", -1):
                if required:
                    raise ValueError("Choose a column for every required field.")
                return None
            try:
                index = int(value)
            except (TypeError, ValueError):
                raise ValueError("Choose a column from the list.") from None
            if not 0 <= index < width:
                raise ValueError("Choose a column from the list.")
            return index

        mode = raw.get("amount_mode", "signed")
        if mode not in ("signed", "split"):
            raise ValueError("Choose how amounts are laid out.")
        order = raw.get("date_order", "auto")
        if order not in ("auto", "dmy", "mdy", "ymd"):
            raise ValueError("Choose a date order.")
        mapping = cls(
            has_header=str(raw.get("has_header", "")).lower() in ("1", "true", "on", "yes"),
            date_col=col("date_col", required=True),
            description_col=col("description_col"),
            ref_col=col("ref_col"),
            amount_mode=mode,
            negative_is_expense=str(raw.get("negative_is_expense", "1")).lower() in ("1", "true", "on", "yes"),
            date_order=order,
        )
        if mode == "signed":
            mapping.amount_col = col("amount_col", required=True)
        else:
            mapping.debit_col = col("debit_col")
            mapping.credit_col = col("credit_col")
            if mapping.debit_col is None and mapping.credit_col is None:
                raise ValueError("Choose a debit column, a credit column, or both.")
        return mapping


_KEYWORDS = {
    "date": ("date", "posted", "transaction date", "value date"),
    "description": ("description", "details", "detail", "memo", "payee", "merchant", "narrative", "particulars"),
    "ref": ("reference", "ref", "txn", "transaction no", "transaction id", "cheque", "receipt"),
    "debit": ("debit", "withdraw", "paid out", "money out", "outgoing"),
    "credit": ("credit", "deposit", "paid in", "money in", "incoming"),
    "amount": ("amount", "value", "total"),
}


def _find(headers: list[str], key: str, taken: set[int]) -> int | None:
    for word in _KEYWORDS[key]:
        for index, header in enumerate(headers):
            if index not in taken and word in header:
                taken.add(index)
                return index
    return None


def guess_mapping(table: list[list[str]]) -> Mapping:
    """A first guess at the columns, from header names (or from the shape of the first row)."""
    first = table[0] if table else []
    has_header = not any(
        parse_date(cell) is not None or (parse_amount(cell) is not None and any(ch.isdigit() for ch in cell))
        for cell in first
        if cell
    )
    mapping = Mapping(has_header=has_header)
    taken: set[int] = set()
    if has_header:
        headers = [cell.lower() for cell in first]
        date_col = _find(headers, "date", taken)
        mapping.date_col = date_col if date_col is not None else 0
        mapping.description_col = _find(headers, "description", taken)
        mapping.ref_col = _find(headers, "ref", taken)
        debit, credit = _find(headers, "debit", taken), _find(headers, "credit", taken)
        amount = _find(headers, "amount", taken)
        if amount is None and (debit is not None or credit is not None):
            mapping.amount_mode, mapping.debit_col, mapping.credit_col = "split", debit, credit
        else:
            mapping.amount_col = amount
    else:
        for index, cell in enumerate(first):
            if parse_date(cell) is not None:
                mapping.date_col = index
                break
        numeric = [i for i, cell in enumerate(first) if parse_amount(cell) is not None and i != mapping.date_col]
        mapping.amount_col = numeric[-1] if numeric else None
    return mapping


@dataclass
class ParsedRow:
    line: int
    occurred_on: date
    direction: str
    amount_minor: int
    description: str | None
    ref: str | None
    refund_of: str | None = None  # payee prefix of the expense this row reverses (a refund), else None
    own_transfer: bool = False  # money moved between the owner's own accounts


@dataclass
class ParseResult:
    rows: list[ParsedRow] = field(default_factory=list)
    skipped: list[tuple[int, str]] = field(default_factory=list)  # (line number, reason)
    left_out: int = 0  # own transfers: money moved between the owner's own accounts, kept but never counted


def _cell(row: list[str], index: int | None) -> str:
    return row[index] if index is not None and index < len(row) else ""


def apply_mapping(table: list[list[str]], mapping: Mapping, today: date) -> ParseResult:
    result = ParseResult()
    start = 1 if mapping.has_header else 0
    latest = today + timedelta(days=1)
    for offset, row in enumerate(table[start:]):
        line = start + offset + 1
        own = OWN_TRANSFER in row  # set by the PDF readers: recorded, never counted
        flag = row[-1] if row and row[-1].lower().startswith(REFUND_OF) else ""
        when = parse_date(_cell(row, mapping.date_col), mapping.date_order)
        if when is None:
            result.skipped.append((line, "date not recognised"))
            continue
        if not date(2000, 1, 1) <= when <= latest:
            result.skipped.append((line, "date out of range"))
            continue

        direction: str | None = None
        minor: int | None = None
        if mapping.amount_mode == "signed":
            signed = parse_amount(_cell(row, mapping.amount_col))
            if signed is None or signed == 0:
                result.skipped.append((line, "no amount"))
                continue
            is_expense = (signed < 0) == mapping.negative_is_expense
            direction, minor = ("expense" if is_expense else "income"), abs(signed)
        else:
            debit = parse_amount(_cell(row, mapping.debit_col)) if mapping.debit_col is not None else None
            credit = parse_amount(_cell(row, mapping.credit_col)) if mapping.credit_col is not None else None
            if debit and credit:
                result.skipped.append((line, "both debit and credit filled"))
                continue
            if debit:
                direction, minor = "expense", abs(debit)
            elif credit:
                direction, minor = "income", abs(credit)
            else:
                result.skipped.append((line, "no amount"))
                continue

        description = _cell(row, mapping.description_col)[:200] or None
        ref = _cell(row, mapping.ref_col) or None
        refund_of = flag[len(REFUND_OF):].strip() if flag and direction == "income" else None
        result.rows.append(ParsedRow(line, when, direction, minor, description, ref, refund_of, own))
        result.left_out += 1 if own else 0
    return result
