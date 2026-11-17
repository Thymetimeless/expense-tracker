import json
from datetime import date, timedelta

import pytest

from app import categories, categorize, db, entries, extract, ingest
from tests.conftest import csrf_from
from tests.test_ingest import GOOD, TODAY, FakeText


class FakeAI:
    """Stands in for the AI and counts how many times it is asked."""

    def __init__(self, answer="transport", error=None):
        self.answer, self.error, self.calls = answer, error, []

    def categorize(self, payee, direction, names):
        self.calls.append((payee, direction, list(names)))
        if self.error:
            raise self.error
        return self.answer


@pytest.fixture
def conn(db_file):
    connection = db.connect(db_file)
    connection.execute("INSERT INTO mail_accounts (user_id, address, created_at) VALUES (1, 'a@example.com', 'x')")
    categories.ensure_defaults(connection, 1)
    connection.commit()
    yield connection
    connection.close()


def notify(conn, ai, payee="Grab", n=[0]):
    n[0] += 1
    result = dict(GOOD, counterparty=payee, transaction_ref=f"R{n[0]}", amount=str(100 + n[0]))
    return ingest.process_notification(
        conn, FakeText(result=result), user_id=1, package="com.grab", title="Paid", text=f"text {n[0]}",
        posted_at=__import__("datetime").datetime(2026, 11, 8, 10, n[0] % 60, tzinfo=__import__("datetime").timezone.utc),
        key=f"k{n[0]}", today=TODAY, categorizer=ai,
    )  # fmt: skip


def entry_for(conn, payee):
    return conn.execute("SELECT * FROM entries WHERE counterparty = ? ORDER BY rowid DESC", (payee,)).fetchone()


def test_normalize_payee():
    n = categorize.normalize_payee
    assert n("7-Eleven #1234") == n(" 7-ELEVEN ") == n("7-eleven") == "7-eleven"
    assert n("Big C") != n("Big C Extra")
    assert n("Shop  Branch 12") == "shop" and n("   ") is None and n(None) is None


def test_new_payee_asks_ai_once_then_remembers(conn):
    ai = FakeAI("transport")
    assert notify(conn, ai) == "created"
    first = entry_for(conn, "Grab")
    assert (first["category"], first["category_source"], first["status"]) == ("transport", "ai", "pending_review")
    assert notify(conn, ai) == "created"  # same payee again, still not confirmed
    assert len(ai.calls) == 1
    assert entry_for(conn, "Grab")["category_source"] == "rule"


def test_only_payee_direction_and_category_names_are_sent(conn):
    ai = FakeAI("food")
    notify(conn, ai, payee="Tops Market")
    payee, direction, names = ai.calls[0]
    assert (payee, direction) == ("tops market", "expense")
    assert "food" in names and not any(ch.isdigit() for ch in payee)  # no amounts, dates or references


def test_confirmed_history_is_used_without_asking(conn):
    entries.add_entry(conn, 1, direction="expense", amount_minor=5000, occurred_on=date(2026, 11, 1),
                      counterparty="Coffee Bean", category="food")  # fmt: skip
    conn.commit()
    ai = FakeAI("transport")
    notify(conn, ai, payee="COFFEE BEAN #12")
    assert entry_for(conn, "COFFEE BEAN #12")["category"] == "food" and ai.calls == []
    assert conn.execute("SELECT COUNT(*) FROM category_rules").fetchone()[0] == 0  # remembering is the owner's switch


def test_none_answer_is_remembered_for_30_days(conn):
    ai = FakeAI(None)
    notify(conn, ai, payee="Mystery Shop")
    assert entry_for(conn, "Mystery Shop")["category"] is None
    notify(conn, ai, payee="Mystery Shop")
    assert len(ai.calls) == 1
    old = (categorize.datetime.now(categorize.timezone.utc) - timedelta(days=31)).isoformat(timespec="seconds")
    conn.execute("UPDATE category_rules SET updated_at = ?", (old,))
    conn.commit()
    notify(conn, ai, payee="Mystery Shop")
    assert len(ai.calls) == 2


