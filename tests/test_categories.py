import re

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
    cid2, name2 = categories.resolve(conn, uid, "expense", "rent")
    assert name2 == "rent" and cid2 != cid
    new_id, new_name = categories.resolve(conn, uid, "expense", "pets")
    assert new_name == "pets"
    assert categories.resolve(conn, uid, "expense", "Pets")[0] == new_id  # no duplicate
    assert categories.resolve(conn, uid, "expense", "  ") == (None, None)
    conn.close()


def test_entry_gets_category_id(authed, db_file):
    add_entry(authed, "Rent")
    row = rows(
        db_file,
        "SELECT e.category, c.name FROM entries e JOIN categories c ON c.id = e.category_id",
    )[0]
    assert row["category"] == "rent" and row["name"] == "rent"


def test_picker_lists_groups(authed):
    html = authed.get("/add").text
    assert '<option value="food"' in html and '<option value="rent"' in html
    assert "optgroup" not in html and "&rsaquo;" not in html  # flat list


def test_edit_keeps_hidden_category_selected(authed, db_file):
    add_entry(authed, "parking")
    entry = rows(db_file, "SELECT id, category_id FROM entries")[0]
    assert post(authed, f"/categories/{entry['category_id']}/hide", hidden="1").status_code == 303
    html = authed.get(f"/entries/{entry['id']}/edit").text
    assert re.search(r'<option value="parking"[^>]*selected', html)


def test_rename_updates_entries(authed, db_file):
    add_entry(authed, "fuel")
    cid = rows(db_file, "SELECT category_id FROM entries")[0]["category_id"]
    assert post(authed, f"/categories/{cid}/rename", name="petrol").status_code == 303
    assert rows(db_file, "SELECT category FROM entries")[0]["category"] == "petrol"


def test_flat_unique_names_and_colours(db_file):
    conn = db.connect(db_file)
    uid = user_id(db_file)
    categories.ensure_defaults(conn, uid)
    assert conn.execute("SELECT COUNT(*) FROM categories WHERE parent_id IS NOT NULL").fetchone()[0] == 0
    assert categories.find(conn, uid, "rent") and categories.find(conn, uid, "subscriptions")
    assert categories.find(conn, uid, "dining") is None
    with pytest.raises(ValueError):
        categories.create(conn, uid, "x", "expense", categories.find(conn, uid, "food")["id"])  # no parents any more
    with pytest.raises(ValueError):
        categories.create(conn, uid, "FOOD", "expense")
    colors = [r[0] for r in conn.execute("SELECT color FROM categories WHERE user_id = ? AND direction = 'expense'", (uid,))]
    assert all(c in categories.PALETTE for c in colors) and len(set(colors)) == len(colors) == 10
    new_id = categories.create(conn, uid, "Pets", "expense")
    assert conn.execute("SELECT color FROM categories WHERE id = ?", (new_id,)).fetchone()[0] in categories.PALETTE
    categories.set_color(conn, uid, new_id, "#cc79a7")
    assert conn.execute("SELECT color FROM categories WHERE id = ?", (new_id,)).fetchone()[0] == "#CC79A7"
    with pytest.raises(ValueError):
        categories.set_color(conn, uid, new_id, "#123456")
    conn.close()


def test_migration_flattens_and_colours(tmp_path):
    path = tmp_path / "old.db"
    conn = db.connect(path)
    conn.execute("CREATE TABLE schema_version (version INTEGER NOT NULL)")
    for index, script in enumerate(db.MIGRATIONS[: db.MIGRATIONS.index(db._migration_flat_colours)], start=1):  # everything before the flattening
        script(conn) if callable(script) else conn.executescript(script)
        conn.execute("INSERT INTO schema_version (version) VALUES (?)", (index,))
    uid = db.create_user(conn, "carol", "long enough pw")
    conn.execute("INSERT INTO categories (user_id, parent_id, name, direction, sort, created_at) VALUES (?, NULL, 'food', 'expense', 0, 'x')", (uid,))
    conn.commit()
    categories.ensure_defaults(conn, uid)  # already has categories: nothing added; build the old tree by hand
    food = conn.execute("SELECT id FROM categories WHERE name = 'food'").fetchone()[0]
    ids = {}
    for name in ("dining", "rent"):
        ids[name] = conn.execute(
            "INSERT INTO categories (user_id, parent_id, name, direction, sort, created_at) VALUES (?, ?, ?, 'expense', 0, 'x')",
            (uid, food, name),
        ).lastrowid
    conn.execute("INSERT INTO entries (id, user_id, direction, amount_minor, occurred_on, category, category_id, created_at, updated_at) VALUES ('e1', ?, 'expense', 100, '2026-11-01', 'dining', ?, 'x', 'x')", (uid, ids["dining"]))
    conn.execute("INSERT INTO entries (id, user_id, direction, amount_minor, occurred_on, category, category_id, created_at, updated_at) VALUES ('e2', ?, 'expense', 100, '2026-11-01', 'rent', ?, 'x', 'x')", (uid, ids["rent"]))
    conn.execute("INSERT INTO category_rules (user_id, direction, pattern, category_id, source, updated_at) VALUES (?, 'expense', 'noodle bar', ?, 'owner', 'x')", (uid, ids["dining"]))
    conn.commit()

    db.migrate(conn)

    assert conn.execute("SELECT COUNT(*) FROM categories WHERE parent_id IS NOT NULL").fetchone()[0] == 0
    assert conn.execute("SELECT id FROM categories WHERE name = 'dining'").fetchone() is None  # merged into food
    e1, e2 = (conn.execute("SELECT category, category_id FROM entries WHERE id = ?", (i,)).fetchone() for i in ("e1", "e2"))
    assert tuple(e1) == ("food", food)
    assert tuple(e2) == ("rent", ids["rent"])  # kept as a category of its own
    assert conn.execute("SELECT category_id FROM category_rules WHERE pattern = 'noodle bar'").fetchone()[0] == food
    colors = [r[0] for r in conn.execute("SELECT color FROM categories")]
    assert all(c in categories.PALETTE for c in colors)
    conn.close()


def test_users_do_not_share_categories(authed, bob, db_file):
    response = post(authed, "/categories/add", name="alice only", direction="expense")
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

    post(authed, "/categories/add", name="Pets", direction="expense")
    post(authed, "/categories/add", name="Vet", direction="expense")
    add_entry(authed, "Vet")
    post(authed, f"/categories/{cid('Vet')}/delete")  # used by an entry
    assert exists("Vet")
    assert post(authed, f"/categories/{cid('Pets')}/delete").status_code == 303
    assert not exists("Pets")
    assert authed.post(f"/categories/{cid('Vet')}/delete", data={"csrf": "bad"}).status_code == 403
