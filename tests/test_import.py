import json
import re
from datetime import date

from app import db, entries
from tests.conftest import csrf_from

CSV = (
    "Date,Description,Reference,Amount\n"
    "05/11/2026,Grab,REF-0001,-120.00\n"
    "06/11/2026,Cafe Amazon,REF-0002,-65.50\n"
    "07/11/2026,Salary,REF-0003,30000.00\n"
    "garbage,line,,\n"
)
MAPPING = {"has_header": "1", "date_col": "0", "description_col": "1", "ref_col": "2", "amount_col": "3"}


def rows(db_file, sql, args=()):
    conn = db.connect(db_file)
    try:
        return conn.execute(sql, args).fetchall()
    finally:
        conn.close()


def user_id(db_file, name="alice"):
    conn = db.connect(db_file)
    try:
        return db.get_user_by_name(conn, name)["id"]
    finally:
        conn.close()


def upload(client, content=CSV, filename="statement.csv"):
    page = client.get("/import")
    return client.post(
        "/import",
        data={"csrf": csrf_from(page.text)},
        files={"file": (filename, content.encode() if isinstance(content, str) else content)},
        follow_redirects=False,
    )


def batch_id_from(response):
    return re.search(r"/import/([0-9a-f]{32})", response.headers["location"]).group(1)


def run(client, batch, **overrides):
    page = client.get(f"/import/{batch}")
    data = {**MAPPING, "csrf": csrf_from(page.text), **overrides}
    return client.post(f"/import/{batch}/run", data=data, follow_redirects=False)


def do_import(client, content=CSV, **overrides):
    batch = batch_id_from(upload(client, content))
    response = run(client, batch, **overrides)
    assert response.status_code == 303, response.text
    return batch


def post_batch(client, batch, action):
    page = client.get(f"/import/{batch}/result")
    return client.post(f"/import/{batch}/{action}", data={"csrf": csrf_from(page.text)}, follow_redirects=False)


def test_full_flow_creates_pending_entries(authed, db_file):
    batch = do_import(authed)
    got = rows(db_file, "SELECT * FROM entries ORDER BY occurred_on")
    assert [(r["direction"], r["amount_minor"], r["counterparty"], r["txn_ref"], r["status"]) for r in got] == [
        ("expense", 12000, "Grab", "REF0001", "pending_review"),
        ("expense", 6550, "Cafe Amazon", "REF0002", "pending_review"),
        ("income", 3000000, "Salary", "REF0003", "pending_review"),
    ]
    assert all(r["import_batch_id"] == batch and r["dedupe_flag"] == "none" for r in got)
    result = authed.get(f"/import/{batch}/result").text
    assert "Added for review" in result and "garbage" not in result and "line 5: date not recognised" in result
    stored = rows(db_file, "SELECT rows_json, status FROM import_batches")[0]
    assert stored["rows_json"] is None and stored["status"] == "done"  # raw rows are dropped


def test_pending_rows_are_in_review_and_not_in_totals(authed):
    do_import(authed)
    assert "Grab" in authed.get("/review").text
    summary = re.search(r'<section class="summary".*?</section>', authed.get("/entries?month=2026-11").text, re.S).group(0)
    assert "30,000.00" not in summary and "120.00" not in summary


def test_confirm_clean_moves_rows_into_totals(authed, db_file):
    batch = do_import(authed)
    assert post_batch(authed, batch, "confirm").status_code == 303
    assert {r["status"] for r in rows(db_file, "SELECT status FROM entries")} == {"confirmed"}
    assert "30,000.00" in authed.get("/?month=2026-11").text


def test_same_file_cannot_be_imported_twice_until_undone(authed, db_file):
    batch = do_import(authed)
    again = upload(authed)
    assert again.status_code == 400 and "already imported" in again.text
    assert post_batch(authed, batch, "undo").status_code == 303
    assert {r["status"] for r in rows(db_file, "SELECT status FROM entries")} == {"rejected"}
    assert upload(authed).status_code == 303  # allowed again


