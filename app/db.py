"""SQLite access and schema migrations (stdlib sqlite3, no ORM)."""

from __future__ import annotations

import re
import secrets
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable, Union

from . import categories, dedupe, security

MIN_PASSWORD = 6
USERNAME_RE = re.compile(r"^[A-Za-z0-9_.-]{2,32}$")


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _migration_users(conn: sqlite3.Connection) -> None:
    """Add users and tie entries to a user. A legacy single password becomes user 'owner'."""
    conn.executescript(
        """
        CREATE TABLE users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            username TEXT NOT NULL UNIQUE COLLATE NOCASE,
            password_hash TEXT NOT NULL,
            created_at TEXT NOT NULL
        );
        ALTER TABLE entries ADD COLUMN user_id INTEGER REFERENCES users(id);
        CREATE INDEX idx_entries_user_date ON entries (user_id, occurred_on);
        """
    )
    legacy = conn.execute("SELECT value FROM settings WHERE key = 'password_hash'").fetchone()
    if legacy:
        cursor = conn.execute(
            "INSERT INTO users (username, password_hash, created_at) VALUES ('owner', ?, ?)",
            (legacy[0], _now_iso()),
        )
        conn.execute("UPDATE entries SET user_id = ?", (cursor.lastrowid,))
        conn.execute("DELETE FROM settings WHERE key = 'password_hash'")


def _migration_categories(conn: sqlite3.Connection) -> None:
    """Two-level categories. Each user gets the default tree, and the free-text categories already
    on their entries become categories (matched case-insensitively) and are linked by id."""
    conn.executescript(
        """
        CREATE TABLE categories (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL REFERENCES users(id),
            parent_id INTEGER REFERENCES categories(id),
            name TEXT NOT NULL COLLATE NOCASE,
            direction TEXT NOT NULL CHECK (direction IN ('income', 'expense')),
            sort INTEGER NOT NULL DEFAULT 0,
            hidden INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL,
            UNIQUE (user_id, name)
        );
        CREATE INDEX idx_categories_user ON categories (user_id, parent_id);
        ALTER TABLE entries ADD COLUMN category_id INTEGER REFERENCES categories(id);
        CREATE INDEX idx_entries_category ON entries (category_id);
        """
    )
    for user in conn.execute("SELECT id FROM users").fetchall():
        user_id = user[0]
        categories.ensure_defaults(conn, user_id)
        used = conn.execute(
            "SELECT category, direction, COUNT(*) AS n FROM entries "
            "WHERE user_id = ? AND category IS NOT NULL AND category != '' "
            "GROUP BY category COLLATE NOCASE, direction ORDER BY n DESC",
            (user_id,),
        ).fetchall()
        for row in used:
            category_id, name = categories.resolve(conn, user_id, row[1], row[0])
            conn.execute(
                "UPDATE entries SET category_id = ?, category = ? "
                "WHERE user_id = ? AND category = ? COLLATE NOCASE",
                (category_id, name, user_id, row[0]),
            )
    conn.commit()


# Append new migrations to the end. Never edit or reorder existing ones.
KEEP_AS_MAIN = ("rent", "subscriptions", "phone & internet")  # sub-categories the owner kept as categories of their own


def _migration_flat_colours(conn: sqlite3.Connection) -> None:
    """Flatten the category tree and give every category a colour.

    A sub-category named in KEEP_AS_MAIN becomes a top-level category; every other one is merged into its parent:
    its entries, recurring rules and remembered payee rules move to the parent and the row is deleted.
    Not reversible: take a backup first."""
    conn.execute("ALTER TABLE categories ADD COLUMN color TEXT")
    # Keep the display order: a kept sub-category lands right after its old parent.
    conn.execute("UPDATE categories SET sort = (SELECT p.sort FROM categories p WHERE p.id = categories.parent_id) * 100 + sort + 1 WHERE parent_id IS NOT NULL")
    conn.execute("UPDATE categories SET sort = sort * 100 WHERE parent_id IS NULL")
    for sub in conn.execute("SELECT id, parent_id, name FROM categories WHERE parent_id IS NOT NULL").fetchall():
        if sub["name"].lower() in KEEP_AS_MAIN:
            conn.execute("UPDATE categories SET parent_id = NULL WHERE id = ?", (sub["id"],))
            continue
        parent = conn.execute("SELECT id, name FROM categories WHERE id = ?", (sub["parent_id"],)).fetchone()
        conn.execute("UPDATE entries SET category_id = ?, category = ? WHERE category_id = ?", (parent["id"], parent["name"], sub["id"]))
        conn.execute("UPDATE recurring_rules SET category_id = ?, category = ? WHERE category_id = ?", (parent["id"], parent["name"], sub["id"]))
        conn.execute("UPDATE category_rules SET category_id = ? WHERE category_id = ?", (parent["id"], sub["id"]))
        conn.execute("DELETE FROM categories WHERE id = ?", (sub["id"],))
    # Colours, in display order per user: expense from the first palette colour, income from green.
    for user in conn.execute("SELECT DISTINCT user_id FROM categories").fetchall():
        for direction in ("expense", "income"):
            order = categories.PALETTE[categories.INCOME_START :] + categories.PALETTE[: categories.INCOME_START] if direction == "income" else categories.PALETTE
            rows = conn.execute(
                "SELECT id FROM categories WHERE user_id = ? AND direction = ? ORDER BY sort, name", (user["user_id"], direction)
            ).fetchall()
            for index, row in enumerate(rows):
                conn.execute(
                    "UPDATE categories SET color = ?, sort = ? WHERE id = ?", (order[index % len(order)], index, row["id"])
                )


