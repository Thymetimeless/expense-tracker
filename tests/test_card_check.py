"""One entry per K PLUS movement, whichever source arrives first and however late it is."""

from datetime import date, datetime, timedelta, timezone

import pytest

from app import config, db, ingest, kbank, mail
from tests.test_mail import make_raw

TODAY = date(2026, 12, 14)
BANK = "kasikornbank.com"


class NoReader:
    """The bank's own texts must never reach the reader."""

    def extract_text(self, *args, **kwargs):
        raise AssertionError("the reader was called for a bank text")


class FakeMail:
    def __init__(self, **fields):
        self.fields = {
            "is_financial_record": True, "direction": "expense", "occurred_on": "2026-12-14", "occurred_time": None,
            "amount": "25.00", "counterparty": None, "description": None, "transaction_ref": None,
            "needs_review": False, "reason": "x",
        } | fields  # fmt: skip

    def extract_text(self, *args, **kwargs):
        return dict(self.fields)


@pytest.fixture(autouse=True)
def never_sweep_on_intake(monkeypatch):
    """Intake also sweeps with the real clock; these tests use fixed 2026 dates, so keep that sweep out of the way."""
    monkeypatch.setenv("EXPENSE_CARD_HOLD_HOURS", "1000000")


def sweep(conn, now):
    return kbank.settle_waiting(conn, now, hold_hours=12)


@pytest.fixture
def conn(db_file):
    connection = db.connect(db_file)
    connection.execute("INSERT INTO mail_accounts (user_id, address, created_at) VALUES (1, 'a@example.com', 'x')")
    connection.commit()
    yield connection
    connection.close()


_n = [0]


LINE_SAMPLE = (
    "11:03 PM ‌ รายการโอน/ถอน 14 ธ.ค. 69 20:51 น. จากบัญชี xxx-x-x3456-x "
    "จำนวนเงิน -25.00 บาท ยอดเงินคงเหลือ 1,185.14 บาท"
)


def kplus(conn, amount="25.00", when="8:51 PM", title="Transfer/Withdrawal", day="14 Dec 26"):
    _n[0] += 1
    return ingest.process_notification(
        conn, NoReader(), user_id=1, package=kbank.KPLUS_PACKAGE, title=title,
        text=f"Account No. xxx-x-x3456-x Amount {amount} Baht Date {day} {when}",
        posted_at=datetime.now(timezone.utc), key=f"k{_n[0]}", today=TODAY,
    )  # fmt: skip


def line(conn, amount="-25.00", balance="1,185.14", hhmm="20:51", kind="รายการโอน/ถอน"):
    _n[0] += 1
    where = "เข้าบัญชี" if kind == "รายการเงินเข้า" else "จากบัญชี"
    text = f"11:03 PM {kind} 14 ธ.ค. 69 {hhmm} น. {where} xxx-x-x3456-x จำนวนเงิน {amount} บาท ยอดเงินคงเหลือ {balance} บาท"
    return ingest.process_notification(
        conn, NoReader(), user_id=1, package=kbank.LINE_PACKAGE, title="KBank Live", text=text,
        posted_at=datetime.now(timezone.utc), key=f"l{_n[0]}", today=TODAY,
    )  # fmt: skip


def mail_in(conn, sender, fields, hour=20, minute=40):
    _n[0] += 1
    when = f"Mon, 14 Dec 2026 {hour:02d}:{minute:02d}:00 +0700"
    subject = "Result of QR Payment (Success)" if BANK in sender else "Your receipt"  # the bank's own receipts are titled like this
    parsed = mail.parse_message(make_raw(subject=subject, body="Total 25.00 THB", sender=sender, date=when))
    return ingest.process_message(
        conn, FakeMail(**fields), user_id=1, account_id=1, external_id=f"1:{_n[0]}", parsed=parsed, today=TODAY,
    )  # fmt: skip


def entries_of(conn):
    return conn.execute("SELECT * FROM entries ORDER BY created_at, rowid").fetchall()


def sources_of(conn, entry_id):
    return conn.execute("SELECT COUNT(*) FROM entry_sources WHERE entry_id = ?", (entry_id,)).fetchone()[0]


def at(hour, minute=0):
    return datetime(2026, 12, 14, hour, minute, tzinfo=config.TZ)


def test_a_notification_makes_a_waiting_entry_without_the_reader(conn):
    assert kplus(conn) == "created"
    (row,) = entries_of(conn)
    assert (row["direction"], row["amount_minor"], row["occurred_on"], row["occurred_time"]) == ("expense", 2500, "2026-12-14", "20:51")
    assert (row["card_check"], row["status"], row["note"]) == ("waiting", "pending_review", None)


