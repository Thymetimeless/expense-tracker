from datetime import timedelta

from fastapi.testclient import TestClient

from app import config, db
from app.main import create_app
from tests.conftest import OTHER_PASSWORD, PASSWORD


def sign_in(client, username="alice", password=PASSWORD):
    response = client.post("/api/login", json={"username": username, "password": password})
    assert response.status_code == 200, response.text
    return {"X-CSRF": response.json()["csrf"]}


def entry(**overrides):
    body = {
        "direction": "expense",
        "amount": "245.50",
        "occurred_on": config.today().isoformat(),
        "counterparty": "Cafe",
        "category": "food",
        "note": "",
    }
    body.update(overrides)
    return body


def test_everything_needs_a_session(client):
    for path in ("/api/me", "/api/home", "/api/entries", "/api/review", "/api/stats", "/api/categories"):
        response = client.get(path)
        assert response.status_code == 401, path
        assert response.json() == {"detail": "Not signed in."}


def test_login_errors_and_session(client):
    assert client.post("/api/login", json={"username": "alice", "password": "nope"}).status_code == 401
    assert client.post("/api/login", json={"username": "ghost", "password": "nope"}).status_code == 401
    headers = sign_in(client)
    me = client.get("/api/me").json()
    assert me["username"] == "alice" and me["csrf"] == headers["X-CSRF"] and me["pending_count"] == 0
    # the same cookie also opens the web pages
    assert client.get("/", follow_redirects=False).status_code == 200


def test_login_is_rate_limited_like_the_web_form(client):
    for _ in range(10):
        client.post("/api/login", json={"username": "alice", "password": "nope"})
    assert client.post("/api/login", json={"username": "alice", "password": PASSWORD}).status_code == 429


def test_changes_need_the_csrf_header(client):
    sign_in(client)
    assert client.post("/api/entries", json=entry()).status_code == 403
    assert client.post("/api/entries", json=entry(), headers={"X-CSRF": "wrong"}).status_code == 403
    assert client.post("/api/logout").status_code == 403


def test_add_list_edit_delete(client):
    headers = sign_in(client)
    saved = client.post("/api/entries", json=entry(), headers=headers)
    assert saved.status_code == 200 and saved.json()["duplicate"] is False
    assert client.post("/api/entries", json=entry(), headers=headers).json()["duplicate"] is True

    listing = client.get("/api/entries").json()
    assert listing["count"] == 2 and listing["expense"] == 49100 and listing["income"] == 0
    row = listing["days"][0]["rows"][0]
    assert row["amount_minor"] == 24550 and row["category"] == "food" and row["status"] == "confirmed"

    assert client.get("/api/entries", params={"q": "nothing like it"}).json()["count"] == 0
    assert client.get("/api/entries", params={"direction": "income"}).json()["count"] == 0

    edited = client.put(f"/api/entries/{row['id']}", json=entry(amount="10.00", counterparty="Tea"), headers=headers)
    assert edited.status_code == 200 and edited.json()["amount_minor"] == 1000 and edited.json()["counterparty"] == "Tea"

    assert client.delete(f"/api/entries/{row['id']}", headers=headers).status_code == 200
    assert client.get(f"/api/entries/{row['id']}").status_code == 404
    assert client.delete(f"/api/entries/{row['id']}", headers=headers).status_code == 404
    assert client.get("/api/entries").json()["count"] == 1


def test_bad_input_is_a_400_with_the_same_messages_as_the_form(client):
    headers = sign_in(client)
    assert client.post("/api/entries", json=entry(amount="abc"), headers=headers).status_code == 400
    assert client.post("/api/entries", json=entry(direction="x"), headers=headers).status_code == 400
    future = (config.today() + timedelta(days=30)).isoformat()
    response = client.post("/api/entries", json=entry(occurred_on=future), headers=headers)
    assert response.status_code == 400 and response.json()["detail"] == "Date cannot be in the future."
    assert client.get("/api/entries").json()["count"] == 0