def _migration_clear_stale_duplicate_flags(conn: sqlite3.Connection) -> None:
    """A waiting entry flagged "possible duplicate" only because another entry of the same amount sits within a day,
    while both carry exact times that are far apart (three rides of 26.00 on three days), is not a duplicate."""
    for row in conn.execute(
        "SELECT id, user_id, direction, amount_minor, occurred_on, occurred_on_estimated, occurred_time FROM entries "
        "WHERE status = 'pending_review' AND dedupe_flag = 'possible_duplicate'"
    ).fetchall():
        when = datetime.fromisoformat(row["occurred_on"]).date()
        others = conn.execute(
            "SELECT occurred_on, occurred_on_estimated, occurred_time FROM entries WHERE user_id = ? AND id != ? "
            "AND direction = ? AND amount_minor = ? AND status != 'rejected' AND occurred_on BETWEEN ? AND ?",
            (row["user_id"], row["id"], row["direction"], row["amount_minor"],
             (when - timedelta(days=1)).isoformat(), (when + timedelta(days=1)).isoformat()),
        ).fetchall()  # fmt: skip
        real = [
            o for o in others
            if row["occurred_on_estimated"] or o["occurred_on_estimated"]
            or not dedupe.moments_differ(when, row["occurred_time"], o["occurred_on"], o["occurred_time"])
        ]  # fmt: skip
        if not real:
            conn.execute("UPDATE entries SET dedupe_flag = 'none' WHERE id = ?", (row["id"],))


def _migration_clear_same_source_flags(conn: sqlite3.Connection) -> None:
    """A waiting entry flagged "possible duplicate" only because of entries that came through the same message source
    (two KBank Live messages of 25.00 a minute apart) is not a duplicate: each message is a real payment."""
    for row in conn.execute(
        "SELECT id, user_id, direction, amount_minor, occurred_on, occurred_on_estimated, occurred_time FROM entries "
        "WHERE status = 'pending_review' AND dedupe_flag = 'possible_duplicate'"
    ).fetchall():
        when = datetime.fromisoformat(row["occurred_on"]).date()
        others = conn.execute(
            "SELECT id, occurred_on, occurred_on_estimated, occurred_time FROM entries WHERE user_id = ? AND id != ? "
            "AND direction = ? AND amount_minor = ? AND status != 'rejected' AND occurred_on BETWEEN ? AND ?",
            (row["user_id"], row["id"], row["direction"], row["amount_minor"],
             (when - timedelta(days=1)).isoformat(), (when + timedelta(days=1)).isoformat()),
        ).fetchall()  # fmt: skip
        real = [
            o for o in others
            if not dedupe.came_from_same_source(conn, row["id"], o["id"])
            and (row["occurred_on_estimated"] or o["occurred_on_estimated"]
                 or not dedupe.moments_differ(when, row["occurred_time"], o["occurred_on"], o["occurred_time"]))
        ]  # fmt: skip
        if not real:
            conn.execute("UPDATE entries SET dedupe_flag = 'none' WHERE id = ?", (row["id"],))