def test_a_late_notification_uses_the_time_in_its_text(conn):
    kplus(conn, when="3:17 AM", title="Deposit", day="15 Dec 26", amount="41.00")  # posted now, happened on the 11th
    (row,) = entries_of(conn)
    assert (row["occurred_on"], row["occurred_time"], row["card_check"]) == ("2026-12-15", "03:17", "transfer")


def test_line_after_the_notification_joins_the_same_entry(conn):
    kplus(conn)
    assert line(conn) == "matched"
    (row,) = entries_of(conn)
    assert sources_of(conn, row["id"]) == 2


def test_line_first_then_the_notification_joins_it_too(conn):
    assert line(conn) == "created"
    assert kplus(conn) == "matched"
    (row,) = entries_of(conn)
    assert (row["card_check"], row["txn_ref"], sources_of(conn, row["id"])) == ("waiting", "KPLUS3456202612142051118514", 2)


def test_two_equal_payments_in_one_minute_stay_two_entries(conn):
    kplus(conn), kplus(conn)
    assert len(entries_of(conn)) == 2
    assert line(conn, balance="1,185.14") == "matched" and line(conn, balance="1,160.14") == "matched"
    first, second = entries_of(conn)
    assert sources_of(conn, first["id"]) == 2 and sources_of(conn, second["id"]) == 2


def test_a_different_minute_or_amount_is_a_different_movement(conn):
    kplus(conn)
    assert kplus(conn, when="8:55 PM") == "created"
    assert kplus(conn, amount="26.00") == "created"
    assert len(entries_of(conn)) == 3


def test_a_bank_mail_proves_it_was_not_a_card_payment(conn):
    kplus(conn)
    assert mail_in(conn, f"K PLUS <noreply@{BANK}>", {"occurred_time": "20:51", "counterparty": "Mae Somchai", "transaction_ref": "A1B2C3D4"}) == "matched"
    (row,) = entries_of(conn)
    assert (row["card_check"], row["counterparty"], row["txn_ref"]) == ("transfer", "Mae Somchai", "A1B2C3D4")
    assert sweep(conn, at(23)) == 0 and sweep(conn, at(20, 51) + timedelta(days=2)) == 0


def test_a_bank_mail_first_then_the_notification_keeps_it_a_transfer(conn):
    assert mail_in(conn, f"K PLUS <noreply@{BANK}>", {"occurred_time": "20:51", "counterparty": "Mae Somchai"}) == "created"
    assert kplus(conn) == "matched"
    (row,) = entries_of(conn)
    assert (row["card_check"], row["counterparty"], sources_of(conn, row["id"])) == ("transfer", "Mae Somchai", 2)


def test_without_a_bank_mail_the_expense_becomes_a_card_payment_after_the_wait(conn):
    kplus(conn)
    assert sweep(conn, at(20, 51) + timedelta(hours=11, minutes=59)) == 0
    assert sweep(conn, at(20, 51) + timedelta(hours=12)) == 1
    (row,) = entries_of(conn)
    assert (row["card_check"], row["note"]) == ("card", "Card payment")


def test_the_wait_counts_from_the_transaction_not_from_arrival(conn):
    kplus(conn, when="8:51 AM")  # arrives "now" in the test but happened 12 h before the sweep time below
    assert sweep(conn, at(20, 51)) == 1


def test_a_bank_mail_that_comes_after_the_label_removes_it(conn):
    kplus(conn)
    sweep(conn, at(20, 51) + timedelta(hours=13))
    mail_in(conn, f"K PLUS <noreply@{BANK}>", {"occurred_time": "20:51"}, hour=9)
    (row,) = entries_of(conn)
    assert (row["card_check"], row["note"]) == ("transfer", None)


def test_income_is_never_a_card_payment(conn):
    kplus(conn, title="Deposit", amount="500.00", when="8:37 PM")
    assert sweep(conn, at(20, 37) + timedelta(days=3)) == 0
    assert entries_of(conn)[0]["card_check"] == "transfer"


def test_a_shop_receipt_merges_into_the_card_payment(conn):
    kplus(conn, amount="89.00")
    assert mail_in(conn, "Grab <receipts@grab.com>", {"amount": "89.00", "occurred_time": "20:40", "counterparty": "Grab", "description": "Bike ride"}, hour=20, minute=45) == "matched"
    sweep(conn, at(20, 51) + timedelta(hours=13))
    (row,) = entries_of(conn)
    assert (row["counterparty"], row["card_check"], row["note"]) == ("Grab", "card", "Card payment - Bike ride")


