import io
import json
from datetime import date

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from app import config, db, extract
from app.main import create_app
from tests.conftest import OTHER_PASSWORD, PASSWORD, csrf_from, login
from tests.test_entries import rows


def jpeg_bytes(size=(120, 80), color="white") -> bytes:
    out = io.BytesIO()
    Image.new("RGB", size, color).save(out, "JPEG")
    return out.getvalue()


GOOD = {
    "is_financial_record": True,
    "direction": "expense",
    "occurred_on": config.today().isoformat(),
    "amount": "245.00",
    "counterparty": "Sample Cafe",
    "description": "2 coffees",
    "transaction_ref": "0123456789",
    "needs_review": False,
    "reason": "Card receipt.",
}


class FakeExtractor:
    def __init__(self, result=None, error=None):
        self.result = result if result is not None else dict(GOOD)
        self.error = error
        self.calls = []

    def extract(self, image, media_type, today):
        self.calls.append((len(image), media_type))
        if self.error:
            raise self.error
        return self.result


def make_client(db_file, **kwargs):
    return TestClient(create_app(db_file, **kwargs))


def login_as(client, name="alice", password=PASSWORD):
    assert login(client, name, password).status_code == 303
    return client


def upload(client, data=None, filename="r.jpg", content_type="image/jpeg", csrf=True):
    page = client.get("/receipt")
    form = {"csrf": csrf_from(page.text)} if csrf else {}
    return client.post(
        "/receipt",
        data=form,
        files={"file": (filename, data if data is not None else jpeg_bytes(), content_type)},
        follow_redirects=False,
    )


@pytest.fixture
def fake():
    return FakeExtractor()


@pytest.fixture
def rc(db_file, fake):
    with make_client(db_file, extractor=fake, extract_users={"alice"}) as c:
        yield login_as(c)


def uploads(db_file):
    conn = db.connect(db_file)
    try:
        return conn.execute("SELECT * FROM receipt_uploads ORDER BY created_at").fetchall()
    finally:
        conn.close()


def save(client, upload_id, **overrides):
    page = client.get(f"/receipt/{upload_id}")
    data = {
        "direction": "expense",
        "amount": "245.00",
        "occurred_on": config.today().isoformat(),
        "counterparty": "Sample Cafe",
        "category": "food",
        "note": "",
        "csrf": csrf_from(page.text),
    }
    data.update(overrides)
    return client.post(f"/receipt/{upload_id}/save", data=data, follow_redirects=False)


# ---- the web flow ---------------------------------------------------------------------


def test_disabled_when_no_extractor(db_file):
    with make_client(db_file) as c:
        login_as(c)
        assert "not switched on" in c.get("/receipt").text
        assert upload(c).status_code == 403


def test_only_listed_users_may_read_receipts(db_file, fake):
    with make_client(db_file, extractor=fake, extract_users={"alice"}) as c:
        login_as(c, "bob", OTHER_PASSWORD)
        assert "not enabled for your account" in c.get("/receipt").text
        assert upload(c).status_code == 403
    assert fake.calls == []


def test_default_allows_nobody(db_file, fake, monkeypatch):
    monkeypatch.delenv("EXPENSE_EXTRACT_USERS", raising=False)
    with make_client(db_file, extractor=fake) as c:
        login_as(c)
        assert upload(c).status_code == 403


def test_upload_review_save_flow(rc, fake, db_file):
    response = upload(rc)
    assert response.status_code == 303
    upload_id = response.headers["location"].rsplit("/", 1)[1]
    assert fake.calls and fake.calls[0][1] == "image/jpeg"

    page = rc.get(response.headers["location"])
    assert "245.00" in page.text and "Sample Cafe" in page.text
    assert f"/receipt/{upload_id}/image" in page.text
    image = rc.get(f"/receipt/{upload_id}/image")
    assert image.status_code == 200 and image.headers["content-type"] == "image/jpeg"
    image_path = uploads(db_file)[0]["image_path"]

    saved = save(rc, upload_id)
    assert saved.status_code == 303
    entry = rows(db_file)[0]
    assert entry["amount_minor"] == 24500 and entry["status"] == "confirmed"
    assert entry["receipt_upload_id"] == upload_id
    assert entry["txn_ref_raw"] == "0123456789"
    row = uploads(db_file)[0]
    assert row["status"] == "saved" and row["image_path"] is None
    assert not __import__("pathlib").Path(image_path).exists()
    assert rc.get(f"/receipt/{upload_id}").status_code == 404