def test_failures_and_unknown_answers_leave_no_category_and_no_rule(conn):
    assert notify(conn, FakeAI(error=categorize.CategorizeError("down")), payee="A Shop") == "created"
    assert notify(conn, FakeAI("not-a-real-category"), payee="B Shop") == "created"
    assert notify(conn, FakeAI(error=RuntimeError("boom")), payee="C Shop") == "created"
    for payee in ("A Shop", "B Shop", "C Shop"):
        assert entry_for(conn, payee)["category"] is None
    assert conn.execute("SELECT COUNT(*) FROM category_rules").fetchone()[0] == 0


def test_daily_limit_skips_ai(conn):
    ai = FakeAI("food")
    notify(conn, ai, payee="One")
    notify(conn, ai, payee="Two")
    assert len(ai.calls) == 2
    assert categorize.suggest(conn, 1, "Three", "expense", ai, daily_limit=2) == (None, None)
    assert len(ai.calls) == 2


def test_owner_rule_is_never_overwritten_by_ai(conn):
    food = categories.find(conn, 1, "food")["id"]
    categorize.remember(conn, 1, "Grab", "expense", food, "owner")
    categorize.remember(conn, 1, "grab", "expense", categories.find(conn, 1, "transport")["id"], "ai")
    assert conn.execute("SELECT category_id, source FROM category_rules").fetchone()[:] == (food, "owner")
    categorize.remember(conn, 1, "Grab", "expense", categories.find(conn, 1, "transport")["id"], "owner")
    assert conn.execute("SELECT category_id FROM category_rules").fetchone()[0] != food


def test_hidden_category_rule_is_skipped_and_deleted_category_drops_its_rules(conn):
    cid = categories.create(conn, 1, "Pets", "expense")
    categorize.remember(conn, 1, "Pet Mart", "expense", cid, "ai")
    assert categorize.suggest(conn, 1, "Pet Mart", "expense") == ("Pets", "rule")
    categories.set_hidden(conn, 1, cid, True)
    assert categorize.suggest(conn, 1, "Pet Mart", "expense") == (None, None)
    categories.set_hidden(conn, 1, cid, False)
    categories.delete(conn, 1, cid)
    assert conn.execute("SELECT COUNT(*) FROM category_rules").fetchone()[0] == 0


def test_rules_are_per_user(conn):
    other = db.create_user(conn, "carol", "carol-password-123")
    categorize.remember(conn, 1, "Grab", "expense", categories.find(conn, 1, "transport")["id"], "owner")
    assert categorize.suggest(conn, other, "Grab", "expense") == (None, None)


def test_owner_confirming_clears_the_badge_but_sets_no_rule(authed, db_file):
    conn = db.connect(db_file)
    ai = FakeAI("food")
    notify(conn, ai, payee="Noodle House")
    conn.execute("DELETE FROM category_rules")  # the AI answer's own rule
    conn.commit()
    entry = entry_for(conn, "Noodle House")
    token = csrf_from(authed.get("/").text)
    assert authed.post(f"/entries/{entry['id']}/confirm", data={"csrf": token}, follow_redirects=False).status_code == 303
    conn.close()
    conn = db.connect(db_file)
    row = conn.execute("SELECT category_source FROM entries WHERE counterparty = 'Noodle House'").fetchone()
    assert row["category_source"] is None
    assert conn.execute("SELECT COUNT(*) FROM category_rules").fetchone()[0] == 0
    conn.close()


def add(conn, payee, category=None, direction="expense", status="confirmed", day=1):
    entry_id = entries.add_entry(conn, 1, direction=direction, amount_minor=1000 + day, occurred_on=date(2026, 11, day),
                                 counterparty=payee, category=category, status=status)  # fmt: skip
    conn.commit()
    return entry_id


def category_of(conn, entry_id):
    return conn.execute("SELECT category, category_source FROM entries WHERE id = ?", (entry_id,)).fetchone()[:]