def test_undo_keeps_confirmed_rows(authed, db_file):
    batch = do_import(authed)
    conn = db.connect(db_file)
    conn.execute("UPDATE entries SET status = 'confirmed' WHERE counterparty = 'Grab'")
    conn.commit()
    conn.close()
    post_batch(authed, batch, "undo")
    statuses = {r["counterparty"]: r["status"] for r in rows(db_file, "SELECT counterparty, status FROM entries")}
    assert statuses == {"Grab": "confirmed", "Cafe Amazon": "rejected", "Salary": "rejected"}


def test_exact_duplicate_by_reference_is_skipped(authed, db_file):
    conn = db.connect(db_file)
    entries.add_entry(conn, user_id(db_file), direction="expense", amount_minor=12000,
                      occurred_on=date(2026, 11, 5), txn_ref_raw="REF-0001")
    conn.commit()
    conn.close()
    batch = do_import(authed)
    result = json.loads(rows(db_file, "SELECT result_json FROM import_batches WHERE id = ?", (batch,))[0][0])
    assert result["created"] == 2 and result["duplicates"] == 1
    assert len(rows(db_file, "SELECT id FROM entries")) == 3


def test_similar_entry_without_reference_is_flagged(authed, db_file):
    conn = db.connect(db_file)
    entries.add_entry(conn, user_id(db_file), direction="expense", amount_minor=12000,
                      occurred_on=date(2026, 11, 5), counterparty="Grab", status="confirmed")
    conn.commit()
    conn.close()
    batch = do_import(authed)
    flagged = rows(db_file, "SELECT counterparty FROM entries WHERE dedupe_flag = 'possible_duplicate' AND import_batch_id = ?", (batch,))
    assert [r["counterparty"] for r in flagged] == ["Grab"]
    assert "Flagged similar" in authed.get(f"/import/{batch}/result").text
    # confirm only confirms the unflagged rows
    post_batch(authed, batch, "confirm")
    left = rows(db_file, "SELECT counterparty FROM entries WHERE status = 'pending_review'")
    assert [r["counterparty"] for r in left] == ["Grab"]


def test_bad_mapping_keeps_batch_open_and_creates_nothing(authed, db_file):
    batch = batch_id_from(upload(authed))
    assert run(authed, batch, date_col="").status_code == 400
    assert run(authed, batch, amount_col="99").status_code == 400
    assert run(authed, batch, date_col="1").status_code == 400  # a column with no dates: nothing readable
    assert rows(db_file, "SELECT COUNT(*) FROM entries")[0][0] == 0
    assert rows(db_file, "SELECT status FROM import_batches")[0]["status"] == "mapping"
    assert run(authed, batch).status_code == 303  # still possible afterwards


def test_upload_validation(authed):
    assert upload(authed, "x", "notes.pdf").status_code == 400
    assert upload(authed, "", "empty.csv").status_code == 400
    assert upload(authed, b"PK\x03\x04junk", "broken.xlsx").status_code == 400


def test_batches_are_private(authed, bob):
    batch = batch_id_from(upload(authed))
    assert bob.get(f"/import/{batch}").status_code == 404
    page = bob.get("/import")
    assert bob.post(f"/import/{batch}/run", data={**MAPPING, "csrf": csrf_from(page.text)}).status_code == 404
    assert bob.post(f"/import/{batch}/undo", data={"csrf": csrf_from(page.text)}).status_code == 404
    assert batch not in bob.get("/import").text


def test_import_requires_login_and_csrf(client, authed):
    anonymous = client.__class__(client.app)
    assert anonymous.get("/import", follow_redirects=False).status_code == 303
    response = authed.post("/import", files={"file": ("a.csv", b"a,b\n1,2")}, data={"csrf": "wrong"})
    assert response.status_code in (400, 403)


def test_preset_saves_and_loads(authed):
    batch = batch_id_from(upload(authed))
    run(authed, batch, preset_name="Savings")
    other = batch_id_from(upload(authed, CSV.replace("Grab", "Taxi"), "second.csv"))
    page = authed.get(f"/import/{other}")
    preset = re.search(r'<option value="(\d+)">Savings</option>', page.text).group(1)
    loaded = authed.get(f"/import/{other}?preset={preset}").text
    assert re.search(r'<option value="3" selected>', loaded)  # the amount column from the preset


