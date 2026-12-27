"""Fails if git tracks something that must never be public (docs/reader.md).

python scripts/check_public.py             what git tracks now, staged changes included
python scripts/check_public.py --history   every file of every commit as well

Looks for banned files, phone numbers, keys, tokens and passwords, changed training data and restricted text.
The restricted text is only on the team's laptop: where it is missing, that one check says so and is skipped.
Point NDR_PRIVATE_DATA at the folder that holds extra_data/ if it is not found by itself.

Only the file, the line and the kind of problem are printed, never the text itself.
"""

import argparse
import csv
import gzip
import hashlib
import json
import os
import re
import subprocess
import sys
import unicodedata
from fnmatch import fnmatch
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

BANNED_PATHS = [
    "*classifier.json.gz", "*provided_data/*", "*extra_data/*", "*research_notes/*", "*ml-model/*",
    "*real_message_check*", "classifier/data/fetched/*", "*ndr_events*.jsonl", "*sample_conversations*.jsonl",
    ".env", "*/.env", ".env.*", "*/.env.*", "*.env.local", "*.pem", "*.key", "*.p12", "*id_rsa*", "*id_ed25519*",
    "*tms_key*.json", "private/*", "*/private/*", "*.sql.gz", "*backup*.sql", "*dump*.sql", "*.dump",
]  # fmt: skip
ARCHIVES = (
    ".gz",
    ".zip",
    ".xz",
    ".bz2",
    ".tar",
    ".7z",
    ".xlsx",
    ".xls",
    ".parquet",
    ".pkl",
    ".sqlite",
    ".db",
)
MODELS = ("classifier/model.json.gz", "classifier/language.json.gz")

PHONE = re.compile(r"(?<![0-9A-Za-z_])(?:\+?91[ \-]?)?([6-9](?:[ \-]?\d){9})(?![0-9A-Za-z_])")
MADE_UP = {"9876543210", "9123456789"}  # plus any number with six equal digits in a row
KEYS = {
    "courier key": re.compile(r"\btms_(?=[A-Za-z0-9\-]*\d)[A-Za-z0-9\-]{16,}"),
    "API key": re.compile(r"\bsk-(?:ant-)?[A-Za-z0-9_\-]{24,}"),
    "private key": re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
    "access token": re.compile(
        r"\b(?:gh[pousr]_[A-Za-z0-9]{30,}|github_pat_\w{30,}|A[KS]IA[0-9A-Z]{16}|rnd_[A-Za-z0-9]{20,}"
        r"|xox[abprs]-[A-Za-z0-9-]{12,}|AIza[\w-]{30,})"
    ),
    "database address with a password": re.compile(
        r"postgres(?:ql)?://[^:/@\s\"']+:[^@\s\"'<{$]{4,}@(?!localhost\b|127\.0\.0\.1\b)"
    ),
    "value of a secret setting": re.compile(
        r"\b(?:APP_SECRET|ID_SECRET|HOOK_SECRET|OPS_PASSWORD|MANAGER_PASSWORD|TMS_API_KEY)\s*=\s*[\"']?"
        r"(?=[^\s\"'#]*[0-9])(?![^\s\"'#]*(?:test|lab|demo|fake|try|example))[^\s\"'#$<{(\[]{8,}"
    ),
}
ALLOWED = {".env.example"}  # a banned pattern fits it, but it holds no values
# A shorter match is a common phrase that anyone might write.
MIN_LETTERS = 22


def private_root() -> Path | None:
    """The folder with extra_data/ and provided_data/, which are never in the repo."""
    env = os.environ.get("NDR_PRIVATE_DATA")
    candidates = [Path(env)] if env else list(ROOT.parents)
    return next((p for p in candidates if (p / "extra_data/prepared").is_dir()), None)


def key(text: str) -> str:
    """Lower case letters, vowel signs and digits, one space between words."""
    t = unicodedata.normalize("NFKC", text).lower()
    return " ".join("".join(c if unicodedata.category(c)[0] in "LMN" else " " for c in t).split())