def test_the_switch_on_remembers_and_syncs_every_entry_of_the_payee(conn):
    old = add(conn, "Grab", "food", day=1)
    pending = add(conn, "GRAB", status="pending_review", day=2)
    conn.execute("UPDATE entries SET category = 'shopping', category_source = 'ai' WHERE id = ?", (pending,))
    income = add(conn, "Grab", direction="income", day=3)
    other = add(conn, "Grab Food", day=4)
    rejected = add(conn, "Grab", status="rejected", day=5)
    mine = add(conn, "Grab", "transport", day=6)
    row = conn.execute("SELECT * FROM entries WHERE id = ?", (mine,)).fetchone()
    assert categorize.set_owner_rule(conn, 1, row, True) == 2
    assert category_of(conn, old) == ("transport", None)
    assert category_of(conn, pending) == ("transport", None)
    assert category_of(conn, income)[0] is None and category_of(conn, other)[0] is None
    assert category_of(conn, rejected)[0] is None
    assert categorize.owner_rule(conn, 1, "grab", "expense") and not categorize.owner_rule(conn, 1, "Grab", "income")
    assert categorize.suggest(conn, 1, "Grab #12", "expense") == ("transport", "rule")  # the next one arrives with it


def test_the_switch_off_forgets_the_rule_and_keeps_categories(conn):
    mine = add(conn, "Grab", "transport", day=1)
    old = add(conn, "Grab", "food", day=2)
    row = conn.execute("SELECT * FROM entries WHERE id = ?", (mine,)).fetchone()
    categorize.set_owner_rule(conn, 1, row, True)
    categorize.set_owner_rule(conn, 1, row, False)
    assert not categorize.owner_rule(conn, 1, "Grab", "expense")
    assert category_of(conn, old)[0] == "transport"


def test_a_payee_that_arrives_later_gets_a_category(conn, monkeypatch):
    from tests.test_card_check import FakeMail, line
    from tests.test_mail import make_raw
    from app import mail

    monkeypatch.setenv("EXPENSE_CARD_HOLD_HOURS", "1000000")
    assert line(conn) == "created"  # KBank Live: no payee
    entry = conn.execute("SELECT * FROM entries").fetchone()
    assert entry["counterparty"] is None and entry["category"] is None
    parsed = mail.parse_message(make_raw(subject="Your receipt", body="Total 25.00 THB", sender="shop@grab.com",
                                         date="Mon, 14 Dec 2026 20:55:00 +0700"))  # fmt: skip
    ai = FakeAI("transport")
    found = {"counterparty": "Grab", "occurred_time": "20:51"}
    assert ingest.process_message(conn, FakeMail(**found), user_id=1, account_id=1, external_id="g1", parsed=parsed,
                                  today=date(2026, 12, 14), categorizer=ai) == "matched"  # fmt: skip
    row = conn.execute("SELECT counterparty, category, category_source FROM entries").fetchone()
    assert row[:] == ("Grab", "transport", "ai") and len(ai.calls) == 1


FAKE_AGY = """
import json, pathlib, sys
args = sys.argv[1:]
prompt = args[args.index("-p") + 1]
schema = json.loads(pathlib.Path("schema.json").read_text())  # the schema sits in the working directory
assert schema["properties"]["category"]["enum"] == ["food", "transport", "none"]
assert "Payee: grab" in prompt and "9.99" not in prompt
mode = args[args.index("--fake") + 1] if "--fake" in args else "food"
if mode == "fail":
    sys.exit(3)
print(json.dumps({"status": "SUCCESS", "structured_output": {"category": mode}}))
"""


@pytest.fixture
def fake_agy(tmp_path):
    import sys

    script = tmp_path / "fake_agy.py"
    script.write_text(FAKE_AGY)
    return [sys.executable, str(script)]


def test_agy_categorizer_sends_only_the_payee_and_names(fake_agy):
    ai = categorize.AgyCategorizer(extract.AgyExtractor(command=fake_agy))
    assert ai.categorize("grab", "expense", ["food", "transport"]) == "food"
    assert categorize.AgyCategorizer(extract.AgyExtractor(command=[*fake_agy, "--fake", "none"])).categorize(
        "grab", "expense", ["food", "transport"]
    ) is None


def test_agy_categorizer_turns_reader_failures_into_categorize_errors(fake_agy):
    ai = categorize.AgyCategorizer(extract.AgyExtractor(command=[*fake_agy, "--fake", "fail"]))
    with pytest.raises(categorize.CategorizeError):
        ai.categorize("grab", "expense", ["food", "transport"])


def test_categorizer_follows_the_reader_switch(monkeypatch):
    monkeypatch.delenv("EXPENSE_READER_ENABLED", raising=False)
    assert categorize.from_config() is None
    monkeypatch.setenv("EXPENSE_READER_ENABLED", "1")
    assert isinstance(categorize.from_config(), categorize.AgyCategorizer)