def test_home_and_stats_use_confirmed_entries_only(client, db_file):
    headers = sign_in(client)
    client.post("/api/entries", json=entry(amount="100.00"), headers=headers)
    client.post("/api/entries", json=entry(direction="income", amount="1000.00", counterparty="Pay", category="salary"), headers=headers)
    conn = db.connect(db_file)
    uid = conn.execute("SELECT id FROM users WHERE username = 'alice'").fetchone()["id"]
    from app import entries

    entries.add_entry(
        conn, uid, direction="expense", amount_minor=99900, occurred_on=config.today(), counterparty="Maybe", status="pending_review"
    )
    conn.commit()
    conn.close()

    home = client.get("/api/home").json()
    assert home["income"] == 100000 and home["expense"] == 10000 and home["net"] == 90000
    assert home["pending_count"] == 1 and home["confirmable_count"] == 1 and home["kept"] == 90
    assert [r["counterparty"] for r in home["recent"]][0] in ("Maybe", "Pay", "Cafe")
    assert home["breakdown"]["groups"][0]["name"] == "food" and len(home["months"]) == 6

    stats = client.get("/api/stats", params={"span": 3}).json()
    assert stats["span"] == 3 and stats["totals"]["net"] == 90000 and len(stats["months"]) == 12
    assert stats["income"]["groups"][0]["name"] == "salary"
    assert client.get("/api/stats", params={"span": 7}).json()["span"] == 1  # same fallback as the page


def test_review_confirm_reject_merge_and_confirm_all(client, db_file):
    headers = sign_in(client)
    client.post("/api/entries", json=entry(amount="50.00", counterparty="Shop"), headers=headers)
    conn = db.connect(db_file)
    uid = conn.execute("SELECT id FROM users WHERE username = 'alice'").fetchone()["id"]
    from app import entries

    ids = [
        entries.add_entry(conn, uid, direction="expense", amount_minor=n, occurred_on=config.today(), counterparty=name,
                          status="pending_review", dedupe_flag=flag)
        for n, name, flag in ((1000, "A", "none"), (2000, "B", "none"), (3000, "C", "none"), (5000, "Dup", "possible_duplicate"))
    ]
    conn.commit()
    conn.close()

    queue = client.get("/api/review").json()
    assert len(queue["pending"]) == 4 and queue["confirmable_count"] == 3
    dup = next(p for p in queue["pending"] if p["entry"]["counterparty"] == "Dup")
    assert dup["entry"]["possible_duplicate"] is True and dup["similar"][0]["counterparty"] == "Shop"

    assert client.post(f"/api/entries/{ids[0]}/confirm", headers=headers).status_code == 200
    assert client.post(f"/api/entries/{ids[0]}/confirm", headers=headers).status_code == 404  # no longer pending
    assert client.post(f"/api/entries/{ids[1]}/reject", headers=headers).status_code == 200
    assert client.post(f"/api/entries/{ids[3]}/merge", json={"target": dup["similar"][0]["id"]}, headers=headers).status_code == 200
    assert client.post(f"/api/entries/{ids[2]}/merge", json={"target": "missing"}, headers=headers).status_code == 404
    assert client.post("/api/review/confirm-all", headers=headers).json() == {"confirmed": 1}
    assert client.get("/api/review").json()["pending"] == []
    assert client.get("/api/me").json()["pending_count"] == 0


def test_users_cannot_see_each_others_data(client, db_file):
    headers = sign_in(client)
    saved = client.post("/api/entries", json=entry(), headers=headers)
    assert saved.status_code == 200
    entry_id = client.get("/api/entries").json()["days"][0]["rows"][0]["id"]

    with TestClient(create_app(db_file)) as bob:
        bob_headers = sign_in(bob, "bob", OTHER_PASSWORD)
        assert bob.get("/api/entries").json()["count"] == 0
        assert bob.get(f"/api/entries/{entry_id}").status_code == 404
        assert bob.put(f"/api/entries/{entry_id}", json=entry(), headers=bob_headers).status_code == 404
        assert bob.delete(f"/api/entries/{entry_id}", headers=bob_headers).status_code == 404
        assert bob.post(f"/api/entries/{entry_id}/confirm", headers=bob_headers).status_code == 404


def test_categories_tree_and_logout(client):
    headers = sign_in(client)
    groups = client.get("/api/categories").json()["groups"]
    names = [g["name"] for g in groups]
    assert "food" in names and "salary" in names
    food = next(g for g in groups if g["name"] == "food")
    assert food["direction"] == "expense" and food["children"] == []  # flat: no sub categories
    assert food["color"].startswith("#") and "rent" in names and "groceries" not in names
    assert set(food) == {"id", "name", "direction", "color", "children"}  # no internal columns leak out
    assert client.post("/api/logout", headers=headers).status_code == 200
    assert client.get("/api/me").status_code == 401


