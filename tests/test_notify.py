from datetime import date, datetime, timezone

import pytest
from fastapi.testclient import TestClient

from app import db, entries, notify
from app.main import create_app
from tests.conftest import csrf_from, login

PKG = "com.example.bank"
GOOD = {
    "is_financial_record": True, "direction": "expense", "occurred_on": "2026-11-07", "amount": "245.00",
    "counterparty": "Sample Cafe", "description": "2 coffees", "transaction_ref": "REF-12345",
    "needs_review": False, "reason": "Card payment.",
}  # fmt: skip
NOTE = {"package": PKG, "title": "Payment", "text": "You paid 245.00 THB to Sample Cafe. Ref REF-12345",
        "posted_at": "2026-11-07T10:00:00Z", "key": "n-1"}  # fmt: skip


class FakeText:
    def __init__(self, result=None):
        self.result = dict(GOOD) if result is None else result
        self.texts = []

    def extract_text(self, text, channel, meta, today):
        self.texts.append((text, channel, dict(meta)))
        return self.result


@pytest.fixture
def phone(db_file):
    """A client signed in as alice with the reader faked, like the Android app after its web login."""
    fake = FakeText()
    app = create_app(db_file, extractor=fake, extract_users={"alice"}, notification_limit=5)
    with TestClient(app) as client:
        assert login(client).status_code == 303
        yield client, fake


def allow(db_file, user="alice", package=PKG):
    conn = db.connect(db_file)
    uid = db.get_user_by_name(conn, user)["id"]
    if package:
        notify.add_app(conn, uid, package)
    conn.close()
    return uid


def rows(db_file, sql, args=()):
    conn = db.connect(db_file)
    try:
        return conn.execute(sql, args).fetchall()
    finally:
        conn.close()


def send(client, body=None, **kwargs):
    return client.post("/api/notifications", json=dict(NOTE) if body is None else body, **kwargs)


# ---- text handling ----------------------------------------------------------------------------


def test_redact_cards_only_removes_real_card_numbers():
    assert "[card number removed]" in notify.redact_cards("Card 4111 1111 1111 1111 charged")
    assert "[card number removed]" in notify.redact_cards("4111-1111-1111-1111")
    kept = "Ref 1234567890123456 amount 1,234.50"  # 16 digits but fails the Luhn check
    assert notify.redact_cards(kept) == kept
    assert notify.redact_cards("Txn 20261107123456789") == "Txn 20261107123456789"


def test_sensitive_and_model_text():
    assert notify.is_sensitive("Bank", "Your OTP is 482913. Do not share.")
    assert not notify.is_sensitive("Bank", "You paid 245.00 THB")
    text = notify.model_text("Bank", "Password reset code 123456. Card 4111 1111 1111 1111")
    assert "123456" not in text and "4111" not in text and text.startswith("Title: Bank")
    assert len(notify.model_text("", "x" * 9000)) == notify.MAX_MODEL_CHARS


def test_parse_payload():
    clean, error = notify.parse_payload(dict(NOTE))
    assert error is None and clean["package"] == PKG and clean["posted_at"] == datetime(2026, 11, 7, 10, tzinfo=timezone.utc)
    millis, _ = notify.parse_payload({**NOTE, "posted_at": 1794045600000})
    seconds, _ = notify.parse_payload({**NOTE, "posted_at": "1794045600"})
    assert millis["posted_at"] == seconds["posted_at"]
    future, _ = notify.parse_payload({**NOTE, "posted_at": "2999-01-01T00:00:00Z"})
    assert future["posted_at"] <= datetime.now(timezone.utc)
    none_given, _ = notify.parse_payload({"package": PKG, "text": "x"})
    assert none_given["title"] == "" and none_given["key"] is None
    for bad in (
        "text", [], {}, {"package": "nodots", "text": "x"}, {"package": "bad package.x", "text": "x"},
        {**NOTE, "title": 5}, {**NOTE, "text": "x" * 3001}, {**NOTE, "key": 5}, {**NOTE, "posted_at": "yesterday"},
        {**NOTE, "posted_at": True}, {**NOTE, "posted_at": {"a": 1}},
    ):
        assert notify.parse_payload(bad)[0] is None, bad