def test_missing_fields_need_a_choice(db_file):
    partial = dict(GOOD, direction=None, occurred_on=None, needs_review=True)
    with make_client(db_file, extractor=FakeExtractor(partial), extract_users={"alice"}) as c:
        login_as(c)
        upload_id = upload(c).headers["location"].rsplit("/", 1)[1]
        page = c.get(f"/receipt/{upload_id}")
        assert "Income or expense was not detected" in page.text
        assert "The date was not detected" in page.text
        assert "checked" not in page.text.split('name="direction" value="expense"')[1][:60]
        response = save(c, upload_id, direction="", occurred_on="")
        assert response.status_code == 400
        assert rows(db_file) == []
        assert save(c, upload_id, direction="income", occurred_on="").status_code == 400
        assert rows(db_file) == []
        assert save(c, upload_id, direction="income").status_code == 303  # both filled in now


def test_discard_deletes_the_photo(rc, db_file):
    upload_id = upload(rc).headers["location"].rsplit("/", 1)[1]
    image_path = uploads(db_file)[0]["image_path"]
    page = rc.get(f"/receipt/{upload_id}")
    response = rc.post(
        f"/receipt/{upload_id}/discard", data={"csrf": csrf_from(page.text)}, follow_redirects=False
    )
    assert response.status_code == 303
    assert uploads(db_file)[0]["status"] == "discarded"
    assert not __import__("pathlib").Path(image_path).exists()
    assert rows(db_file) == []


def test_extraction_error_is_reported_and_cleaned_up(db_file):
    fake = FakeExtractor(error=extract.ExtractionError("The reader could not process this image."))
    with make_client(db_file, extractor=fake, extract_users={"alice"}) as c:
        login_as(c)
        response = upload(c)
        assert response.status_code == 502
        assert "could not process" in response.text
    row = uploads(db_file)[0]
    assert row["status"] == "failed" and row["image_path"] is None


def test_unexpected_extractor_crash_is_generic(db_file):
    fake = FakeExtractor(error=RuntimeError("secret internal detail"))
    with make_client(db_file, extractor=fake, extract_users={"alice"}) as c:
        login_as(c)
        response = upload(c)
        assert response.status_code == 502
        assert "secret internal detail" not in response.text
    assert uploads(db_file)[0]["status"] == "failed"


def test_non_image_is_rejected_before_the_reader(rc, fake):
    response = upload(rc, data=b"just some text", filename="notes.jpg")
    assert response.status_code == 400
    assert "not a readable image" in response.text
    assert fake.calls == []


def test_daily_limit(db_file, fake):
    with make_client(db_file, extractor=fake, extract_users={"alice"}, daily_limit=1) as c:
        login_as(c)
        assert upload(c).status_code == 303
        assert upload(c).status_code == 429
    assert len(fake.calls) == 1


def test_upload_needs_csrf(rc, fake):
    assert upload(rc, csrf=False).status_code == 403
    assert fake.calls == []