def test_an_entry_lists_every_source_it_was_built_from(client, db_file):
    import json
    import uuid

    from app import entries, kbank

    headers = sign_in(client)
    conn = db.connect(db_file)
    conn.execute("INSERT INTO mail_accounts (id, user_id, address, created_at) VALUES (1, 1, 'a@example.com', 'x')")
    items = {}
    for kind, domain, at, link in (
        ("notification", kbank.LINE_PACKAGE, "2026-11-05T09:20:00+00:00", "created"),
        ("email", "kasikornbank.com", "2026-11-05T09:30:00+00:00", "matched"),
        ("photo", None, "2026-11-05T10:00:00+00:00", "manual_matched"),
    ):
        sid = uuid.uuid4().hex
        conn.execute(
            "INSERT INTO source_items (id, user_id, account_id, source_type, external_id, sender_domain, received_at, "
            "prefilter_result, decision, extraction_json, created_at) VALUES (?, 1, ?, ?, ?, ?, ?, 'passed', 'created', ?, 'x')",
            (sid, 1 if kind == "email" else None, kind, sid[:8], domain, at, json.dumps({})),
        )
        items[kind] = (sid, link)
    entry_id = entries.add_entry(conn, 1, direction="expense", amount_minor=24931, occurred_on=config.today(), counterparty="Shop",
                                 status="pending_review", txn_ref_raw="016313162849APM04134")  # fmt: skip
    for sid, link in items.values():
        entries.link_source(conn, entry_id, sid, link)
    plain = entries.add_entry(conn, 1, direction="expense", amount_minor=100, occurred_on=config.today())
    conn.commit()
    conn.close()

    got = client.get(f"/api/entries/{entry_id}").json()
    assert [s["label"] for s in got["sources"]] == ["KBank Live (LINE)", "K PLUS email", "Slip photo"]
    assert got["ref"] == "016313162849APM04134"
    assert [s["label"] for s in client.get(f"/api/entries/{plain}").json()["sources"]] == ["Entered by hand"]
    assert client.get("/api/entries/nope").status_code == 404

    # a similar candidate in the review queue says what it is and where it came from, not just a reference
    other = entries.add_entry(conn := db.connect(db_file), 1, direction="expense", amount_minor=24931, occurred_on=config.today(),
                              counterparty="Shop", status="pending_review", dedupe_flag="possible_duplicate")  # fmt: skip
    conn.commit()
    conn.close()
    queue = client.get("/api/review").json()["pending"]
    card = next(p for p in queue if p["entry"]["id"] == other)
    assert card["entry"]["sources"] == ["Entered by hand"] and "time" in card["entry"]  # for comparing with the candidates
    candidate = next(s for s in card["similar"] if s["id"] == entry_id)
    assert candidate["amount_minor"] == 24931 and candidate["counterparty"] == "Shop" and candidate["direction"] == "expense"
    assert candidate["sources"] == ["KBank Live (LINE)", "K PLUS email", "Slip photo"]
    assert headers  # signed in with a writer token


def test_an_entry_waiting_for_the_bank_mail_says_until_when(client, db_file, monkeypatch):
    from app import entries

    monkeypatch.setenv("EXPENSE_CARD_HOLD_HOURS", "12")
    sign_in(client)
    conn = db.connect(db_file)
    waiting = entries.add_entry(conn, 1, direction="expense", amount_minor=100, occurred_on=config.today(), status="pending_review")
    conn.execute("UPDATE entries SET occurred_time = '14:36', card_check = 'waiting' WHERE id = ?", (waiting,))
    done = entries.add_entry(conn, 1, direction="expense", amount_minor=200, occurred_on=config.today(), status="pending_review")
    conn.execute("UPDATE entries SET occurred_time = '14:36', card_check = 'card' WHERE id = ?", (done,))
    conn.commit()
    conn.close()
    got = client.get(f"/api/entries/{waiting}").json()["card_wait_until"]
    assert got.endswith("+07:00") and got[11:16] == "02:36"  # 14:36 plus the 12-hour hold, next day
    assert client.get(f"/api/entries/{done}").json()["card_wait_until"] is None