def test_external_id_prefers_key():
    when = datetime(2026, 11, 7, 10, 0, tzinfo=timezone.utc)
    same_key = notify.external_id(PKG, "a", "b", when, "k1"), notify.external_id(PKG, "changed", "text", when, "k1")
    assert same_key[0] == same_key[1]
    assert notify.external_id(PKG, "a", "b", when, None) == notify.external_id(PKG, "a", "b", when, None)
    assert notify.external_id(PKG, "a", "b", when, None) != notify.external_id(PKG, "a", "c", when, None)


# ---- apps -------------------------------------------------------------------------------------


def test_app_allow_list(db_file):
    conn = db.connect(db_file)
    uid = db.get_user_by_name(conn, "alice")["id"]
    notify.add_app(conn, uid, PKG, "My bank")
    notify.add_app(conn, uid, PKG, "Renamed")  # upsert
    assert [(r["package"], r["label"]) for r in notify.list_apps(conn, uid)] == [(PKG, "Renamed")]
    assert notify.is_allowed(conn, uid, PKG) and not notify.is_allowed(conn, uid + 1, PKG)
    assert not notify.is_allowed(conn, uid, "com.other.app")
    for bad in ("nodots", "has space.x", "", "x" * 200 + ".y"):
        with pytest.raises(ValueError):
            notify.add_app(conn, uid, bad)
    assert notify.remove_app(conn, uid, PKG) and not notify.remove_app(conn, uid, PKG)
    conn.close()


# ---- the endpoint -----------------------------------------------------------------------------


def test_accepts_notification_and_creates_pending_entry(phone, db_file):
    client, fake = phone
    uid = allow(db_file)
    response = send(client)
    assert response.status_code == 202 and response.json() == {"status": "accepted"}
    entry = rows(db_file, "SELECT * FROM entries")[0]
    assert (entry["user_id"], entry["status"], entry["amount_minor"], entry["counterparty"], entry["txn_ref"]) == (
        uid, "pending_review", 24500, "Sample Cafe", "REF12345")
    source = rows(db_file, "SELECT * FROM source_items")[0]
    assert (source["source_type"], source["account_id"], source["decision"], source["sender_domain"]) == (
        "notification", None, "created", PKG)
    assert source["entry_id"] == entry["id"] and entry["source_item_id"] == source["id"]
    assert fake.texts[0][1] == "notification" and fake.texts[0][2]["App"] == PKG
    assert source["subject"] == "Payment"


def test_review_page_shows_notification_entry(phone, db_file):
    client, _ = phone
    allow(db_file)
    send(client)
    assert "Sample Cafe" in client.get("/review").text


def test_only_a_signed_in_session_may_post(phone, db_file):
    client, fake = phone
    allow(db_file)
    anonymous = TestClient(client.app)
    for headers in ({}, {"Authorization": "Bearer etn_anything"}):  # a leftover token header means nothing
        response = send(anonymous, headers=headers)
        assert response.status_code == 401 and response.json() == {"error": "Not signed in."}
    assert anonymous.get("/api/notifications/apps").status_code == 401
    assert fake.texts == [] and rows(db_file, "SELECT COUNT(*) FROM entries")[0][0] == 0
    client.post("/logout", data={"csrf": csrf_from(client.get("/more").text)})
    assert send(client).status_code == 401  # signing out ends the phone's access too


def test_the_body_must_be_json(phone, db_file):
    client, fake = phone
    allow(db_file)
    form = client.post("/api/notifications", data={"package": PKG, "text": "x"})  # what a page on another site could send
    assert form.status_code == 415
    plain = client.post("/api/notifications", content=b'{"package": "x"}', headers={"Content-Type": "text/plain"})
    assert plain.status_code == 415 and fake.texts == []


def test_bad_requests(phone, db_file):
    client, fake = phone
    allow(db_file)
    json_header = {"Content-Type": "application/json"}
    assert client.post("/api/notifications", content=b"not json", headers=json_header).status_code == 400
    assert send(client, {"package": "nodots", "text": "x"}).status_code == 422
    assert send(client, {**NOTE, "text": "x" * 3001}).status_code == 422
    big = client.post("/api/notifications", content=b"x" * (notify.MAX_BODY_BYTES + 1), headers=json_header)
    assert big.status_code == 413
    assert fake.texts == []


def test_app_not_on_allow_list_is_ignored(phone, db_file):
    client, fake = phone
    allow(db_file)
    response = send(client, {**NOTE, "package": "com.other.app"})
    assert response.status_code == 200 and response.json()["status"] == "ignored"
    assert fake.texts == [] and rows(db_file, "SELECT COUNT(*) FROM source_items")[0][0] == 0