def test_xlsx_upload_end_to_end(authed, db_file):
    import io
    from openpyxl import Workbook

    wb = Workbook()
    ws = wb.active
    ws.append(["Date", "Details", "Debit", "Credit"])
    ws.append([date(2026, 11, 5), "Lotus", 250.75, None])
    ws.append([date(2026, 11, 6), "Refund", None, 40])
    buffer = io.BytesIO()
    wb.save(buffer)
    batch = batch_id_from(upload(authed, buffer.getvalue(), "export.xlsx"))
    response = run(authed, batch, has_header="1", date_col="0", description_col="1", ref_col="",
                   amount_mode="split", amount_col="", debit_col="2", credit_col="3")
    assert response.status_code == 303
    got = rows(db_file, "SELECT direction, amount_minor, counterparty FROM entries ORDER BY occurred_on")
    assert [tuple(r) for r in got] == [("expense", 25075, "Lotus"), ("income", 4000, "Refund")]


def test_unmapped_uploads_expire(authed, db_file):
    batch = batch_id_from(upload(authed))
    conn = db.connect(db_file)
    conn.execute("UPDATE import_batches SET created_at = '2020-01-01T00:00:00+00:00'")
    conn.commit()
    conn.close()
    authed.get("/import")
    assert rows(db_file, "SELECT COUNT(*) FROM import_batches WHERE id = ?", (batch,))[0][0] == 0


# ---- PDF statements (K PLUS and TrueMoney) -----------------------------------------------------


def test_pdf_upload_passes_the_password_on_and_never_stores_it(authed, db_file, monkeypatch):
    from app import statement_pdf

    seen = {}

    def fake_read_pdf(data, password=""):
        seen["password"] = password
        return [
            statement_pdf.HEADERS,
            ["2026-11-05", "10:00", "Payment", "HOMEPRO", "120.00", "", "880.00", "KPLUS789020261105100000088000", ""],
            ["2026-11-05", "10:05", "Direct Debit", "TRUE MONEY CO.,LTD", "50.00", "", "830.00", "KPLUS789020261105100500083000",
             statement_pdf.OWN_TRANSFER],
            ["2026-11-06", "09:00", "Transfer Deposit", "SOMCHAI", "", "300.00", "1130.00", "KPLUS789020261106090000113000", ""],
        ]  # fmt: skip

    monkeypatch.setattr(statement_pdf, "read_pdf", fake_read_pdf)
    page = authed.get("/import")
    response = authed.post(
        "/import",
        data={"csrf": csrf_from(page.text), "password": "s3cret-pass"},
        files={"file": ("STM.pdf", b"%PDF-1.4 fake")},
        follow_redirects=False,
    )
    assert response.status_code == 303 and seen["password"] == "s3cret-pass"
    batch = batch_id_from(response)

    mapping_page = authed.get(f"/import/{batch}").text  # the fixed header is mapped without any help
    assert 'value="split"' in mapping_page
    result = authed.post(
        f"/import/{batch}/run",
        data={
            "csrf": csrf_from(mapping_page), "has_header": "1", "date_col": "0", "description_col": "3", "ref_col": "7",
            "amount_mode": "split", "debit_col": "4", "credit_col": "5",
        },
        follow_redirects=False,
    )  # fmt: skip
    assert result.status_code == 303
    got = rows(db_file, "SELECT direction, amount_minor, counterparty, own_transfer FROM entries ORDER BY occurred_on, occurred_time")
    assert [tuple(r) for r in got] == [
        ("expense", 12000, "HOMEPRO", 0), ("expense", 5000, "TRUE MONEY CO.,LTD", 1), ("income", 30000, "SOMCHAI", 0),
    ]  # the own transfer is kept but marked, so no total counts it
    stored = json.loads(rows(db_file, "SELECT result_json FROM import_batches")[0][0])
    assert stored["left_out"] == 1 and stored["skipped"] == 0
    assert "Own transfers (kept, not counted)" in authed.get(f"/import/{batch}/result").text
    everything = " ".join(str(tuple(r)) for t in ("import_batches", "entries") for r in rows(db_file, f"SELECT * FROM {t}"))
    assert "s3cret-pass" not in everything


