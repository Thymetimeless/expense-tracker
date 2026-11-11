from datetime import timedelta

from fastapi.testclient import TestClient

from app import config, db
from app.main import create_app
from tests.conftest import csrf_from


def add(client, **overrides):
    page = client.get("/add")
    data = {
        "direction": "expense",
        "amount": "245.00",
        "occurred_on": config.today().isoformat(),
        "counterparty": "Cafe",
        "category": "food",
        "note": "",
        "csrf": csrf_from(page.text),
    }
    data.update(overrides)
    return client.post("/add", data=data, follow_redirects=False)


def test_display_polish_on_home_and_entries(authed):
    # Thai payee that starts with a leading vowel: the avatar must show the consonant, not the lone vowel.
    assert add(authed, counterparty="เซเว่น", category="food").status_code == 303
    month = config.today().strftime("%Y-%m")
    home = authed.get("/").text
    assert 'aria-hidden="true">ซ</span>' in home
    assert "&middot; Food" in home and "&middot; food" not in home  # lowercase seed category shown capitalised
    assert f"{config.today():%b} {config.today().year}" in home  # "Nov 2026", not "2026-11"
    entries = authed.get(f"/entries?month={month}").text
    assert "Today &middot;" not in entries.split("daygroup", 1)[1]  # day header already says Today


def rows(db_file):
    conn = db.connect(db_file)
    try:
        return conn.execute("SELECT * FROM entries ORDER BY created_at").fetchall()
    finally:
        conn.close()


def test_add_expense_and_list(authed, db_file):
    response = add(authed)
    assert response.status_code == 303
    page = authed.get(response.headers["location"])
    assert "245.00" in page.text
    assert "Cafe" in page.text
    saved = rows(db_file)
    assert len(saved) == 1
    assert saved[0]["amount_minor"] == 24500
    assert saved[0]["direction"] == "expense"
    assert saved[0]["status"] == "confirmed"


def test_income_counts_in_net(authed):
    add(authed, direction="income", amount="1000", counterparty="Employer", category="salary")
    add(authed, amount="250.50")
    page = authed.get("/")
    assert "1,000.00" in page.text
    assert "250.50" in page.text
    assert "749.50" in page.text  # net


def test_invalid_amount_rejected(authed, db_file):
    for bad in ("", "0", "-3", "abc", "1.234"):
        response = add(authed, amount=bad)
        assert response.status_code == 400
    assert rows(db_file) == []


def test_invalid_direction_and_date_rejected(authed, db_file):
    assert add(authed, direction="transfer").status_code == 400
    assert add(authed, occurred_on="not-a-date").status_code == 400
    future = (config.today() + timedelta(days=10)).isoformat()
    assert add(authed, occurred_on=future).status_code == 400
    assert rows(db_file) == []


def test_missing_csrf_rejected(authed, db_file):
    response = authed.post(
        "/add",
        data={"direction": "expense", "amount": "5", "occurred_on": config.today().isoformat()},
        follow_redirects=False,
    )
    assert response.status_code == 403
    assert rows(db_file) == []


def test_same_amount_same_day_warns_but_saves(authed, db_file):
    add(authed)
    response = add(authed)
    assert response.status_code == 303
    page = authed.get(response.headers["location"])
    assert "already exists" in page.text
    assert len(rows(db_file)) == 2


def test_delete_hides_entry(authed, db_file):
    add(authed)
    entry_id = rows(db_file)[0]["id"]
    page = authed.get("/")
    response = authed.post(
        f"/entries/{entry_id}/delete",
        data={"csrf": csrf_from(page.text)},
        follow_redirects=False,
    )
    assert response.status_code == 303
    assert "Cafe" not in authed.get("/").text
    assert rows(db_file)[0]["status"] == "rejected"


def test_delete_unknown_entry_404(authed):
    page = authed.get("/")
    response = authed.post(
        "/entries/doesnotexist/delete", data={"csrf": csrf_from(page.text)}
    )
    assert response.status_code == 404


def test_html_is_escaped(authed):
    add(authed, counterparty="<script>alert(1)</script>")
    page = authed.get("/")
    assert "<script>alert(1)</script>" not in page.text
    assert "&lt;script&gt;" in page.text


