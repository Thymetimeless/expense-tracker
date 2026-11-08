import io
import sqlite3

import pytest

from app import db, users
from tests.conftest import OTHER_PASSWORD, PASSWORD, csrf_from, login
from tests.test_entries import add, rows


def test_each_user_only_sees_own_entries(authed, bob):
    add(authed, counterparty="Alice cafe")
    add(bob, counterparty="Bob kiosk")
    assert "Alice cafe" in authed.get("/").text
    assert "Bob kiosk" not in authed.get("/").text
    assert "Bob kiosk" in bob.get("/").text
    assert "Alice cafe" not in bob.get("/").text


def test_user_cannot_delete_someone_elses_entry(authed, bob, db_file):
    add(authed, counterparty="Alice cafe")
    entry_id = rows(db_file)[0]["id"]
    response = bob.post(
        f"/entries/{entry_id}/delete", data={"csrf": csrf_from(bob.get("/").text)}
    )
    assert response.status_code == 404
    assert rows(db_file)[0]["status"] == "confirmed"
    assert "Alice cafe" in authed.get("/").text


def test_totals_are_per_user(authed, bob):
    add(authed, amount="100")
    add(bob, amount="900")
    assert "100.00" in authed.get("/").text
    assert "900.00" not in authed.get("/").text


def test_entries_store_the_owner(authed, db_file):
    add(authed)
    conn = db.connect(db_file)
    try:
        alice = db.get_user_by_name(conn, "alice")
    finally:
        conn.close()
    assert rows(db_file)[0]["user_id"] == alice["id"]


def test_create_user_validation(tmp_path):
    conn = db.connect(tmp_path / "v.db")
    db.migrate(conn)
    with pytest.raises(ValueError):
        db.create_user(conn, "a", "long enough password")
    with pytest.raises(ValueError):
        db.create_user(conn, "bad name!", "long enough password")
    with pytest.raises(ValueError):
        db.create_user(conn, "carol", "12345")
    db.create_user(conn, "Carol", "123456")
    with pytest.raises(ValueError):
        db.create_user(conn, "carol", "another password")  # same name, different case
    conn.close()


def test_change_password(client, db_file):
    conn = db.connect(db_file)
    db.set_user_password(conn, "alice", "brand new pass")
    with pytest.raises(ValueError):
        db.set_user_password(conn, "nobody", "brand new pass")
    conn.close()
    assert login(client, "alice", PASSWORD).status_code == 401
    assert login(client, "alice", "brand new pass").status_code == 303


def test_legacy_single_password_becomes_owner(tmp_path):
    path = tmp_path / "legacy.db"
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.executescript(db.MIGRATIONS[0])
    conn.execute("CREATE TABLE schema_version (version INTEGER NOT NULL)")
    conn.execute("INSERT INTO schema_version VALUES (1)")
    conn.execute(
        "INSERT INTO settings (key, value) VALUES ('password_hash', 'scrypt$legacy-hash')"
    )
    conn.execute(
        "INSERT INTO entries (id, direction, amount_minor, occurred_on, status, created_at, updated_at)"
        " VALUES ('e1', 'expense', 100, '2026-11-01', 'confirmed', 'x', 'x')"
    )
    conn.commit()

    db.migrate(conn)

    owner = conn.execute("SELECT * FROM users").fetchall()
    assert [u["username"] for u in owner] == ["owner"]
    assert owner[0]["password_hash"] == "scrypt$legacy-hash"
    assert conn.execute("SELECT user_id FROM entries").fetchone()["user_id"] == owner[0]["id"]
    assert db.get_setting(conn, "password_hash") is None
    conn.close()


def test_cli_add_list_passwd(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("EXPENSE_DB", str(tmp_path / "cli.db"))

    monkeypatch.setattr("sys.stdin", io.StringIO("123456\n"))
    assert users.main(["add", "owner", "--password-stdin"]) == 0

    monkeypatch.setattr("sys.stdin", io.StringIO("123456\n"))
    assert users.main(["add", "owner", "--password-stdin"]) == 1  # duplicate

    monkeypatch.setattr("sys.stdin", io.StringIO("short\n"))
    assert users.main(["add", "friend", "--password-stdin"]) == 1  # too short

    monkeypatch.setattr("sys.stdin", io.StringIO("a better password\n"))
    assert users.main(["add", "friend", "--password-stdin"]) == 0

    monkeypatch.setattr("sys.stdin", io.StringIO("changed password\n"))
    assert users.main(["passwd", "friend", "--password-stdin"]) == 0

    capsys.readouterr()
    assert users.main(["list"]) == 0
    listing = capsys.readouterr().out
    assert "owner" in listing and "friend" in listing
    assert "123456" not in listing and "password" not in listing.lower()

    conn = db.connect(tmp_path / "cli.db")
    try:
        from app import security

        stored = db.get_user_by_name(conn, "owner")["password_hash"]
        assert security.verify_password("123456", stored)
    finally:
        conn.close()


def test_other_password_does_not_work_for_wrong_user(client):
    assert login(client, "alice", OTHER_PASSWORD).status_code == 401
