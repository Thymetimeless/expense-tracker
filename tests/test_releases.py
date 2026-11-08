import hashlib
import json

import pytest

from app import db, notify, releases

APK = b"PK\x03\x04 pretend this is an apk " * 100


@pytest.fixture
def release_dir(db_file):
    folder = db_file.parent / "app-releases"
    folder.mkdir()
    return folder


@pytest.fixture
def token(db_file):
    conn = db.connect(db_file)
    uid = db.get_user_by_name(conn, "alice")["id"]
    value = notify.create_token(conn, uid, "phone")
    conn.close()
    return value


def publish(folder, code=2, name="1.1", notes="Fixes", filename="expense-notifier-2.apk", data=APK, **extra):
    (folder / filename).write_bytes(data)
    meta = {"version_code": code, "version_name": name, "file": filename, "notes": notes, **extra}
    (folder / "latest.json").write_text(json.dumps(meta), encoding="utf-8")


def auth(token):
    return {"Authorization": f"Bearer {token}"}


def test_latest_reports_the_release_with_a_measured_hash(client, release_dir, token):
    publish(release_dir, sha256="0" * 64, size=1)  # hash and size in the JSON are ignored
    response = client.get("/api/app/latest", headers=auth(token))
    assert response.status_code == 200
    assert response.json() == {
        "version_code": 2, "version_name": "1.1", "notes": "Fixes", "size": len(APK),
        "sha256": hashlib.sha256(APK).hexdigest(),
    }  # fmt: skip


def test_download_returns_the_apk(client, release_dir, token):
    publish(release_dir)
    response = client.get("/api/app/download", headers=auth(token))
    assert response.status_code == 200 and response.content == APK
    assert response.headers["content-type"] == "application/vnd.android.package-archive"
    assert "expense-notifier-2.apk" in response.headers["content-disposition"]


def test_both_endpoints_need_a_device_token(client, release_dir, token, db_file):
    publish(release_dir)
    for url in ("/api/app/latest", "/api/app/download"):
        assert client.get(url).status_code == 401
        assert client.get(url, headers=auth("etn_wrong")).status_code == 401
        assert client.get(url, headers={"Authorization": "Basic abc"}).status_code == 401
    # a logged-in browser session is not a device
    from tests.conftest import login

    assert login(client).status_code == 303
    assert client.get("/api/app/latest").status_code == 401
    conn = db.connect(db_file)
    notify.revoke_token(conn, 1, notify.list_tokens(conn, 1)[0]["id"])
    conn.close()
    assert client.get("/api/app/latest", headers=auth(token)).status_code == 401


def test_nothing_published_is_a_404(client, release_dir, token):
    assert client.get("/api/app/latest", headers=auth(token)).status_code == 404
    assert client.get("/api/app/download", headers=auth(token)).status_code == 404


@pytest.mark.parametrize(
    "meta",
    [
        {"version_code": "2", "version_name": "1", "file": "a.apk"},
        {"version_code": True, "version_name": "1", "file": "a.apk"},
        {"version_code": 0, "version_name": "1", "file": "a.apk"},
        {"version_code": 2, "version_name": "", "file": "a.apk"},
        {"version_code": 2, "version_name": "1", "file": "../secret.apk"},
        {"version_code": 2, "version_name": "1", "file": "sub/a.apk"},
        {"version_code": 2, "version_name": "1", "file": "a.txt"},
        {"version_code": 2, "version_name": "1", "file": "missing.apk"},
        {"version_code": 2, "version_name": "1"},
    ],
)
def test_bad_metadata_is_never_served(client, release_dir, token, meta):
    (release_dir / "a.apk").write_bytes(APK)
    (release_dir.parent / "secret.apk").write_bytes(b"do not serve")
    (release_dir / "latest.json").write_text(json.dumps(meta), encoding="utf-8")
    assert client.get("/api/app/latest", headers=auth(token)).status_code == 404
    assert client.get("/api/app/download", headers=auth(token)).status_code == 404


def test_latest_json_with_a_byte_order_mark_is_accepted(client, release_dir, token):
    publish(release_dir)
    raw = (release_dir / "latest.json").read_bytes()
    (release_dir / "latest.json").write_bytes(b"\xef\xbb\xbf" + raw)  # what Windows PowerShell's utf8 writes
    assert client.get("/api/app/latest", headers=auth(token)).status_code == 200


def test_broken_json_and_empty_files_are_ignored(client, release_dir, token):
    (release_dir / "latest.json").write_text("{not json", encoding="utf-8")
    assert client.get("/api/app/latest", headers=auth(token)).status_code == 404
    publish(release_dir, data=b"")
    assert client.get("/api/app/latest", headers=auth(token)).status_code == 404


def test_hash_follows_a_replaced_file_and_notes_are_limited(client, release_dir, token):
    publish(release_dir, notes="x" * 5000)
    first = client.get("/api/app/latest", headers=auth(token)).json()
    assert len(first["notes"]) == releases.MAX_NOTES
    publish(release_dir, code=3, name="1.2", filename="expense-notifier-2.apk", data=APK + b"more")
    second = client.get("/api/app/latest", headers=auth(token)).json()
    assert second["version_code"] == 3 and second["sha256"] == hashlib.sha256(APK + b"more").hexdigest()
    assert second["sha256"] != first["sha256"]


def test_release_dir_follows_the_database_folder(db_file, monkeypatch):
    from app import config

    monkeypatch.delenv("EXPENSE_APP_DIR", raising=False)
    assert config.app_release_dir(db_file) == db_file.parent / "app-releases"
    monkeypatch.setenv("EXPENSE_APP_DIR", "/somewhere/else")
    assert str(config.app_release_dir(db_file)).replace("\\", "/") == "/somewhere/else"
