"""Reading K PLUS (KBank) and TrueMoney Wallet PDF statements into the table that import understands.

Both banks only export password-protected PDFs. Words are placed into columns by their x position,
a line that starts with a date begins a row and a line without one continues the row above. Every
row is checked against the printed balance, so a misread layout is refused instead of imported.

The result is a plain table with the fixed header HEADERS, which `statement.guess_mapping` already
maps correctly, so the rest of the import flow (mapping page, dedupe, review) is unchanged.
"""

from __future__ import annotations

import io
import re
from dataclasses import dataclass, field
from datetime import date

from .statement import MAX_ROWS, OWN_TRANSFER, REFUND_OF, StatementError, parse_amount

MAX_PAGES = 60
HEADERS = ["Date", "Time", "Type", "Description", "Withdrawal", "Deposit", "Balance", "Reference", "Flag"]
LINE_GAP = 16  # a wrapped line is at most this many points under the line above it

_MONEY = re.compile(r"^-?\d{1,3}(?:,\d{3})*\.\d{2}$")
_TITLE = re.compile(r"^(?:mr|mrs|ms|miss|master|นาย|นาง|นางสาว|น\.ส\.)\.?\s+", re.IGNORECASE)


# ---- shared helpers -----------------------------------------------------------------------------


@dataclass
class _Row:
    page: int
    when: date
    time: str = ""
    kind: str = ""
    channel: str = ""
    details: str = ""
    amount: int | None = None  # minor units, as printed
    balance: int | None = None
    before: int | None = None  # TrueMoney prints the balance before each row too
    parts: dict[str, list[str]] = field(default_factory=dict)


def _money(minor: int) -> str:
    return f"{minor // 100}.{minor % 100:02d}"


def _lines(page) -> list[list[dict]]:
    """The page's words grouped into lines, top to bottom, each line left to right."""
    words = sorted(page.extract_words(), key=lambda w: (w["top"], w["x0"]))
    lines: list[list[dict]] = []
    top = None
    for word in words:
        if top is None or abs(word["top"] - top) > 3:
            lines.append([])
            top = word["top"]
        lines[-1].append(word)
    return [sorted(line, key=lambda w: w["x0"]) for line in lines]


def _open(data: bytes, password: str):
    import pdfplumber
    from pdfminer.pdfdocument import PDFPasswordIncorrect

    try:
        return pdfplumber.open(io.BytesIO(data), password=password or None)
    except Exception as exc:  # pdfplumber wraps everything in its own exception type
        if exc.args and isinstance(exc.args[0], PDFPasswordIncorrect):
            raise StatementError(
                "Wrong password for this PDF." if password else "This PDF needs its password: type it in the password box."
            ) from None
        raise StatementError("That file is not a readable PDF.") from None


def _unique(reference: str, seen: dict[str, int]) -> str:
    """Two different payments can share minute and balance (a hold, its reversal, the same hold again).
    The second one gets an "X2" tail, so each is its own transaction and a re-import still matches."""
    seen[reference] = seen.get(reference, 0) + 1
    return reference if seen[reference] == 1 else f"{reference}X{seen[reference]}"


def _last4(text: str) -> str:
    digits = re.sub(r"\D", "", text)
    return digits[-4:] or "0000"


def _name_key(text: str) -> str:
    """Lower-case name without a title and without the bank's trailing '+' truncation marks."""
    text = re.sub(r"\s+", " ", text.replace("+", " ")).strip()
    return _TITLE.sub("", text).strip().lower()


# ---- K PLUS -------------------------------------------------------------------------------------

_K_DATE = re.compile(r"^\d{2}-\d{2}-\d{2}$")
_TIME = re.compile(r"^\d{2}:\d{2}(?::\d{2})?$")
_K_BEGIN = "beginning balance"
# Money a card hold or a card purchase gave back. Each reverses an earlier "Debit Card Spending" row.
_K_REFUNDS = ("error correction", "automatic deposit", "refunded from debit card")


def _k_rows(pdf) -> list[_Row]:
    rows: list[_Row] = []
    for number, page in enumerate(pdf.pages, start=1):
        current: _Row | None = None
        last_top = 0.0
        for line in _lines(page):
            line = [w for w in line if w["x0"] >= 64]  # rotated form codes sit in the left margin
            if not line:
                continue
            first = line[0]
            top = min(w["top"] for w in line)
            if first["x0"] < 100 and _K_DATE.match(first["text"]):
                day, month, year = (int(p) for p in first["text"].split("-"))
                try:
                    when = date(2000 + year, month, day)
                except ValueError:
                    raise StatementError(f"A date on page {number} could not be read.") from None
                current = _Row(page=number, when=when, parts={"kind": [], "channel": [], "details": []})
                rows.append(current)
                for w in line[1:]:
                    _k_place(current, w)
            elif current is not None and first["x0"] >= 118 and top - last_top <= LINE_GAP:
                for w in line:
                    _k_place(current, w)
            else:
                current = None  # header, footer or anything else ends the row
            last_top = top
    for row in rows:
        row.kind = " ".join(row.parts["kind"])
        row.channel = " ".join(row.parts["channel"])
        row.details = " ".join(row.parts["details"])
    return rows


