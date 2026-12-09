import json
import uuid
from datetime import date, datetime, timedelta, timezone

from app import config, db, entries
from tests.conftest import csrf_from
from tests.test_entries import rows

TODAY = config.today()


def seed_source(db_file, *, user_id=1, decision="created", subject="Your receipt", extraction=None, entry_id=None):
    conn = db.connect(db_file)
    conn.execute("INSERT OR IGNORE INTO mail_accounts (id, user_id, address, created_at) VALUES (1, ?, 'a@example.com', 'x')", (user_id,))
    source_id = uuid.uuid4().hex
    conn.execute(
        "INSERT INTO source_items (id, user_id, account_id, source_type, external_id, sender_domain, subject, "
        "received_at, prefilter_result, decision, extraction_json, entry_id, created_at) "
        "VALUES (?, ?, 1, 'email', ?, 'shop.example.com', ?, ?, 'passed', ?, ?, ?, 'x')",
        (source_id, user_id, source_id[:8], subject, f"{TODAY.isoformat()}T05:00:00+00:00", decision,
         json.dumps(extraction) if extraction else None, entry_id),
    )  # fmt: skip
    conn.commit()
    conn.close()
    return source_id


def seed_entry(db_file, *, user_id=1, status="pending_review", amount=24500, when=None, ref=None,
               flag="none", source_id=None, counterparty="Sample Cafe", direction="expense"):  # fmt: skip
    conn = db.connect(db_file)
    entry_id = entries.add_entry(
        conn, user_id, direction=direction, amount_minor=amount, occurred_on=when or TODAY, counterparty=counterparty,
        status=status, txn_ref_raw=ref, dedupe_flag=flag, source_item_id=source_id,
    )  # fmt: skip
    if source_id:
        entries.link_source(conn, entry_id, source_id, "created")
    conn.commit()
    conn.close()
    return entry_id


def post(client, path, **data):
    token = csrf_from(client.get("/review").text)
    return client.post(path, data={"csrf": token, **data}, follow_redirects=False)


def status_of(db_file, entry_id):
    return next(r["status"] for r in rows(db_file) if r["id"] == entry_id)


def test_empty_review_page(authed):
    assert "Nothing is waiting" in authed.get("/review").text


def test_pending_entries_are_listed_but_not_counted(authed, db_file):
    source = seed_source(db_file, subject="Your receipt from Cafe")
    seed_entry(db_file, source_id=source)
    page = authed.get("/review").text
    assert "Sample Cafe" in page and "Your receipt from Cafe" in page and "245.00" in page
    home = authed.get("/").text
    assert "1 item waiting for your check" in home
    assert "<span class=\"num out\">0.00</span>" in home  # month expense total excludes pending
    assert "Needs review" in home  # but the row is visible, marked


def test_confirm_counts_the_entry(authed, db_file):
    entry_id = seed_entry(db_file)
    response = post(authed, f"/entries/{entry_id}/confirm")
    assert response.status_code == 303
    assert status_of(db_file, entry_id) == "confirmed"
    home = authed.get("/").text
    assert "245.00" in home and "waiting for your check" not in home


def test_reject_hides_the_entry(authed, db_file):
    entry_id = seed_entry(db_file)
    assert post(authed, f"/entries/{entry_id}/reject").status_code == 303
    assert status_of(db_file, entry_id) == "rejected"
    assert "Sample Cafe" not in authed.get("/").text


def test_confirm_twice_is_a_404(authed, db_file):
    entry_id = seed_entry(db_file)
    post(authed, f"/entries/{entry_id}/confirm")
    assert post(authed, f"/entries/{entry_id}/confirm").status_code == 404


def test_similar_entries_are_offered_and_merging_links_the_evidence(authed, db_file):
    existing = seed_entry(db_file, status="confirmed", counterparty="Manual entry")
    source = seed_source(db_file)
    pending = seed_entry(db_file, flag="possible_duplicate", source_id=source)
    page = authed.get("/review").text
    assert "Might be the same payment" in page and f'name="target" value="{existing}"' in page
    assert "Manual entry" in page and "245.00" in page and "waiting for review" not in page  # readable, not just a ref
    assert "return confirm(" in page  # merging asks first

    assert post(authed, f"/entries/{pending}/merge", target=existing).status_code == 303
    assert status_of(db_file, pending) == "rejected" and status_of(db_file, existing) == "confirmed"
    conn = db.connect(db_file)
    try:
        link = conn.execute("SELECT * FROM entry_sources WHERE entry_id = ? AND source_item_id = ?", (existing, source)).fetchone()
        assert link["link_kind"] == "manual_matched"
        src = conn.execute("SELECT decision, entry_id FROM source_items WHERE id = ?", (source,)).fetchone()
        assert (src["decision"], src["entry_id"]) == ("matched", existing)
    finally:
        conn.close()


