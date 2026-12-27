"""The shape of the answer, the language rules, threads, and that the package needs no database."""

import subprocess
import sys
import threading
from pathlib import Path

import nlu_scoring as score
import pytest

import nlu
from core.types import ACTS, LANGS, Reading
from nlu.reader import Reader
from nlu.rules import base

SRC = Path(__file__).resolve().parents[2] / "src"


@pytest.fixture(scope="module")
def reader():
    return nlu.build(None)


def check_shape(out: dict) -> None:
    assert set(out) == set(Reading.__annotations__)
    assert out["status"] in ("ok", "unsure", "stop", "pause")
    assert set(out["acts"]) | set(out["maybe"]) <= set(ACTS)
    assert out["language"] in LANGS
    assert out["why"].replace("_", "").isalpha(), "why is a fixed code, never the customer's words"
    assert out["stop_hint"] or out["status"] not in ("stop", "pause")


def test_build_follows_the_protocol(reader):
    assert reader.model_version and reader.fingerprint == "b8cb8af06d41528c"
    for asked in score.QUESTIONS.values():
        for text in ("yes", "2", "tomorrow evening", "stop", "14 MG Road, near the school, 560038", ""):
            check_shape(reader.read(text, asked, "en"))


def test_answers_a_plain_request(reader):
    out = reader.read("kal shaam ko bhej dijiye", None, "hinglish")
    assert (out["status"], out["acts"], out["day"], out["slot"]) == (
        "ok",
        ["request_slot"],
        "TOMORROW",
        "evening",
    )
    found = {"rules_day", "rules_slot"}  # only when the rules saw one
    assert set(out["signals"]) == {"rules_act", "clf_act", "clf_conf", "clf_stop", "rules_version"} | found
    assert out["model_version"] == reader.model_version and out["language"] == "hinglish"


@pytest.mark.parametrize("asked", [None, {"kind": "address", "missing": ["pincode"]}])
def test_bare_yes_returns_confirm_so_the_app_must_guard_it(reader, asked):
    assert reader.read("haan", asked)["acts"] in (["confirm"], [])


@pytest.mark.parametrize(
    "text, chat, expected",
    [
        ("कल शाम को भेज दीजिए", "en", "hi"),
        ("நாளை காலை அனுப்புங்க", "en", "ta"),
        ("evening மாலை please", "en", "ta"),
        ("560038", "hi", "hi"),
        ("👍", "ta", "ta"),
        ("?!", "tanglish", "tanglish"),
        ("५६००३८ ।", "en", "en"),  # digits and a full stop say nothing about the language
        ("ok", "hinglish", "hinglish"),  # too short to switch
        ("kal shaam ko bhej dijiye", "en", "hinglish"),
        ("please deliver it tomorrow evening", "hi", "en"),
        ("naalaikku kaalai anuppunga sir", "en", "tanglish"),
    ],
)
def test_reply_language(reader, text, chat, expected):
    assert reader.read(text, None, chat)["language"] == expected


def test_import_needs_no_database_and_loads_nothing():
    code = (
        "import sys, nlu; assert 'nlu.reader' not in sys.modules; nlu.build(None); "
        "assert not {'psycopg', 'fastapi', 'core.db'} & set(sys.modules)"
    )
    subprocess.run([sys.executable, "-c", code], env={"PYTHONPATH": str(SRC)}, check=True)


def test_four_threads_get_the_same_answers(reader):
    texts = [r["text"] for r in score.replies_602()]
    asked = list(score.QUESTIONS.values())
    jobs = [(t, asked[i % len(asked)]) for i, t in enumerate(texts)]
    alone = [reader.read(t, a) for t, a in jobs]
    base._CACHE.clear()  # the rules remember words: let the threads fill that memory together
    found: list = [None] * 4

    def run(n: int) -> None:
        order = jobs if n % 2 else jobs[::-1]
        answers = [reader.read(t, a) for t, a in order]
        found[n] = answers if n % 2 else answers[::-1]

    threads = [threading.Thread(target=run, args=(n,)) for n in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert all(answers == alone for answers in found)


def test_a_second_reader_agrees(reader):
    other = Reader()
    for text in ("yes but morning", "cancel it, no wait, send tomorrow", "stop calling me"):
        assert other.read(text, score.CONFIRM) == reader.read(text, score.CONFIRM)
