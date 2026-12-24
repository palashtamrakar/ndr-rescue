"""The judge of the sample chats: it accepts right results and must notice wrong ones. All chats are invented."""

import copy

import pytest

from tools import replay


def chat(n: int, action: str, turns: list[str], reason: str = "CUSTOMER_NOT_REACHABLE", **gold) -> dict:
    return {"conversation_id": f"T{n}", "reason_code": reason, "language": "en", "brand": "Plum",
            "customer_turns": turns, "gold": {"action": action, **gold}}  # fmt: skip


HOME = {"line1": "Flat 12, Lotus Residency", "landmark": "water tank", "pincode": "411045"}
CHATS = [
    chat(1, "reattempt", ["please come tomorrow evening", "yes"], day_offset=1, slot="evening"),
    chat(2, "address_update", ["Flat 12, Lotus Residency, near water tank, 411045", "yes"], "ADDRESS_ISSUE", **HOME),
    chat(3, "opt_out", ["stop"]),
    chat(4, "no_reply", []),
    chat(5, "redirect", ["what is the weather today?"]),
]  # fmt: skip


@pytest.fixture(scope="module")
def right():
    return replay.run(CHATS)


def test_right_results_pass(right):
    score, text = right
    assert score.problems == [] and "| **All** | **5** | **5** |" in text and "Booked twice: 0" in text


def test_the_report_never_quotes_a_customer(right):
    assert not [t for c in CHATS for t in c["customer_turns"] if len(t) > 5 and t in right[1]]


def test_wrong_results_are_noticed():
    wrong = copy.deepcopy(CHATS)
    wrong[0]["gold"]["slot"] = "morning"
    wrong[1]["gold"]["pincode"] = "411046"
    wrong[2]["gold"]["action"] = "redirect"
    wrong[3]["customer_turns"] = [
        "tomorrow evening"
    ]  # nothing is written, but it answers in place of waiting
    wrong[3]["gold"] = {"action": "rto"}
    wrong[4]["gold"] = {"action": "prepaid"}
    score, _ = replay.run(wrong)
    assert {p.split(" ")[0] for p in score.problems} == {"T1", "T2", "T3", "T4", "T5"}


def test_lost_answers_do_not_change_the_result():
    score, text = replay.run(CHATS * 3, faults=True, seed=7)
    assert score.problems == [] and "Booked twice: 0" in text