def test_entries_carry_their_exact_time_and_card_check(client, db_file):
    from app import entries

    sign_in(client)
    conn = db.connect(db_file)
    entry_id = entries.add_entry(conn, 1, direction="expense", amount_minor=2600, occurred_on=config.today(), status="pending_review")
    conn.execute("UPDATE entries SET occurred_time = '12:20', card_check = 'card' WHERE id = ?", (entry_id,))
    conn.commit()
    conn.close()
    row = client.get("/api/review").json()["pending"][0]["entry"]
    assert (row["time"], row["card_check"]) == ("12:20", "card")


def test_a_flag_with_no_candidate_left_is_cleared_when_the_queue_loads(client, db_file):
    sign_in(client)
    conn = db.connect(db_file)
    uid = conn.execute("SELECT id FROM users WHERE username = 'alice'").fetchone()["id"]
    from app import entries

    entries.add_entry(conn, uid, direction="expense", amount_minor=4900, occurred_on=config.today(), counterparty="Lonely",
                      status="pending_review", dedupe_flag="possible_duplicate")  # nothing else of 49.00 exists
    conn.commit()
    conn.close()
    queue = client.get("/api/review").json()
    assert queue["pending"][0]["entry"]["possible_duplicate"] is False and queue["confirmable_count"] == 1
    conn = db.connect(db_file)
    assert conn.execute("SELECT dedupe_flag FROM entries WHERE counterparty = 'Lonely'").fetchone()[0] == "none"


def test_expense_only_mode_hides_income_everywhere_and_switching_back_shows_it(client, db_file):
    headers = sign_in(client)
    assert client.get("/api/me").json()["mode"] == "both"
    client.post("/api/entries", json=entry(amount="100.00", counterparty="Cafe"), headers=headers)
    client.post("/api/entries", json=entry(direction="income", amount="900.00", counterparty="Boss", category="salary"), headers=headers)
    conn = db.connect(db_file)
    uid = conn.execute("SELECT id FROM users WHERE username = 'alice'").fetchone()["id"]
    from app import entries

    for direction, amount in (("expense", 5000), ("income", 7000)):  # one waiting entry of each kind
        entries.add_entry(conn, uid, direction=direction, amount_minor=amount, occurred_on=config.today(), counterparty="W",
                          status="pending_review")  # fmt: skip
    conn.commit()
    conn.close()
    both = client.get("/api/home").json()
    assert both["income"] == 90000 and both["net"] == 90000 - 10000 and client.get("/api/review").json()["confirmable_count"] == 2

    assert client.post("/api/mode", json={"mode": "bogus"}, headers=headers).status_code == 422
    assert client.post("/api/mode", json={"mode": "expense"}, headers=headers).json() == {"mode": "expense"}
    assert client.get("/api/me").json()["mode"] == "expense" and client.get("/api/me").json()["pending_count"] == 1

    home = client.get("/api/home").json()
    assert home["income"] == 0 and home["income_count"] == 0 and home["kept"] is None and home["expense"] == 10000
    assert all(r["direction"] == "expense" for r in home["recent"]) and all(m["income"] == 0 for m in home["months"])
    stats = client.get("/api/stats").json()
    assert stats["totals"]["income"] == 0 and stats["income"]["groups"] == []
    listing = client.get("/api/entries").json()
    assert listing["income"] == 0 and all(r["direction"] == "expense" for d in listing["days"] for r in d["rows"])
    review = client.get("/api/review").json()
    assert [p["entry"]["direction"] for p in review["pending"]] == ["expense"] and review["confirmable_count"] == 1
    assert client.post("/api/review/confirm-all", headers=headers).json() == {"confirmed": 1}  # the hidden income waits
    assert all(g["direction"] != "income" for g in client.get("/api/categories/tree").json()["groups"])

    assert client.post("/api/mode", json={"mode": "both"}, headers=headers).status_code == 200
    back = client.get("/api/home").json()
    assert back["income"] == 90000 and client.get("/api/review").json()["pending"][0]["entry"]["direction"] == "income"


