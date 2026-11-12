"""Read the "KBank Live" LINE room with the owner's line-cli and post each K PLUS movement to the tracker.

Runs on the PC (line-cli drives the LINE extension in Brave, which must be open and signed in), on a
Windows Task Scheduler trigger every 15 minutes: python -m scripts.poll_line
Prints counts only, never message text. Posting a message twice is harmless: its key is its reference.

Environment (nothing is stored in the repo):
  EXPENSE_URL        base address of the tracker, for example https://desktop.example.ts.net:8443
  EXPENSE_USER       tracker user name
  EXPENSE_PASSWORD   tracker password
  EXPENSE_LINE_CLI   path of line-cli's line.mjs
  EXPENSE_LINE_ROOM  chat name (default "KBank Live")
  EXPENSE_LINE_COUNT how many latest messages to read (default 40, a day or more of normal use)
"""

from __future__ import annotations

import http.cookiejar
import json
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter
from datetime import date

from app import kbank


def payloads(lines: list[str], since: date | None = None) -> tuple[list[dict], list[str]]:
    """The bodies to post (oldest first) and warnings. The balance of each account must chain from one of its
    messages to the next (the room mixes all accounts), otherwise a message was missed and the count to read
    should be raised. Messages dated before `since` are read (for the chain) but not posted."""
    out, warnings, previous = [], [], {}
    for line in lines:
        item = kbank.parse_line(line)
        if item is None:
            continue
        signed = item.amount_minor if item.direction == "income" else -item.amount_minor
        if item.account in previous and previous[item.account] + signed != item.balance_minor:
            warnings.append(f"balance does not chain before the message of {item.at:%d %b %H:%M}: a message may be missing")
        previous[item.account] = item.balance_minor
        if since is not None and item.at.date() < since:
            continue
        out.append({
            "package": kbank.LINE_PACKAGE, "title": "KBank Live", "text": line, "key": item.reference,
            "posted_at": item.at.isoformat(),
        })  # fmt: skip
    return out, warnings


def read_room(cli: str, room: str, count: int) -> list[str]:
    result = subprocess.run(
        ["node", cli, "read", room, "-n", str(count)], capture_output=True, text=True, encoding="utf-8", timeout=120
    )
    if result.returncode != 0:
        raise RuntimeError("line-cli failed: " + result.stderr.strip()[:200])
    return result.stdout.splitlines()


def cookie_jar(base: str) -> http.cookiejar.CookieJar:
    """The tracker's session cookie is Secure. A poller on the same machine talks to http://127.0.0.1 (no TLS needed
    there), so for a loopback address only, Secure cookies are sent over http too."""
    loopback = urllib.parse.urlsplit(base).hostname in ("127.0.0.1", "localhost")
    policy = http.cookiejar.DefaultCookiePolicy(secure_protocols=("https", "wss", "http") if loopback else ("https", "wss"))
    return http.cookiejar.CookieJar(policy=policy)


def sign_in(base: str, user: str, password: str) -> urllib.request.OpenerDirector:
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(cookie_jar(base)))
    page = opener.open(base + "/login", timeout=30).read().decode("utf-8")
    token = re.search(r'name="csrf" value="([^"]+)"', page)
    if not token:
        raise RuntimeError("login page has no CSRF token")
    form = urllib.parse.urlencode({"username": user, "password": password, "csrf": token.group(1)}).encode()
    opener.open(urllib.request.Request(base + "/login", data=form), timeout=30)
    return opener


def post(opener: urllib.request.OpenerDirector, base: str, body: dict) -> str:
    request = urllib.request.Request(
        base + "/api/notifications", data=json.dumps(body).encode("utf-8"), headers={"Content-Type": "application/json"}
    )
    with opener.open(request, timeout=30) as response:
        return json.load(response).get("status", "?")


def heartbeat(opener: urllib.request.OpenerDirector, base: str) -> None:
    """Tell the tracker this run worked, so its Status page can tell a quiet day from a poller that stopped."""
    token = json.load(opener.open(base + "/api/me", timeout=30))["csrf"]
    request = urllib.request.Request(
        base + "/api/heartbeat", data=json.dumps({"source": "line"}).encode(),
        headers={"Content-Type": "application/json", "X-CSRF": token},
    )  # fmt: skip
    opener.open(request, timeout=30).read()


def heartbeat_with_retry(opener: urllib.request.OpenerDirector, base: str, tries: int = 4, wait: float = 5.0) -> None:
    """Right after a batch the server is still saving the messages in the background, and on a slow disk the heartbeat's
    own write can lose the race for the database ("database is locked", HTTP 500). The messages are already in, so wait."""
    for attempt in range(tries):
        try:
            return heartbeat(opener, base)
        except urllib.error.HTTPError:
            if attempt == tries - 1:
                raise
            time.sleep(wait)


def main() -> int:
    try:
        base = os.environ["EXPENSE_URL"].rstrip("/")
        user, password, cli = os.environ["EXPENSE_USER"], os.environ["EXPENSE_PASSWORD"], os.environ["EXPENSE_LINE_CLI"]
    except KeyError as missing:
        print(f"Set {missing.args[0]} first.", file=sys.stderr)
        return 2
    room = os.environ.get("EXPENSE_LINE_ROOM", "KBank Live")
    count = int(os.environ.get("EXPENSE_LINE_COUNT", "40"))
    try:
        since = os.environ.get("EXPENSE_LINE_SINCE")
        bodies, warnings = payloads(read_room(cli, room, count), date.fromisoformat(since) if since else None)
        opener = sign_in(base, user, password)
        counts = Counter(post(opener, base, body) for body in bodies)
        heartbeat_with_retry(opener, base)
    except Exception as exc:  # a failed run is retried by the next trigger
        print(f"poll_line failed: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 1
    for warning in warnings:
        print("warning:", warning, file=sys.stderr)
    print(", ".join(f"{k}={v}" for k, v in sorted(counts.items())) or "no movements found")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
