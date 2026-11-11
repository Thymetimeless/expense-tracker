"""Two-level categories (a top-level category with optional sub-categories), one tree per user.

Names are unique per user across both levels and both directions, matched case-insensitively.
That lets a form post just the category name and keeps lookups simple.
"""

from __future__ import annotations

import sqlite3
from datetime import datetime, timezone

MAX_NAME = 60

# direction -> [(top-level name, [sub-category names])]
DEFAULTS: dict[str, list[tuple[str, list[str]]]] = {
    "expense": [
        ("food", ["dining", "groceries", "snacks"]),
        ("transport", ["ride hailing", "fuel", "public transit", "parking"]),
        ("shopping", ["clothes", "electronics", "online orders"]),
        ("bills", ["utilities", "phone & internet", "rent", "subscriptions"]),
        ("health", []),
        ("entertainment", []),
        ("other", []),
    ],
    "income": [
        ("salary", []),
        ("bonus", []),
        ("interest", []),
        ("refund", []),
        ("other income", []),
    ],
}


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _insert(conn: sqlite3.Connection, user_id: int, name: str, direction: str, parent_id: int | None, sort: int) -> int:
    cursor = conn.execute(
        "INSERT INTO categories (user_id, parent_id, name, direction, sort, hidden, created_at) "
        "VALUES (?, ?, ?, ?, ?, 0, ?)",
        (user_id, parent_id, name, direction, sort, _now_iso()),
    )
    return int(cursor.lastrowid)


def ensure_defaults(conn: sqlite3.Connection, user_id: int) -> None:
    """Give a user the default tree the first time they have no categories at all."""
    if conn.execute("SELECT 1 FROM categories WHERE user_id = ? LIMIT 1", (user_id,)).fetchone():
        return
    for direction, groups in DEFAULTS.items():
        for top_sort, (name, children) in enumerate(groups):
            parent_id = _insert(conn, user_id, name, direction, None, top_sort)
            for child_sort, child in enumerate(children):
                _insert(conn, user_id, child, direction, parent_id, child_sort)
    conn.commit()


def find(conn: sqlite3.Connection, user_id: int, name: str) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT * FROM categories WHERE user_id = ? AND name = ? COLLATE NOCASE", (user_id, name.strip())
    ).fetchone()


def resolve(conn: sqlite3.Connection, user_id: int, direction: str, name: str | None) -> tuple[int | None, str | None]:
    """Map a typed or posted category name to (id, canonical name). Unknown names become new top-level
    categories of the entry's direction, so free-text entry keeps working. The caller commits."""
    name = (name or "").strip()
    if not name:
        return None, None
    ensure_defaults(conn, user_id)
    row = find(conn, user_id, name)
    if row is not None:
        return int(row["id"]), row["name"]
    name = name[:MAX_NAME]
    row = find(conn, user_id, name)  # the cut-down name may exist
    if row is not None:
        return int(row["id"]), row["name"]
    sort = conn.execute(
        "SELECT COALESCE(MAX(sort), -1) + 1 AS n FROM categories WHERE user_id = ? AND parent_id IS NULL",
        (user_id,),
    ).fetchone()["n"]
    direction = direction if direction in ("income", "expense") else "expense"
    return _insert(conn, user_id, name, direction, None, sort), name


def tree(conn: sqlite3.Connection, user_id: int, *, include_hidden: bool = False) -> list[dict]:
    """Top-level categories, each with a `children` list, ordered for display."""
    ensure_defaults(conn, user_id)
    rows = conn.execute(
        "SELECT * FROM categories WHERE user_id = ? ORDER BY sort, name", (user_id,)
    ).fetchall()
    groups: dict[int, dict] = {}
    for row in rows:
        if row["parent_id"] is None:
            groups[row["id"]] = {**dict(row), "children": []}
    for row in rows:
        if row["parent_id"] is not None and row["parent_id"] in groups:
            groups[row["parent_id"]]["children"].append(dict(row))
    result = []
    for group in groups.values():
        if not include_hidden:
            group["children"] = [c for c in group["children"] if not c["hidden"]]
            if group["hidden"]:
                continue
        result.append(group)
    result.sort(key=lambda g: (g["direction"] != "expense", g["sort"], g["name"]))
    return result


def picker(conn: sqlite3.Connection, user_id: int, current: str | None = None) -> list[dict]:
    """The tree for a form's drop-down. A category that is hidden, or not in the tree yet, still shows
    when it is the one already chosen, so editing an old entry never loses its value."""
    groups = tree(conn, user_id)
    current = (current or "").strip()
    if not current:
        return groups
    lowered = current.lower()
    for group in groups:
        if group["name"].lower() == lowered or any(c["name"].lower() == lowered for c in group["children"]):
            return groups
    row = find(conn, user_id, current)
    if row is not None and row["parent_id"] is not None:
        parent = conn.execute("SELECT * FROM categories WHERE id = ?", (row["parent_id"],)).fetchone()
        groups.append({**dict(parent), "children": [dict(row)]})
    else:
        direction = row["direction"] if row is not None else ""
        groups.append({"id": 0, "name": current, "direction": direction, "children": [], "hidden": 0})
    return groups