def jsonl(path: Path) -> list[dict]:
    if not path.exists():
        return []
    with open(path, encoding="utf8") as f:
        return [json.loads(line) for line in f if line.strip()]


def restricted(root: Path) -> tuple[dict[str, list[str]], set[str], set[str], str]:
    """-> (phrases by their first letters, customer phone numbers, customer names, public text)"""
    prepared, pack = root / "extra_data/prepared", root / "provided_data"
    texts: list[str] = []
    for name in ("clean_swiggy", "clean_comumdr", "clean_support", "labelled_train", "labelled_test"):
        texts += [r["text"] for r in jsonl(prepared / f"{name}.jsonl")]
    for name in ("tamil_train", "tamil_test"):
        texts += [r["text"] for r in jsonl(prepared / f"{name}.jsonl") if r["src"] == "codemix_dstc2"]
    # A short, everyday phrase that the public HINT3 files also hold is not restricted.
    public: list[str] = []
    for path in (root / "extra_data/english/hint3").glob("*.csv"):
        with open(path, encoding="utf8", newline="") as f:
            public.extend(key(r["sentence"]) for r in csv.DictReader(f))
    # The organisers' pack is banned as files. Its short messages are not in this list: many of our own
    # AI-written rows say the same things. Its names and phone numbers are looked for.
    phones: set[str] = set()
    names: set[str] = set()
    for path in pack.rglob("*.jsonl"):
        for row in jsonl(path):
            for found in walk(row):
                phones.update(re.sub(r"\D", "", m[1]) for m in PHONE.finditer(found))
            for name in full_names(row):
                names.add(key(name))
    index: dict[str, list[str]] = {}
    for t in texts:
        k = key(t)
        if len(k) >= MIN_LETTERS:
            index.setdefault(k[:MIN_LETTERS], []).append(k)
    return index, phones, names, "\n".join(public)


def full_names(value):
    """Customer names of two words or more, wherever they sit in a record."""
    if isinstance(value, dict):
        for field, v in value.items():
            person = field in ("customer_name", "consignee_name") or field == "customer"
            name = v.get("name") if person and isinstance(v, dict) else v if person else None
            if isinstance(name, str) and len(name.split()) > 1:
                yield name
            yield from full_names(v)
    elif isinstance(value, list):
        for v in value:
            yield from full_names(v)


def walk(value):
    """Every string inside parsed JSON."""
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for v in value.values():
            yield from walk(v)
    elif isinstance(value, list):
        for v in value:
            yield from walk(v)


def lines_of(path: str, blob: bytes):
    """-> (line number, text). JSON is also read value by value, so escaped letters are not missed."""
    text = blob.decode("utf8", errors="replace")
    yield from enumerate(text.splitlines(), 1)
    if path.endswith(".jsonl"):
        for n, line in enumerate(text.splitlines(), 1):
            if "\\u" in line:
                yield from ((n, s) for s in walk(json.loads(line)))
    elif path.endswith(".json") and "\\u" in text:
        yield from ((0, s) for s in walk(json.loads(text)))


def digits(text: str) -> str:
    return "".join(str(unicodedata.digit(c)) if c.isdigit() and not c.isascii() else c for c in text)


def scan(path: str, blob: bytes, secret) -> list[str]:
    problems = []
    if path not in ALLOWED and any(fnmatch(path, pattern) for pattern in BANNED_PATHS):
        problems.append(f"{path}: banned file")
    if path.endswith(ARCHIVES):
        if path not in MODELS:  # check_models looks inside the two that are allowed
            problems.append(f"{path}: archives and binary data files are not allowed")
        return problems
    if b"\0" in blob[:4096]:
        return problems  # an image or a font
    index, phones, names, public = secret or ({}, set(), set(), "")
    for n, line in lines_of(path, blob):
        for m in PHONE.finditer(digits(line)):
            number = re.sub(r"\D", "", m[1])
            if number in phones:
                problems.append(f"{path}:{n}: a customer's phone number")
            elif number not in MADE_UP and not re.search(r"(\d)\1{5}", number):
                problems.append(f"{path}:{n}: phone number")
        problems += [f"{path}:{n}: {kind}" for kind, pattern in KEYS.items() if pattern.search(line)]
        if not secret:
            continue
        k = key(line)
        if any(
            k.startswith(full, i) and full not in public
            for i in range(len(k) - MIN_LETTERS + 1)
            for full in index.get(k[i : i + MIN_LETTERS], ())
        ):
            problems.append(f"{path}:{n}: restricted text")
        if any(f" {name} " in f" {k} " for name in names):
            problems.append(f"{path}:{n}: a customer's name")
    return problems


