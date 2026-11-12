"""Flat categories with a colour each, one list per user (the old two-level tree was flattened by migration 14).

Names are unique per user across both directions, matched case-insensitively. That lets a form post just the
category name and keeps lookups simple. `parent_id` still exists in the table but is always NULL.
"""

from __future__ import annotations

import sqlite3
from datetime import datetime, timezone

MAX_NAME = 60

# Colour-blind-safe categorical colours (Okabe-Ito first). Every colour is also labelled with text.
PALETTE = [
    "#0072B2", "#D55E00", "#009E73", "#CC79A7", "#E69F00", "#56B4E9",
    "#7A5195", "#8C564B", "#17BECF", "#BCBD22", "#AD1457", "#3F51B5",
]  # fmt: skip
INCOME_START = 2  # income starts on green, so a salary slice is not the red or blue of the first expense categories

# direction -> [category names]. Rent, subscriptions and phone & internet used to sit under bills; the owner kept them.
DEFAULTS: dict[str, list[str]] = {
    "expense": [
        "food", "transport", "shopping", "bills", "rent", "subscriptions", "phone & internet",
        "health", "entertainment", "other",
    ],
    "income": ["salary", "bonus", "interest", "refund", "other income"],
}  # fmt: skip


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _has_color(conn: sqlite3.Connection) -> bool:
    """Migration 14 adds the colour column; older migrations still create defaults before it exists."""
    return any(r[1] == "color" for r in conn.execute("PRAGMA table_info(categories)"))


def next_color(conn: sqlite3.Connection, user_id: int, direction: str) -> str:
    """The first palette colour not yet used by this user's categories (income starts further in), else cycling."""
    used = {r[0] for r in conn.execute("SELECT color FROM categories WHERE user_id = ? AND color IS NOT NULL", (user_id,))}
    order = PALETTE[INCOME_START:] + PALETTE[:INCOME_START] if direction == "income" else PALETTE
    for color in order:
        if color not in used:
            return color
    count = conn.execute("SELECT COUNT(*) FROM categories WHERE user_id = ?", (user_id,)).fetchone()[0]
    return order[count % len(order)]


def _insert(conn: sqlite3.Connection, user_id: int, name: str, direction: str, parent_id: int | None, sort: int) -> int:
    if _has_color(conn):
        cursor = conn.execute(
            "INSERT INTO categories (user_id, parent_id, name, direction, sort, hidden, created_at, color) "
            "VALUES (?, ?, ?, ?, ?, 0, ?, ?)",
            (user_id, parent_id, name, direction, sort, _now_iso(), next_color(conn, user_id, direction)),
        )
    else:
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
    for direction, names in DEFAULTS.items():
        for sort, name in enumerate(names):
            _insert(conn, user_id, name, direction, None, sort)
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
        "SELECT COALESCE(MAX(sort), -1) + 1 AS n FROM categories WHERE user_id = ?",
        (user_id,),
    ).fetchone()["n"]
    direction = direction if direction in ("income", "expense") else "expense"
    return _insert(conn, user_id, name, direction, None, sort), name


def tree(conn: sqlite3.Connection, user_id: int, *, include_hidden: bool = False) -> list[dict]:
    """The categories, expense first, each with an empty `children` list (kept so older callers still work)."""
    ensure_defaults(conn, user_id)
    rows = conn.execute("SELECT * FROM categories WHERE user_id = ? ORDER BY sort, name", (user_id,)).fetchall()
    result = [{**dict(row), "children": []} for row in rows if include_hidden or not row["hidden"]]
    result.sort(key=lambda g: (g["direction"] != "expense", g["sort"], g["name"]))
    return result


def picker(conn: sqlite3.Connection, user_id: int, current: str | None = None) -> list[dict]:
    """The list for a form's drop-down. A category that is hidden, or not there yet, still shows
    when it is the one already chosen, so editing an old entry never loses its value."""
    groups = tree(conn, user_id)
    current = (current or "").strip()
    if not current or any(g["name"].lower() == current.lower() for g in groups):
        return groups
    row = find(conn, user_id, current)
    if row is not None:
        groups.append({**dict(row), "children": []})
    else:
        groups.append({"id": 0, "name": current, "direction": "", "hidden": 0, "color": None, "children": []})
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
        raise ValueError("Categories have no sub categories any more.")
    if direction not in ("income", "expense"):
        raise ValueError("Choose income or expense.")
    sort = conn.execute("SELECT COALESCE(MAX(sort), -1) + 1 AS n FROM categories WHERE user_id = ?", (user_id,)).fetchone()["n"]
    new_id = _insert(conn, user_id, name, direction, None, sort)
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


def set_color(conn: sqlite3.Connection, user_id: int, category_id: int, color: str) -> None:
    get(conn, user_id, category_id)
    color = (color or "").strip().upper()
    if color not in PALETTE:
        raise ValueError("Pick one of the offered colours.")
    conn.execute("UPDATE categories SET color = ? WHERE id = ?", (color, category_id))
    conn.commit()


def delete(conn: sqlite3.Connection, user_id: int, category_id: int) -> None:
    """Remove a category that nothing uses. Used ones must be hidden instead, so history stays intact."""
    row = get(conn, user_id, category_id)
    used = conn.execute("SELECT 1 FROM entries WHERE category_id = ? LIMIT 1", (category_id,)).fetchone()
    used = used or conn.execute("SELECT 1 FROM recurring_rules WHERE category_id = ? LIMIT 1", (category_id,)).fetchone()
    if used:
        raise ValueError(f"'{row['name']}' is used by entries or recurring rules. Hide it instead.")
    conn.execute("DELETE FROM category_rules WHERE category_id = ?", (category_id,))
    conn.execute("DELETE FROM categories WHERE id = ?", (category_id,))
    conn.commit()
