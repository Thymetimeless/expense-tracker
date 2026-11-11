from datetime import date

from app import db, entries, stats


def uid(db_file, name="alice"):
    conn = db.connect(db_file)
    try:
        return db.get_user_by_name(conn, name)["id"]
    finally:
        conn.close()


def add(db_file, user, amount, category=None, *, day="2026-11-05", direction="expense",
        status="confirmed", payee=None, note=None):
    conn = db.connect(db_file)
    entries.add_entry(
        conn, user, direction=direction, amount_minor=amount, occurred_on=date.fromisoformat(day),
        category=category, status=status, counterparty=payee, note=note,
    )
    conn.commit()
    conn.close()


def breakdown(db_file, user, direction="expense", start="2026-11-01", end="2026-12-01"):
    conn = db.connect(db_file)
    try:
        return stats.category_breakdown(conn, user, start, end, direction)
    finally:
        conn.close()


def test_children_roll_up_into_parent(db_file):
    alice = uid(db_file)
    add(db_file, alice, 10000, "food")
    add(db_file, alice, 5000, "dining")
    add(db_file, alice, 3000, "groceries")
    add(db_file, alice, 2000, "fuel")
    data = breakdown(db_file, alice)
    assert data["total"] == 20000
    food = data["groups"][0]
    assert food["name"] == "food" and food["total"] == 18000 and food["pct"] == 90.0
    assert {c["name"]: c["total"] for c in food["children"]} == {
        "dining": 5000, "groceries": 3000, "(no sub-category)": 10000,
    }
    assert data["groups"][1]["name"] == "transport"


def test_only_confirmed_own_entries_in_range_count(db_file):
    alice, bob = uid(db_file), uid(db_file, "bob")
    add(db_file, alice, 1000, "food")
    add(db_file, alice, 9999, "food", status="pending_review")
    add(db_file, alice, 8888, "food", status="rejected")
    add(db_file, alice, 7777, "food", day="2026-10-31")
    add(db_file, bob, 6666, "food")
    assert breakdown(db_file, alice)["total"] == 1000


def test_no_category_group_and_empty(db_file):
    alice = uid(db_file)
    assert breakdown(db_file, alice) == {"total": 0, "groups": []}
    add(db_file, alice, 500)
    groups = breakdown(db_file, alice)["groups"]
    assert [g["name"] for g in groups] == ["No category"]


def test_many_groups_merge_into_everything_else(db_file):
    alice = uid(db_file)
    for index in range(10):
        add(db_file, alice, 1000 + index, f"custom {index}")
    groups = breakdown(db_file, alice)["groups"]
    assert len(groups) == stats.MAX_SLICES + 1
    assert groups[-1]["name"] == "Everything else" and groups[-1]["color"] == stats.OTHER_COLOR
    assert len(groups[-1]["children"]) == 3
    assert round(sum(g["pct"] for g in groups)) == 100


def test_gradient_covers_full_circle(db_file):
    alice = uid(db_file)
    add(db_file, alice, 3000, "food")
    add(db_file, alice, 1000, "fuel")
    css = stats.conic_gradient(breakdown(db_file, alice)["groups"])
    assert css.startswith("conic-gradient(") and "75.0%" in css.replace("75%", "75.0%") and css.rstrip(")").endswith("100.0%")
    assert "var(--line)" in stats.conic_gradient([])


def test_monthly_totals_twelve_months(db_file):
    alice = uid(db_file)
    add(db_file, alice, 4000, "food", day="2026-11-05")
    add(db_file, alice, 1000, "food", day="2026-01-15")
    add(db_file, alice, 9000, "salary", day="2026-11-25", direction="income")
    conn = db.connect(db_file)
    months = stats.monthly_totals(conn, alice, "2026-11")
    conn.close()
    assert [m["month"] for m in months][0] == "2025-12" and months[-1]["month"] == "2026-11"
    assert len(months) == 12
    assert months[-1]["expense"] == 4000 and months[-1]["income"] == 9000
    assert months[1]["expense"] == 1000
    assert months[-1]["income_pct"] == 100.0 and months[-1]["expense_pct"] == 44.4


