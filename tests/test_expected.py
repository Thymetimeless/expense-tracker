"""Recurring charges that wait for the real bank payment (app/expected.py)."""

from datetime import date, timedelta

from app import api, config, entries, expected, main, recurring
from tests.test_card_check import TODAY, _statement, conn, entries_of, line, never_sweep_on_intake  # noqa: F401


def _rule(conn, amount="25.00", payee="Spotify", day=TODAY):
    clean, error = recurring.validate(
        {"direction": "expense", "amount": amount, "counterparty": payee, "category": "", "note": "",
         "frequency": "monthly", "start_date": day.isoformat(), "end_date": "", "wait_for_charge": "1"},
        day,
    )  # fmt: skip
    assert error is None
    recurring.create_rule(conn, 1, clean)
    recurring.generate_due(conn, day - timedelta(days=expected.WINDOW_DAYS))  # made a few days ahead of the due date
    (row,) = [r for r in entries_of(conn) if r["expected"]]
    return row


def _counted(conn):
    return conn.execute(f"SELECT COUNT(*) FROM entries WHERE status = 'confirmed' AND {entries.NOT_OFFSET}").fetchone()[0]


def test_an_expected_charge_waits_uncounted_and_turns_late(conn, monkeypatch):
    row = _rule(conn)
    assert (row["status"], row["occurred_on"], _counted(conn)) == ("confirmed", TODAY.isoformat(), 0)
    assert api.expected_state(row) in ("due", "late")
    monkeypatch.setattr(config, "today", lambda: TODAY + timedelta(days=expected.WINDOW_DAYS + 1))
    assert api.expected_state(row) == "late"


def test_a_payment_with_only_the_amount_waits_for_the_owner(conn):
    waiting = _rule(conn)
    assert line(conn) == "created"  # KBank Live: 25.00 at 20:51, no payee
    real = next(r for r in entries_of(conn) if not r["expected"])
    assert (real["status"], real["dedupe_flag"]) == ("pending_review", "possible_duplicate")
    pending, _ = main.review_items(conn, 1)
    assert [s["id"] for s in pending[0]["similar"]] == [waiting["id"]]  # shown under "Might be the same payment as"

    main.merge_pending(conn, 1, real["id"], waiting["id"])  # the owner taps "Same payment"
    done = conn.execute("SELECT * FROM entries WHERE id = ?", (waiting["id"],)).fetchone()
    assert (done["expected"], done["status"], done["occurred_time"], done["counterparty"]) == (0, "confirmed", "20:51", "Spotify")
    assert conn.execute("SELECT status FROM entries WHERE id = ?", (real["id"],)).fetchone()[0] == "rejected"
    assert _counted(conn) == 1


def test_a_payment_naming_the_payee_joins_by_itself(conn):
    waiting = _rule(conn, amount="79.00", payee="Spotify")
    _statement(conn, (7900, "SPOTIFY AB STOCKHOLM", "KPLUS4567202612140301100000"))
    done = conn.execute("SELECT * FROM entries WHERE id = ?", (waiting["id"],)).fetchone()
    assert (done["expected"], done["status"], done["occurred_time"], done["account"]) == (0, "confirmed", "03:01", "4567")
    assert [r["status"] for r in entries_of(conn) if r["id"] != waiting["id"]] == ["rejected"]


def test_a_different_payee_is_left_for_the_owner(conn):
    _rule(conn, amount="79.00", payee="Spotify")
    _statement(conn, (7900, "NOODLE SHOP", "KPLUS4567202612141230100000"))
    assert [(r["expected"], r["status"]) for r in entries_of(conn)] == [(1, "confirmed"), (0, "pending_review")]
    assert expected.same_payee("Spotify", "SPOTIFY AB") and not expected.same_payee("Sp", "Spotify")
    assert date.fromisoformat(entries_of(conn)[0]["occurred_on"]) == TODAY
