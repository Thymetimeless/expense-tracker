import pytest
from fastapi.testclient import TestClient

from app import config, db
from app.main import create_app
from tests.conftest import OTHER_PASSWORD, PASSWORD
from tests.test_api import entry, sign_in
from tests.test_import import CSV
from tests.test_receipts import GOOD, FakeExtractor, jpeg_bytes
from tests.test_review import seed_source


FULL = {
    "is_financial_record": True, "direction": "expense", "occurred_on": None, "amount_minor": None, "counterparty": "Shop",
    "description": None, "transaction_ref": None, "needs_review": True, "reason": "Amount missing.",
}


def test_tools_need_a_session(client):
    for path in ("/api/categories/tree", "/api/recurring", "/api/devices", "/api/imports", "/api/receipts", "/api/inbox/x"):
        assert client.get(path).status_code == 401, path


def test_category_management(client):
    headers = sign_in(client)
    tree = client.get("/api/categories/tree").json()["groups"]
    food = next(g for g in tree if g["name"] == "food")
    assert food["direction"] == "expense" and food["count"] == 0 and food["children"] == [] and food["color"]

    made = client.post("/api/categories", json={"name": "Pets", "direction": "expense"}, headers=headers)
    assert made.status_code == 200
    pets = made.json()["id"]
    assert client.post("/api/categories", json={"name": "Vet", "direction": "expense", "parent_id": pets}, headers=headers).status_code == 400
    sub = client.post("/api/categories", json={"name": "Vet", "direction": "expense", "color": "#009E73"}, headers=headers).json()["id"]
    assert client.post("/api/categories", json={"name": "", "direction": "expense"}, headers=headers).status_code == 400

    assert client.put(f"/api/categories/{pets}", json={"name": "Animals"}, headers=headers).status_code == 200
    assert client.post(f"/api/categories/{pets}/hide", json={"hidden": True}, headers=headers).status_code == 200
    names = [g["name"] for g in client.get("/api/categories").json()["groups"]]
    assert "Animals" not in names  # hidden from the pickers
    hidden = next(g for g in client.get("/api/categories/tree").json()["groups"] if g["id"] == pets)
    assert hidden["hidden"] is True
    vet = next(g for g in client.get("/api/categories/tree").json()["groups"] if g["id"] == sub)
    assert vet["color"] == "#009E73"  # the colour sent when adding is kept

    assert client.post(f"/api/categories/{sub}/color", json={"color": "#D55E00"}, headers=headers).status_code == 200
    assert client.post(f"/api/categories/{sub}/color", json={"color": "#123456"}, headers=headers).status_code == 400  # not in the palette
    assert client.delete(f"/api/categories/{sub}", headers=headers).status_code == 200
    assert client.post(f"/api/categories/{pets}/hide", json={"hidden": True}).status_code == 403  # no token


def test_a_used_category_cannot_be_deleted_silently(client):
    headers = sign_in(client)
    client.post("/api/entries", json=entry(category="food"), headers=headers)
    food = next(g for g in client.get("/api/categories/tree").json()["groups"] if g["name"] == "food")
    assert food["count"] == 1


def test_recurring_rules(client):
    headers = sign_in(client)
    body = {
        "direction": "expense", "amount": "500.00", "counterparty": "Rent", "category": "rent", "frequency": "monthly",
        "start_date": config.today().isoformat(), "end_date": "", "auto_confirm": False,
    }  # fmt: skip
    added = client.post("/api/recurring", json=body, headers=headers)
    assert added.status_code == 200 and added.json()["created"] == 1  # due today, created straight away
    rules = client.get("/api/recurring").json()
    assert rules["today"] == config.today().isoformat() and len(rules["rules"]) == 1
    rule = rules["rules"][0]
    assert rule["amount_minor"] == 50000 and rule["active"] is True and rule["next"]

    assert client.post("/api/recurring", json={**body, "amount": "x"}, headers=headers).status_code == 400
    assert client.post(f"/api/recurring/{rule['id']}/pause", json={"active": False}, headers=headers).status_code == 200
    assert client.get("/api/recurring").json()["rules"][0]["active"] is False
    assert client.post("/api/recurring/run", headers=headers).json() == {"created": 0}
    assert client.delete(f"/api/recurring/{rule['id']}", headers=headers).status_code == 200
    assert client.delete(f"/api/recurring/{rule['id']}", headers=headers).status_code == 404
    assert client.get("/api/review").json()["pending"][0]["entry"]["counterparty"] == "Rent"  # the created entry was kept