def _migration_slip_means_transfer(conn: sqlite3.Connection) -> None:
    """An entry with a slip photo is a transfer, never a card payment: drop the card label from the ones that have it."""
    conn.execute(
        """
    UPDATE entries SET card_check = 'transfer',
        note = CASE WHEN note = 'Card payment' THEN NULL
                    WHEN note LIKE 'Card payment - %' THEN substr(note, 16) ELSE note END
    WHERE card_check IN ('waiting', 'card') AND EXISTS (
        SELECT 1 FROM entry_sources es JOIN source_items s ON s.id = es.source_item_id
        WHERE es.entry_id = entries.id AND s.source_type = 'photo');"""
    )


def _migration_photos(conn: sqlite3.Connection) -> None:
    """Slip photos from the phone: an allow-list of albums, and 'photo' as a third kind of source item.

    SQLite cannot change a CHECK in place, so source_items is rebuilt the documented way (foreign keys off,
    copy, drop, rename). Entries and entry_sources keep pointing at it by name."""
    conn.executescript(
        """
        PRAGMA foreign_keys = OFF;
        BEGIN;
        CREATE TABLE photo_albums (
            user_id INTEGER NOT NULL REFERENCES users(id),
            album TEXT NOT NULL,
            created_at TEXT NOT NULL,
            PRIMARY KEY (user_id, album)
        );
        CREATE TABLE source_items_new (
            id TEXT PRIMARY KEY,
            user_id INTEGER NOT NULL REFERENCES users(id),
            account_id INTEGER REFERENCES mail_accounts(id),
            source_type TEXT NOT NULL CHECK (source_type IN ('email', 'notification', 'photo')),
            external_id TEXT NOT NULL,
            message_id TEXT,
            content_hash TEXT,
            sender_domain TEXT,
            subject TEXT,
            received_at TEXT NOT NULL,
            prefilter_result TEXT NOT NULL
                CHECK (prefilter_result IN ('passed', 'ignored', 'dropped_sensitive')),
            prefilter_rule TEXT,
            decision TEXT NOT NULL
                CHECK (decision IN ('created', 'matched', 'pending', 'not_receipt', 'ignored',
                                    'dropped_sensitive', 'duplicate_content', 'error', 'discarded', 'saved')),
            extraction_json TEXT,
            entry_id TEXT,
            error TEXT,
            created_at TEXT NOT NULL,
            purge_after TEXT,
            UNIQUE (account_id, external_id)
        );
        INSERT INTO source_items_new (id, user_id, account_id, source_type, external_id, message_id, content_hash,
            sender_domain, subject, received_at, prefilter_result, prefilter_rule, decision, extraction_json,
            entry_id, error, created_at, purge_after)
        SELECT id, user_id, account_id, source_type, external_id, message_id, content_hash,
            sender_domain, subject, received_at, prefilter_result, prefilter_rule, decision, extraction_json,
            entry_id, error, created_at, purge_after FROM source_items;
        DROP TABLE source_items;
        ALTER TABLE source_items_new RENAME TO source_items;
        CREATE INDEX idx_source_user_hash ON source_items (user_id, content_hash);
        CREATE INDEX idx_source_user_created ON source_items (user_id, created_at);
        COMMIT;
        PRAGMA foreign_keys = ON;
        """
    )
    if conn.execute("PRAGMA foreign_key_check").fetchall():
        raise RuntimeError("Rebuilding source_items broke a foreign key.")


