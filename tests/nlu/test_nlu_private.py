"""The pinned numbers that need files which may not be published. Run on the team's laptop before a release.

Skipped where the files are missing, as in CI. Set NDR_PRIVATE_DATA to the folder that holds extra_data/
if it is not found by itself.
"""

import nlu_scoring as score
import pytest

from nlu.classifier import MODEL_DIR
from nlu.reader import Reader
from scripts.check_public import private_root

ROOT = private_root()
pytestmark = pytest.mark.skipif(
    ROOT is None, reason="needs extra_data/ and provided_data/, which are never in the repo"
)
KNOWN = score.KNOWN["laptop_only"]


@pytest.fixture(scope="module")
def reader():
    return Reader()


def prepared(name: str) -> list[dict]:
    path = ROOT / f"extra_data/prepared/{name}.jsonl"
    if not path.exists():
        pytest.skip(f"{path.name} is not on this machine")
    return score.rows(path)


def sample_chats() -> list[dict]:
    found = sorted((ROOT / "provided_data").rglob("sample_conversations.jsonl"))
    if not found:
        pytest.skip("the organisers' sample_conversations.jsonl is not on this machine")
    return score.rows(found[0])


def every_set() -> list[list[dict]]:
    return [
        score.rows(MODEL_DIR / "data/ours/rows.jsonl"),
        score.replies_602(),
        prepared("labelled_train") + prepared("labelled_test"),
        prepared("tamil_train") + prepared("tamil_test"),
        [dict(r, act="off_topic") for r in prepared("results_sweep")],
    ]


def test_139_real_messages(reader):
    test = prepared("labelled_test")
    assert len(test) == 139
    assert score.labelled(reader.read, test) == KNOWN["real_139"]


def test_176_tamil_messages(reader):
    test = prepared("tamil_test")
    assert len(test) == 176
    assert score.labelled(reader.read, test) == KNOWN["tamil_176"]


def test_3026_off_topic_messages(reader):
    test = prepared("results_sweep")
    assert len(test) == 3026
    assert score.off_topic(reader.read, test) == KNOWN["off_topic_3026_wrongly_acted_on"]


@pytest.mark.parametrize("name, opener", [("chats", False), ("chats_with_opening_question", True)])
def test_organisers_279_chats(reader, name, opener):
    assert score.chats(reader.read, sample_chats(), with_opener=opener) == KNOWN[name]


def test_false_yes_and_real_yes(reader):
    assert score.yes_checks(reader.read, every_set()) == KNOWN["yes_checks_all"]


def test_no_stop_or_refusal_is_hidden_by_a_question(reader):
    found = score.stop_checks(reader.read, every_set()[:4])
    assert found["read_as_something_else"] == 0
    assert found == KNOWN["stop_checks_all"]