def test_devices_apps_and_albums(client):
    headers = sign_in(client)
    state = client.get("/api/devices").json()
    assert state["apps"] == [] and state["albums"] == [] and state["disabled"]  # no reader switched on in tests

    assert client.post("/api/devices/apps", json={"package": "com.example.bank", "label": "My bank"}, headers=headers).status_code == 200
    assert client.post("/api/devices/apps", json={"package": "not a package"}, headers=headers).status_code == 400
    assert client.post("/api/devices/albums", json={"album": "Screenshots"}, headers=headers).status_code == 200
    state = client.get("/api/devices").json()
    assert state["apps"] == [{"package": "com.example.bank", "label": "My bank"}] and state["albums"] == ["Screenshots"]

    assert client.post("/api/devices/apps/remove", json={"package": "com.example.bank"}, headers=headers).status_code == 200
    assert client.post("/api/devices/apps/remove", json={"package": "com.example.bank"}, headers=headers).status_code == 404
    assert client.post("/api/devices/albums/remove", json={"album": "Screenshots"}, headers=headers).status_code == 200
    # the notification and photo endpoints the phone already uses see the same list
    client.post("/api/devices/apps", json={"package": "com.example.bank"}, headers=headers)
    assert client.get("/api/notifications/apps").json()["packages"] == ["com.example.bank"]


def test_statement_import_end_to_end(client):
    headers = sign_in(client)
    up = client.post("/api/imports", files={"file": ("statement.csv", CSV.encode())}, headers=headers)
    assert up.status_code == 200, up.text
    batch = up.json()["batch_id"]

    shown = client.get(f"/api/imports/{batch}").json()
    assert shown["status"] == "mapping" and shown["total_rows"] == 4 and len(shown["columns"]) == 4
    assert shown["preview"][0][0] == "Date" and shown["mapping"]["has_header"] is True

    bad = client.post(f"/api/imports/{batch}/run", json={"date_col": 99, "amount_col": 3}, headers=headers)
    assert bad.status_code == 400
    mapping = {"has_header": True, "date_col": 0, "description_col": 1, "ref_col": 2, "amount_col": 3, "amount_mode": "signed"}
    ran = client.post(f"/api/imports/{batch}/run", json=mapping, headers=headers)
    assert ran.status_code == 200 and ran.json()["result"]["created"] == 3
    assert client.post(f"/api/imports/{batch}/run", json=mapping, headers=headers).status_code == 400  # only once

    # the same file again is refused once it was imported
    again = client.post("/api/imports", files={"file": ("statement.csv", CSV.encode())}, headers=headers)
    assert again.status_code == 400 and "already imported" in again.json()["detail"]

    done = client.get(f"/api/imports/{batch}").json()
    assert done["status"] == "done" and done["counts"]["waiting"] == 3
    assert client.post(f"/api/imports/{batch}/confirm", headers=headers).json() == {"confirmed": 3}
    assert client.get("/api/imports").json()["batches"][0]["id"] == batch
    assert client.post(f"/api/imports/{batch}/undo", headers=headers).json() == {"removed": 0}  # all were confirmed
    assert client.get("/api/imports/nope").status_code == 404


def test_import_with_a_bad_file(client):
    headers = sign_in(client)
    response = client.post("/api/imports", files={"file": ("notes.docx", b"hello")}, headers=headers)
    assert response.status_code == 400 and response.json()["detail"]


@pytest.fixture
def reader(db_file):
    fake = FakeExtractor()
    with TestClient(create_app(db_file, extractor=fake, extract_users={"alice"})) as c:
        yield c, fake