def test_merge_target_must_exist_and_belong_to_the_user(authed, db_file):
    pending = seed_entry(db_file)
    foreign = seed_entry(db_file, user_id=2, status="confirmed")
    assert post(authed, f"/entries/{pending}/merge", target=foreign).status_code == 404
    assert post(authed, f"/entries/{pending}/merge", target="nope").status_code == 404
    assert post(authed, f"/entries/{pending}/merge", target=pending).status_code == 404
    assert status_of(db_file, pending) == "pending_review"


def test_other_users_cannot_touch_my_pending_items(authed, bob, db_file):
    entry_id = seed_entry(db_file)
    for action in ("confirm", "reject"):
        assert post(bob, f"/entries/{entry_id}/{action}").status_code == 404
    assert "Sample Cafe" not in bob.get("/review").text
    assert status_of(db_file, entry_id) == "pending_review"


def test_review_actions_need_csrf(authed, db_file):
    entry_id = seed_entry(db_file)
    assert authed.post(f"/entries/{entry_id}/confirm", data={}).status_code == 403
    assert status_of(db_file, entry_id) == "pending_review"


# ---- items that need details -------------------------------------------------------------


INCOMPLETE = {
    "is_financial_record": True, "direction": None, "occurred_on": None, "amount_minor": 12000,
    "counterparty": "Power Co", "description": "October electricity", "transaction_ref": "REF-777777", "needs_review": True, "reason": "No direction.",
}  # fmt: skip


def test_incomplete_mail_is_completed_by_the_owner(authed, db_file):
    source = seed_source(db_file, decision="pending", subject="Electricity bill", extraction=INCOMPLETE)
    assert "Electricity bill" in authed.get("/review").text
    form = authed.get(f"/inbox/{source}").text
    assert "120.00" in form and "Power Co" in form and "Income or expense was not detected" in form
    assert "October electricity" in form  # the description prefills the note

    token = csrf_from(form)
    bad = authed.post(f"/inbox/{source}/save", data={"csrf": token, "direction": "", "amount": "120", "occurred_on": TODAY.isoformat()})
    assert bad.status_code == 400
    ok = authed.post(
        f"/inbox/{source}/save",
        data={"csrf": token, "direction": "expense", "amount": "120.00", "occurred_on": TODAY.isoformat(), "counterparty": "Power Co"},
        follow_redirects=False,
    )
    assert ok.status_code == 303
    entry = rows(db_file)[0]
    assert entry["status"] == "confirmed" and entry["amount_minor"] == 12000
    assert entry["source_item_id"] == source and entry["txn_ref_raw"] == "REF-777777"
    conn = db.connect(db_file)
    try:
        assert conn.execute("SELECT decision FROM source_items WHERE id = ?", (source,)).fetchone()["decision"] == "saved"
    finally:
        conn.close()
    assert authed.get(f"/inbox/{source}").status_code == 404


def test_incomplete_mail_can_be_discarded(authed, db_file):
    source = seed_source(db_file, decision="pending", extraction=INCOMPLETE)
    token = csrf_from(authed.get(f"/inbox/{source}").text)
    assert authed.post(f"/inbox/{source}/discard", data={"csrf": token}, follow_redirects=False).status_code == 303
    assert rows(db_file) == []
    assert authed.get(f"/inbox/{source}").status_code == 404


def test_other_users_cannot_open_my_inbox_items(authed, bob, db_file):
    source = seed_source(db_file, decision="pending", extraction=INCOMPLETE)
    assert bob.get(f"/inbox/{source}").status_code == 404
    token = csrf_from(bob.get("/review").text)
    assert bob.post(f"/inbox/{source}/discard", data={"csrf": token}).status_code == 404


def test_pending_count_includes_items_needing_details(authed, db_file):
    seed_source(db_file, decision="pending", extraction=INCOMPLETE)
    seed_entry(db_file)
    assert "2 items waiting for your check" in authed.get("/").text


# ---- mail health banner ---------------------------------------------------------------------


def set_account(db_file, **fields):
    conn = db.connect(db_file)
    conn.execute("INSERT OR IGNORE INTO mail_accounts (id, user_id, address, created_at) VALUES (1, 1, 'a@example.com', 'x')")
    for key, value in fields.items():
        conn.execute(f"UPDATE mail_accounts SET {key} = ? WHERE id = 1", (value,))
    conn.commit()
    conn.close()


