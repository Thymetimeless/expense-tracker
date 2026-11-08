import pytest
from fastapi.testclient import TestClient

from app import db, notify
from app.main import create_app


@pytest.fixture
def token(db_file):
    conn = db.connect(db_file)
    value = notify.create_token(conn, db.get_user_by_name(conn, "alice")["id"], "phone")
    conn.close()
    return value


def test_a_device_token_opens_a_web_session(client, token):
    first = client.get("/app/enter", headers={"Authorization": f"Bearer {token}"}, follow_redirects=False)
    assert first.status_code == 303 and first.headers["location"] == "/"
    page = client.get("/", follow_redirects=False)  # the cookie from the sign-in is all the next request needs
    assert page.status_code == 200 and "alice" in client.get("/more").text
    assert client.post("/logout", data={"csrf": "x"}).status_code in (400, 403)  # csrf still enforced


def test_the_session_belongs_to_the_token_owner(db_file):
    conn = db.connect(db_file)
    bob_token = notify.create_token(conn, db.get_user_by_name(conn, "bob")["id"], "bob phone")
    conn.close()
    with TestClient(create_app(db_file)) as bob:
        bob.get("/app/enter", headers={"Authorization": f"Bearer {bob_token}"})
        assert "bob" in bob.get("/more").text and "alice" not in bob.get("/more").text


@pytest.mark.parametrize("header", [None, "Bearer etn_wrong", "Basic abc", "Bearer ", "etn_x"])
def test_no_valid_token_means_no_session(client, header):
    headers = {"Authorization": header} if header else {}
    response = client.get("/app/enter", headers=headers, follow_redirects=False)
    assert response.status_code == 401 and response.headers["www-authenticate"] == "Bearer"
    assert client.get("/", follow_redirects=False).status_code == 303  # still sent to /login


def test_a_revoked_token_cannot_sign_in_and_the_url_never_carries_it(client, token, db_file):
    conn = db.connect(db_file)
    notify.revoke_token(conn, 1, notify.list_tokens(conn, 1)[0]["id"])
    conn.close()
    assert client.get("/app/enter", headers={"Authorization": f"Bearer {token}"}).status_code == 401
    assert client.get(f"/app/enter?token={token}", follow_redirects=False).status_code == 401


def test_the_app_settings_link_shows_only_inside_the_app(authed):
    assert "app://settings" not in authed.get("/more").text
    inside = authed.get("/more", headers={"User-Agent": "Mozilla/5.0 ExpenseNotifier/1.2"})
    assert "app://settings" in inside.text