def test_within_a_day_the_later_time_comes_first_whatever_the_arrival_order(client, db_file):
    sign_in(client)
    conn = db.connect(db_file)
    uid = conn.execute("SELECT id FROM users WHERE username = 'alice'").fetchone()["id"]
    from app import entries

    for name, hhmm in (("Evening", "18:30"), ("Morning", "09:05"), ("Noon", "12:00"), ("NoTime", None)):  # arrival order
        entry_id = entries.add_entry(conn, uid, direction="expense", amount_minor=100, occurred_on=config.today(), counterparty=name,
                                     status="pending_review")  # fmt: skip
        conn.execute("UPDATE entries SET occurred_time = ? WHERE id = ?", (hhmm, entry_id))
    conn.commit()
    conn.close()
    names = [r["counterparty"] for d in client.get("/api/entries").json()["days"] for r in d["rows"]]
    assert names == ["Evening", "Noon", "Morning", "NoTime"]
    assert [p["entry"]["counterparty"] for p in client.get("/api/review").json()["pending"]] == names
    assert [r["counterparty"] for r in client.get("/api/home").json()["recent"]] == names


def test_paid_by_picked_by_hand_beats_the_bank_check(client, db_file):
    from app import entries, kbank

    headers = sign_in(client)
    conn = db.connect(db_file)
    today = config.today()
    waiting = entries.add_entry(conn, 1, direction="expense", amount_minor=24550, occurred_on=today, counterparty="Cafe")
    shown = entries.add_entry(conn, 1, direction="expense", amount_minor=24550, occurred_on=today, counterparty="Cafe")
    conn.execute("UPDATE entries SET occurred_time = '00:00', card_check = 'waiting' WHERE id = ?", (waiting,))
    conn.execute("UPDATE entries SET occurred_time = '00:00', card_check = 'transfer' WHERE id = ?", (shown,))
    conn.commit()

    # Saving other fields with Paid by left as shown changes nothing about the payment.
    kept = client.put(f"/api/entries/{waiting}", json=entry(note="lunch", payment=""), headers=headers).json()
    assert (kept["card_check"], kept["card_wait_until"] is not None) == ("waiting", True)
    assert client.put(f"/api/entries/{shown}", json=entry(payment="transfer"), headers=headers).json()["card_check"] == "transfer"

    # Picking by hand during the wait stops the countdown; the sweep leaves the entry alone.
    picked = client.put(f"/api/entries/{waiting}", json=entry(payment="cash"), headers=headers).json()
    assert (picked["payment"], picked["card_check"], picked["card_wait_until"]) == ("cash", None, None)
    assert kbank.settle_waiting(conn, hold_hours=0) == 0
    # "Not set" over a bank-found transfer shows nothing.
    cleared = client.put(f"/api/entries/{shown}", json=entry(payment=""), headers=headers).json()
    assert (cleared["payment"], cleared["card_check"]) == (None, None)
    conn.close()


def test_the_owner_can_set_how_an_entry_was_paid(client):
    headers = sign_in(client)
    assert client.post("/api/entries", json=entry(payment="cash"), headers=headers).status_code == 200
    assert client.post("/api/entries", json=entry(payment="bitcoin"), headers=headers).status_code == 400
    row = client.get("/api/entries").json()["days"][0]["rows"][0]
    assert row["payment"] == "cash"
    changed = client.put(f"/api/entries/{row['id']}", json=entry(payment="qr"), headers=headers).json()
    assert changed["payment"] == "transfer"  # scan-to-pay and a bank transfer are one kind
    cleared = client.put(f"/api/entries/{row['id']}", json=entry(payment=""), headers=headers).json()
    assert cleared["payment"] is None


def test_entries_list_the_months_that_have_entries(client):
    headers = sign_in(client)
    assert client.get("/api/entries").json()["months"] == []
    client.post("/api/entries", json=entry(occurred_on="2026-09-03"), headers=headers)
    client.post("/api/entries", json=entry(), headers=headers)
    client.post("/api/entries", json=entry(occurred_on="2026-09-20"), headers=headers)
    assert client.get("/api/entries").json()["months"] == [config.today().strftime("%Y-%m"), "2026-09"]


