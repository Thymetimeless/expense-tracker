import itertools
from datetime import date

import pytest

from app import config, db, entries, recurring
from tests.conftest import csrf_from

TODAY = date(2026, 11, 8)


def take(start, frequency, count, end=None):
    return list(itertools.islice(recurring.occurrences(start, frequency, end), count))


def test_monthly_clamps_to_month_end():
    assert take(date(2026, 1, 31), "monthly", 5) == [
        date(2026, 1, 31), date(2026, 2, 28), date(2026, 3, 31), date(2026, 4, 30), date(2026, 5, 31)]
    assert take(date(2026, 11, 30), "monthly", 4)[2:] == [date(2027, 1, 30), date(2027, 2, 28)]


def test_yearly_handles_leap_day_and_weekly_steps():
    assert take(date(2024, 2, 29), "yearly", 3) == [date(2024, 2, 29), date(2025, 2, 28), date(2026, 2, 28)]
    assert take(date(2026, 11, 2), "weekly", 3) == [date(2026, 11, 2), date(2026, 11, 9), date(2026, 11, 16)]


def test_end_date_stops_the_sequence():
    assert take(date(2026, 1, 15), "monthly", 99, end=date(2026, 3, 15)) == [
        date(2026, 1, 15), date(2026, 2, 15), date(2026, 3, 15)]
    assert take(date(2026, 1, 15), "monthly", 99, end=date(2026, 3, 14))[-1] == date(2026, 2, 15)


def form(**overrides):
    values = {"direction": "expense", "amount": "8,500", "frequency": "monthly", "start_date": "2026-11-05",
              "end_date": "", "counterparty": "Landlord", "category": "rent", "note": ""}
    values.update(overrides)
    return values


@pytest.mark.parametrize(
    "overrides",
    [
        {"direction": "x"}, {"amount": "0"}, {"amount": "abc"}, {"frequency": "daily"},
        {"start_date": "nope"}, {"start_date": "2026-09-01"}, {"start_date": "2040-01-01"},
        {"end_date": "2026-10-01"}, {"end_date": "garbage"}, {"counterparty": "x" * 201},
    ],
)
def test_validate_rejects(overrides):
    clean, error = recurring.validate(form(**overrides), TODAY)
    assert clean is None and error


def test_validate_accepts_and_normalises():
    clean, error = recurring.validate(form(auto_confirm="1", end_date="2027-01-05"), TODAY)
    assert error is None
    assert clean["amount_minor"] == 850000 and clean["start"] == date(2026, 11, 5) and clean["auto_confirm"]


def make_rule(db_file, user="alice", *, today=date(2026, 9, 5), **overrides):
    conn = db.connect(db_file)
    uid = db.get_user_by_name(conn, user)["id"]
    clean, error = recurring.validate(form(start_date="2026-09-05", **overrides), today)
    assert error is None, error
    rule_id = recurring.create_rule(conn, uid, clean)
    conn.close()
    return uid, rule_id


def fetch(db_file, sql="SELECT * FROM entries ORDER BY occurred_on", args=()):
    conn = db.connect(db_file)
    try:
        return conn.execute(sql, args).fetchall()
    finally:
        conn.close()


def generate(db_file, today=TODAY, user_id=None):
    conn = db.connect(db_file)
    try:
        return recurring.generate_due(conn, today, user_id)
    finally:
        conn.close()


def test_generates_each_due_date_once(db_file):
    make_rule(db_file)
    assert generate(db_file) == 3  # Sep 5, Oct 5, Nov 5
    assert generate(db_file) == 0  # idempotent
    got = fetch(db_file)
    assert [r["occurred_on"] for r in got] == ["2026-09-05", "2026-10-05", "2026-11-05"]
    assert all(r["status"] == "pending_review" and r["amount_minor"] == 850000 and r["category"] == "rent"
               and r["counterparty"] == "Landlord" and r["category_id"] for r in got)
    assert generate(db_file, date(2026, 12, 4)) == 0 and generate(db_file, date(2026, 12, 5)) == 1


def test_rejected_entry_is_not_recreated(db_file):
    make_rule(db_file)
    generate(db_file)
    conn = db.connect(db_file)
    conn.execute("UPDATE entries SET status = 'rejected' WHERE occurred_on = '2026-10-05'")
    conn.commit()
    conn.close()
    assert generate(db_file) == 0
    assert len(fetch(db_file)) == 3


def test_paused_and_ended_rules_create_nothing(db_file):
    uid, rule_id = make_rule(db_file)
    conn = db.connect(db_file)
    recurring.set_active(conn, uid, rule_id, False)
    conn.close()
    assert generate(db_file) == 0
    _, ended = make_rule(db_file, end_date="2026-09-30", counterparty="Ended")
    assert generate(db_file) == 1  # only Sep 5 for the rule with an end date
    assert [r["counterparty"] for r in fetch(db_file)] == ["Ended"]


