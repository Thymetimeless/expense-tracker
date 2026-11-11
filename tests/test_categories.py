import pytest

from app import categories, db
from tests.conftest import csrf_from


def user_id(db_file, name="alice"):
    conn = db.connect(db_file)
    try:
        return db.get_user_by_name(conn, name)["id"]
    finally:
        conn.close()


def rows(db_file, sql, args=()):
    conn = db.connect(db_file)
    try:
        return conn.execute(sql, args).fetchall()
    finally:
        conn.close()


def post(client, url, **data):
    page = client.get("/categories")
    return client.post(url, data={**data, "csrf": csrf_from(page.text)}, follow_redirects=False)


def add_entry(client, category, direction="expense"):
    page = client.get("/add")
    client.post(
        "/add",
        data={"direction": direction, "amount": "50", "occurred_on": "2026-11-01", "counterparty": "",
              "category": category, "note": "", "csrf": csrf_from(page.text)},
    )


def test_defaults_seeded_once(db_file):
    conn = db.connect(db_file)
    uid = user_id(db_file)
    categories.ensure_defaults(conn, uid)
    first = conn.execute("SELECT COUNT(*) FROM categories WHERE user_id = ?", (uid,)).fetchone()[0]
    categories.ensure_defaults(conn, uid)
    again = conn.execute("SELECT COUNT(*) FROM categories WHERE user_id = ?", (uid,)).fetchone()[0]
    assert first == again > 10
    assert conn.execute("SELECT COUNT(*) FROM categories WHERE user_id != ?", (uid,)).fetchone()[0] == 0
    conn.close()


def test_resolve_known_unknown_and_case(db_file):
    conn = db.connect(db_file)
    uid = user_id(db_file)
    cid, name = categories.resolve(conn, uid, "expense", "FOOD")
    assert name == "food" and cid
    cid2, name2 = categories.resolve(conn, uid, "expense", "dining")
    assert name2 == "dining" and cid2 != cid
    new_id, new_name = categories.resolve(conn, uid, "expense", "pets")
    assert new_name == "pets"
    assert categories.resolve(conn, uid, "expense", "Pets")[0] == new_id  # no duplicate
    assert categories.resolve(conn, uid, "expense", "  ") == (None, None)
    conn.close()


def test_entry_gets_category_id(authed, db_file):
    add_entry(authed, "Dining")
    row = rows(
        db_file,
        "SELECT e.category, c.name FROM entries e JOIN categories c ON c.id = e.category_id",
    )[0]
    assert row["category"] == "dining" and row["name"] == "dining"


def test_picker_lists_groups(authed):
    html = authed.get("/add").text
    assert '<optgroup label="food"' in html
    assert "food &rsaquo; dining" in html


def test_edit_keeps_hidden_category_selected(authed, db_file):
    add_entry(authed, "parking")
    entry = rows(db_file, "SELECT id, category_id FROM entries")[0]
    assert post(authed, f"/categories/{entry['category_id']}/hide", hidden="1").status_code == 303
    html = authed.get(f"/entries/{entry['id']}/edit").text
    assert 'value="parking" selected' in html


def test_rename_updates_entries(authed, db_file):
    add_entry(authed, "fuel")
    cid = rows(db_file, "SELECT category_id FROM entries")[0]["category_id"]
    assert post(authed, f"/categories/{cid}/rename", name="petrol").status_code == 303
    assert rows(db_file, "SELECT category FROM entries")[0]["category"] == "petrol"


def test_two_levels_only_and_unique_names(db_file):
    conn = db.connect(db_file)
    uid = user_id(db_file)
    categories.ensure_defaults(conn, uid)
    food = categories.find(conn, uid, "food")
    dining = categories.find(conn, uid, "dining")
    with pytest.raises(ValueError):
        categories.create(conn, uid, "x", "expense", dining["id"])
    with pytest.raises(ValueError):
        categories.create(conn, uid, "FOOD", "expense")
    with pytest.raises(ValueError):  # a parent that has children cannot become a child
        categories.move(conn, uid, food["id"], categories.find(conn, uid, "transport")["id"])
    categories.move(conn, uid, dining["id"], None)
    assert categories.find(conn, uid, "dining")["parent_id"] is None
    conn.close()


def test_users_do_not_share_categories(authed, bob, db_file):
    response = post(authed, "/categories/add", name="alice only", direction="expense", parent_id="")
    assert response.status_code == 303
    assert "alice only" in authed.get("/categories").text
    assert "alice only" not in bob.get("/categories").text
    cid = rows(db_file, "SELECT id FROM categories WHERE name = 'alice only'")[0]["id"]
    page = bob.get("/categories")
    bob.post(f"/categories/{cid}/rename", data={"name": "hijacked", "csrf": csrf_from(page.text)})
    assert rows(db_file, "SELECT name FROM categories WHERE id = ?", (cid,))[0]["name"] == "alice only"


def test_migration_backfills_existing_free_text(tmp_path):
    path = tmp_path / "old.db"
    conn = db.connect(path)
    conn.execute("CREATE TABLE schema_version (version INTEGER NOT NULL)")
    for index, script in enumerate(db.MIGRATIONS[:4], start=1):
        if isinstance(script, str):
            conn.executescript(script)
        else:
            script(conn)
        conn.execute("INSERT INTO schema_version (version) VALUES (?)", (index,))
    uid = db.create_user(conn, "carol", "long enough pw")
    for i, cat in enumerate(["Food", "food", "Gym", None]):
        conn.execute(
            "INSERT INTO entries (id, user_id, direction, amount_minor, occurred_on, category, "
            "created_at, updated_at) VALUES (?, ?, 'expense', 100, '2026-11-01', ?, 'x', 'x')",
            (f"e{i}", uid, cat),
        )
    conn.commit()
    db.migrate(conn)
    got = {r["id"]: (r["category"], r["category_id"]) for r in conn.execute("SELECT * FROM entries")}
    assert got["e0"][0] == got["e1"][0] == "food" and got["e0"][1] == got["e1"][1]
    assert got["e2"][0] == "Gym" and got["e2"][1]
    assert got["e3"] == (None, None)
    conn.close()


def test_delete_only_unused_leaf_categories(authed, db_file):
    uid = user_id(db_file)

    def cid(name):
        return rows(db_file, "SELECT id FROM categories WHERE user_id = ? AND name = ?", (uid, name))[0]["id"]

    def exists(name):
        return bool(rows(db_file, "SELECT 1 FROM categories WHERE user_id = ? AND name = ?", (uid, name)))

    post(authed, "/categories/add", name="Pets", parent_id="", direction="expense")
    post(authed, "/categories/add", name="Vet", parent_id=str(cid("Pets")))
    post(authed, f"/categories/{cid('Pets')}/delete")  # has a sub category
    assert exists("Pets")
    add_entry(authed, "Vet")
    post(authed, f"/categories/{cid('Vet')}/delete")  # used by an entry
    assert exists("Vet")
    post(authed, "/categories/add", name="Toys", parent_id=str(cid("Pets")))
    assert post(authed, f"/categories/{cid('Toys')}/delete").status_code == 303
    assert not exists("Toys")
    assert authed.post(f"/categories/{cid('Vet')}/delete", data={"csrf": "bad"}).status_code == 403