def test_resend_is_recognised_and_same_text_is_not_read_twice(phone, db_file):
    client, fake = phone
    allow(db_file)
    send(client)
    send(client)  # same key
    send(client, {**NOTE, "key": "n-2"})  # same text, new key
    assert len(fake.texts) == 1 and rows(db_file, "SELECT COUNT(*) FROM entries")[0][0] == 1
    decisions = [r["decision"] for r in rows(db_file, "SELECT decision FROM source_items ORDER BY created_at")]
    assert sorted(decisions) == ["created", "duplicate_content"]


def test_one_time_codes_never_reach_the_reader(phone, db_file):
    client, fake = phone
    allow(db_file)
    send(client, {**NOTE, "text": "Your OTP is 482913. Do not share it.", "key": "otp"})
    assert fake.texts == []
    source = rows(db_file, "SELECT decision, prefilter_result FROM source_items")[0]
    assert (source["decision"], source["prefilter_result"]) == ("dropped_sensitive", "dropped_sensitive")


def test_card_numbers_are_redacted_before_reading(phone, db_file):
    client, fake = phone
    allow(db_file)
    send(client, {**NOTE, "text": "Card 4111 1111 1111 1111 paid 245.00. Ref REF-12345"})
    sent = fake.texts[0][0]
    assert "4111" not in sent and "REF-12345" in sent


def test_matches_an_entry_that_mail_already_created(phone, db_file):
    client, _ = phone
    uid = allow(db_file)
    conn = db.connect(db_file)
    existing = entries.add_entry(conn, uid, direction="expense", amount_minor=24500,
                                 occurred_on=date(2026, 11, 7), txn_ref_raw="REF-12345", status="confirmed")
    conn.commit()
    conn.close()
    send(client)
    assert [r["id"] for r in rows(db_file, "SELECT id FROM entries")] == [existing]
    source = rows(db_file, "SELECT decision, entry_id FROM source_items")[0]
    assert (source["decision"], source["entry_id"]) == ("matched", existing)


def test_not_a_receipt_creates_nothing(db_file):
    fake = FakeText({**GOOD, "is_financial_record": False})
    with TestClient(create_app(db_file, extractor=fake, extract_users={"alice"})) as client:
        allow(db_file)
        assert login(client).status_code == 303
        assert send(client).status_code == 202
    assert rows(db_file, "SELECT COUNT(*) FROM entries")[0][0] == 0
    assert rows(db_file, "SELECT decision FROM source_items")[0][0] == "not_receipt"


def test_daily_limit_stops_reading(phone, db_file):
    client, fake = phone  # limit is 5
    allow(db_file)
    for index in range(7):
        send(client, {**NOTE, "key": f"k{index}", "text": f"Paid {100 + index}.00 THB to Shop {index}"})
    assert len(fake.texts) == 5
    errors = rows(db_file, "SELECT error FROM source_items WHERE decision = 'error'")
    assert len(errors) == 2 and "limit" in errors[0][0]


def test_reading_disabled_for_user_or_server(db_file):
    allow(db_file)
    for extractor, users in ((FakeText(), {"bob"}), (None, {"alice"})):
        with TestClient(create_app(db_file, extractor=extractor, extract_users=users)) as client:
            assert login(client).status_code == 303
            assert send(client).status_code == 503
    assert rows(db_file, "SELECT COUNT(*) FROM entries")[0][0] == 0


def test_each_user_gets_their_own_entries_and_app_list(db_file):
    allow(db_file, "alice", "com.alice.bank")
    allow(db_file, "bob", "com.bob.bank")
    fake = FakeText()
    app = create_app(db_file, extractor=fake, extract_users={"alice", "bob"})
    with TestClient(app) as alice, TestClient(app) as bob:
        assert login(alice).status_code == 303 and login(bob, "bob", "another long passphrase").status_code == 303
        assert alice.get("/api/notifications/apps").json() == {"packages": ["com.alice.bank"]}
        assert bob.get("/api/notifications/apps").json() == {"packages": ["com.bob.bank"]}
        assert send(alice, {**NOTE, "package": "com.bob.bank"}).json()["status"] == "ignored"  # not alice's app
        assert send(bob, {**NOTE, "package": "com.bob.bank"}).status_code == 202
    owners = {r["user_id"] for r in rows(db_file, "SELECT user_id FROM entries")}
    assert owners == {rows(db_file, "SELECT id FROM users WHERE username = 'bob'")[0][0]}


# ---- the page ---------------------------------------------------------------------------------


