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
    fake = FakeText()
    app = create_app(db_file, extractor=fake, extract_users={"alice"}, notification_limit=5)
    with TestClient(app) as client:
        yield client, fake


def setup_device(db_file, user="alice", package=PKG):
    conn = db.connect(db_file)
    uid = db.get_user_by_name(conn, user)["id"]
    token = notify.create_token(conn, uid, f"{user} phone")
    if package:
        notify.add_app(conn, uid, package)
    conn.close()
    return uid, token


def rows(db_file, sql, args=()):
    conn = db.connect(db_file)
    try:
        return conn.execute(sql, args).fetchall()
    finally:
        conn.close()


def send(client, token, body=None, **kwargs):
    payload = dict(NOTE) if body is None else body
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    return client.post("/api/notifications", json=payload, headers=headers, **kwargs)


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


# ---- tokens and apps --------------------------------------------------------------------------


def test_tokens_are_hashed_verified_and_revocable(db_file):
    conn = db.connect(db_file)
    uid = db.get_user_by_name(conn, "alice")["id"]
    token = notify.create_token(conn, uid, "phone")
    assert token.startswith(notify.TOKEN_PREFIX)
    stored = conn.execute("SELECT token_hash FROM device_tokens").fetchone()[0]
    assert token not in stored and len(stored) == 64
    assert notify.verify_token(conn, token)["username"] == "alice"
    assert notify.verify_token(conn, token + "x") is None and notify.verify_token(conn, None) is None
    assert notify.verify_token(conn, "etn_" + "a" * 20) is None and notify.verify_token(conn, "nope") is None
    assert conn.execute("SELECT last_used_at FROM device_tokens").fetchone()[0]
    token_id = notify.list_tokens(conn, uid)[0]["id"]
    assert notify.revoke_token(conn, uid + 1, token_id) is False  # not yours
    assert notify.revoke_token(conn, uid, token_id) is True
    assert notify.verify_token(conn, token) is None
    with pytest.raises(ValueError):
        notify.create_token(conn, uid, "  ")
    for index in range(notify.MAX_DEVICES):
        notify.create_token(conn, uid, f"d{index}")
    with pytest.raises(ValueError):
        notify.create_token(conn, uid, "one too many")
    conn.close()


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
    uid, token = setup_device(db_file)
    response = send(client, token)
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
    setup_device(db_file)
    send(client, setup_device(db_file, package=None)[1])
    assert login(client).status_code == 303
    assert "Sample Cafe" in client.get("/review").text


def test_authentication_is_required(phone, db_file):
    client, _ = phone
    uid, token = setup_device(db_file)
    assert send(client, None).status_code == 401
    assert send(client, "etn_wrong").status_code == 401
    assert send(client, token.replace("etn_", "xxx_")).status_code == 401
    # a logged-in browser session is not enough
    assert login(client).status_code == 303
    assert send(client, None).status_code == 401
    conn = db.connect(db_file)
    notify.revoke_token(conn, uid, notify.list_tokens(conn, uid)[0]["id"])
    conn.close()
    assert send(client, token).status_code == 401
    assert rows(db_file, "SELECT COUNT(*) FROM entries")[0][0] == 0


def test_bad_requests(phone, db_file):
    client, fake = phone
    _, token = setup_device(db_file)
    headers = {"Authorization": f"Bearer {token}"}
    assert client.post("/api/notifications", content=b"not json", headers=headers).status_code == 400
    assert send(client, token, {"package": "nodots", "text": "x"}).status_code == 422
    assert send(client, token, {**NOTE, "text": "x" * 3001}).status_code == 422
    assert client.post("/api/notifications", content=b"x" * (notify.MAX_BODY_BYTES + 1), headers=headers).status_code == 413
    assert fake.texts == []


def test_app_not_on_allow_list_is_ignored(phone, db_file):
    client, fake = phone
    _, token = setup_device(db_file)
    response = send(client, token, {**NOTE, "package": "com.other.app"})
    assert response.status_code == 200 and response.json()["status"] == "ignored"
    assert fake.texts == [] and rows(db_file, "SELECT COUNT(*) FROM source_items")[0][0] == 0


def test_resend_is_recognised_and_same_text_is_not_read_twice(phone, db_file):
    client, fake = phone
    _, token = setup_device(db_file)
    send(client, token)
    send(client, token)  # same key
    send(client, token, {**NOTE, "key": "n-2"})  # same text, new key
    assert len(fake.texts) == 1 and rows(db_file, "SELECT COUNT(*) FROM entries")[0][0] == 1
    decisions = [r["decision"] for r in rows(db_file, "SELECT decision FROM source_items ORDER BY created_at")]
    assert sorted(decisions) == ["created", "duplicate_content"]


def test_one_time_codes_never_reach_the_reader(phone, db_file):
    client, fake = phone
    _, token = setup_device(db_file)
    send(client, token, {**NOTE, "text": "Your OTP is 482913. Do not share it.", "key": "otp"})
    assert fake.texts == []
    source = rows(db_file, "SELECT decision, prefilter_result FROM source_items")[0]
    assert (source["decision"], source["prefilter_result"]) == ("dropped_sensitive", "dropped_sensitive")


