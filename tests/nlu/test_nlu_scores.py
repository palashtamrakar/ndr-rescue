"""The pinned numbers that need only files in the repo (final approach.md, section 10). CI runs these.

Each test asks for the exact count, not "at least": the reader has no randomness, so any difference means
its behaviour changed, and even a better score should be a deliberate edit.
"""

import csv
import json
from collections import Counter

import nlu_scoring as score
import pytest

from nlu.classifier import MODEL_DIR
from nlu.reader import Reader

KNOWN = score.KNOWN


@pytest.fixture(scope="module")
def reader():
    return Reader()


def test_model_is_the_expected_one(reader):
    assert reader.model_version == KNOWN["model_version"]
    assert reader.fingerprint == KNOWN["fingerprint"] == "b8cb8af06d41528c"
    assert reader.language.model.fingerprint == KNOWN["language_fingerprint"]
    assert len(reader.model.acts) == 12 and "unclear" not in reader.model.acts


def test_cutoffs_come_from_the_model_file(reader):
    assert reader.model.cutoffs == KNOWN["cutoffs"]
    used = (reader.sure, reader.over, reader.stop_hint, reader.yes_sure, reader.stop_in_address)
    assert used == (0.8, 0.98, 0.1, 0.9, 0.5)


def test_mix_holds_the_stated_rows_and_no_text():
    with open(MODEL_DIR / "mix.csv", encoding="utf8", newline="") as f:
        lines = list(csv.DictReader(f))
    assert set(lines[0]) == {"source", "row", "act"}
    n = Counter(line["source"] for line in lines)
    assert n == {"ours": 4028, "everyday": 137, "grocery": 40, "hint3": 611, "youtube": 150, "tanglish": 150}
    assert len(lines) == 5116


def test_602_delivery_replies(reader):
    assert score.labelled(reader.read, score.replies_602()) == KNOWN["replies_602"]


def test_no_stop_is_acted_on_as_something_else(reader):  # never relax this one
    found = score.labelled(reader.read, score.replies_602())["stops"]
    assert found["acted_on_as_something_else"] == 0
    assert found["opted_out"] + found["paused"] + found["asked_again"] == 108


@pytest.mark.parametrize("part", ["dev", "test", "fresh", "landmark"])
def test_case_sets(reader, part):
    assert score.cases(reader.read, part) == KNOWN["cases"][part]


def test_hint3_gaming_messages(reader):
    test = score.rows(score.HERE / "hint3_offtopic/powerplay11.jsonl")
    assert len(test) == 922
    assert score.off_topic(reader.read, test) == KNOWN["hint3_gaming_922_wrongly_acted_on"]


def _public_sets():
    return [score.rows(MODEL_DIR / "data/ours/rows.jsonl"), score.replies_602()]


def test_yes_checks_on_our_own_rows(reader):
    assert score.yes_checks(reader.read, _public_sets()) == KNOWN["yes_checks_public"]


def test_stops_and_refusals_after_every_kind_of_question(reader):
    found = score.stop_checks(reader.read, _public_sets())
    assert found["read_as_something_else"] == 0
    assert found["refusals_read_as_booking"] == 0
    assert found == KNOWN["stop_checks_public"]


def test_reply_language_on_the_602(reader):
    test = score.replies_602()
    right = sum(reader.language.guess(r["text"])[0] == r["lang"] for r in test)
    assert right == 600, f"{right / len(test):.1%}"  # 99.7%
    # In a chat already in the customer's language, no reply switches it away.
    assert all(reader.read(r["text"], None, r["lang"])["language"] == r["lang"] for r in test)


def test_known_scores_file_is_plain_json():
    assert json.loads((score.HERE / "known_scores.json").read_text(encoding="utf8")) == KNOWN
