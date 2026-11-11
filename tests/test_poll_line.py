from scripts import poll_line
from tests.test_kbank import LINE_IN, LINE_OUT

# Chain: +500.00 -> 2,260.14, then -25.00 -> 2,235.14 (the real balance after LINE_IN, one payment later).
NEXT = LINE_OUT.replace("1,185.14", "2,235.14").replace("20:51", "20:55")


def test_payloads_are_posted_with_the_reference_as_key_and_the_transaction_time():
    bodies, warnings = poll_line.payloads(["not a movement", LINE_IN, NEXT])
    assert warnings == []
    assert [b["key"] for b in bodies] == ["KPLUS3456202612142037226014", "KPLUS3456202612142055223514"]
    assert bodies[0]["posted_at"].startswith("2026-12-14T20:37") and bodies[0]["package"] == "line.kbank"


def test_a_broken_balance_chain_warns_that_a_message_is_missing():
    _, warnings = poll_line.payloads([LINE_IN, LINE_OUT])  # 2,260.14 - 25.00 is not 1,185.14
    assert len(warnings) == 1 and "missing" in warnings[0]


def test_the_chain_is_checked_per_account_because_the_room_mixes_accounts():
    other_account = LINE_IN.replace("x3456-x", "x7777-x").replace("2,260.14", "9,999.00").replace("20:37", "20:40")
    _, warnings = poll_line.payloads([LINE_IN, other_account, NEXT])
    assert warnings == []