MIGRATIONS: list[Union[str, Callable[[sqlite3.Connection], None]]] = [
    """
    CREATE TABLE entries (
        id TEXT PRIMARY KEY,
        direction TEXT NOT NULL CHECK (direction IN ('income', 'expense')),
        amount_minor INTEGER NOT NULL CHECK (amount_minor > 0),
        currency TEXT NOT NULL DEFAULT 'THB',
        occurred_on TEXT NOT NULL,
        occurred_on_estimated INTEGER NOT NULL DEFAULT 0,
        counterparty TEXT,
        category TEXT,
        note TEXT,
        status TEXT NOT NULL DEFAULT 'confirmed'
            CHECK (status IN ('confirmed', 'pending_review', 'rejected')),
        txn_ref TEXT,
        txn_ref_raw TEXT,
        dedupe_flag TEXT NOT NULL DEFAULT 'none'
            CHECK (dedupe_flag IN ('none', 'possible_duplicate')),
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL
    );
    CREATE INDEX idx_entries_date ON entries (occurred_on);
    CREATE INDEX idx_entries_amount_date ON entries (amount_minor, occurred_on);
    CREATE TABLE settings (
        key TEXT PRIMARY KEY,
        value TEXT NOT NULL
    );
    """,
    _migration_users,
    """
    CREATE TABLE receipt_uploads (
        id TEXT PRIMARY KEY,
        user_id INTEGER NOT NULL REFERENCES users(id),
        status TEXT NOT NULL DEFAULT 'pending'
            CHECK (status IN ('pending', 'saved', 'discarded', 'failed')),
        extraction_json TEXT,
        error TEXT,
        image_path TEXT,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL
    );
    CREATE INDEX idx_receipt_user_created ON receipt_uploads (user_id, created_at);
    ALTER TABLE entries ADD COLUMN receipt_upload_id TEXT REFERENCES receipt_uploads(id);
    """,
    """
    CREATE TABLE mail_accounts (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL REFERENCES users(id),
        address TEXT NOT NULL,
        imap_host TEXT NOT NULL DEFAULT 'imap.gmail.com',
        uidvalidity INTEGER,
        last_uid INTEGER NOT NULL DEFAULT 0,
        last_success_at TEXT,
        last_error TEXT,
        created_at TEXT NOT NULL,
        UNIQUE (user_id, address)
    );
    CREATE TABLE source_items (
        id TEXT PRIMARY KEY,
        user_id INTEGER NOT NULL REFERENCES users(id),
        account_id INTEGER REFERENCES mail_accounts(id),
        source_type TEXT NOT NULL CHECK (source_type IN ('email', 'notification')),
        external_id TEXT NOT NULL,
        message_id TEXT,
        content_hash TEXT,
        sender_domain TEXT,
        subject TEXT,
        received_at TEXT NOT NULL,
        prefilter_result TEXT NOT NULL
            CHECK (prefilter_result IN ('passed', 'ignored', 'dropped_sensitive')),
        prefilter_rule TEXT,
        decision TEXT NOT NULL
            CHECK (decision IN ('created', 'matched', 'pending', 'not_receipt', 'ignored',
                                'dropped_sensitive', 'duplicate_content', 'error', 'discarded', 'saved')),
        extraction_json TEXT,
        entry_id TEXT,
        error TEXT,
        created_at TEXT NOT NULL,
        purge_after TEXT,
        UNIQUE (account_id, external_id)
    );
    CREATE INDEX idx_source_user_hash ON source_items (user_id, content_hash);
    CREATE INDEX idx_source_user_created ON source_items (user_id, created_at);
    CREATE TABLE entry_sources (
        entry_id TEXT NOT NULL REFERENCES entries(id),
        source_item_id TEXT NOT NULL REFERENCES source_items(id),
        link_kind TEXT NOT NULL
            CHECK (link_kind IN ('created', 'matched', 'manual_matched')),
        linked_at TEXT NOT NULL,
        PRIMARY KEY (entry_id, source_item_id)
    );
    ALTER TABLE entries ADD COLUMN source_item_id TEXT REFERENCES source_items(id);
    """,
    _migration_categories,
    """
    CREATE TABLE import_batches (
        id TEXT PRIMARY KEY,
        user_id INTEGER NOT NULL REFERENCES users(id),
        filename TEXT,
        content_hash TEXT,
        status TEXT NOT NULL DEFAULT 'mapping' CHECK (status IN ('mapping', 'done', 'undone')),
        rows_json TEXT,
        mapping_json TEXT,
        result_json TEXT,
        created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL
    );
    CREATE INDEX idx_import_user_created ON import_batches (user_id, created_at);
    CREATE TABLE import_presets (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL REFERENCES users(id),
        name TEXT NOT NULL COLLATE NOCASE,
        mapping_json TEXT NOT NULL,
        created_at TEXT NOT NULL,
        UNIQUE (user_id, name)
    );
    ALTER TABLE entries ADD COLUMN import_batch_id TEXT REFERENCES import_batches(id);
    CREATE INDEX idx_entries_import ON entries (import_batch_id);
    """,
    """
    CREATE TABLE recurring_rules (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL REFERENCES users(id),
        direction TEXT NOT NULL CHECK (direction IN ('income', 'expense')),
        amount_minor INTEGER NOT NULL CHECK (amount_minor > 0),
        counterparty TEXT,
        category TEXT,
        category_id INTEGER REFERENCES categories(id),
        note TEXT,
        frequency TEXT NOT NULL CHECK (frequency IN ('weekly', 'monthly', 'yearly')),
        start_date TEXT NOT NULL,
        end_date TEXT,
        auto_confirm INTEGER NOT NULL DEFAULT 0,
        active INTEGER NOT NULL DEFAULT 1,
        created_at TEXT NOT NULL
    );
    CREATE INDEX idx_recurring_user ON recurring_rules (user_id, active);
    CREATE TABLE recurring_runs (
        rule_id INTEGER NOT NULL REFERENCES recurring_rules(id),
        occurs_on TEXT NOT NULL,
        entry_id TEXT REFERENCES entries(id),
        created_at TEXT NOT NULL,
        PRIMARY KEY (rule_id, occurs_on)
    );
    """,
    """
    CREATE TABLE device_tokens (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL REFERENCES users(id),
        name TEXT NOT NULL,
        token_hash TEXT NOT NULL UNIQUE,
        created_at TEXT NOT NULL,
        last_used_at TEXT,
        revoked INTEGER NOT NULL DEFAULT 0
    );
    CREATE INDEX idx_tokens_user ON device_tokens (user_id);
    CREATE TABLE notification_apps (
        user_id INTEGER NOT NULL REFERENCES users(id),
        package TEXT NOT NULL,
        label TEXT,
        created_at TEXT NOT NULL,
        PRIMARY KEY (user_id, package)
    );
    """,
    # Device tokens are gone: the Android app signs in with the user's name and password like the website.
    "DROP TABLE device_tokens;",
    # Category suggestions: remembered "payee -> category" rules, and where an entry's category came from.
    """
    ALTER TABLE entries ADD COLUMN category_source TEXT;
    CREATE TABLE category_rules (
        user_id INTEGER NOT NULL REFERENCES users(id),
        direction TEXT NOT NULL CHECK (direction IN ('income', 'expense')),
        pattern TEXT NOT NULL,
        category_id INTEGER REFERENCES categories(id),
        source TEXT NOT NULL CHECK (source IN ('ai', 'owner')),
        updated_at TEXT NOT NULL,
        PRIMARY KEY (user_id, direction, pattern)
    );
    """,
    # A refund and the payment it reverses point at each other and stop counting in income and expense.
    """
    ALTER TABLE entries ADD COLUMN offset_with TEXT;
    CREATE INDEX idx_entries_offset ON entries (offset_with);
    """,
    _migration_photos,
    # K PLUS movements: the minute of the transaction (HH:MM, Bangkok) lets sources that can arrive hours apart
    # find each other; card_check says whether a bank K PLUS mail has been seen (waiting / card / transfer).
    """
    ALTER TABLE entries ADD COLUMN occurred_time TEXT;
    ALTER TABLE entries ADD COLUMN card_check TEXT CHECK (card_check IN ('waiting', 'card', 'transfer'));
    CREATE INDEX idx_entries_card ON entries (card_check) WHERE card_check = 'waiting';
    """,
    # Flat categories with a colour each (the sub-category level is gone).
    _migration_flat_colours,
    # Entries flagged "possible duplicate" whose printed times are far apart are separate payments.
    _migration_clear_stale_duplicate_flags,
    # Entries from the same message source (KBank Live, one bank's mail) are never copies of each other.
    _migration_clear_same_source_flags,
    # Per-account tracking mode: "both" (income and expenses) or "expense" (income is kept but hidden everywhere).
    "ALTER TABLE users ADD COLUMN tracking TEXT NOT NULL DEFAULT 'both' CHECK (tracking IN ('both', 'expense'));",
    # An entry with a slip photo is a transfer, never a card payment: fix the entries already labelled the other way.
    _migration_slip_means_transfer,
    # How an entry was paid, when a receipt prints it or the owner picks it: card, cash, qr (scan to pay) or transfer.
    "ALTER TABLE entries ADD COLUMN payment TEXT CHECK (payment IN ('card', 'cash', 'qr', 'transfer'));",
    # 1 once the owner changed "Paid by" by hand (even to "Not set"): the bank check and later sources leave it alone.
    "ALTER TABLE entries ADD COLUMN payment_owner INTEGER NOT NULL DEFAULT 0;",
    # The bank account the money left or entered (the last 4 digits a K PLUS statement prints); K PLUS references
    # carry it already ("KPLUS" + 4 digits + ...).
    """
    ALTER TABLE entries ADD COLUMN account TEXT;
    UPDATE entries SET account = substr(txn_ref_raw, 6, 4) WHERE txn_ref_raw GLOB 'KPLUS[0-9][0-9][0-9][0-9]*';
    """,
    # Money moved between the owner's own accounts (a bank account to another, a TrueMoney top-up): kept as an
    # entry, paired with the other side through offset_with when both are known, never counted.
    "ALTER TABLE entries ADD COLUMN own_transfer INTEGER NOT NULL DEFAULT 0;",
    # Entries made from TrueMoney notifications belong to the wallet, whose payments are not counted.
    """
    UPDATE entries SET account = 'TrueMoney' WHERE account IS NULL AND id IN (
        SELECT es.entry_id FROM entry_sources es JOIN source_items s ON s.id = es.source_item_id
        WHERE s.sender_domain = 'th.co.truemoney.wallet');
    """,
    # Expected charges: a recurring rule can make an entry that waits for the real bank charge (app/expected.py).
    """
    ALTER TABLE entries ADD COLUMN expected INTEGER NOT NULL DEFAULT 0;
    ALTER TABLE recurring_rules ADD COLUMN wait_for_charge INTEGER NOT NULL DEFAULT 0;
    """,
    # Income the owner moves to the month it is meant for (a salary paid on the last day, spent next month): YYYY-MM.
    "ALTER TABLE entries ADD COLUMN counts_in TEXT;",
    # An entry the owner joined into another as the same payment (rejected, so it never counts); unlink clears it.
    "ALTER TABLE entries ADD COLUMN merged_into TEXT;",
]