def test_income_can_count_in_the_next_month(client):
    headers = sign_in(client)
    salary = entry(direction="income", amount="20000.00", occurred_on="2026-10-31", category="", counts_next_month=True)
    client.post("/api/entries", json=salary, headers=headers)
    client.post("/api/entries", json=entry(occurred_on="2026-10-31", counts_next_month=True), headers=headers)  # an expense never moves
    october, november = client.get("/api/entries?month=2026-10").json(), client.get("/api/entries?month=2026-11").json()
    assert (october["income"], october["expense"], november["income"]) == (0, 24550, 2000000)
    row = november["days"][0]["rows"][0]
    assert (row["occurred_on"], row["counts_in"]) == ("2026-10-31", "2026-11")
    assert {"2026-10", "2026-11"} <= set(november["months"])
    assert client.get("/api/home?month=2026-11").json()["income"] == 2000000
    moved_back = client.put(f"/api/entries/{row['id']}", json={**salary, "counts_next_month": False}, headers=headers).json()
    assert moved_back["counts_in"] is None


def test_the_remember_switch_syncs_the_payee_and_an_old_app_leaves_it_alone(client):
    headers = sign_in(client)
    client.post("/api/entries", json=entry(occurred_on="2026-10-01", category="shopping"), headers=headers)
    client.post("/api/entries", json=entry(remember_category=True), headers=headers)
    rows = [r for d in client.get("/api/entries?month=2026-10").json()["days"] for r in d["rows"]]
    assert rows[0]["category"] == "food"  # the older Cafe entry follows the switch
    detail = client.get(f"/api/entries/{rows[0]['id']}").json()
    assert detail["remember_category"] is True
    client.put(f"/api/entries/{rows[0]['id']}", json=entry(occurred_on="2026-10-01"), headers=headers)  # no field: an older app
    assert client.get(f"/api/entries/{rows[0]['id']}").json()["remember_category"] is True
    client.put(f"/api/entries/{rows[0]['id']}", json=entry(occurred_on="2026-10-01", remember_category=False), headers=headers)
    assert client.get(f"/api/entries/{rows[0]['id']}").json()["remember_category"] is False


def test_the_widget_shows_the_last_7_days_by_category_including_pending(client, db_file):
    headers = sign_in(client)
    today = config.today()
    client.post("/api/entries", json=entry(amount="50.00", category="food"), headers=headers)
    client.post("/api/entries", json=entry(amount="20.00", category=""), headers=headers)
    client.post("/api/entries", json=entry(amount="99.00", occurred_on=(today - timedelta(days=7)).isoformat()), headers=headers)  # 8 days ago
    client.post("/api/entries", json=entry(direction="income", amount="1000.00", category=""), headers=headers)
    conn = db.connect(db_file)
    from app import entries as e

    e.add_entry(conn, 1, direction="expense", amount_minor=700, occurred_on=today - timedelta(days=1), status="pending_review")
    e.add_entry(conn, 1, direction="expense", amount_minor=900, occurred_on=today, status="rejected")
    own = e.add_entry(conn, 1, direction="expense", amount_minor=800, occurred_on=today)
    conn.execute("UPDATE entries SET own_transfer = 1 WHERE id = ?", (own,))
    conn.commit()
    conn.close()
    data = client.get("/api/widget").json()
    assert data["today"] == today.isoformat() and len(data["days"]) == 7
    assert [d["date"] for d in data["days"]][-1] == today.isoformat()
    last = data["days"][-1]
    assert last["total"] == 7000
    assert [(p["name"], p["total"]) for p in last["parts"]] == [("food", 5000), ("No category", 2000)]
    assert last["parts"][1]["color"] == "#94A3B8"
    assert data["days"][-2]["total"] == 700  # pending counts
    assert sum(d["total"] for d in data["days"]) == 7700  # 8 days ago, income, rejected and own transfer are out
    assert data["pending_count"] == 1