def _k_place(row: _Row, word: dict) -> None:
    text, x0, x1 = word["text"], word["x0"], word["x1"]
    if _TIME.match(text) and x0 < 130:
        row.time = text
    elif _MONEY.match(text) and 200 < x1 <= 280:
        row.amount = parse_amount(text)
    elif _MONEY.match(text) and 280 < x1 < 340:
        row.balance = parse_amount(text)
    elif x0 >= 400:
        row.parts["details"].append(text)
    elif 330 <= x0 < 400:
        row.parts["channel"].append(text)
    elif 118 <= x0 < 210:
        row.parts["kind"].append(text)


def _k_payee(row: _Row) -> str:
    text = row.details
    text = re.sub(r"^Paid for Ref X\w{4}\s*", "", text)  # the code is letters and digits, e.g. X24PC
    text = re.sub(r"^(?:From|To)\s+(?:[A-Za-z]+\s+)*?X\d{4}\s*", "", text)
    text = re.sub(r"\s+Ref\s+X\w{4}.*$", "", text)  # direct debit: "... Ref X9936 TRUE MONEY CO., LTD (ODD)"
    text = re.sub(r"\s*\(A/C\b.*$", "", text)  # "(A/C Name: ...)" is the account holder, not the shop
    text = re.sub(r"^Ref Code\s+\S+\s*", "", text)
    text = re.sub(r"\s+", " ", text.replace("+", " ")).strip()  # the bank cuts long names and marks it with "+"
    if text:
        return text
    return f"{row.kind} ({row.channel})" if row.channel else row.kind


def _k_is_own(row: _Row, holder: str, payee: str) -> bool:
    squeezed = re.sub(r"\s+", "", row.details.lower())
    if "truemoney" in squeezed and "truemoneyshop" not in squeezed:
        return True  # a top-up of the TrueMoney wallet, counted in the wallet's own statement (a "TrueMoney Shop" is a real shop)
    if re.match(r"^(?:from|to)\s", row.details, re.IGNORECASE):
        name = _name_key(payee)
        return len(name) >= 8 and holder.startswith(name)
    return False


def _read_kplus(pdf) -> list[list[str]]:
    first_text = pdf.pages[0].extract_text() or ""
    account = re.search(r"Account Number\s+([\d-]+)", first_text)
    holder_match = re.search(r"Account\s*(.+?)\s+Reference Code", first_text)
    last4 = _last4(account.group(1) if account else "")
    holder = _name_key(holder_match.group(1)) if holder_match else ""

    previous: int | None = None
    table: list[list[str]] = []
    seen: dict[str, int] = {}
    out_total = in_total = out_count = in_count = 0
    for row in _k_rows(pdf):
        if row.kind.lower().startswith(_K_BEGIN):
            if row.balance is None or (previous is not None and row.balance != previous):
                raise StatementError(f"The balances do not carry over at the top of page {row.page}. Not imported.")
            previous = row.balance
            continue
        where = f"{row.when.isoformat()} {row.time} (page {row.page})"
        if previous is None or row.balance is None:
            raise StatementError(f"The row on {where} has no balance. Not imported.")
        change = row.balance - previous
        if abs(change) != (row.amount or 0):
            raise StatementError(f"The row on {where} does not add up with its balance. Not imported.")
        previous = row.balance
        if change == 0:
            continue  # "Open Account" and similar rows that move no money
        payee = _k_payee(row)
        own = _k_is_own(row, holder, payee)
        reference = _unique(f"KPLUS{last4}{row.when:%Y%m%d}{row.time.replace(':', '')}{row.balance}", seen)
        if change < 0:
            out_total, out_count = out_total - change, out_count + 1
        else:
            in_total, in_count = in_total + change, in_count + 1
        withdrawal, deposit = ("", "") if own else (_money(-change), "") if change < 0 else ("", _money(change))
        refund = change > 0 and row.kind.lower().startswith(_K_REFUNDS)
        table.append(
            [row.when.isoformat(), row.time, row.kind, payee, withdrawal, deposit, _money(row.balance), reference,
             OWN_TRANSFER if own else f"{REFUND_OF}Debit Card Spending" if refund else ""]
        )  # fmt: skip

    totals = re.search(
        r"Total Withdrawal\s+(\d+)\s+Items\s+([\d,]+\.\d{2}).*?Total Deposit\s+(\d+)\s+Items\s+([\d,]+\.\d{2})",
        first_text,
        re.DOTALL,
    )
    if totals:
        printed = (int(totals.group(1)), parse_amount(totals.group(2)), int(totals.group(3)), parse_amount(totals.group(4)))
        if printed != (out_count, out_total, in_count, in_total):
            raise StatementError("The rows do not match the totals printed on the statement. Not imported.")
    return table