def test_a_shop_receipt_first_then_the_notification_still_merges(conn):
    assert mail_in(conn, "Grab <receipts@grab.com>", {"amount": "89.00", "occurred_time": "20:40", "counterparty": "Grab"}) == "created"
    assert kplus(conn, amount="89.00") == "matched"
    (row,) = entries_of(conn)
    assert (row["counterparty"], row["card_check"], row["occurred_time"]) == ("Grab", "waiting", "20:51")


def test_a_shop_receipt_far_from_the_bank_time_is_its_own_entry(conn):
    kplus(conn, amount="89.00")
    assert mail_in(conn, "Grab <receipts@grab.com>", {"amount": "89.00", "occurred_time": "18:00"}, hour=18) == "created"
    assert len(entries_of(conn)) == 2


def test_entries_without_a_time_are_never_matched(conn):
    from app import entries

    entries.add_entry(conn, 1, direction="expense", amount_minor=2500, occurred_on=date(2026, 12, 14))
    conn.commit()
    assert kplus(conn) == "created"
    assert len(entries_of(conn)) == 2


def test_another_users_entry_is_not_touched(conn):
    kplus(conn)
    assert ingest.process_notification(
        conn, NoReader(), user_id=2, package=kbank.KPLUS_PACKAGE, title="Transfer/Withdrawal",
        text="Account No. xxx-x-x3456-x Amount 25.00 Baht Date 14 Dec 26 8:51 PM",
        posted_at=datetime.now(timezone.utc), key="other", today=TODAY,
    ) == "created"  # fmt: skip


def test_the_same_notification_posted_twice_is_seen(conn):
    kwargs = dict(
        user_id=1, package=kbank.KPLUS_PACKAGE, title="Deposit",
        text="Account No. xxx-x-x3456-x Amount 9.00 Baht Date 14 Dec 26 8:51 PM",
        posted_at=datetime.now(timezone.utc), key="same", today=TODAY,
    )  # fmt: skip
    assert ingest.process_notification(conn, NoReader(), **kwargs) == "created"
    assert ingest.process_notification(conn, NoReader(), **kwargs) == "seen"


# ---- through the HTTP endpoint (what the phone and the LINE poller call) ----------------------------


def _client(db_file, **kwargs):
    from fastapi.testclient import TestClient

    from app.main import create_app
    from tests.conftest import login

    client = TestClient(create_app(db_file, **kwargs))
    client.__enter__()
    assert login(client).status_code == 303
    return client


def test_line_posts_work_without_the_reader_and_without_an_allow_list_entry(db_file):
    client = _client(db_file)  # no extractor: receipt reading is off
    body = {
        "package": kbank.LINE_PACKAGE, "title": "KBank Live", "key": "KPLUS3456202612142051118514",
        "text": "11:03 PM รายการโอน/ถอน 14 ธ.ค. 69 20:51 น. จากบัญชี xxx-x-x3456-x จำนวนเงิน -25.00 บาท ยอดเงินคงเหลือ 1,185.14 บาท",
    }  # fmt: skip
    assert client.post("/api/notifications", json=body).status_code == 202
    conn = db.connect(db_file)
    row = conn.execute("SELECT amount_minor, occurred_time, card_check FROM entries").fetchone()
    conn.close()
    assert (row["amount_minor"], row["occurred_time"], row["card_check"]) == (2500, "20:51", "waiting")


def test_kplus_notifications_still_need_the_allow_list_but_not_the_reader(db_file):
    client = _client(db_file)
    body = {
        "package": kbank.KPLUS_PACKAGE, "title": "Deposit", "key": "k-1",
        "text": "Account No. xxx-x-x3456-x Amount 41.00 Baht Date 15 Dec 26 3:17 AM",
    }  # fmt: skip
    assert client.post("/api/notifications", json=body).json()["status"] == "ignored"
    from app import notify

    conn = db.connect(db_file)
    notify.add_app(conn, 1, kbank.KPLUS_PACKAGE)
    conn.close()
    assert client.post("/api/notifications", json=body).status_code == 202


# ---- account map, seconds in mail times, failure mails -------------------------------------------------


