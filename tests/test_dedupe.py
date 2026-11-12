from datetime import date

import pytest

from app import db, dedupe, entries

D = date(2026, 11, 7)


@pytest.fixture
def conn(db_file):
    connection = db.connect(db_file)
    yield connection
    connection.close()


def add(conn, user_id=1, *, direction="expense", amount=24500, when=D, ref=None, estimated=False, status="confirmed"):
    entry_id = entries.add_entry(
        conn, user_id, direction=direction, amount_minor=amount, occurred_on=when,
        txn_ref_raw=ref, occurred_on_estimated=estimated, status=status,
    )  # fmt: skip
    conn.commit()
    return entry_id


def new(**overrides):
    base = dict(direction="expense", amount_minor=24500, occurred_on=D, date_estimated=False, txn_ref=None)
    base.update(overrides)
    return dedupe.Candidate(**base)


@pytest.mark.parametrize(
    "raw, expected",
    [
        ("0123-4567 8901", "012345678901"),
        ("ab12 cd34", "AB12CD34"),
        ("abc", None),  # too short
        ("x" * 41, None),  # too long
        (None, None),
        (12345, None),
        ("---", None),
    ],
)
def test_normalize_txn_ref(raw, expected):
    assert dedupe.normalize_txn_ref(raw) == expected


def test_no_candidates_creates(conn):
    verdict = dedupe.classify(conn, 1, new())
    assert verdict == dedupe.Verdict("create")


def test_same_date_amount_and_ref_is_a_duplicate(conn):
    entry_id = add(conn, ref="REF-12345")
    verdict = dedupe.classify(conn, 1, new(txn_ref="REF12345"))
    assert verdict.action == "duplicate" and verdict.entry_id == entry_id


def test_same_date_amount_different_ref_creates_with_flag(conn):
    add(conn, ref="REF-11111")
    verdict = dedupe.classify(conn, 1, new(txn_ref="REF22222"))
    assert verdict.action == "create" and verdict.possible_duplicate is True


def test_same_ref_but_one_day_apart_creates_with_flag(conn):
    add(conn, ref="REF-12345", when=date(2026, 11, 6))
    verdict = dedupe.classify(conn, 1, new(txn_ref="REF12345"))
    assert verdict.action == "create" and verdict.possible_duplicate is True


@pytest.mark.parametrize("existing_ref, new_ref", [(None, "REF12345"), ("REF-12345", None), (None, None)])
def test_a_missing_reference_goes_to_review(conn, existing_ref, new_ref):
    entry_id = add(conn, ref=existing_ref)
    verdict = dedupe.classify(conn, 1, new(txn_ref=new_ref))
    assert verdict.action == "review" and verdict.candidate_ids == [entry_id]


def test_an_estimated_date_goes_to_review(conn):
    add(conn, ref="REF-12345")
    assert dedupe.classify(conn, 1, new(txn_ref="REF12345", date_estimated=True)).action == "review"
    other = new(occurred_on=date(2026, 11, 8))
    assert dedupe.classify(conn, 1, other).action == "review"  # no ref, one day apart


def test_existing_estimated_date_goes_to_review(conn):
    add(conn, ref="REF-12345", estimated=True)
    assert dedupe.classify(conn, 1, new(txn_ref="REF12345")).action == "review"


def test_different_amount_direction_or_far_date_creates_cleanly(conn):
    add(conn, ref="REF-12345")
    for candidate in (
        new(amount_minor=24501),
        new(direction="income"),
        new(occurred_on=date(2026, 11, 9)),
        new(occurred_on=date(2026, 11, 5)),
    ):
        assert dedupe.classify(conn, 1, candidate) == dedupe.Verdict("create")


def test_rejected_entries_and_other_users_are_ignored(conn):
    add(conn, ref="REF-12345", status="rejected")
    add(conn, user_id=2, ref="REF-12345")
    assert dedupe.classify(conn, 1, new(txn_ref="REF12345")) == dedupe.Verdict("create")


def test_pending_entries_count_as_candidates(conn):
    entry_id = add(conn, ref="REF-12345", status="pending_review")
    verdict = dedupe.classify(conn, 1, new(txn_ref="REF12345"))
    assert verdict.action == "duplicate" and verdict.entry_id == entry_id


def test_duplicate_wins_over_review(conn):
    add(conn, ref=None)
    exact = add(conn, ref="REF-12345")
    verdict = dedupe.classify(conn, 1, new(txn_ref="REF12345"))
    assert verdict.action == "duplicate" and verdict.entry_id == exact


def from_source(conn, entry_id, domain, source_type="notification"):
    sid = f"s-{entry_id}-{domain}"
    conn.execute(
        "INSERT INTO source_items (id, user_id, source_type, external_id, sender_domain, received_at, created_at, prefilter_result, decision) "
        "VALUES (?, 1, ?, ?, ?, '2026-11-07T00:00:00+00:00', '2026-11-07T00:00:00+00:00', 'passed', 'created')",
        (sid, source_type, sid, domain),
    )
    entries.link_source(conn, entry_id, sid, "created")
    conn.commit()


def test_two_messages_of_the_same_source_are_never_copies(conn):
    first = add(conn, amount=2500, ref="KPLUS1111")
    from_source(conn, first, "line.kbank")
    other_kind = new(amount_minor=2500, txn_ref="KPLUS2222", kind="line.kbank")
    assert dedupe.classify(conn, 1, other_kind).possible_duplicate is False  # same source: a separate payment
    assert dedupe.classify(conn, 1, new(amount_minor=2500, txn_ref="KPLUS2222", kind="grab.com")).possible_duplicate is True


def test_same_source_check_between_two_entries_ignores_photos(conn):
    a, b = add(conn, amount=2500, ref="A1111"), add(conn, amount=2500, ref="B2222")
    from_source(conn, a, "line.kbank")
    from_source(conn, b, "line.kbank")
    assert dedupe.came_from_same_source(conn, a, b)
    c, d = add(conn, amount=900, ref="C3333"), add(conn, amount=900, ref="D4444")
    from_source(conn, c, "photo", "photo")
    from_source(conn, d, "photo", "photo")
    assert not dedupe.came_from_same_source(conn, c, d)  # the same slip can be photographed twice