def _check_name(conn: sqlite3.Connection, user_id: int, name: str, own_id: int | None = None) -> str:
    name = name.strip()
    if not name:
        raise ValueError("Enter a category name.")
    if len(name) > MAX_NAME:
        raise ValueError(f"A category name must be at most {MAX_NAME} characters.")
    existing = find(conn, user_id, name)
    if existing is not None and existing["id"] != own_id:
        raise ValueError("A category with that name already exists.")
    return name


def create(conn: sqlite3.Connection, user_id: int, name: str, direction: str, parent_id: int | None = None) -> int:
    ensure_defaults(conn, user_id)
    name = _check_name(conn, user_id, name)
    if parent_id is not None:
        parent = get(conn, user_id, parent_id)
        if parent["parent_id"] is not None:
            raise ValueError("Categories have two levels only: pick a top-level parent.")
        direction = parent["direction"]
    elif direction not in ("income", "expense"):
        raise ValueError("Choose income or expense.")
    sort = conn.execute(
        "SELECT COALESCE(MAX(sort), -1) + 1 AS n FROM categories WHERE user_id = ? AND parent_id IS ?",
        (user_id, parent_id),
    ).fetchone()["n"]
    new_id = _insert(conn, user_id, name, direction, parent_id, sort)
    conn.commit()
    return new_id


def get(conn: sqlite3.Connection, user_id: int, category_id: int) -> sqlite3.Row:
    row = conn.execute(
        "SELECT * FROM categories WHERE id = ? AND user_id = ?", (category_id, user_id)
    ).fetchone()
    if row is None:
        raise ValueError("No such category.")
    return row


def rename(conn: sqlite3.Connection, user_id: int, category_id: int, name: str) -> None:
    """Rename and keep the display name on this category's entries in step."""
    row = get(conn, user_id, category_id)
    name = _check_name(conn, user_id, name, own_id=category_id)
    conn.execute("UPDATE categories SET name = ? WHERE id = ?", (name, category_id))
    conn.execute(
        "UPDATE entries SET category = ? WHERE user_id = ? AND category_id = ?", (name, user_id, row["id"])
    )
    conn.commit()


def set_hidden(conn: sqlite3.Connection, user_id: int, category_id: int, hidden: bool) -> None:
    get(conn, user_id, category_id)
    conn.execute("UPDATE categories SET hidden = ? WHERE id = ?", (1 if hidden else 0, category_id))
    conn.commit()


def move(conn: sqlite3.Connection, user_id: int, category_id: int, parent_id: int | None) -> None:
    """Make a category a sub-category of `parent_id`, or a top-level category when it is None."""
    row = get(conn, user_id, category_id)
    if parent_id is None:
        conn.execute("UPDATE categories SET parent_id = NULL WHERE id = ?", (category_id,))
        conn.commit()
        return
    if parent_id == category_id:
        raise ValueError("A category cannot be its own parent.")
    parent = get(conn, user_id, parent_id)
    if parent["parent_id"] is not None:
        raise ValueError("Categories have two levels only: pick a top-level parent.")
    has_children = conn.execute("SELECT 1 FROM categories WHERE parent_id = ? LIMIT 1", (category_id,)).fetchone()
    if has_children:
        raise ValueError("Move or remove its sub-categories first: categories have two levels only.")
    if parent["direction"] != row["direction"]:
        raise ValueError("A sub-category must be the same type (income or expense) as its parent.")
    conn.execute("UPDATE categories SET parent_id = ? WHERE id = ?", (parent_id, category_id))
    conn.commit()


def delete(conn: sqlite3.Connection, user_id: int, category_id: int) -> None:
    """Remove a category that nothing uses. Used ones must be hidden instead, so history stays intact."""
    row = get(conn, user_id, category_id)
    if conn.execute("SELECT 1 FROM categories WHERE parent_id = ? LIMIT 1", (category_id,)).fetchone():
        raise ValueError("Delete or move its sub categories first.")
    used = conn.execute("SELECT 1 FROM entries WHERE category_id = ? LIMIT 1", (category_id,)).fetchone()
    used = used or conn.execute("SELECT 1 FROM recurring_rules WHERE category_id = ? LIMIT 1", (category_id,)).fetchone()
    if used:
        raise ValueError(f"'{row['name']}' is used by entries or recurring rules. Hide it instead.")
    conn.execute("DELETE FROM category_rules WHERE category_id = ?", (category_id,))
    conn.execute("DELETE FROM categories WHERE id = ?", (category_id,))
    conn.commit()