def test_auto_confirm_but_flag_beats_it(db_file):
    uid, _ = make_rule(db_file, auto_confirm="1")
    conn = db.connect(db_file)
    entries.add_entry(conn, uid, direction="expense", amount_minor=850000, occurred_on=date(2026, 10, 5),
                      counterparty="Manual entry", status="confirmed")
    conn.commit()
    conn.close()
    generate(db_file)
    by_date = {r["occurred_on"]: r for r in fetch(db_file) if r["counterparty"] == "Landlord"}
    assert by_date["2026-09-05"]["status"] == "confirmed" and by_date["2026-11-05"]["status"] == "confirmed"
    assert by_date["2026-10-05"]["status"] == "pending_review"
    assert by_date["2026-10-05"]["dedupe_flag"] == "possible_duplicate"


def test_users_only_get_their_own_entries(db_file):
    alice, _ = make_rule(db_file)
    bob, _ = make_rule(db_file, "bob", counterparty="Bob rent")
    assert generate(db_file, user_id=alice) == 3
    assert {r["user_id"] for r in fetch(db_file)} == {alice}
    assert generate(db_file) == 3  # now everyone
    assert {r["user_id"] for r in fetch(db_file)} == {alice, bob}


def test_delete_rule_keeps_entries(db_file):
    uid, rule_id = make_rule(db_file)
    generate(db_file)
    conn = db.connect(db_file)
    assert recurring.delete_rule(conn, uid, rule_id) is True
    assert recurring.delete_rule(conn, uid, rule_id) is False
    conn.close()
    assert len(fetch(db_file)) == 3 and generate(db_file) == 0


def test_next_due(db_file):
    uid, rule_id = make_rule(db_file)
    conn = db.connect(db_file)
    rule = recurring.get_rule(conn, uid, rule_id)
    conn.close()
    assert recurring.next_due(rule, date(2026, 11, 8)) == date(2026, 12, 5)
    assert recurring.next_due(rule, date(2026, 11, 5)) == date(2026, 11, 5)


def page_post(client, url, **data):
    page = client.get("/recurring")
    return client.post(url, data={**data, "csrf": csrf_from(page.text)}, follow_redirects=False)


def test_pages_add_pause_delete(authed, bob, db_file):
    today = config.today().isoformat()
    response = page_post(authed, "/recurring/add", **form(start_date=today, counterparty="Netflix", amount="419"))
    assert response.status_code == 303
    assert "Netflix" in authed.get("/recurring").text
    created = fetch(db_file, "SELECT * FROM entries WHERE counterparty = 'Netflix'")
    assert len(created) == 1 and created[0]["status"] == "pending_review" and created[0]["occurred_on"] == today
    assert "Netflix" in authed.get("/review").text
    rule_id = fetch(db_file, "SELECT id FROM recurring_rules")[0]["id"]
    assert page_post(bob, f"/recurring/{rule_id}/pause", active="0").status_code == 404
    assert page_post(bob, f"/recurring/{rule_id}/delete").status_code == 404
    assert page_post(authed, f"/recurring/{rule_id}/pause", active="0").status_code == 303
    assert fetch(db_file, "SELECT active FROM recurring_rules")[0]["active"] == 0
    assert "Paused" in authed.get("/recurring").text
    assert page_post(authed, "/recurring/run").status_code == 303
    assert page_post(authed, f"/recurring/{rule_id}/delete").status_code == 303
    assert fetch(db_file, "SELECT COUNT(*) AS n FROM recurring_rules")[0]["n"] == 0
    assert len(fetch(db_file, "SELECT * FROM entries WHERE counterparty = 'Netflix'")) == 1


def test_add_rule_validation_error_keeps_values(authed, db_file):
    response = page_post(authed, "/recurring/add", **form(amount="oops", counterparty="Keep me"))
    assert response.status_code == 400 and "Keep me" in response.text
    assert fetch(db_file, "SELECT COUNT(*) AS n FROM recurring_rules")[0]["n"] == 0


def test_script_runs_and_is_safe_twice(db_file, monkeypatch, capsys):
    make_rule(db_file)
    monkeypatch.setenv("EXPENSE_DB", str(db_file))
    monkeypatch.setattr(config, "today", lambda: TODAY)
    from scripts import run_recurring

    assert run_recurring.main() == 0
    assert "3 entries created" in capsys.readouterr().out
    assert run_recurring.main() == 0
    assert "0 entries created" in capsys.readouterr().out
