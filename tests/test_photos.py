import io
from datetime import date

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from app import db, entries, extract, notify
from app.main import create_app
from tests.conftest import csrf_from, login

GOOD = {
    "is_financial_record": True, "direction": "expense", "occurred_on": "2026-11-07", "amount": "245.00",
    "counterparty": "Sample Cafe", "description": "Transfer", "transaction_ref": "REF-12345",
    "needs_review": False, "reason": "Transfer slip.",
}  # fmt: skip
NOT_A_SLIP = {"is_financial_record": False, "reason": "A landscape photo."}
HEADER = {"X-Expense-App": "1"}


class FakeReader:
    def __init__(self, result=None, error=None):
        self.result = dict(GOOD) if result is None else result
        self.error = error
        self.calls = 0

    def extract(self, image, media_type, today):
        self.calls += 1
        if self.error:
            raise self.error
        return self.result


def png(color=(200, 30, 30), size=(600, 1200)) -> bytes:
    out = io.BytesIO()
    Image.new("RGB", size, color).save(out, "PNG")
    return out.getvalue()


@pytest.fixture
def phone(db_file):
    reader = FakeReader()
    with TestClient(create_app(db_file, extractor=reader, extract_users={"alice"})) as client:
        assert login(client).status_code == 303
        yield client, reader


def allow(db_file, album="Screenshots", user="alice"):
    conn = db.connect(db_file)
    notify.add_album(conn, db.get_user_by_name(conn, user)["id"], album)
    conn.close()


def rows(db_file, sql):
    conn = db.connect(db_file)
    try:
        return conn.execute(sql).fetchall()
    finally:
        conn.close()


def send(client, image=None, album="Screenshots", headers=HEADER, taken_at="1794045600000"):
    return client.post(
        "/api/photos",
        files={"file": ("slip.png", png() if image is None else image, "image/png")},
        data={"album": album, "taken_at": taken_at},
        headers=headers,
    )


def test_a_slip_becomes_a_pending_entry_and_the_image_is_not_kept(phone, db_file):
    client, reader = phone
    allow(db_file)
    reply = send(client)
    assert reply.status_code == 200 and reply.json() == {"status": "created"}
    entry = rows(db_file, "SELECT * FROM entries")[0]
    assert (entry["status"], entry["amount_minor"], entry["counterparty"]) == ("pending_review", 24500, "Sample Cafe")
    source = rows(db_file, "SELECT * FROM source_items")[0]
    assert source["source_type"] == "photo" and source["subject"] == "Screenshots" and entry["source_item_id"] == source["id"]
    assert "Slip photo" in client.get("/review").text
    assert not list(db_file.parent.glob("receipts/*"))  # nothing stored on disk


def test_a_photo_that_is_not_a_slip_is_remembered_and_never_read_twice(phone, db_file):
    client, reader = phone
    allow(db_file)
    reader.result = NOT_A_SLIP
    assert send(client).json() == {"status": "not_receipt"}
    assert send(client).json() == {"status": "seen"}
    assert reader.calls == 1 and rows(db_file, "SELECT * FROM entries") == []


def test_a_slip_that_matches_an_existing_entry_is_not_added_again(phone, db_file):
    client, reader = phone
    allow(db_file)
    conn = db.connect(db_file)
    entries.add_entry(conn, 1, direction="expense", amount_minor=24500, occurred_on=date(2026, 11, 7),
                      counterparty="Sample Cafe", txn_ref_raw="REF-12345")  # fmt: skip
    conn.commit()
    conn.close()
    assert send(client).json() == {"status": "matched"}
    assert len(rows(db_file, "SELECT * FROM entries")) == 1