def test_pdf_errors_are_shown_on_the_upload_page(authed):
    page = authed.get("/import")
    response = authed.post(
        "/import",
        data={"csrf": csrf_from(page.text)},
        files={"file": ("STM.pdf", b"%PDF-1.4 not really")},
    )
    assert response.status_code == 400 and "not a readable PDF" in response.text


# ---- refunds cancel out with the payment they reverse ------------------------------------------

REFUND = "refund of:Debit Card Spending"


def pdf_table(monkeypatch, *body):
    from app import statement_pdf

    monkeypatch.setattr(statement_pdf, "read_pdf", lambda data, password="": [statement_pdf.HEADERS, *body])


def pdf_row(day, kind, payee, out="", income="", ref="", flag=""):
    return [day, "10:00", kind, payee, out, income, "0.00", ref, flag]


def import_pdf(authed, monkeypatch, *body):
    pdf_table(monkeypatch, *body)
    page = authed.get("/import")
    up = authed.post("/import", data={"csrf": csrf_from(page.text)}, files={"file": ("s.pdf", b"%PDF-1.4 x")}, follow_redirects=False)
    batch = batch_id_from(up)
    mapping_page = authed.get(f"/import/{batch}").text
    form = {"csrf": csrf_from(mapping_page), "has_header": "1", "date_col": "0", "description_col": "3", "ref_col": "7",
            "amount_mode": "split", "debit_col": "4", "credit_col": "5"}  # fmt: skip
    assert authed.post(f"/import/{batch}/run", data=form, follow_redirects=False).status_code == 303
    return batch


def offsets(db_file):
    return {r["counterparty"] + r["direction"]: r["offset_with"] for r in rows(db_file, "SELECT * FROM entries")}


def test_a_refund_is_listed_and_cancels_out_with_its_payment(authed, db_file, monkeypatch):
    batch = import_pdf(
        authed, monkeypatch,
        pdf_row("2026-08-20", "Debit Card Spending", "Debit Card Spending (EDC/E-Commerce)", out="55.00", ref="REF-R1"),
        pdf_row("2026-08-20", "Error Correction", "Error Correction (EDC/E-Commerce)", income="55.00", ref="REF-R2", flag=REFUND),
        pdf_row("2026-08-21", "Payment", "HOMEPRO", out="70.00", ref="REF-R3"),
    )  # fmt: skip
    got = {r["direction"]: r for r in rows(db_file, "SELECT * FROM entries WHERE amount_minor = 5500")}
    assert got["income"]["offset_with"] == got["expense"]["id"] and got["expense"]["offset_with"] == got["income"]["id"]
    assert [r["offset_with"] for r in rows(db_file, "SELECT * FROM entries WHERE counterparty = 'HOMEPRO'")] == [None]
    result = json.loads(rows(db_file, "SELECT result_json FROM import_batches WHERE id = ?", (batch,))[0][0])
    assert result["offset"] == 1
    assert "Refunds matched to a payment" in authed.get(f"/import/{batch}/result").text
    assert post_batch(authed, batch, "confirm").status_code == 303
    month = authed.get("/entries?month=2026-08").text
    summary = re.search(r'<section class="summary".*?</section>', month, re.S).group(0)
    assert "55.00" not in summary and "70.00" in summary  # the pair is gone from the totals, the real payment stays
    assert month.count('title="A refund and the payment it reverses cancel out"') == 2  # but both rows are listed


def test_rejecting_the_payment_makes_the_refund_count_again(authed, db_file, monkeypatch):
    batch = import_pdf(
        authed, monkeypatch,
        pdf_row("2026-08-20", "Debit Card Spending", "Debit Card Spending (EDC)", out="55.00", ref="REF-R1"),
        pdf_row("2026-08-20", "Error Correction", "Error Correction (EDC)", income="55.00", ref="REF-R2", flag=REFUND),
    )  # fmt: skip
    post_batch(authed, batch, "confirm")
    conn = db.connect(db_file)
    conn.execute("UPDATE entries SET status = 'rejected' WHERE direction = 'expense'")
    conn.commit()
    conn.close()
    summary = re.search(r'<section class="summary".*?</section>', authed.get("/entries?month=2026-08").text, re.S).group(0)
    assert "55.00" in summary