def test_card_numbers_are_redacted_before_reading(phone, db_file):
    client, fake = phone
    _, token = setup_device(db_file)
    send(client, token, {**NOTE, "text": "Card 4111 1111 1111 1111 paid 245.00. Ref REF-12345"})
    sent = fake.texts[0][0]
    assert "4111" not in sent and "REF-12345" in sent


def test_matches_an_entry_that_mail_already_created(phone, db_file):
    client, _ = phone
    uid, token = setup_device(db_file)
    conn = db.connect(db_file)
    existing = entries.add_entry(conn, uid, direction="expense", amount_minor=24500,
                                 occurred_on=date(2026, 11, 7), txn_ref_raw="REF-12345", status="confirmed")
    conn.commit()
    conn.close()
    send(client, token)
    assert [r["id"] for r in rows(db_file, "SELECT id FROM entries")] == [existing]
    source = rows(db_file, "SELECT decision, entry_id FROM source_items")[0]
    assert (source["decision"], source["entry_id"]) == ("matched", existing)


def test_not_a_receipt_creates_nothing(db_file):
    fake = FakeText({**GOOD, "is_financial_record": False})
    with TestClient(create_app(db_file, extractor=fake, extract_users={"alice"})) as client:
        _, token = setup_device(db_file)
        assert send(client, token).status_code == 202
    assert rows(db_file, "SELECT COUNT(*) FROM entries")[0][0] == 0
    assert rows(db_file, "SELECT decision FROM source_items")[0][0] == "not_receipt"


def test_daily_limit_stops_reading(phone, db_file):
    client, fake = phone  # limit is 5
    _, token = setup_device(db_file)
    for index in range(7):
        send(client, token, {**NOTE, "key": f"k{index}", "text": f"Paid {100 + index}.00 THB to Shop {index}"})
    assert len(fake.texts) == 5
    errors = rows(db_file, "SELECT error FROM source_items WHERE decision = 'error'")
    assert len(errors) == 2 and "limit" in errors[0][0]


def test_reading_disabled_for_user_or_server(db_file):
    _, token = setup_device(db_file)
    with TestClient(create_app(db_file, extractor=FakeText(), extract_users={"bob"})) as client:
        assert send(client, token).status_code == 503
    with TestClient(create_app(db_file, extractor=None, extract_users={"alice"})) as client:
        assert send(client, token).status_code == 503
    assert rows(db_file, "SELECT COUNT(*) FROM entries")[0][0] == 0


def test_entries_belong_to_the_token_owner(phone, db_file):
    client, _ = phone
    _, bob_token = setup_device(db_file, "bob")
    # bob is not in extract_users, so his notifications are refused and never become anyone's entry
    assert send(client, bob_token).status_code == 503
    assert rows(db_file, "SELECT COUNT(*) FROM entries")[0][0] == 0


# ---- the page ---------------------------------------------------------------------------------


def devices_post(client, url, **data):
    page = client.get("/devices")
    return client.post(url, data={**data, "csrf": csrf_from(page.text)}, follow_redirects=False)


def test_devices_page_flow(phone, db_file):
    client, _ = phone
    assert login(client).status_code == 303
    created = devices_post(client, "/devices/add", name="Pixel Zed")
    assert created.status_code == 200
    token = created.text.split('value="etn_', 1)[1].split('"', 1)[0]
    assert "Pixel Zed" in client.get("/devices").text and token not in client.get("/devices").text
    assert devices_post(client, "/devices/apps/add", package=PKG, label="Zed Bank").status_code == 303
    assert "Zed Bank" in client.get("/devices").text
    assert send(client.__class__(client.app), "etn_" + token).status_code == 202
    assert devices_post(client, "/devices/apps/add", package="bad").status_code == 303
    assert devices_post(client, "/devices/apps/remove", package=PKG).status_code == 303
    token_id = rows(db_file, "SELECT id FROM device_tokens")[0]["id"]
    assert devices_post(client, f"/devices/{token_id}/revoke").status_code == 303
    assert "Pixel Zed" not in client.get("/devices").text


def test_devices_are_private_and_need_login(phone, db_file):
    client, _ = phone
    uid, token = setup_device(db_file, package="com.secret.alicebank")
    token_id = rows(db_file, "SELECT id FROM device_tokens")[0]["id"]
    anonymous = TestClient(client.app)
    assert anonymous.get("/devices", follow_redirects=False).status_code == 303
    bob = TestClient(client.app)
    assert login(bob, "bob", "another long passphrase").status_code == 303
    assert devices_post(bob, f"/devices/{token_id}/revoke").status_code == 404
    assert "com.secret.alicebank" not in bob.get("/devices").text
    assert send(client, token, {**NOTE, "package": "com.secret.alicebank"}).status_code == 202  # still valid