def test_the_account_map_gives_line_and_the_statement_one_reference(monkeypatch, conn):
    from app import dedupe

    monkeypatch.setenv("EXPENSE_KBANK_ACCOUNTS", "0011234567, 9988776655")  # invented: shown 3456 -> statement 4567
    assert kbank.parse_line(LINE_SAMPLE).reference == "KPLUS4567202612142051118514"
    assert kbank.parse_notification("Deposit", "Account No. xxx-x-x3456-x Amount 5.00 Baht Date 14 Dec 26 8:51 PM").account == "4567"
    assert line(conn) == "created"
    verdict = dedupe.classify(  # what a later statement import asks about the same row
        conn, 1, dedupe.Candidate("expense", 2500, date(2026, 12, 14), txn_ref=dedupe.normalize_txn_ref("KPLUS4567202612142051118514"))
    )  # fmt: skip
    assert verdict.action == "duplicate"


def test_an_unknown_account_keeps_the_digits_it_shows(monkeypatch):
    monkeypatch.setenv("EXPENSE_KBANK_ACCOUNTS", "9988776655")
    assert kbank.parse_line(LINE_SAMPLE).account == "3456"


def test_a_bank_mail_time_with_seconds_is_kept_to_the_minute(conn):
    assert kplus(conn) == "created"
    assert mail_in(conn, f"K PLUS <KPLUS@{BANK}>", {"occurred_time": "20:51:06"}) == "matched"
    (row,) = entries_of(conn)
    assert (row["card_check"], sources_of(conn, row["id"])) == ("transfer", 2)


def test_a_failed_bank_payment_mail_never_reaches_the_reader_or_an_entry(conn):
    parsed = mail.parse_message(
        make_raw(subject="Result of QR Payment (Failure)", body="Amount (THB): 100.00 payment request has failed",
                 sender=f"K PLUS <KPLUS@{BANK}>")
    )  # fmt: skip
    assert ingest.process_message(conn, NoReader(), user_id=1, account_id=1, external_id="1:fail", parsed=parsed, today=TODAY) == "ignored"
    assert entries_of(conn) == []


class FakeSlip(FakeMail):
    def extract(self, image, media_type, today):
        return dict(self.fields)


def slip(conn, **fields):
    _n[0] += 1
    reader = FakeSlip(**({"occurred_time": "20:51"} | fields))
    return ingest.process_photo(
        conn, reader, user_id=1, image=f"slip-{_n[0]}".encode(), album="K PLUS", taken_at=datetime.now(timezone.utc), today=TODAY,
    )


def test_a_slip_proves_it_was_a_transfer_and_removes_the_card_label(conn):
    kplus(conn)
    assert slip(conn) == "matched"
    (row,) = entries_of(conn)
    assert (row["card_check"], row["note"]) == ("transfer", None)
    sweep(conn, at(20, 51) + timedelta(hours=13))
    assert entries_of(conn)[0]["card_check"] == "transfer"  # the wait never turns it into a card payment


def test_a_slip_first_then_the_notification_is_a_transfer_too(conn):
    assert slip(conn) == "created"
    assert kplus(conn) == "matched"
    (row,) = entries_of(conn)
    assert row["card_check"] == "transfer"


def test_an_entry_that_was_already_a_card_payment_loses_the_label_when_a_slip_arrives(conn):
    kplus(conn)
    sweep(conn, at(20, 51) + timedelta(hours=13))
    assert entries_of(conn)[0]["card_check"] == "card"
    assert slip(conn) == "matched"
    (row,) = entries_of(conn)
    assert (row["card_check"], row["note"]) == ("transfer", None)


def test_the_migration_fixes_entries_that_already_have_a_slip_and_a_card_label(conn):
    kplus(conn)
    sweep(conn, at(20, 51) + timedelta(hours=13))
    conn.execute("UPDATE entries SET note = 'Card payment - Lunch'")
    conn.execute("INSERT INTO source_items (id, user_id, source_type, external_id, received_at, created_at, prefilter_result, decision) "
                 "VALUES ('p1', 1, 'photo', 'h1', 'x', 'x', 'passed', 'matched')")  # fmt: skip
    conn.execute("INSERT INTO entry_sources (entry_id, source_item_id, link_kind, linked_at) SELECT id, 'p1', 'matched', 'x' FROM entries")
    conn.commit()
    db._migration_slip_means_transfer(conn)
    (row,) = entries_of(conn)
    assert (row["card_check"], row["note"]) == ("transfer", "Lunch")