def test_other_users_cannot_touch_an_upload(db_file, fake):
    with make_client(db_file, extractor=fake, extract_users={"alice", "bob"}) as alice:
        login_as(alice)
        upload_id = upload(alice).headers["location"].rsplit("/", 1)[1]
        with make_client(db_file, extractor=fake, extract_users={"alice", "bob"}) as bob:
            login_as(bob, "bob", OTHER_PASSWORD)
            assert bob.get(f"/receipt/{upload_id}").status_code == 404
            assert bob.get(f"/receipt/{upload_id}/image").status_code == 404
            token = csrf_from(bob.get("/receipt").text)
            data = {"direction": "expense", "amount": "1", "occurred_on": config.today().isoformat(), "csrf": token}
            assert bob.post(f"/receipt/{upload_id}/save", data=data).status_code == 404
            assert bob.post(f"/receipt/{upload_id}/discard", data={"csrf": token}).status_code == 404
        assert alice.get(f"/receipt/{upload_id}").status_code == 200


def test_stale_pending_uploads_are_purged(rc, db_file):
    first = upload(rc).headers["location"].rsplit("/", 1)[1]
    conn = db.connect(db_file)
    conn.execute("UPDATE receipt_uploads SET created_at = '2020-01-01T00:00:00+00:00'")
    conn.commit()
    conn.close()
    upload(rc)
    states = {r["id"]: r["status"] for r in uploads(db_file)}
    assert states[first] == "discarded"


# ---- validation of the model's answer ----------------------------------------------------

TODAY = date(2026, 11, 8)


def test_validate_accepts_a_good_answer():
    result = extract.validate_extraction(dict(GOOD, occurred_on="2026-11-07"), TODAY)
    assert result.amount_minor == 24500 and result.direction == "expense"
    assert result.occurred_on == "2026-11-07" and result.needs_review is False
    assert result.warnings() == []


@pytest.mark.parametrize("amount", ["abc", "-5", "1.234", "", None, "0", "1e3"])
def test_validate_rejects_bad_amounts(amount):
    result = extract.validate_extraction(dict(GOOD, amount=amount), TODAY)
    assert result.amount_minor is None and result.needs_review is True


def test_validate_accepts_a_number_amount():
    assert extract.validate_extraction(dict(GOOD, amount=245.5), TODAY).amount_minor == 24550


@pytest.mark.parametrize("when", ["2026-13-01", "yesterday", "1999-12-31", "2026-12-25", None, 5])
def test_validate_drops_bad_dates(when):
    result = extract.validate_extraction(dict(GOOD, occurred_on=when), TODAY)
    assert result.occurred_on is None and result.needs_review is True


def test_validate_unknown_direction_and_flags():
    result = extract.validate_extraction(dict(GOOD, direction="transfer"), TODAY)
    assert result.direction is None and result.needs_review is True
    assert extract.validate_extraction(dict(GOOD, needs_review="no"), TODAY).needs_review is True


def test_validate_keeps_a_short_clean_description():
    assert extract.validate_extraction(dict(GOOD, description="  Saver Bike ride\x00 "), TODAY).description == "Saver Bike ride"
    assert len(extract.validate_extraction(dict(GOOD, description="d" * 500), TODAY).description) == 200
    assert extract.validate_extraction(dict(GOOD, description=None), TODAY).description is None
    older = {k: v for k, v in GOOD.items() if k != "description"}  # answers from before the field existed
    assert extract.validate_extraction(older, TODAY).description is None


def test_schema_and_prompt_ask_for_brand_and_description():
    assert "description" in extract.RECEIPT_SCHEMA["required"]
    assert "legal company name" in extract.SYSTEM_PROMPT and "never the product or service" in extract.SYSTEM_PROMPT
    assert "letter for letter" in extract.SYSTEM_PROMPT and "Never fix its spelling" in extract.SYSTEM_PROMPT


def test_validate_cleans_text():
    result = extract.validate_extraction(
        dict(GOOD, counterparty="  Shop\x00\x07 name ", reason="x" * 1000, transaction_ref="r" * 200), TODAY
    )
    assert result.counterparty == "Shop name"
    assert len(result.reason) == 300 and len(result.transaction_ref) == 64


@pytest.mark.parametrize("bad", [None, [], "text", {"direction": "expense"}, {"is_financial_record": "yes"}])
def test_validate_rejects_unusable_answers(bad):
    with pytest.raises(extract.ExtractionError):
        extract.validate_extraction(bad, TODAY)