def test_a_day_opened_from_the_widget_lists_its_categories_and_entries(client, db_file):
    headers = sign_in(client)
    today = config.today()
    client.post("/api/entries", json=entry(amount="50.00", category="food", counterparty="Rice"), headers=headers)
    client.post("/api/entries", json=entry(amount="30.00", category="food", counterparty="Tea"), headers=headers)
    client.post("/api/entries", json=entry(amount="20.00", category="", counterparty="Shop"), headers=headers)
    conn = db.connect(db_file)
    from app import entries as e

    e.add_entry(conn, 1, direction="expense", amount_minor=700, occurred_on=today, counterparty="Waiting", category="food", status="pending_review")
    e.add_entry(conn, 1, direction="expense", amount_minor=900, occurred_on=today, counterparty="Gone", status="rejected")
    own = e.add_entry(conn, 1, direction="expense", amount_minor=800, occurred_on=today, counterparty="Mine")
    conn.execute("UPDATE entries SET own_transfer = 1 WHERE id = ?", (own,))
    conn.commit()
    conn.close()
    data = client.get(f"/api/day?date={today.isoformat()}").json()
    assert data["total"] == 10700  # 50 + 30 + 20 + 7 pending; rejected and own transfer are out
    assert [(p["name"], p["total"], p["count"]) for p in data["parts"]] == [("food", 8700, 3), ("No category", 2000, 1)]
    payees = {x["counterparty"] for x in data["entries"]}
    assert {"Rice", "Tea", "Shop", "Waiting", "Mine"} == payees  # own transfer listed (with its badge), rejected not
    assert client.get("/api/widget").json()["days"][-1]["total"] == data["total"]
    assert client.get("/api/day?date=23-11-2026").status_code == 400



def test_receipts_join_the_real_payment_only_when_its_edit_is_saved_and_can_be_unlinked(client, db_file):
    # A reseller charged one discounted total (604.92) for two separate Riot receipt mails (520 + 130).
    headers = sign_in(client)
    conn = db.connect(db_file)
    uid = conn.execute("SELECT id FROM users WHERE username = 'alice'").fetchone()["id"]
    other = conn.execute("SELECT id FROM users WHERE username != 'alice'").fetchone()["id"]
    from app import entries

    def add(amount, name, status="pending_review", days=0, user=uid, **kw):
        return entries.add_entry(conn, user, direction="expense", amount_minor=amount, occurred_on=config.today() - timedelta(days=days),
                                 counterparty=name, status=status, **kw)  # fmt: skip

    bank = add(60492, None, "confirmed")
    mail_a = add(52000, "Riot Games", category="entertainment", note="2050 VALORANT Points")
    mail_b = add(13000, "Riot Games", "confirmed", note="475 VALORANT Points")
    far = add(100, "Far", days=5)
    foreign = add(100, "Other user", user=other)
    expected = add(100, "Due", "confirmed")
    conn.execute("UPDATE entries SET expected = 1 WHERE id = ?", (expected,))
    conn.commit()
    conn.close()

    def save(**joins):
        body = entry(amount="604.92", counterparty="", category="", note="")
        return client.put(f"/api/entries/{bank}", json={**body, **joins}, headers=headers)

    found = [c["id"] for c in client.get(f"/api/entries/{bank}/join-candidates").json()["candidates"]]
    assert mail_a in found and mail_b in found and far not in found and foreign not in found and expected not in found
    assert client.get("/api/entries/missing/join-candidates").status_code == 404
    assert client.get(f"/api/entries/{bank}").json()["joined"] == []  # listing candidates changes nothing

    # All or nothing: one bad id and neither the joins nor the edit are kept.
    for bad in (foreign, bank, "missing", expected):
        assert save(join=[mail_a, bad]).status_code == 404
    assert client.get(f"/api/entries/{bank}").json()["joined"] == []
    assert save(join=[mail_a, mail_b]).status_code == 200

    parent = client.get(f"/api/entries/{bank}").json()
    # The parent is never changed by a join (owner's rule): no payee, category or note taken from the receipts.
    assert (parent["amount_minor"], parent["counterparty"], parent["category"]) == (60492, None, None) and not parent["note"]
    assert sorted(j["id"] for j in parent["joined"]) == sorted([mail_a, mail_b])
    assert client.get("/api/home").json()["expense"] == 60492  # counted once, at the real amount
    assert [p["entry"]["id"] for p in client.get("/api/review").json()["pending"]] == [far]

    assert save(unjoin=[mail_a]).status_code == 200
    assert save(unjoin=[mail_a]).status_code == 404  # no longer joined
    after = client.get(f"/api/entries/{bank}").json()
    assert [j["id"] for j in after["joined"]] == [mail_b] and after["counterparty"] is None and not after["note"]
    assert sorted(p["entry"]["id"] for p in client.get("/api/review").json()["pending"]) == sorted([mail_a, far])
    assert save().status_code == 200  # an older app sends no join lists
