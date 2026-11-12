from app import security
from tests.conftest import OTHER_PASSWORD, PASSWORD, csrf_from, login


def test_unauthenticated_redirects_to_login(client):
    for path in ("/", "/add"):
        response = client.get(path, follow_redirects=False)
        assert response.status_code == 303
        assert response.headers["location"] == "/login"


def test_healthz_is_public(client):
    body = client.get("/healthz").json()
    assert body["ok"] is True and set(body) == {"ok", "started_at"}  # nothing else about the server is public


def test_docs_are_disabled(client):
    for path in ("/docs", "/redoc", "/openapi.json"):
        assert client.get(path, follow_redirects=False).status_code in (303, 404)


def test_wrong_password_rejected(client):
    response = login(client, "alice", "nope")
    assert response.status_code == 401
    assert client.get("/", follow_redirects=False).status_code == 303


def test_unknown_user_gets_same_error_as_wrong_password(client):
    wrong_pw = client.post(
        "/login",
        data={"username": "alice", "password": "nope", "csrf": csrf_from(client.get("/login").text)},
    )
    unknown = client.post(
        "/login",
        data={"username": "ghost", "password": "nope", "csrf": csrf_from(client.get("/login").text)},
    )
    assert wrong_pw.status_code == unknown.status_code == 401
    assert "Wrong username or password." in wrong_pw.text
    assert "Wrong username or password." in unknown.text


def test_wrong_password_keeps_the_username_in_the_form(client):
    response = login(client, "alice", "nope")
    assert 'value="alice"' in response.text


def test_login_without_csrf_rejected(client):
    client.get("/login")
    response = client.post(
        "/login", data={"username": "alice", "password": PASSWORD}, follow_redirects=False
    )
    assert response.status_code == 403


def test_login_and_logout(authed):
    page = authed.get("/")
    assert page.status_code == 200
    assert "alice" in page.text
    response = authed.post("/logout", data={"csrf": csrf_from(page.text)}, follow_redirects=False)
    assert response.status_code == 303
    assert authed.get("/", follow_redirects=False).status_code == 303


def test_username_is_case_insensitive(client):
    assert login(client, "ALICE", PASSWORD).status_code == 303


def test_lockout_is_per_username(client):
    for _ in range(5):
        assert login(client, "alice", "bad").status_code == 401
    assert login(client, "alice", PASSWORD).status_code == 429
    # bob is not affected by alice's failures
    assert login(client, "bob", OTHER_PASSWORD).status_code == 303


def test_login_blocked_when_no_users_exist(tmp_path):
    from fastapi.testclient import TestClient

    from app.main import create_app

    with TestClient(create_app(tmp_path / "empty.db")) as c:
        page = c.get("/login")
        assert "app.users" in page.text
        assert login(c, "anyone", "anything").status_code == 403


def test_session_of_deleted_user_is_rejected(authed, db_file):
    from app import db

    conn = db.connect(db_file)
    conn.execute("PRAGMA foreign_keys = OFF")
    conn.execute("DELETE FROM users WHERE username = 'alice'")
    conn.commit()
    conn.close()
    assert authed.get("/", follow_redirects=False).status_code == 303


def test_password_hash_roundtrip():
    stored = security.hash_password("s3cret-pass")
    assert security.verify_password("s3cret-pass", stored)
    assert not security.verify_password("other", stored)
    assert not security.verify_password("x", None)
    assert not security.verify_password("x", "garbage")


def test_limiter_unlocks_after_time():
    now = [0.0]
    limiter = security.LoginLimiter(max_failures=2, lock_seconds=30, clock=lambda: now[0])
    limiter.record_failure("k")
    assert limiter.seconds_locked("k") == 0
    limiter.record_failure("k")
    assert limiter.seconds_locked("k") > 0
    now[0] = 31
    assert limiter.seconds_locked("k") == 0