def test_receipt_flow(reader):
    client, fake = reader
    headers = sign_in(client)
    assert client.get("/api/receipts").json() == {"disabled": None, "pending": []}

    up = client.post("/api/receipts", files={"file": ("r.jpg", jpeg_bytes(), "image/jpeg")}, headers=headers)
    assert up.status_code == 200, up.text
    upload_id = up.json()["id"]
    assert len(fake.calls) == 1

    shown = client.get(f"/api/receipts/{upload_id}").json()
    assert shown["values"]["amount"] == "245.00" and shown["values"]["counterparty"] == "Sample Cafe" and shown["has_image"] is True
    assert shown["warnings"] == [] and shown["reason"] == GOOD["reason"]
    assert client.get(f"/api/receipts/{upload_id}/image").headers["content-type"] == "image/jpeg"
    assert [p["id"] for p in client.get("/api/receipts").json()["pending"]] == [upload_id]

    saved = client.post(f"/api/receipts/{upload_id}/save", json=entry(amount="245.00", counterparty="Sample Cafe"), headers=headers)
    assert saved.status_code == 200 and saved.json()["saved"] is True
    assert client.get(f"/api/receipts/{upload_id}").status_code == 404  # closed, and the photo is deleted
    assert client.get("/api/entries").json()["count"] == 1


def test_receipt_discard_errors_and_switch_off(reader, client):
    rc, fake = reader
    headers = sign_in(rc)
    upload_id = rc.post("/api/receipts", files={"file": ("r.jpg", jpeg_bytes(), "image/jpeg")}, headers=headers).json()["id"]
    assert rc.post(f"/api/receipts/{upload_id}/save", json=entry(amount="oops"), headers=headers).status_code == 400
    assert rc.post(f"/api/receipts/{upload_id}/discard", headers=headers).status_code == 200
    assert rc.post(f"/api/receipts/{upload_id}/discard", headers=headers).status_code == 404

    bad = rc.post("/api/receipts", files={"file": ("r.jpg", b"not an image", "image/jpeg")}, headers=headers)
    assert bad.status_code == 400

    off_headers = sign_in(client)  # the plain client has no reader
    off = client.post("/api/receipts", files={"file": ("r.jpg", jpeg_bytes(), "image/jpeg")}, headers=off_headers)
    assert off.status_code == 403 and "not switched on" in off.json()["detail"]


def test_mail_that_needs_details(client, db_file):
    headers = sign_in(client)
    source = seed_source(db_file, decision="pending", subject="Order shipped", extraction=FULL)
    shown = client.get(f"/api/inbox/{source}").json()
    assert shown["subject"] == "Order shipped" and shown["values"]["counterparty"] == "Shop" and shown["values"]["occurred_on"]

    assert client.post(f"/api/inbox/{source}/save", json=entry(amount="x"), headers=headers).status_code == 400
    assert client.post(f"/api/inbox/{source}/save", json=entry(amount="99.00", counterparty="Shop"), headers=headers).status_code == 200
    assert client.get(f"/api/inbox/{source}").status_code == 404  # no longer pending
    assert client.get("/api/entries").json()["count"] == 1

    other = seed_source(db_file, decision="pending")
    assert client.post(f"/api/inbox/{other}/discard", headers=headers).status_code == 200
    assert client.post(f"/api/inbox/{other}/discard", headers=headers).status_code == 404


def test_other_users_cannot_reach_my_tools_data(client, db_file):
    headers = sign_in(client)
    source = seed_source(db_file, decision="pending")
    client.post("/api/devices/apps", json={"package": "com.example.bank"}, headers=headers)
    with TestClient(create_app(db_file)) as bob:
        bob_headers = sign_in(bob, "bob", OTHER_PASSWORD)
        assert bob.get(f"/api/inbox/{source}").status_code == 404
        assert bob.post(f"/api/inbox/{source}/discard", headers=bob_headers).status_code == 404
        assert bob.get("/api/devices").json()["apps"] == []
        assert bob.get("/api/recurring").json()["rules"] == []
