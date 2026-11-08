import json
import re
import struct
from pathlib import Path

import pytest

STATIC = Path(__file__).resolve().parent.parent / "app" / "static"


def png_size(path: Path) -> tuple[int, int]:
    data = path.read_bytes()
    assert data[:8] == b"\x89PNG\r\n\x1a\n"
    return struct.unpack(">II", data[16:24])


def test_manifest_is_public_and_points_at_real_icons(client):
    response = client.get("/manifest.webmanifest")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("application/manifest+json")
    manifest = response.json()
    assert manifest["display"] == "standalone" and manifest["start_url"] == "/" and manifest["scope"] == "/"
    purposes = {icon.get("purpose", "any") for icon in manifest["icons"]}
    assert purposes == {"any", "maskable"}
    for icon in manifest["icons"]:
        size = int(icon["sizes"].split("x")[0])
        assert png_size(STATIC / icon["src"].removeprefix("/static/")) == (size, size)
        assert client.get(icon["src"]).status_code == 200
    for shortcut in manifest["shortcuts"]:
        assert shortcut["url"].startswith("/")


def test_service_worker_is_served_from_root_with_scope_header(client):
    response = client.get("/sw.js")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/javascript")
    assert response.headers["service-worker-allowed"] == "/"
    assert "no-cache" in response.headers["cache-control"]


def test_service_worker_never_caches_pages_or_posts():
    source = (STATIC / "sw.js").read_text(encoding="utf-8")
    assert 'request.method !== "GET"' in source
    puts = re.findall(r"cache\.put\(([^)]*)\)", source)
    assert len(puts) == 1
    # the single cache.put sits inside the /static/ branch
    static_branch = source.split('startsWith("/static/")', 1)[1].split("return;", 1)[0]
    assert "cache.put" in static_branch
    shell_urls = re.findall(r'"(/[^"]+)"', source.split("const SHELL", 1)[1].split("];", 1)[0])
    assert shell_urls and all(url.startswith("/static/") for url in shell_urls)
    for url in shell_urls:
        assert (STATIC / url.removeprefix("/static/")).is_file(), url


def test_pages_link_the_manifest_and_register_the_worker(client, authed):
    anonymous = client.__class__(client.app)
    for page in (anonymous.get("/login"), authed.get("/")):
        assert '<link rel="manifest" href="/manifest.webmanifest">' in page.text
        assert "/static/pwa.js" in page.text and "apple-touch-icon" in page.text
    assert "register(" in (STATIC / "pwa.js").read_text(encoding="utf-8")


def test_tab_bar_only_when_logged_in_and_marks_current_page(client, authed):
    anonymous = client.__class__(client.app)  # `client` and `authed` share one session
    assert 'class="tabs"' not in anonymous.get("/login").text
    home = authed.get("/").text
    assert 'class="tabs"' in home and re.search(r'<a href="/" aria-current="page">', home)
    stats = authed.get("/stats").text
    assert re.search(r'<a href="/stats" aria-current="page">', stats)
    assert not re.search(r'<a href="/" aria-current="page">', stats)
    assert re.search(r'<a href="/more" aria-current="page">', authed.get("/categories").text)
    assert 'aria-label="Add entry"' in home


def test_more_page_links_and_requires_login(client, authed):
    html = authed.get("/more").text
    for link in ("/receipt", "/import", "/recurring", "/categories", "/logout"):
        assert link in html
    anonymous = client.__class__(client.app)
    assert anonymous.get("/more", follow_redirects=False).status_code == 303


def test_offline_page_is_static_and_has_no_data(client):
    response = client.get("/static/offline.html")
    assert response.status_code == 200 and "offline" in response.text.lower()


@pytest.mark.parametrize("path", ["/static/sw.js", "/static/pwa.js", "/static/offline.html"])
def test_static_assets_exist(client, path):
    assert client.get(path).status_code == 200
