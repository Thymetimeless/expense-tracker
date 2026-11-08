import re

import pytest
from fastapi.testclient import TestClient

from app import db
from app.main import create_app

PASSWORD = "correct horse battery"
OTHER_PASSWORD = "another long passphrase"
CSRF_RE = re.compile(r'name="csrf" value="([^"]+)"')


def csrf_from(html: str) -> str:
    match = CSRF_RE.search(html)
    assert match, "no csrf token in page"
    return match.group(1)


def login(client, username="alice", password=PASSWORD):
    page = client.get("/login")
    return client.post(
        "/login",
        data={"username": username, "password": password, "csrf": csrf_from(page.text)},
        follow_redirects=False,
    )


@pytest.fixture
def db_file(tmp_path):
    path = tmp_path / "test.db"
    conn = db.connect(path)
    db.migrate(conn)
    db.create_user(conn, "alice", PASSWORD)
    db.create_user(conn, "bob", OTHER_PASSWORD)
    conn.close()
    return path


@pytest.fixture
def client(db_file):
    app = create_app(db_file)
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture
def authed(client):
    assert login(client).status_code == 303
    return client


@pytest.fixture
def bob(db_file):
    """A second, separate browser session logged in as bob on the same database."""
    app = create_app(db_file)
    with TestClient(app) as test_client:
        assert login(test_client, "bob", OTHER_PASSWORD).status_code == 303
        yield test_client
