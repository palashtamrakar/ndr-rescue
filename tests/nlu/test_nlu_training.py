"""The committed models are what the committed code and rows give."""

import gzip
import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from nlu.classifier import MODEL_DIR, load, pieces
from scripts.check_public import private_root

NEEDS_PRIVATE = "needs the local copies of the fetched files in extra_data/, which are not in the repo"


def run(*args) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, *map(str, args)], capture_output=True, text=True)


def test_pieces_stay_inside_words():
    assert pieces("Ab  cd") == [
        " a",
        "ab",
        "b ",
        " ab",
        "ab ",
        " ab ",
        " c",
        "cd",
        "d ",
        " cd",
        "cd ",
        " cd ",
    ]


def test_loader_refuses_a_changed_file(tmp_path: Path):
    data = json.loads(gzip.decompress((MODEL_DIR / "model.json.gz").read_bytes()))
    piece = next(iter(data["pieces"]))
    data["pieces"][piece][1] += 1
    changed = tmp_path / "model.json.gz"
    changed.write_bytes(gzip.compress(json.dumps(data).encode()))
    with pytest.raises(ValueError, match="fingerprint"):
        load(changed)


def test_language_model_rebuilds_from_the_repo_alone():
    done = run(MODEL_DIR / "train.py", "--check", "--language")
    assert done.returncode == 0, done.stdout + done.stderr


def test_model_rebuilds_with_the_fetched_rows(tmp_path: Path):
    root = private_root()
    if root is None:
        pytest.skip(NEEDS_PRIVATE)
    done = run(MODEL_DIR / "fetch_open.py", "--from", root / "extra_data", "--out", tmp_path)
    assert done.returncode == 0, done.stdout + done.stderr
    assert len((tmp_path / "rows.jsonl").read_text(encoding="utf8").splitlines()) == 477
    done = run(MODEL_DIR / "train.py", "--check", "--fetched", tmp_path / "rows.jsonl")
    assert done.returncode == 0, done.stdout + done.stderr
    assert "b8cb8af06d41528c" in done.stdout


def test_training_without_the_fetched_rows_says_what_to_do(tmp_path: Path):
    done = run(MODEL_DIR / "train.py", "--check", "--fetched", tmp_path / "none.jsonl")
    assert done.returncode != 0 and "fetch_open.py" in done.stderr


def test_fetch_refuses_a_file_that_is_not_the_pinned_one(tmp_path: Path):
    sources = json.loads((MODEL_DIR / "sources.json").read_text(encoding="utf8"))
    for source in sources.values():
        if source["kind"] == "fetch":
            path = tmp_path / source["local"]
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("not the file", encoding="utf8")
    done = run(MODEL_DIR / "fetch_open.py", "--from", tmp_path, "--out", tmp_path / "out")
    assert done.returncode != 0 and "not the pinned version" in done.stderr
    assert not (tmp_path / "out/rows.jsonl").exists()
    shutil.rmtree(tmp_path / "out")