def check_models(files: dict[str, bytes]) -> list[str]:
    """The models must say where their rows came from, and the committed rows must be the listed ones."""
    problems = []
    if "classifier/sources.json" not in files:
        return [f"{p}: no classifier/sources.json to check it against" for p in MODELS if p in files]
    sources = json.loads(files["classifier/sources.json"])
    listed = {f"classifier/{s['file']}": s["sha256"] for s in sources.values() if s["kind"] == "commit"}
    for path, blob in files.items():
        if not path.startswith("classifier/data/") or path.endswith(("LICENSE.md", "README.md")):
            continue
        if path not in listed:
            problems.append(f"{path}: not listed in classifier/sources.json")
        elif hashlib.sha256(blob).hexdigest() != listed[path]:
            problems.append(f"{path}: changed since it was listed in classifier/sources.json")
    for path in MODELS:
        if path not in files:
            continue
        model = json.loads(gzip.decompress(files[path]))
        unknown = {d["source"] for d in model["data"]} - set(sources)
        if unknown:
            problems.append(f"{path}: trained on unlisted sources {sorted(unknown)}")
        body = {"acts": model["acts"], "pieces": dict(sorted(model["pieces"].items()))}
        text = json.dumps(body, ensure_ascii=False, separators=(",", ":"))
        if hashlib.sha256(text.encode()).hexdigest()[:16] != model["fingerprint"]:
            problems.append(f"{path}: contents do not match the fingerprint")
        if any(len(piece) > 4 for piece in model["pieces"]):
            problems.append(f"{path}: holds something longer than a letter piece")
    return problems


def git(*args: str, data: bytes | None = None) -> bytes:
    return subprocess.run(["git", *args], cwd=ROOT, input=data, capture_output=True, check=True).stdout


def blobs(objects: list[tuple[str, str]]):
    """[(object id, path)] -> (path, contents), read in one git process."""
    out = git("cat-file", "--batch", data="".join(f"{oid}\n" for oid, _ in objects).encode())
    at = 0
    for _, path in objects:
        end = out.index(b"\n", at)
        _, kind, size = out[at:end].split()
        at = end + 1
        if kind == b"blob":
            yield path, out[at : at + int(size)]
        at += int(size) + 1


def tracked() -> list[tuple[str, str]]:
    entries = git("ls-files", "-s", "-z").decode().split("\0")
    return [(e.split()[1], e.split("\t", 1)[1]) for e in entries if e and not e.startswith("160000")]


def history() -> list[tuple[str, str]]:
    lines = git("-c", "core.quotepath=off", "rev-list", "--objects", "--all").decode().splitlines()
    return [tuple(line.split(" ", 1)) for line in lines if " " in line]


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--history", action="store_true", help="scan every commit too")
    args = ap.parse_args()
    root = private_root()
    secret = restricted(root) if root else None
    files = dict(blobs(tracked()))
    problems = [p for path, blob in files.items() for p in scan(path, blob, secret)]
    problems += check_models(files)
    if args.history:
        now = set(tracked())
        old = [entry for entry in history() if entry not in now]
        problems += [f"in history: {p}" for path, blob in blobs(old) for p in scan(path, blob, secret)]
    for p in sorted(set(problems)):
        print(p)
    if secret is None:
        print("skipped: the restricted-text check, because the private data folder is not on this machine")
    print(f"{len(files)} tracked files checked, {len(set(problems))} problems")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
