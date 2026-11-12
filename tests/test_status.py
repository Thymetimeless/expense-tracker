"""The Status page: what each check says, and that the reader test and the LINE heartbeat work."""

from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import db, status
from app.main import create_app
from tests.conftest import PASSWORD, csrf_from, login
from tests.test_api import sign_in


class GoodReader:
    def extract_text(self, text, channel, meta, today):
        return {"is_financial_record": True, "amount": "10.00"}


class BrokenReader:
    def extract_text(self, text, channel, meta, today):
        raise RuntimeError("agy is not signed in")


def levels(report):
    return {c["name"]: c["level"] for c in report["checks"]}


def user_row(conn):
    return db.get_user_by_name(conn, "alice")


def collect(conn, tmp_path, **overrides):
    args = dict(
        started_at=datetime.now(timezone.utc).isoformat(timespec="seconds"), db_path=tmp_path / "x.db",
        reader_ready=True, reader_for_user=True, reader_test=None,
    )  # fmt: skip
    return status.collect(conn, user_row(conn), **(args | overrides))


@pytest.fixture
def conn(db_file):
    connection = db.connect(db_file)
    yield connection
    connection.close()


def test_a_fresh_database_is_healthy_except_for_the_line_poller(conn, tmp_path):
    report = collect(conn, tmp_path)
    got = levels(report)
    assert got["Server"] == "ok" and got["Database"] == "ok" and got["Disk"] in ("ok", "warn")
    assert got["LINE (KBank Live)"] == "warn"  # it has never reported
    assert report["worst"] == "warn" and report["problems"] >= 1


def test_line_heartbeat_ages_from_ok_to_warn_to_fail(conn, tmp_path):
    def line_level(minutes_ago):
        then = (datetime.now(timezone.utc) - timedelta(minutes=minutes_ago)).isoformat(timespec="seconds")
        db.set_setting(conn, status.HEARTBEAT_LINE, then)
        return levels(collect(conn, tmp_path))["LINE (KBank Live)"]

    assert (line_level(10), line_level(90), line_level(400)) == ("ok", "warn", "fail")


def test_mail_errors_and_the_reader_switch_show_up(conn, tmp_path):
    conn.execute(
        "INSERT INTO mail_accounts (user_id, address, last_error, created_at) VALUES (1, 'a@example.com', 'login refused', 'x')"
    )
    conn.commit()
    got = levels(collect(conn, tmp_path, reader_ready=False))
    assert got["Email a***"] == "fail" and got["Reader (agy)"] == "warn"
    assert levels(collect(conn, tmp_path, reader_test={"ok": False, "at": "2026-11-12T10:00:00", "message": "failed"}))["Reader (agy)"] == "fail"


def test_a_stale_schema_is_flagged(conn, tmp_path):
    conn.execute("INSERT INTO schema_version (version) VALUES (9999)")
    conn.commit()
    assert levels(collect(conn, tmp_path))["Database"] == "warn"


def test_selftest_reports_pass_and_failure():
    assert status.reader_selftest(GoodReader(), None)["ok"] is True
    broken = status.reader_selftest(BrokenReader(), None)
    assert broken["ok"] is False and "not signed in" in broken["message"]


def test_the_status_api_needs_a_login_and_healthz_shows_the_start_time(client):
    assert client.get("/api/status").status_code == 401
    assert client.post("/api/status/test-reader").status_code in (401, 403)
    health = client.get("/healthz").json()
    assert health["ok"] is True and health["started_at"].startswith("20")


def test_status_page_api_test_button_and_heartbeat(db_file):
    with TestClient(create_app(db_file, extractor=GoodReader(), extract_users={"alice"})) as client:
        headers = sign_in(client)
        before = client.get("/api/status").json()
        assert before["checks"][0]["name"] == "Server" and levels(before)["Reader (agy)"] == "ok"

        assert client.post("/api/heartbeat", json={"source": "line"}, headers=headers).status_code == 200
        assert client.post("/api/heartbeat", json={"source": "other"}, headers=headers).status_code == 400
        assert levels(client.get("/api/status").json())["LINE (KBank Live)"] == "ok"

        result = client.post("/api/status/test-reader", headers=headers).json()
        assert result["ok"] is True
        assert "passed" in [c for c in client.get("/api/status").json()["checks"] if c["name"] == "Reader (agy)"][0]["detail"]

        assert login(client).status_code in (303, 200)
        page = client.get("/status")
        assert page.status_code == 200 and "Test the reader now" in page.text and "LINE (KBank Live)" in page.text
        assert client.post("/status/test-reader", data={"csrf": "bad"}, follow_redirects=False).status_code == 403
        ok = client.post("/status/test-reader", data={"csrf": csrf_from(page.text)}, follow_redirects=False)
        assert ok.status_code == 303


def test_the_reader_test_is_refused_when_the_reader_is_off(db_file):
    with TestClient(create_app(db_file)) as client:
        headers = sign_in(client)
        result = client.post("/api/status/test-reader", headers=headers).json()
        assert result["ok"] is False and "not switched on" in result["message"]


def test_an_account_without_the_reader_is_not_a_problem(conn, tmp_path):
    db.set_setting(conn, status.HEARTBEAT_LINE, datetime.now(timezone.utc).isoformat(timespec="seconds"))
    report = collect(conn, tmp_path, reader_for_user=False)
    assert levels(report)["Reader (agy)"] == "info"
    assert "Reader (agy)" not in [c["name"] for c in report["checks"] if c["level"] in ("warn", "fail")]