def connect(path: str | Path) -> sqlite3.Connection:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, check_same_thread=False, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    # thyme's disk can take seconds per sync: with WAL, NORMAL skips the sync on each commit (a power cut may lose
    # the last commits, never corrupts), and writers wait longer for each other instead of failing as "locked".
    conn.execute("PRAGMA synchronous = NORMAL")
    conn.execute("PRAGMA busy_timeout = 30000")
    return conn


def migrate(conn: sqlite3.Connection) -> None:
    conn.execute("CREATE TABLE IF NOT EXISTS schema_version (version INTEGER NOT NULL)")
    row = conn.execute("SELECT MAX(version) AS v FROM schema_version").fetchone()
    current = row["v"] or 0
    for index, script in enumerate(MIGRATIONS, start=1):
        if index <= current:
            continue
        if callable(script):
            script(conn)
        else:
            conn.executescript(script)
        conn.execute("INSERT INTO schema_version (version) VALUES (?)", (index,))
        conn.commit()


def get_setting(conn: sqlite3.Connection, key: str) -> str | None:
    row = conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
    return row["value"] if row else None


def set_setting(conn: sqlite3.Connection, key: str, value: str) -> None:
    conn.execute(
        "INSERT INTO settings (key, value) VALUES (?, ?) "
        "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (key, value),
    )
    conn.commit()


