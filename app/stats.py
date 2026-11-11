"""Numbers for the stats page. Only confirmed entries count, the same rule as the month totals."""

from __future__ import annotations

import sqlite3
from datetime import date

from .entries import NOT_OFFSET

# Colour-blind-safe categorical colours (Okabe-Ito). Every colour is also labelled with text.
PALETTE = ["#0072B2", "#D55E00", "#009E73", "#CC79A7", "#E69F00", "#56B4E9", "#7A5195"]
OTHER_COLOR = "#6B7280"
MAX_SLICES = len(PALETTE)


def month_bounds(month: str) -> tuple[str, str]:
    """First day of `month` (YYYY-MM) and first day of the next month, as ISO dates."""
    year, mon = int(month[:4]), int(month[5:7])
    first = date(year, mon, 1)
    nxt = date(year + (mon == 12), 1 if mon == 12 else mon + 1, 1)
    return first.isoformat(), nxt.isoformat()


def shift_month(month: str, delta: int) -> str:
    year, mon = int(month[:4]), int(month[5:7])
    index = year * 12 + (mon - 1) + delta
    return f"{index // 12:04d}-{index % 12 + 1:02d}"


def range_bounds(month: str, span: int) -> tuple[str, str]:
    """From the first day of the month `span - 1` months before `month`, up to the end of `month`."""
    return month_bounds(shift_month(month, -(span - 1)))[0], month_bounds(month)[1]


def category_breakdown(conn: sqlite3.Connection, user_id: int, start: str, end: str, direction: str) -> dict:
    """Totals per top-level category with their sub-categories, biggest first.

    Returns {"total": int, "groups": [{"name", "total", "pct", "color", "children": [...]}]}.
    Entries without a category are grouped as "No category". Beyond MAX_SLICES groups the smallest
    are merged into one grey "Everything else" group so the donut stays readable.
    """
    rows = conn.execute(
        "SELECT p.id AS top_id, p.name AS top_name, c.id AS cid, c.name AS cname, "
        "       c.parent_id AS parent_id, SUM(e.amount_minor) AS total "
        "FROM entries e "
        "LEFT JOIN categories c ON c.id = e.category_id "
        "LEFT JOIN categories p ON p.id = c.parent_id "
        "WHERE e.user_id = ? AND e.status = 'confirmed' AND e.direction = ? AND (e.offset_with IS NULL OR e.offset_with NOT IN (SELECT id FROM entries WHERE status != 'rejected')) "
        "AND e.occurred_on >= ? AND e.occurred_on < ? "
        "GROUP BY e.category_id",
        (user_id, direction, start, end),
    ).fetchall()

    groups: dict[object, dict] = {}
    for row in rows:
        if row["cid"] is None:
            key, name, child = None, "No category", None
        elif row["parent_id"] is None:
            key, name, child = row["cid"], row["cname"], None
        else:
            key, name, child = row["top_id"], row["top_name"], row["cname"]
        group = groups.setdefault(key, {"name": name, "total": 0, "own": 0, "children": []})
        group["total"] += row["total"]
        if child is None:
            group["own"] += row["total"]
        else:
            group["children"].append({"name": child, "total": row["total"]})

    ordered = sorted(groups.values(), key=lambda g: g["total"], reverse=True)
    if len(ordered) > MAX_SLICES + 1:
        rest = ordered[MAX_SLICES:]
        ordered = ordered[:MAX_SLICES] + [
            {
                "name": "Everything else",
                "total": sum(g["total"] for g in rest),
                "own": 0,
                "children": [{"name": g["name"], "total": g["total"]} for g in rest],
                "merged": True,
            }
        ]

    grand = sum(g["total"] for g in ordered)
    cursor = 0.0
    # Income starts on green, so the same blue does not mean Housing in one chart and Salary in the next.
    offset = 2 if direction == "income" else 0
    for index, group in enumerate(ordered):
        merged = group.get("merged")
        group["color"] = OTHER_COLOR if merged or index >= MAX_SLICES else PALETTE[(index + offset) % MAX_SLICES]
        group["pct"] = round(group["total"] * 100 / grand, 1) if grand else 0.0
        group["from_pct"] = round(cursor, 3)
        cursor += group["total"] * 100 / grand if grand else 0
        group["to_pct"] = round(cursor, 3)
        if group["own"] and group["children"]:
            group["children"].append({"name": "(no sub-category)", "total": group["own"]})
        group["children"].sort(key=lambda c: c["total"], reverse=True)
    return {"total": grand, "groups": ordered}


def conic_gradient(groups: list[dict]) -> str:
    """CSS `conic-gradient(...)` value for the donut."""
    if not groups:
        return "conic-gradient(var(--line) 0 100%)"
    stops = [f"{g['color']} {g['from_pct']}% {g['to_pct']}%" for g in groups]
    return "conic-gradient(" + ", ".join(stops) + ")"


def monthly_totals(conn: sqlite3.Connection, user_id: int, last_month: str, months: int = 12) -> list[dict]:
    """Income and expense per calendar month for the `months` months ending at `last_month`."""
    first = shift_month(last_month, -(months - 1))
    start = month_bounds(first)[0]
    end = month_bounds(last_month)[1]
    rows = conn.execute(
        "SELECT substr(occurred_on, 1, 7) AS month, direction, SUM(amount_minor) AS total "
        f"FROM entries WHERE user_id = ? AND status = 'confirmed' AND {NOT_OFFSET} AND occurred_on >= ? AND occurred_on < ? "
        "GROUP BY month, direction",
        (user_id, start, end),
    ).fetchall()
    sums = {(r["month"], r["direction"]): r["total"] for r in rows}
    result = []
    for offset in range(months):
        month = shift_month(first, offset)
        income = sums.get((month, "income"), 0)
        expense = sums.get((month, "expense"), 0)
        result.append({"month": month, "income": income, "expense": expense})
    peak = max([m["income"] for m in result] + [m["expense"] for m in result] + [0])
    for item in result:
        item["income_pct"] = round(item["income"] * 100 / peak, 1) if peak else 0
        item["expense_pct"] = round(item["expense"] * 100 / peak, 1) if peak else 0
    return result


def top_counterparties(
    conn: sqlite3.Connection, user_id: int, start: str, end: str, limit: int = 5
) -> list[dict]:
    rows = conn.execute(
        "SELECT counterparty AS name, COUNT(*) AS n, SUM(amount_minor) AS total FROM entries "
        f"WHERE user_id = ? AND status = 'confirmed' AND {NOT_OFFSET} AND direction = 'expense' "
        "AND counterparty IS NOT NULL AND counterparty != '' AND occurred_on >= ? AND occurred_on < ? "
        "GROUP BY counterparty COLLATE NOCASE ORDER BY total DESC LIMIT ?",
        (user_id, start, end, limit),
    ).fetchall()
    return [dict(r) for r in rows]


def range_totals(conn: sqlite3.Connection, user_id: int, start: str, end: str) -> dict:
    rows = conn.execute(
        "SELECT direction, SUM(amount_minor) AS total FROM entries "
        f"WHERE user_id = ? AND status = 'confirmed' AND {NOT_OFFSET} AND occurred_on >= ? AND occurred_on < ? "
        "GROUP BY direction",
        (user_id, start, end),
    ).fetchall()
    sums = {r["direction"]: r["total"] for r in rows}
    income, expense = sums.get("income", 0), sums.get("expense", 0)
    return {"income": income, "expense": expense, "net": income - expense}