def test_a_receipt_description_with_the_route_is_added_after_the_card_label(conn):
    kplus(conn, amount="89.00")
    sweep(conn, at(20, 51) + timedelta(hours=13))
    route = "Saver Bike ride: Home Apartment to Faculty Of Engineering"
    assert mail_in(conn, "Grab <receipts@grab.com>", {"amount": "89.00", "occurred_time": "20:45", "counterparty": "Grab", "description": route}) == "matched"
    (row,) = entries_of(conn)
    assert (row["counterparty"], row["card_check"], row["note"]) == ("Grab", "card", f"Card payment - {route}")


def test_a_long_route_description_survives_the_cleaning():
    from datetime import date as d

    from app import extract

    route = "Saver Bike ride: " + "P. S. House Apartment" + " to " + "7-Eleven Booth - Faculty Of Engineering Chulalongkorn University"
    assert len(route) > 100
    found = extract.validate_extraction({"is_financial_record": True, "direction": "expense", "occurred_on": "2026-11-09", "amount": "26.00",
                                         "counterparty": "Grab", "description": route, "needs_review": False, "reason": "x"}, d(2026, 11, 13))  # fmt: skip
    assert found.description == route


def test_the_payment_printed_on_a_receipt_is_kept_and_joins_a_bank_entry(conn):
    line(conn, amount="-26.00", balance="1,234.00")
    route = "Saver Bike: Home to School"
    assert mail_in(conn, "Grab <receipts@grab.com>", {"amount": "26.00", "occurred_time": "20:45", "counterparty": "Grab",
                                                      "description": route, "payment": "cash"}) == "matched"  # fmt: skip
    (row,) = entries_of(conn)
    assert (row["payment"], row["note"]) == ("cash", route)


def test_a_receipt_alone_keeps_its_payment_and_unknown_values_are_dropped(conn):
    assert mail_in(conn, "Grab <receipts@grab.com>", {"amount": "27.00", "counterparty": "Grab", "payment": "card"}) == "created"
    assert [r["payment"] for r in entries_of(conn)] == ["card"]
    from app import extract

    odd = extract.validate_extraction({"is_financial_record": True, "direction": "expense", "occurred_on": "2026-12-14", "amount": "1.00",
                                       "payment": "bitcoin", "needs_review": False, "reason": "x"}, TODAY)  # fmt: skip
    assert odd.payment is None


# ---- which account, statement rows merged into existing entries -----------------------------------------


def test_bank_texts_record_the_account_and_its_name(monkeypatch, conn):
    from app.api import account_name

    monkeypatch.setenv("EXPENSE_KBANK_ACCOUNTS", "0011234567=Main, 9988776655")  # invented numbers
    assert config.kbank_accounts() == {"3456": "4567", "7665": "6655"}  # a name does not change the digits
    assert line(conn) == "created"
    (row,) = entries_of(conn)
    assert row["account"] == "4567"
    assert (account_name("4567"), account_name("6655")) == ("Main", "...6655")


def _statement(conn, *rows):
    from app import imports, statement

    batch = imports.get_batch(conn, 1, imports.create_batch(conn, 1, "stm.pdf", [["x"]]))
    parsed = statement.ParseResult(rows=[
        statement.ParsedRow(line=i, occurred_on=date(2026, 12, 14), direction="expense", amount_minor=amount,
                            description=payee, ref=ref)
        for i, (amount, payee, ref) in enumerate(rows)
    ])  # fmt: skip
    return imports.run_import(conn, 1, batch, statement.Mapping(), TODAY, parsed=parsed)


def test_a_statement_row_joins_the_entry_line_or_the_notification_made(monkeypatch, conn):
    monkeypatch.setenv("EXPENSE_KBANK_ACCOUNTS", "0011234567")
    assert line(conn) == "created"  # 20:51, balance 1,185.14: the same reference the statement prints
    assert kplus(conn, amount="40.00", when="9:10 PM") == "created"  # a notification has no reference
    result = _statement(
        conn,
        (2500, "Shop A", "KPLUS4567202612142051118514"),
        (4000, "Shop B", "KPLUS4567202612142112100000"),  # 2 minutes after the notification's time
        (4000, "Shop C", "KPLUS4567202612141500105000"),  # same amount hours earlier: another payment
    )
    assert (result["duplicates"], result["merged"], result["created"], result["flagged"]) == (1, 1, 1, 0)
    rows = {r["amount_minor"]: r for r in entries_of(conn) if r["import_batch_id"] is None}
    assert (rows[2500]["counterparty"], rows[2500]["account"]) == ("Shop A", "4567")
    assert (rows[4000]["counterparty"], rows[4000]["account"]) == ("Shop B", "4567")
    assert len(entries_of(conn)) == 3