def test_range_bounds_and_totals(db_file):
    assert stats.range_bounds("2026-02", 3) == ("2025-12-01", "2026-03-01")
    alice = uid(db_file)
    add(db_file, alice, 700, "food", day="2026-09-10")
    add(db_file, alice, 300, "food", day="2026-11-10")
    conn = db.connect(db_file)
    start, end = stats.range_bounds("2026-11", 3)
    totals = stats.range_totals(conn, alice, start, end)
    payees = stats.top_counterparties(conn, alice, start, end)
    conn.close()
    assert totals == {"income": 0, "expense": 1000, "net": -1000} and payees == []


def test_top_counterparties_groups_case_insensitively(db_file):
    alice = uid(db_file)
    add(db_file, alice, 1000, "food", payee="Grab")
    add(db_file, alice, 2000, "food", payee="grab")
    add(db_file, alice, 500, "food", payee="Cafe")
    conn = db.connect(db_file)
    payees = stats.top_counterparties(conn, alice, "2026-11-01", "2026-12-01")
    conn.close()
    assert [(p["name"].lower(), p["n"], p["total"]) for p in payees] == [("grab", 2, 3000), ("cafe", 1, 500)]


def test_stats_page_renders_and_isolates_users(authed, bob, db_file):
    add(db_file, uid(db_file), 12345, "food", payee="Grab")
    add(db_file, uid(db_file, "bob"), 99999, "food")
    html = authed.get("/stats?month=2026-11").text
    assert "Expenses by category" in html and "123.45" in html and "Grab" in html
    assert "999.99" not in html and "conic-gradient" in html
    assert "999.99" in bob.get("/stats?month=2026-11").text


def test_stats_page_handles_bad_parameters(authed):
    for query in ("?month=nonsense", "?month=2999-01", "?span=7", "?span=abc"):
        response = authed.get("/stats" + query, follow_redirects=False)
        assert response.status_code in (200, 422), query
    assert authed.get("/stats?month=2026-11&span=12").status_code == 200


def test_stats_requires_login(client):
    assert client.get("/stats", follow_redirects=False).status_code == 303


def test_list_filters(authed, db_file):
    alice, bob = uid(db_file), uid(db_file, "bob")
    add(db_file, alice, 5000, "dining", payee="Noodle Bar", note="lunch")
    add(db_file, alice, 12000, "fuel", payee="Shell")
    add(db_file, alice, 30000, "salary", payee="Employer", direction="income")
    add(db_file, bob, 5000, "dining", payee="Bob Only Cafe")

    def page(**params):
        query = "&".join(f"{k}={v}" for k, v in params.items())
        return authed.get(f"/entries?month=2026-11&{query}").text

    assert "Noodle Bar" in page(q="NOODLE") and "Shell" not in page(q="noodle")
    assert "Noodle Bar" in page(q="lunch")
    both = page(category="food")  # parent includes its sub-categories
    assert "Noodle Bar" in both and "Shell" not in both
    assert "Shell" in page(category="transport") and "Noodle Bar" not in page(category="transport")
    assert "Noodle Bar" not in page(category="no-such-category")
    income = page(direction="income")
    assert "Employer" in income and "Shell" not in income
    ranged = page(min_amount="100", max_amount="200")  # Shell is 120.00, Noodle Bar 50.00, Employer 300.00
    assert "Shell" in ranged and "Noodle Bar" not in ranged and "Employer" not in ranged
    assert "Bob Only Cafe" not in page(q="cafe")


def test_bad_amount_filter_shows_message_not_error(authed, db_file):
    add(db_file, uid(db_file), 5000, "dining", payee="Noodle Bar")
    response = authed.get("/entries?month=2026-11&min_amount=abc")
    assert response.status_code == 200
    assert "Amount filters must be numbers" in response.text and "Noodle Bar" in response.text


def test_month_links_keep_filters(authed):
    html = authed.get("/entries?month=2026-11&q=grab&direction=expense").text
    assert "/entries?month=2026-10&amp;" in html and "q=grab" in html