def create_user(conn: sqlite3.Connection, username: str, password: str) -> int:
    username = username.strip()
    if not USERNAME_RE.match(username):
        raise ValueError("Username must be 2-32 characters: letters, digits, _ . -")
    if len(password) < MIN_PASSWORD:
        raise ValueError(f"Password must be at least {MIN_PASSWORD} characters.")
    try:
        cursor = conn.execute(
            "INSERT INTO users (username, password_hash, created_at) VALUES (?, ?, ?)",
            (username, security.hash_password(password), _now_iso()),
        )
    except sqlite3.IntegrityError:
        raise ValueError("That username already exists.") from None
    conn.commit()
    return int(cursor.lastrowid)


def set_user_password(conn: sqlite3.Connection, username: str, password: str) -> None:
    if len(password) < MIN_PASSWORD:
        raise ValueError(f"Password must be at least {MIN_PASSWORD} characters.")
    cursor = conn.execute(
        "UPDATE users SET password_hash = ? WHERE username = ?",
        (security.hash_password(password), username.strip()),
    )
    conn.commit()
    if cursor.rowcount == 0:
        raise ValueError("No such user.")


def get_user_by_name(conn: sqlite3.Connection, username: str) -> sqlite3.Row | None:
    return conn.execute("SELECT * FROM users WHERE username = ?", (username.strip(),)).fetchone()


def get_user(conn: sqlite3.Connection, user_id: int) -> sqlite3.Row | None:
    return conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()


def set_tracking(conn: sqlite3.Connection, user_id: int, mode: str) -> None:
    if mode not in ("both", "expense"):
        raise ValueError("The mode must be 'both' or 'expense'.")
    conn.execute("UPDATE users SET tracking = ? WHERE id = ?", (mode, user_id))
    conn.commit()


def list_users(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    return conn.execute("SELECT id, username, created_at FROM users ORDER BY id").fetchall()


def session_secret(conn: sqlite3.Connection) -> str:
    secret = get_setting(conn, "session_secret")
    if not secret:
        secret = secrets.token_urlsafe(48)
        set_setting(conn, "session_secret", secret)
    return secret
