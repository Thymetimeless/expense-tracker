"""Three rides of the same price on three days are three payments, not one payment seen three times."""

from datetime import date, datetime, timezone

import pytest

from app import db, dedupe, entries, ingest, kbank, mail
from tests.test_card_check import FakeMail, NoReader, never_sweep_on_intake  # noqa: F401 (fixture)
from tests.test_mail import make_raw

TODAY = date(2026, 12, 14)


@pytest.fixture
def conn(db_file):
    connection = db.connect(db_file)
    connection.execute("INSERT INTO mail_accounts (user_id, address, created_at) VALUES (1, 'a@example.com', 'x')")
    connection.commit()
    yield connection
    connection.close()


_n = [100]


def line_on(conn, day, hhmm, balance):
    """A KBank Live message for a 26.00 payment on `day` December 2026 at `hhmm`."""
    _n[0] += 1
    text = (
        f"11:03 PM รายการโอน/ถอน {day} ธ.ค. 69 {hhmm} น. จากบัญชี xxx-x-x3456-x "
        f"จำนวนเงิน -26.00 บาท ยอดเงินคงเหลือ {balance} บาท"
    )
    return ingest.process_notification(
        conn, NoReader(), user_id=1, package=kbank.LINE_PACKAGE, title="KBank Live", text=text,
        posted_at=datetime.now(timezone.utc), key=f"d{_n[0]}", today=TODAY,
    )  # fmt: skip


def receipt_mail(conn, day, fields):
    """A Grab e-receipt; the body names the day so the three mails are not the same text."""
    _n[0] += 1
    parsed = mail.parse_message(make_raw(subject="Your Grab E-Receipt", body=f"Total 26.00 THB, ride of {day} Dec", sender="Grab <no-reply@grab.com>"))
    return ingest.process_message(
        conn, FakeMail(**fields), user_id=1, account_id=1, external_id=f"1:{_n[0]}", parsed=parsed, today=TODAY,
    )  # fmt: skip


def rows(conn):
    return conn.execute("SELECT * FROM entries ORDER BY occurred_on").fetchall()


RIDES = [(12, "12:30", "1,000.00"), (13, "12:20", "974.00"), (14, "09:08", "948.00")]


def test_three_rides_on_three_days_are_three_unflagged_entries(conn):
    for day, hhmm, balance in RIDES:
        assert line_on(conn, day, hhmm, balance) == "created"
    got = rows(conn)
    assert len(got) == 3
    assert [r["dedupe_flag"] for r in got] == ["none", "none", "none"]


def test_each_receipt_mail_joins_its_own_days_entry(conn):
    for day, hhmm, balance in RIDES:
        line_on(conn, day, hhmm, balance)
    for day, mail_time in ((12, "12:48"), (13, "12:35"), (14, "09:25")):  # 18, 15 and 17 minutes after the LINE time
        assert receipt_mail(conn, day, {
            "amount": "26.00", "occurred_on": f"2026-12-{day}", "occurred_time": mail_time, "counterparty": "Grab",
            "description": "Saver Bike ride", "transaction_ref": f"A-RIDE{day}XYZ",
        }) == "matched"  # fmt: skip
    got = rows(conn)
    assert len(got) == 3
    for row in got:
        assert row["counterparty"] == "Grab" and row["dedupe_flag"] == "none"
        assert conn.execute("SELECT COUNT(*) FROM entry_sources WHERE entry_id = ?", (row["id"],)).fetchone()[0] == 2


def test_a_time_far_apart_is_a_different_payment_in_classify(conn):
    entries.add_entry(conn, 1, direction="expense", amount_minor=2600, occurred_on=date(2026, 12, 13))
    conn.execute("UPDATE entries SET occurred_time = '12:20'")
    conn.commit()
    far = dedupe.classify(conn, 1, dedupe.Candidate("expense", 2600, date(2026, 12, 14), occurred_time="09:08"))
    assert (far.action, far.possible_duplicate) == ("create", False)
    near = dedupe.classify(conn, 1, dedupe.Candidate("expense", 2600, date(2026, 12, 13), occurred_time="12:35"))
    assert near.action == "review" or near.possible_duplicate  # 15 minutes apart: still might be the same payment
    unknown = dedupe.classify(conn, 1, dedupe.Candidate("expense", 2600, date(2026, 12, 14)))  # no time: old behaviour
    assert unknown.action == "review" or unknown.possible_duplicate


def test_migration_clears_only_stale_flags(conn):
    def pending(day, hhmm, flag="possible_duplicate"):
        entry_id = entries.add_entry(conn, 1, direction="expense", amount_minor=2600, occurred_on=date(2026, 12, day), status="pending_review", dedupe_flag=flag)
        conn.execute("UPDATE entries SET occurred_time = ? WHERE id = ?", (hhmm, entry_id))
        return entry_id

    stale_a, stale_b = pending(12, "12:30"), pending(13, "12:20")  # a day apart, times far apart
    real_a, real_b = pending(10, "09:00"), pending(10, "09:05")  # the same morning, five minutes apart
    no_time = pending(8, None)
    other_no_time = pending(8, None)
    conn.commit()
    db._migration_clear_stale_duplicate_flags(conn)
    flag = lambda i: conn.execute("SELECT dedupe_flag FROM entries WHERE id = ?", (i,)).fetchone()[0]  # noqa: E731
    assert (flag(stale_a), flag(stale_b)) == ("none", "none")
    assert (flag(real_a), flag(real_b)) == ("possible_duplicate", "possible_duplicate")
    assert (flag(no_time), flag(other_no_time)) == ("possible_duplicate", "possible_duplicate")
