import itertools
import json
from collections import Counter
from datetime import date

import pytest

from app import db, extract, mail
from scripts import poll_mail
from tests.test_ingest import GOOD, FakeText
from tests.test_mail import FakeIMAP, make_raw

TODAY = date(2026, 11, 8)
SPEC = {"username": "alice", "address": "a@example.com", "app_password": "secret"}


@pytest.fixture
def conn(db_file):
    connection = db.connect(db_file)
    yield connection
    connection.close()


_payment_numbers = itertools.count(1)


class Varied(FakeText):
    """Every call returns a different payment, so receipts are not duplicates of each other."""

    def extract_text(self, text, channel, meta, today):
        self.texts.append((text, channel, dict(meta)))
        n = next(_payment_numbers)
        return dict(GOOD, transaction_ref=f"REF-{n:05d}0", amount=f"{245 + n}.00")


def src(messages, **kwargs):
    fake = FakeIMAP(messages, **kwargs)
    return mail.ImapSource("imap.example.com", "a@example.com", "secret", factory=lambda host: fake), fake


def receipt(n):
    return make_raw(subject=f"Receipt {n}", body=f"Order {n} total 245.00 THB")


def sync(conn, extractor, source, **overrides):
    args = dict(today=TODAY, allowed_domains=set(), daily_limit=100)
    args.update(overrides)
    return poll_mail.sync_account(conn, extractor, SPEC, source, **args)


def account(conn):
    return conn.execute("SELECT * FROM mail_accounts WHERE address = 'a@example.com'").fetchone()


def test_a_run_processes_new_mail_and_remembers_where_it_stopped(conn):
    source, _ = src({3: receipt(1), 4: make_raw("Hi", "lunch?")})
    counts = sync(conn, Varied(), source)
    assert counts == Counter(created=1, ignored=1)
    state = account(conn)
    assert state["last_uid"] == 4 and state["uidvalidity"] == 111 and state["last_success_at"] and state["last_error"] is None

    again, fake = src({3: receipt(1), 4: make_raw("Hi", "lunch?"), 5: receipt(2)})
    assert sync(conn, Varied(), again) == Counter(created=1)
    assert account(conn)["last_uid"] == 5
    assert ("SEARCH", None, "UID 5:*") in fake.calls


def test_nothing_new_is_a_quiet_success(conn):
    source, _ = src({3: receipt(1)})
    sync(conn, FakeText(), source)
    quiet, _ = src({3: receipt(1)})
    assert sync(conn, FakeText(), quiet) == Counter()
    assert account(conn)["last_error"] is None


def test_a_mail_error_is_recorded_for_the_banner(conn):
    source, _ = src({}, fail_login=True)
    assert sync(conn, FakeText(), source) == Counter(mail_error=1)
    state = account(conn)
    assert "login refused" in state["last_error"] and state["last_success_at"] is None
    good, _ = src({3: receipt(1)})
    sync(conn, FakeText(), good)
    assert account(conn)["last_error"] is None


def test_the_daily_limit_stops_reading_and_resumes_later(conn):
    source, _ = src({1: receipt(1), 2: receipt(2), 3: receipt(3)})
    counts = sync(conn, Varied(), source, daily_limit=2)
    assert counts["created"] == 2 and counts["limit_reached"] == 1
    assert account(conn)["last_uid"] == 2  # message 3 is retried tomorrow, never skipped
    later, _ = src({1: receipt(1), 2: receipt(2), 3: receipt(3)})
    assert sync(conn, Varied(), later, daily_limit=100) == Counter(created=1)


def test_reader_failures_do_not_block_the_run(conn):
    fake = FakeText(error=extract.ExtractionError("down"))
    source, _ = src({1: receipt(1), 2: receipt(2)})
    assert sync(conn, fake, source) == Counter(error=2)
    assert account(conn)["last_uid"] == 2


def test_a_renumbered_mailbox_starts_over(conn):
    source, _ = src({8: receipt(8)})
    sync(conn, FakeText(), source)
    assert account(conn)["last_uid"] == 8
    renumbered, _ = src({1: receipt(1), 2: make_raw("Hi", "lunch?")}, validity=222)
    sync(conn, FakeText(), renumbered)
    state = account(conn)
    assert state["uidvalidity"] == 222 and state["last_uid"] == 2


def test_unknown_user_is_an_error(conn):
    source, _ = src({})
    with pytest.raises(ValueError, match="unknown user"):
        poll_mail.sync_account(conn, FakeText(), dict(SPEC, username="nobody"), source, today=TODAY, allowed_domains=set(), daily_limit=5)


def test_budget_counts_only_mail_that_was_read(conn):
    source, _ = src({1: make_raw("Hi", "lunch?"), 2: make_raw("Sale", "50% off"), 3: receipt(3)})
    assert poll_mail.llm_budget_left(conn, 1, 5) == 5
    sync(conn, FakeText(), source, daily_limit=5)
    assert poll_mail.llm_budget_left(conn, 1, 5) == 4


def test_load_accounts_cleans_and_validates(tmp_path):
    path = tmp_path / "mail.json"
    path.write_text(json.dumps({"accounts": [{"username": "alice", "address": "a@x.com", "app_password": "abcd efgh ijkl mnop"}]}))
    assert poll_mail.load_accounts(path)[0]["app_password"] == "abcdefghijklmnop"
    path.write_text(json.dumps({"accounts": [{"username": "alice", "address": "a@x.com"}]}))
    with pytest.raises(ValueError):
        poll_mail.load_accounts(path)


def test_allowed_domains_file(tmp_path):
    path = tmp_path / "senders.txt"
    path.write_text("# banks\nKasikornBank.com\n\nscb.co.th\n")
    assert poll_mail.load_allowed_domains(path) == {"kasikornbank.com", "scb.co.th"}
    assert poll_mail.load_allowed_domains(tmp_path / "missing.txt") == set()


def test_main_does_nothing_without_secrets_or_when_switched_off(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("EXPENSE_DB", str(tmp_path / "x.db"))
    monkeypatch.setenv("EXPENSE_MAIL_SECRETS", str(tmp_path / "nope.json"))
    assert poll_mail.main() == 0
    secrets = tmp_path / "mail.json"
    secrets.write_text(json.dumps({"accounts": []}))
    monkeypatch.setenv("EXPENSE_MAIL_SECRETS", str(secrets))
    monkeypatch.delenv("EXPENSE_READER_ENABLED", raising=False)
    assert poll_mail.main() == 0
    assert "switched off" in capsys.readouterr().err
    assert not (tmp_path / "x.db").exists()  # nothing was touched


def test_good_fixture_is_used():
    assert GOOD["amount"] == "245.00"


def test_a_first_read_goes_back_as_far_as_the_setting_says(conn, monkeypatch):
    monkeypatch.setenv("EXPENSE_MAIL_FIRST_DAYS", "13")
    source, _ = src([])
    seen = {}
    real = source.fetch_new

    def spy(last_uid, uidvalidity, first_days=2, limit=100):
        seen.update(first_days=first_days, limit=limit)
        return real(last_uid, uidvalidity, first_days=first_days, limit=limit)

    monkeypatch.setattr(source, "fetch_new", spy)
    sync(conn, FakeText(), source)
    assert seen == {"first_days": 13, "limit": 400}