def test_month_navigation_and_bad_month_falls_back(authed):
    old = (config.today().replace(day=1) - timedelta(days=1)).isoformat()
    add(authed, occurred_on=old, counterparty="Old shop")
    current = authed.get("/")
    assert "Old shop" not in current.text
    previous_month = old[:7]
    assert "Old shop" in authed.get(f"/?month={previous_month}").text
    assert authed.get("/?month=garbage").status_code == 200


def test_security_headers(authed):
    response = authed.get("/")
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["cache-control"] == "no-store"


# ---- editing --------------------------------------------------------------------------------


def edit(client, entry_id, **overrides):
    page = client.get(f"/entries/{entry_id}/edit")
    data = {
        "direction": "expense", "amount": "245.00", "occurred_on": config.today().isoformat(),
        "counterparty": "Cafe", "category": "food", "note": "", "csrf": csrf_from(page.text),
    }  # fmt: skip
    data.update(overrides)
    return client.post(f"/entries/{entry_id}/edit", data=data, follow_redirects=False)


def test_edit_form_is_prefilled_and_saves_changes(authed, db_file):
    add(authed, counterparty="Grabtaxi (Thailand) Co.,Ltd. (Saver Bike)", amount="26")
    entry_id = rows(db_file)[0]["id"]
    page = authed.get(f"/entries/{entry_id}/edit").text
    assert "Grabtaxi (Thailand) Co.,Ltd. (Saver Bike)" in page and 'value="26.00"' in page
    response = edit(authed, entry_id, counterparty="Grab", note="Saver Bike", amount="26.50", category="transport")
    assert response.status_code == 303
    row = rows(db_file)[0]
    assert (row["counterparty"], row["note"], row["amount_minor"], row["category"]) == ("Grab", "Saver Bike", 2650, "transport")
    assert row["status"] == "confirmed" and row["id"] == entry_id


def test_edit_rejects_bad_input_and_keeps_the_entry(authed, db_file):
    add(authed)
    entry_id = rows(db_file)[0]["id"]
    assert edit(authed, entry_id, amount="abc").status_code == 400
    assert edit(authed, entry_id, direction="x").status_code == 400
    assert rows(db_file)[0]["amount_minor"] == 24500


def test_changing_the_date_clears_the_estimated_flag(authed, db_file):
    from app import entries as entries_module

    conn = db.connect(db_file)
    entry_id = entries_module.add_entry(
        conn, 1, direction="expense", amount_minor=500, occurred_on=config.today(), occurred_on_estimated=True
    )
    conn.commit()
    conn.close()
    edit(authed, entry_id, amount="5", occurred_on=config.today().isoformat())
    assert rows(db_file)[0]["occurred_on_estimated"] == 1  # same date: still an estimate
    earlier = (config.today() - timedelta(days=2)).isoformat()
    edit(authed, entry_id, amount="5", occurred_on=earlier)
    assert rows(db_file)[0]["occurred_on_estimated"] == 0


def test_edit_needs_csrf_login_and_ownership(authed, bob, client, db_file):
    add(authed)
    entry_id = rows(db_file)[0]["id"]
    assert authed.post(f"/entries/{entry_id}/edit", data={"direction": "expense", "amount": "1"}).status_code == 403
    assert bob.get(f"/entries/{entry_id}/edit").status_code == 404
    forged = {"direction": "expense", "amount": "1", "occurred_on": config.today().isoformat(),
              "counterparty": "hacked", "csrf": csrf_from(bob.get("/").text)}  # fmt: skip
    assert bob.post(f"/entries/{entry_id}/edit", data=forged).status_code == 404
    assert rows(db_file)[0]["counterparty"] == "Cafe"
    anonymous = TestClient(create_app(db_file))
    assert anonymous.get(f"/entries/{entry_id}/edit", follow_redirects=False).status_code == 303


def test_rejected_entries_cannot_be_edited(authed, db_file):
    add(authed)
    entry_id = rows(db_file)[0]["id"]
    token = csrf_from(authed.get("/").text)
    authed.post(f"/entries/{entry_id}/delete", data={"csrf": token})
    assert authed.get(f"/entries/{entry_id}/edit").status_code == 404


def test_the_list_links_to_the_edit_form(authed, db_file):
    add(authed)
    entry_id = rows(db_file)[0]["id"]
    assert f'/entries/{entry_id}/edit' in authed.get("/").text