def test_refunds_without_a_real_match_stay_plain_income(authed, db_file, monkeypatch):
    import_pdf(
        authed, monkeypatch,
        pdf_row("2026-06-01", "Debit Card Spending", "Debit Card Spending (EDC)", out="40.00", ref="REF-A1"),  # 60 days before
        pdf_row("2026-08-01", "Debit Card Spending", "Debit Card Spending (EDC)", out="41.00", ref="REF-A2"),  # other amount
        pdf_row("2026-08-01", "Payment", "Shop", out="42.00", ref="REF-A3"),  # not a card payment
        pdf_row("2026-08-01", "Debit Card Spending", "Debit Card Spending (EDC)", out="43.00", ref="REF-A4"),
        pdf_row("2026-08-02", "Error Correction", "Error Correction", income="40.00", ref="REF-B1", flag=REFUND),
        pdf_row("2026-08-02", "Error Correction", "Error Correction", income="42.00", ref="REF-B2", flag=REFUND),
        pdf_row("2026-08-02", "Error Correction", "Error Correction", income="44.00", ref="REF-B3", flag=REFUND),
        pdf_row("2026-08-02", "Error Correction", "Error Correction", income="43.00", ref="REF-B4", flag=REFUND),
        pdf_row("2026-08-03", "Error Correction", "Error Correction", income="43.00", ref="REF-B5", flag=REFUND),  # payment already used
    )  # fmt: skip
    matched = rows(db_file, "SELECT amount_minor, txn_ref FROM entries WHERE direction = 'income' AND offset_with IS NOT NULL")
    assert [(r["amount_minor"], r["txn_ref"]) for r in matched] == [(4300, "REFB4")]  # only the 43.00 refund found a card payment
    assert len(rows(db_file, "SELECT id FROM entries WHERE direction = 'income'")) == 5  # every refund is still listed


def test_same_amount_payments_in_one_import_are_not_flagged_as_similar(authed, db_file, monkeypatch):
    import_pdf(
        authed, monkeypatch,
        pdf_row("2026-08-23", "Debit Card Spending", "Coffee", out="29.00", ref="REF-C1"),
        pdf_row("2026-08-23", "Debit Card Spending", "Coffee", out="29.00", ref="REF-C2"),
        pdf_row("2026-08-24", "Debit Card Spending", "Coffee", out="29.00", ref="REF-C3"),
    )  # fmt: skip
    assert {r["dedupe_flag"] for r in rows(db_file, "SELECT dedupe_flag FROM entries")} == {"none"}


def test_a_similar_payment_from_another_source_is_still_flagged(authed, db_file, monkeypatch):
    conn = db.connect(db_file)
    entries.add_entry(conn, user_id(db_file), direction="expense", amount_minor=2900, occurred_on=date(2026, 8, 23),
                      counterparty="Coffee", txn_ref_raw="PHONE-NOTIF-1")  # fmt: skip
    conn.commit()
    conn.close()
    import_pdf(authed, monkeypatch, pdf_row("2026-08-23", "Debit Card Spending", "Coffee", out="29.00", ref="REF-C1"))
    flags = [r["dedupe_flag"] for r in rows(db_file, "SELECT dedupe_flag FROM entries WHERE import_batch_id IS NOT NULL")]
    assert flags == ["possible_duplicate"]


def test_a_refund_only_matches_payments_of_its_own_account(authed, db_file, monkeypatch):
    import_pdf(
        authed, monkeypatch,
        pdf_row("2026-08-20", "Debit Card Spending", "Debit Card Spending (EDC)", out="55.00", ref="KPLUS123420260820100000100000"),
        pdf_row("2026-08-21", "Debit Card Spending", "Debit Card Spending (EDC)", out="55.00", ref="KPLUS567820260821100000100000"),
        pdf_row("2026-08-22", "Error Correction", "Error Correction (EDC)", income="55.00", ref="KPLUS123420260822100000100000", flag=REFUND),
    )  # fmt: skip
    pair = rows(db_file, "SELECT a.txn_ref AS refund, b.txn_ref AS payment FROM entries a JOIN entries b ON b.id = a.offset_with WHERE a.direction = 'income'")
    assert [(r["refund"][:9], r["payment"][:9]) for r in pair] == [("KPLUS1234", "KPLUS1234")]  # not the newer 5678 payment