def devices_post(client, url, **data):
    page = client.get("/devices")
    return client.post(url, data={**data, "csrf": csrf_from(page.text)}, follow_redirects=False)


def test_devices_page_manages_only_apps(phone, db_file):
    client, _ = phone
    html = client.get("/devices").text
    assert "Allowed apps" in html and "token" not in html.lower()
    assert devices_post(client, "/devices/apps/add", package=PKG, label="Zed Bank").status_code == 303
    assert "Zed Bank" in client.get("/devices").text
    assert client.get("/api/notifications/apps").json() == {"packages": [PKG]}
    assert devices_post(client, "/devices/apps/add", package="bad").status_code == 303
    assert devices_post(client, "/devices/apps/remove", package=PKG).status_code == 303
    assert client.get("/api/notifications/apps").json() == {"packages": []}
    assert devices_post(client, "/devices/add", name="phone").status_code in (404, 405)  # tokens are gone


def test_devices_page_is_private_and_needs_login(phone, db_file):
    client, _ = phone
    allow(db_file, package="com.secret.alicebank")
    assert TestClient(client.app).get("/devices", follow_redirects=False).status_code == 303
    bob = TestClient(client.app)
    assert login(bob, "bob", "another long passphrase").status_code == 303
    assert "com.secret.alicebank" not in bob.get("/devices").text


def test_the_picker_script_is_there_for_the_app_only_to_use(phone):
    client, _ = phone
    assert "window.ExpenseApp" in client.get("/devices").text  # it does nothing in a normal browser


def test_the_token_table_is_gone(db_file):
    assert not rows(db_file, "SELECT name FROM sqlite_master WHERE name = 'device_tokens'")


def test_a_stand_in_app_is_read_as_k_plus_when_aliased(phone, db_file, monkeypatch):
    client, fake = phone
    allow(db_file, package="app.test.stand_in")
    body = {
        "package": "app.test.stand_in", "title": "Transfer/Withdrawal",
        "text": "Account No. xxx-x-x1234-x Amount 1.23 Baht Date 12 Nov 26 9:05 PM",
        "posted_at": "2026-11-12T14:05:00Z", "key": "alias-1",
    }  # fmt: skip
    monkeypatch.setenv("EXPENSE_NOTIFY_ALIASES", "app.test.stand_in=com.kasikorn.retail.mbanking.wap")
    assert send(client, body).status_code == 202
    found = rows(db_file, "SELECT amount_minor, direction, occurred_time FROM entries")
    assert [tuple(r) for r in found] == [(123, "expense", "21:05")]
    assert rows(db_file, "SELECT sender_domain FROM source_items")[0][0] == "com.kasikorn.retail.mbanking.wap"
    assert fake.texts == []  # read by the local K PLUS parser, not by the reader


WALLET = {
    "package": "th.co.truemoney.wallet", "title": "Payment successful",
    "text": "You paid ฿ 19.00  to 7-Eleven. Your balance is ฿ 111.75",
    "posted_at": "2026-11-12T05:58:10Z", "key": "tm-1",
}  # fmt: skip


def test_a_truemoney_payment_is_read_locally_with_its_posting_time(phone, db_file):
    client, fake = phone
    allow(db_file, package=WALLET["package"])
    assert send(client, dict(WALLET)).status_code == 202
    again = dict(WALLET, key="tm-2", text=WALLET["text"].replace("111.75", "92.75"))  # a second 19.00 at the same minute
    assert send(client, again).status_code == 202
    found = rows(db_file, "SELECT amount_minor, direction, counterparty, occurred_on, occurred_time, card_check FROM entries")
    assert [tuple(r) for r in found] == [(1900, "expense", "7-Eleven", "2026-11-12", "12:58", None)] * 2
    assert fake.texts == []  # no reader call


def test_truemoney_offers_still_go_to_the_reader(phone, db_file):
    client, fake = phone
    allow(db_file, package=WALLET["package"])
    promo = dict(WALLET, title="You got 2 coins", text="Coins can be exchanged for cashback now.", key="tm-3")
    fake.result = {"is_financial_record": False, "direction": None, "occurred_on": None, "amount": None,
                   "counterparty": None, "description": None, "transaction_ref": None, "needs_review": True,
                   "reason": "Promotion."}  # fmt: skip
    assert send(client, promo).status_code == 202
    assert len(fake.texts) == 1
    assert rows(db_file, "SELECT COUNT(*) FROM entries")[0][0] == 0