def test_the_guards(phone, db_file, monkeypatch):
    client, reader = phone
    allow(db_file)
    assert send(client, headers={}).status_code == 415  # no app header
    assert send(client, album="Camera").json()["status"] == "ignored" and reader.calls == 0
    assert send(client, image=b"not an image").status_code == 422
    monkeypatch.setattr(extract, "MAX_UPLOAD_BYTES", 100)
    assert send(client).status_code == 413
    monkeypatch.undo()
    with TestClient(create_app(db_file)) as anonymous:
        assert send(anonymous).status_code == 401
    with TestClient(create_app(db_file, extractor=reader, extract_users=set())) as nobody:
        login(nobody)
        assert send(nobody).status_code == 503  # reading is not enabled for this account


def test_daily_limit(phone, db_file, monkeypatch):
    client, reader = phone
    allow(db_file)
    monkeypatch.setenv("EXPENSE_PHOTO_DAILY_LIMIT", "1")
    assert send(client, png((1, 2, 3))).status_code == 200
    assert send(client, png((4, 5, 6))).status_code == 429


def test_a_reader_failure_records_nothing_so_the_phone_can_retry(phone, db_file):
    client, reader = phone
    allow(db_file)
    reader.error = extract.ExtractionError("The reader is busy with another item.")
    assert send(client).status_code == 502
    assert rows(db_file, "SELECT * FROM source_items") == []
    reader.error = None
    assert send(client).json() == {"status": "created"}


def test_albums_are_managed_per_user(phone, db_file):
    client, _ = phone
    page = client.get("/devices")
    token = csrf_from(page.text)
    assert client.post("/devices/albums/add", data={"album": "  Screenshots ", "csrf": token}).status_code == 200
    assert client.get("/api/photos/albums").json() == {"albums": ["Screenshots"]}
    assert "Screenshots" in client.get("/devices").text
    with TestClient(create_app(db_file)) as other:
        login(other, "bob", "another long passphrase")
        assert other.get("/api/photos/albums").json() == {"albums": []}
    assert client.post("/devices/albums/add", data={"album": "x", "csrf": "bad"}).status_code == 403
    client.post("/devices/albums/remove", data={"album": "Screenshots", "csrf": token})
    assert client.get("/api/photos/albums").json() == {"albums": []}


def test_albums_api_needs_a_session(client):
    assert client.get("/api/photos/albums").status_code == 401


def test_migration_rebuilds_source_items_and_keeps_every_link(tmp_path):
    path = tmp_path / "old.db"
    conn = db.connect(path)
    conn.execute("CREATE TABLE schema_version (version INTEGER NOT NULL)")
    for index, script in enumerate(db.MIGRATIONS[:-1], start=1):
        conn.executescript(script) if isinstance(script, str) else script(conn)
        conn.execute("INSERT INTO schema_version (version) VALUES (?)", (index,))
    uid = db.create_user(conn, "carol", "long enough pw")
    conn.execute(
        "INSERT INTO source_items (id, user_id, source_type, external_id, received_at, prefilter_result, decision, created_at) "
        "VALUES ('s1', ?, 'notification', 'k1', 'x', 'passed', 'created', 'x')",
        (uid,),
    )
    conn.execute(
        "INSERT INTO entries (id, user_id, direction, amount_minor, occurred_on, source_item_id, created_at, updated_at) "
        "VALUES ('e1', ?, 'expense', 100, '2026-11-01', 's1', 'x', 'x')",
        (uid,),
    )
    conn.execute("INSERT INTO entry_sources (entry_id, source_item_id, link_kind, linked_at) VALUES ('e1', 's1', 'created', 'x')")
    conn.commit()
    db.migrate(conn)
    assert conn.execute("SELECT source_type FROM source_items WHERE id = 's1'").fetchone()[0] == "notification"
    assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
    assert conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1
    conn.execute(
        "INSERT INTO source_items (id, user_id, source_type, external_id, received_at, prefilter_result, decision, created_at) "
        "VALUES ('s2', ?, 'photo', 'h', 'x', 'passed', 'not_receipt', 'x')",
        (uid,),
    )  # a photo row is now allowed
    conn.close()