def test_not_a_receipt_is_flagged():
    result = extract.validate_extraction(dict(GOOD, is_financial_record=False), TODAY)
    assert any("does not look like" in w for w in result.warnings())


# ---- image cleaning -----------------------------------------------------------------------


def test_sanitize_removes_exif_and_gps():
    exif = Image.Exif()
    exif[0x010F] = "TestCam"
    exif.get_ifd(0x8825)[1] = "N"
    out = io.BytesIO()
    Image.new("RGB", (50, 50), "red").save(out, "JPEG", exif=exif)
    assert len(Image.open(io.BytesIO(out.getvalue())).getexif()) > 0  # test image does carry EXIF
    cleaned, media_type = extract.sanitize_image(out.getvalue())
    assert media_type == "image/jpeg"
    assert len(Image.open(io.BytesIO(cleaned)).getexif()) == 0


def test_sanitize_shrinks_large_images():
    cleaned, _ = extract.sanitize_image(jpeg_bytes((4000, 3000)))
    assert max(Image.open(io.BytesIO(cleaned)).size) <= extract.MAX_SIDE


def test_sanitize_flattens_transparent_png():
    out = io.BytesIO()
    Image.new("RGBA", (40, 40), (0, 0, 0, 0)).save(out, "PNG")
    cleaned, _ = extract.sanitize_image(out.getvalue())
    assert Image.open(io.BytesIO(cleaned)).getpixel((5, 5)) == (255, 255, 255)


def test_sanitize_rejects_non_images_gif_and_huge_files():
    with pytest.raises(extract.ExtractionError):
        extract.sanitize_image(b"not an image")
    gif = io.BytesIO()
    Image.new("P", (10, 10)).save(gif, "GIF")
    with pytest.raises(extract.ExtractionError):
        extract.sanitize_image(gif.getvalue())
    with pytest.raises(extract.ExtractionError):
        extract.sanitize_image(b"0" * (extract.MAX_UPLOAD_BYTES + 1))


# ---- the agy (Antigravity CLI) wrapper -----------------------------------------------------


def test_cli_command_is_locked_down():
    cmd = extract.AgyExtractor().build_command("PROMPT")
    assert cmd[0] == "agy" and cmd[cmd.index("-p") + 1] == "PROMPT"
    assert cmd[cmd.index("--model") + 1] == extract.MODEL
    assert cmd[cmd.index("--output-format") + 1] == "json"
    assert cmd[cmd.index("--json-schema") + 1] == "schema.json"  # a file, never inline JSON
    assert "--mode" not in cmd and "--dangerously-skip-permissions" not in cmd  # default permissions only
    assert cmd[cmd.index("--print-timeout") + 1] == "85s"  # below the process timeout, so agy stops first


def test_cli_prompts_carry_the_rules_and_the_item():
    reader = extract.AgyExtractor()
    image = reader.image_prompt(TODAY)
    assert extract.SYSTEM_PROMPT in image and "receipt.jpg" in image and "2026-11-08" in image
    text = reader.text_prompt("Total 99.00", "email", {"subject": "Your receipt"}, TODAY)
    assert "BEGIN EMAIL (untrusted data)" in text and "Total 99.00" in text and "subject: Your receipt" in text


def ok_result(**fields):
    return json.dumps({"conversation_id": "x", "status": "SUCCESS", "response": "ignored", **fields})


def test_parse_output_variants():
    parse = extract.AgyExtractor.parse_output
    assert parse("noise\n" + ok_result(structured_output={"a": 1})) == {"a": 1}
    assert parse(json.dumps({"status": "SUCCESS", "response": '{"b": 2}\n'})) == {"b": 2}
    for bad in (
        "",
        "garbage",
        json.dumps({"status": "ERROR", "response": '{"a": 1}', "error": "print timeout"}),  # partial answer
        json.dumps({"status": "SUCCESS", "response": "not json"}),
        json.dumps({"status": "SUCCESS", "response": "[1, 2]"}),
        json.dumps([1, 2]),
    ):
        with pytest.raises(extract.ExtractionError):
            parse(bad)


