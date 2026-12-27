"""scripts/check_public.py catches what must never be public. Everything planted here is invented."""

import gzip
import json
import subprocess
from pathlib import Path

import pytest

from scripts import check_public

# Put together at run time, so this file itself passes the check.
PHONE = "8" + "123-456" + "-7" + "09"
KEY = "tms" + "_" + "0a1b2c3d4e5f6a7b8c9d"


@pytest.fixture
def repo(tmp_path: Path, monkeypatch):
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    monkeypatch.setattr(check_public, "ROOT", tmp_path)
    monkeypatch.setenv("NDR_PRIVATE_DATA", str(tmp_path / "nowhere"))

    def add(path: str, content: str | bytes) -> None:
        file = tmp_path / path
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_bytes(content.encode() if isinstance(content, str) else content)
        subprocess.run(["git", "-C", str(tmp_path), "add", "-f", path], check=True)

    return add


def found(capsys, *args) -> tuple[int, str]:
    check_public.sys.argv = ["check_public.py", *args]
    return check_public.main(), capsys.readouterr().out


def test_a_clean_repo_passes_and_says_what_was_skipped(repo, capsys):
    repo("readme.md", "Call 98765 43210 or 9999999999. Pincode 560038. tms_write_and_tms_replies.")
    code, out = found(capsys)
    assert code == 0 and "skipped: the restricted-text check" in out


@pytest.mark.parametrize(
    "path, content, kind",
    [
        ("ml-model/reader/classifier.json.gz", "x", "banned file"),
        ("provided_data/pack/x.txt", "x", "banned file"),
        ("research_notes/note.md", "x", "banned file"),
        ("classifier/data/fetched/rows.jsonl", "{}", "banned file"),
        (".env", "A=1", "banned file"),
        ("data.xlsx", "x", "archives and binary"),
        ("other.json.gz", gzip.compress(b"{}"), "archives and binary"),
        ("a.py", f"PHONE = '{PHONE}'", "phone number"),
        ("a.py", f"phone = '+91 {PHONE}'", "phone number"),
        ("a.py", f"KEY = '{KEY}'", "courier key"),
        ("a.pem.txt", "-----BEGIN " + "PRIVATE KEY-----", "private key"),
        ("docs/.env.production", "A=1", "banned file"),
        ("keys/id_rsa", "x", "banned file"),
        ("backup.sql", "x", "banned file"),
        ("a.py", "t = 'ghp" + "_" + "a1" * 18 + "'", "access token"),
        ("a.sh", "AWS=AKI" + "A" + "B2" * 8, "access token"),
        ("a.md", "postgresql://desk:s3" + "cretpw@db.example.com/x", "database address"),
        ("a.sh", "OPS_PASSWORD" + "=mango-river-42", "value of a secret"),
        (".env.example", "OPS_PASSWORD=   # shared", None),
        ("classifier/sources.json", "{}", None),
    ],
)
def test_planted(repo, capsys, path, content, kind):
    repo(path, content)
    code, out = found(capsys)
    if kind is None:
        assert code == 0, out
    else:
        assert code == 1 and kind in out, out
        assert PHONE not in out and KEY not in out, "the finding itself must not be printed"


def test_a_deleted_secret_is_still_in_history(repo, capsys, tmp_path: Path):
    repo("a.py", f"KEY = '{KEY}'")
    git = ["git", "-C", str(tmp_path), "-c", "user.name=t", "-c", "user.email=t@t.invalid"]
    subprocess.run([*git, "commit", "-qm", "one"], check=True)
    repo("a.py", "KEY = None")
    subprocess.run([*git, "commit", "-qm", "two"], check=True)
    assert found(capsys)[0] == 0
    code, out = found(capsys, "--history")
    assert code == 1 and "in history: a.py:1: courier key" in out


def test_restricted_text_names_and_phones(repo, capsys, tmp_path: Path, monkeypatch):
    private = tmp_path / "private_copy"
    (private / "extra_data/prepared").mkdir(parents=True)
    (private / "provided_data").mkdir()
    secret = "an invented sentence that stands for a restricted message"
    (private / "extra_data/prepared/clean_swiggy.jsonl").write_text(json.dumps({"text": secret}) + "\n")
    person = {"customer": {"name": "Invented Person", "phone": PHONE}}
    (private / "provided_data/events.jsonl").write_text(json.dumps(person) + "\n")
    monkeypatch.setenv("NDR_PRIVATE_DATA", str(private))
    repo("notes.md", f"# Notes\nHe wrote: {secret.upper()}!\nby Invented  Person\n{PHONE}\n")
    repo("rows.jsonl", json.dumps({"text": "अ " + secret}) + "\n")
    code, out = found(capsys)
    assert code == 1
    assert "notes.md:2: restricted text" in out and "notes.md:3: a customer's name" in out
    assert "notes.md:4: a customer's phone number" in out and "rows.jsonl:1: restricted text" in out


def test_this_repo_passes(capsys):
    code, out = found(capsys)
    assert code == 0, out
