import hashlib
import json

import pytest
from fastapi.testclient import TestClient

from app import releases
from tests.conftest import login

APK = b"PK\x03\x04 pretend this is an apk " * 100


@pytest.fixture
def release_dir(db_file):
    folder = db_file.parent / "app-releases"
    folder.mkdir()
    return folder


def publish(folder, code=2, name="1.1", notes="Fixes", filename="expense-notifier-2.apk", data=APK, **extra):
    (folder / filename).write_bytes(data)
    meta = {"version_code": code, "version_name": name, "file": filename, "notes": notes, **extra}
    (folder / "latest.json").write_text(json.dumps(meta), encoding="utf-8")


def test_latest_reports_the_release_with_a_measured_hash(authed, release_dir):
    publish(release_dir, sha256="0" * 64, size=1)  # hash and size in the JSON are ignored
    response = authed.get("/api/app/latest")
    assert response.status_code == 200
    assert response.json() == {
        "version_code": 2, "version_name": "1.1", "notes": "Fixes", "size": len(APK),
        "sha256": hashlib.sha256(APK).hexdigest(),
    }  # fmt: skip


def test_download_returns_the_apk(authed, release_dir):
    publish(release_dir)
    response = authed.get("/api/app/download")
    assert response.status_code == 200 and response.content == APK
    assert response.headers["content-type"] == "application/vnd.android.package-archive"
    assert "expense-notifier-2.apk" in response.headers["content-disposition"]


def test_both_endpoints_need_a_signed_in_user(authed, release_dir):
    publish(release_dir)
    anonymous = TestClient(authed.app)
    for url in ("/api/app/latest", "/api/app/download"):
        assert anonymous.get(url).status_code == 401
        assert anonymous.get(url, headers={"Authorization": "Bearer etn_old_token"}).status_code == 401
    assert login(anonymous).status_code == 303
    assert anonymous.get("/api/app/latest").status_code == 200
    anonymous.post("/logout", data={"csrf": "wrong"})  # a bad csrf must not end the session
    assert anonymous.get("/api/app/latest").status_code == 200


def test_nothing_published_is_a_404(authed, release_dir):
    assert authed.get("/api/app/latest").status_code == 404
    assert authed.get("/api/app/download").status_code == 404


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
def test_bad_metadata_is_never_served(authed, release_dir, meta):
    (release_dir / "a.apk").write_bytes(APK)
    (release_dir.parent / "secret.apk").write_bytes(b"do not serve")
    (release_dir / "latest.json").write_text(json.dumps(meta), encoding="utf-8")
    assert authed.get("/api/app/latest").status_code == 404
    assert authed.get("/api/app/download").status_code == 404


def test_latest_json_with_a_byte_order_mark_is_accepted(authed, release_dir):
    publish(release_dir)
    raw = (release_dir / "latest.json").read_bytes()
    (release_dir / "latest.json").write_bytes(b"\xef\xbb\xbf" + raw)  # what Windows PowerShell's utf8 writes
    assert authed.get("/api/app/latest").status_code == 200


def test_broken_json_and_empty_files_are_ignored(authed, release_dir):
    (release_dir / "latest.json").write_text("{not json", encoding="utf-8")
    assert authed.get("/api/app/latest").status_code == 404
    publish(release_dir, data=b"")
    assert authed.get("/api/app/latest").status_code == 404


def test_hash_follows_a_replaced_file_and_notes_are_limited(authed, release_dir):
    publish(release_dir, notes="x" * 5000)
    first = authed.get("/api/app/latest").json()
    assert len(first["notes"]) == releases.MAX_NOTES
    publish(release_dir, code=3, name="1.2", filename="expense-notifier-2.apk", data=APK + b"more")
    second = authed.get("/api/app/latest").json()
    assert second["version_code"] == 3 and second["sha256"] == hashlib.sha256(APK + b"more").hexdigest()
    assert second["sha256"] != first["sha256"]


def test_release_dir_follows_the_database_folder(db_file, monkeypatch):
    from app import config

    monkeypatch.delenv("EXPENSE_APP_DIR", raising=False)
    assert config.app_release_dir(db_file) == db_file.parent / "app-releases"
    monkeypatch.setenv("EXPENSE_APP_DIR", "/somewhere/else")
    assert str(config.app_release_dir(db_file)).replace("\\", "/") == "/somewhere/else"