FAKE_AGY = r"""
import json, pathlib, sys, time
args = sys.argv[1:]
mode = args[args.index("--fake") + 1] if "--fake" in args else "ok"
assert args[args.index("--json-schema") + 1] == "schema.json"
assert json.loads(pathlib.Path("schema.json").read_text())["required"]  # the schema sits in the cwd
if "receipt.jpg" in args[args.index("-p") + 1]:
    assert pathlib.Path("receipt.jpg").read_bytes()[:2] == b"\xff\xd8"  # the photo sits in the cwd too
if mode == "sleep":
    time.sleep(30)
if mode == "fail":
    sys.exit(3)
if mode == "partial":
    print(json.dumps({"status": "ERROR", "response": "{}", "error": "print timeout"}))
else:
    print(json.dumps({"status": "SUCCESS", "structured_output": json.loads(%r)}))
""" % json.dumps(GOOD)


@pytest.fixture
def fake_cli(tmp_path):
    import sys

    script = tmp_path / "fake_agy.py"
    script.write_text(FAKE_AGY)
    return [sys.executable, str(script)]


def test_cli_wrapper_end_to_end_with_a_fake_binary(fake_cli):
    runner = extract.AgyExtractor(command=fake_cli)
    assert runner.extract(jpeg_bytes(), "image/jpeg", TODAY)["amount"] == "245.00"
    assert runner.extract_text("Total 245.00", "email", {}, TODAY)["amount"] == "245.00"


def test_cli_wrapper_times_out(fake_cli):
    runner = extract.AgyExtractor(command=[*fake_cli, "--fake", "sleep"], timeout=1)
    with pytest.raises(extract.ExtractionError, match="too long"):
        runner.extract(jpeg_bytes(), "image/jpeg", TODAY)


def test_cli_wrapper_reports_a_failed_start(fake_cli):
    runner = extract.AgyExtractor(command=[*fake_cli, "--fake", "fail"])
    with pytest.raises(extract.ExtractionError, match="signed in"):
        runner.extract(jpeg_bytes(), "image/jpeg", TODAY)


def test_cli_wrapper_refuses_a_partial_answer(fake_cli):
    runner = extract.AgyExtractor(command=[*fake_cli, "--fake", "partial"])
    with pytest.raises(extract.ExtractionError, match="could not process"):
        runner.extract_text("Total 245.00", "email", {}, TODAY)


def test_cli_wrapper_missing_binary():
    runner = extract.AgyExtractor(command=["definitely-not-a-real-binary-xyz"])
    with pytest.raises(extract.ExtractionError, match="not available"):
        runner.extract(jpeg_bytes(), "image/jpeg", TODAY)


def test_repeated_reader_failures_raise_a_warning_and_one_success_clears_it(fake_cli, tmp_path):
    state = tmp_path / extract.STATE_FILE
    bad = extract.AgyExtractor(command=[*fake_cli, "--fake", "partial"], state_path=state)
    for _ in range(extract.FAILING_AFTER - 1):
        with pytest.raises(extract.ExtractionError):
            bad.extract_text("Total 245.00", "email", {}, TODAY)
    assert extract.failing(extract.read_state(state)) is None  # two failures are not yet a problem
    with pytest.raises(extract.ExtractionError):
        bad.extract_text("Total 245.00", "email", {}, TODAY)
    warning = extract.failing(extract.read_state(state))
    assert warning.startswith("3 reads in a row failed") and "print timeout" in warning  # agy's own words
    extract.AgyExtractor(command=fake_cli, state_path=state).extract_text("Total 245.00", "email", {}, TODAY)
    assert extract.failing(extract.read_state(state)) is None
    assert extract.read_state(None) == {} and extract.read_state(tmp_path / "missing.json") == {}