def test_a_statement_row_never_adds_a_movement_whose_amount_the_owner_changed(monkeypatch, conn):
    monkeypatch.setenv("EXPENSE_KBANK_ACCOUNTS", "0011234567")
    assert line(conn) == "created"
    conn.execute("UPDATE entries SET amount_minor = 1250")  # the owner split a shared bill
    conn.commit()
    result = _statement(conn, (2500, "Shop A", "KPLUS4567202612142051118514"))
    assert (result["duplicates"], result["created"]) == (1, 0)
    assert result["amount_differs"] == ["2026-12-14 20:51: statement 25.00, entry 12.50"]
    (row,) = entries_of(conn)
    assert (row["amount_minor"], row["counterparty"]) == (1250, "Shop A")


def test_a_statement_row_joins_a_lone_entry_without_a_time_on_its_day(conn):
    from app import entries

    lone = entries.add_entry(conn, 1, direction="expense", amount_minor=20000, occurred_on=date(2026, 12, 14), counterparty="Tickets")
    conn.commit()
    result = _statement(conn, (20000, "TICKET SHOP", "KPLUS4567202612141248100000"))
    assert (result["merged"], result["created"]) == (1, 0)
    row = conn.execute("SELECT * FROM entries WHERE id = ?", (lone,)).fetchone()
    assert (row["counterparty"], row["occurred_time"], row["account"]) == ("Tickets", "12:48", "4567")
    # Two such entries on that day: nothing to choose between, so the row is added and flagged instead.
    entries.add_entry(conn, 1, direction="expense", amount_minor=5000, occurred_on=date(2026, 12, 14))
    entries.add_entry(conn, 1, direction="expense", amount_minor=5000, occurred_on=date(2026, 12, 14))
    conn.commit()
    assert _statement(conn, (5000, "X", "KPLUS4567202612141300100000"))["flagged"] == 1


def test_own_transfers_pair_and_truemoney_counts_at_the_top_up(conn):
    from app import imports, statement

    batch = imports.get_batch(conn, 1, imports.create_batch(conn, 1, "two.pdf", [["x"]]))
    day = date(2026, 12, 14)
    parsed = statement.ParseResult(rows=[
        statement.ParsedRow(1, day, "expense", 30000, "Me", "KPLUS4567202612141000100000", own_transfer=True),
        statement.ParsedRow(2, day, "income", 30000, "Me", "KPLUS6655202612141000050000", own_transfer=True),
        statement.ParsedRow(3, day, "expense", 21500, "TRUE MONEY", "KPLUS4567202612141738070000"),  # the top-up
        statement.ParsedRow(4, day, "income", 21500, "debit_kbank", "TMN2815202612141738050000", own_transfer=True),
        statement.ParsedRow(5, day, "expense", 21500, "7-Eleven", "TMN2815202612141740030000"),
    ])  # fmt: skip
    assert imports.run_import(conn, 1, batch, statement.Mapping(), TODAY, parsed=parsed)["created"] == 5
    rows = {(r["counterparty"], r["direction"]): r for r in entries_of(conn)}
    assert rows[("Me", "expense")]["offset_with"] == rows[("Me", "income")]["id"]  # CU -> K-eSavings, paired
    assert rows[("7-Eleven", "expense")]["account"] == "TrueMoney"
    conn.execute("UPDATE entries SET status = 'confirmed'")
    conn.commit()
    totals = conn.execute(
        f"SELECT direction, SUM(amount_minor) FROM entries WHERE status = 'confirmed' AND {entries_not_offset()} GROUP BY 1"
    ).fetchall()
    assert [tuple(t) for t in totals] == [("expense", 21500)]  # only the top-up counts


def test_a_truemoney_payment_notification_belongs_to_the_wallet(conn):
    assert ingest.process_notification(
        conn, NoReader(), user_id=1, package="th.co.truemoney.wallet", title="Payment successful",
        text="You paid ฿ 19.00 to 7-Eleven. Your balance is ฿ 111.75", posted_at=datetime.now(timezone.utc), key="t1",
        today=TODAY,
    ) == "created"  # fmt: skip
    (row,) = entries_of(conn)
    assert (row["account"], row["amount_minor"]) == ("TrueMoney", 1900)


def entries_not_offset():
    from app import entries

    return entries.NOT_OFFSET