# ---- TrueMoney ----------------------------------------------------------------------------------

_T_DATE = re.compile(r"^\d{2}/\d{2}/\d{4}$")
_T_OWN_SOURCES = ("debit_kbank", "kbankimobiledd")  # money moved in from the owner's own KBank account


def _t_rows(pdf) -> list[_Row]:
    rows: list[_Row] = []
    for number, page in enumerate(pdf.pages, start=1):
        current: _Row | None = None
        last_top = 0.0
        for line in _lines(page):
            first = line[0]
            top = min(w["top"] for w in line)
            if first["x0"] < 80 and _T_DATE.match(first["text"]):
                day, month, year = (int(p) for p in first["text"].split("/"))
                try:
                    when = date(year, month, day)
                except ValueError:
                    raise StatementError(f"A date on page {number} could not be read.") from None
                current = _Row(page=number, when=when, parts={"kind": [], "details": []})
                rows.append(current)
                for w in line[1:]:
                    _t_place(current, w)
            elif current is not None and first["x0"] >= 297 and top - last_top <= LINE_GAP:
                for w in line:
                    _t_place(current, w)
            else:
                current = None
            last_top = top
    for row in rows:
        row.kind = " ".join(row.parts["kind"])
        row.details = " ".join(row.parts["details"])
    return rows


def _t_place(row: _Row, word: dict) -> None:
    text, x0, x1 = word["text"], word["x0"], word["x1"]
    if _TIME.match(text) and x0 < 125:
        row.time = text
    elif x0 >= 297 and x1 < 470:
        row.parts["details"].append(text)
    elif _MONEY.match(text) and x1 <= 297:
        row.amount = parse_amount(text)
    elif _MONEY.match(text) and 470 < x1 <= 530:
        row.before = parse_amount(text)
    elif _MONEY.match(text) and x1 > 530:
        row.balance = parse_amount(text)
    elif 125 <= x0 < 200:
        row.parts["kind"].append(text)


def _read_truemoney(pdf) -> list[list[str]]:
    first_text = pdf.pages[0].extract_text() or ""
    account = re.search(r"เลขที่บัญชี\s+(\d+)", first_text)
    last4 = _last4(account.group(1) if account else "")

    previous: int | None = None
    table: list[list[str]] = []
    seen: dict[str, int] = {}
    for row in _t_rows(pdf):
        where = f"{row.when.isoformat()} {row.time} (page {row.page})"
        if row.amount is None or row.before is None or row.balance is None:
            raise StatementError(f"The row on {where} could not be read completely. Not imported.")
        if row.before + row.amount != row.balance:
            raise StatementError(f"The row on {where} does not add up with its balance. Not imported.")
        if previous is not None and row.before != previous:
            raise StatementError(f"The balances do not carry over at the row on {where}. Not imported.")
        previous = row.balance
        own = row.amount > 0 and row.details.lower().startswith(_T_OWN_SOURCES)
        reference = _unique(f"TMN{last4}{row.when:%Y%m%d}{row.time.replace(':', '')}{row.balance}", seen)
        withdrawal, deposit = ("", "") if own else (_money(-row.amount), "") if row.amount < 0 else ("", _money(row.amount))
        table.append(
            [row.when.isoformat(), row.time, row.kind, row.details, withdrawal, deposit, _money(row.balance), reference,
             OWN_TRANSFER if own else ""]
        )  # fmt: skip
    return table


# ---- entry point --------------------------------------------------------------------------------


def read_pdf(data: bytes, password: str = "") -> list[list[str]]:
    """The statement as a table (HEADERS first). The password is used here and never stored."""
    with _open(data, password) as pdf:
        if not pdf.pages or len(pdf.pages) > MAX_PAGES:
            raise StatementError(f"The PDF must have between 1 and {MAX_PAGES} pages.")
        text = pdf.pages[0].extract_text() or ""
        if "Statement of Account" in text and "เงินเข้า" in text:
            table = _read_truemoney(pdf)
        elif "Outstanding Balance" in text and "Descriptions" in text:
            table = _read_kplus(pdf)
        else:
            raise StatementError("This PDF is not a K PLUS or TrueMoney statement.")
    if not table:
        raise StatementError("The statement has no transactions.")
    if len(table) > MAX_ROWS:
        raise StatementError(f"The file has more than {MAX_ROWS} rows. Split it by month and import each part.")
    return [HEADERS, *table]