def test_mail_banner_reports_errors_and_stale_syncs(authed, db_file):
    set_account(db_file, last_error="login refused (wrong app password?)")
    assert "login refused" in authed.get("/").text
    stale = (datetime.now(timezone.utc) - timedelta(hours=5)).isoformat(timespec="seconds")
    set_account(db_file, last_error=None, last_success_at=stale)
    assert "last successful sync" in authed.get("/").text
    set_account(db_file, last_success_at=datetime.now(timezone.utc).isoformat(timespec="seconds"))
    assert "Mail sync problem" not in authed.get("/").text
    set_account(db_file, last_success_at=None)
    assert "not synced yet" in authed.get("/").text


def test_no_mail_banner_without_accounts(authed):
    assert "Mail sync problem" not in authed.get("/").text


def test_review_page_does_not_leak_other_users_accounts(bob, db_file):
    set_account(db_file, last_error="alice secret problem")
    assert "alice secret problem" not in bob.get("/").text


def test_today_import_is_used():
    assert isinstance(TODAY, date)


def test_confirm_all_skips_possible_duplicates_and_needs_csrf(authed, db_file):
    plain = seed_entry(db_file, counterparty="Plain")
    dup = seed_entry(db_file, counterparty="Dup", flag="possible_duplicate")
    token = csrf_from(authed.get("/").text)
    assert authed.post("/review/confirm-all", data={"csrf": "bad"}).status_code == 403
    assert authed.post("/review/confirm-all", data={"csrf": token}, follow_redirects=False).status_code == 303
    status = {r["id"]: r["status"] for r in rows(db_file)}
    assert status[plain] == "confirmed" and status[dup] == "pending_review"


def test_confirm_returns_only_to_a_local_path(authed, db_file):
    token = csrf_from(authed.get("/").text)
    first = seed_entry(db_file, counterparty="One")
    second = seed_entry(db_file, counterparty="Two")
    home = authed.post(f"/entries/{first}/confirm", data={"csrf": token, "next": "/entries?month=2026-11"}, follow_redirects=False)
    assert home.headers["location"] == "/entries?month=2026-11"
    evil = authed.post(f"/entries/{second}/confirm", data={"csrf": token, "next": "//evil.example"}, follow_redirects=False)
    assert evil.headers["location"] == "/review"


def test_entries_page_groups_by_day_and_filters_needs_review(authed, db_file):
    seed_entry(db_file, status="confirmed", counterparty="Done Shop")
    seed_entry(db_file, counterparty="Waiting Shop")
    page = authed.get("/entries").text
    assert "Done Shop" in page and "Waiting Shop" in page and "Today" in page
    only = authed.get("/entries?status=pending_review").text
    assert "Waiting Shop" in only and "Done Shop" not in only



def test_a_mail_receipt_joins_the_bank_entry_when_the_web_edit_is_saved_and_unlinks(authed, db_file):
    bank = seed_entry(db_file, status="confirmed", amount=60492, counterparty=None)
    source = seed_source(db_file)
    mail = seed_entry(db_file, amount=52000, counterparty="Riot Games", source_id=source)
    form = {"direction": "expense", "amount": "604.92", "occurred_on": TODAY.isoformat(), "counterparty": "", "category": "", "note": ""}

    edit = authed.get(f"/entries/{bank}/edit").text
    assert "Same payment" in edit and f'name="join" value="{mail}"' in edit
    assert status_of(db_file, mail) == "pending_review"  # opening the page changes nothing

    assert post(authed, f"/entries/{bank}/edit", join=mail, **form).status_code == 303
    assert status_of(db_file, mail) == "rejected"
    conn = db.connect(db_file)
    try:
        src = conn.execute("SELECT decision, entry_id FROM source_items WHERE id = ?", (source,)).fetchone()
        assert (src["decision"], src["entry_id"]) == ("matched", bank)
        assert conn.execute("SELECT counterparty FROM entries WHERE id = ?", (bank,)).fetchone()[0] is None
    finally:
        conn.close()
    assert f'name="unjoin" value="{mail}"' in authed.get(f"/entries/{bank}/edit").text

    assert post(authed, f"/entries/{bank}/edit", unjoin=mail, **form).status_code == 303
    assert status_of(db_file, mail) == "pending_review"
    conn = db.connect(db_file)
    try:
        src = conn.execute("SELECT decision, entry_id FROM source_items WHERE id = ?", (source,)).fetchone()
        assert (src["decision"], src["entry_id"]) == ("created", mail)
        assert conn.execute("SELECT COUNT(*) FROM entry_sources WHERE entry_id = ?", (bank,)).fetchone()[0] == 0
    finally:
        conn.close()
