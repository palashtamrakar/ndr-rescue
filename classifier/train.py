"""Trains the reader's two models in plain Python. No installs, under two minutes.

python classifier/train.py                      writes model.json.gz and language.json.gz
python classifier/train.py --check              trains again and compares fingerprints, writes nothing
python classifier/train.py --check --language   the language model only, which needs no fetched rows

The act model also needs data/fetched/rows.jsonl: run classifier/fetch_open.py first.
"""

import argparse
import csv
import gzip
import json
import math
import platform
import random
import sys
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "src"))

from nlu.classifier import fingerprint, pieces  # noqa: E402

VERSION = "2026.12.24-1"
BUILT_ON = "2026-12-24"
# final approach.md, section 6. Chosen on held-back training rows. They travel inside the model file.
CUTOFFS = {
    "off_topic_alone": 0.8,  # rules found nothing, the classifier says off-topic
    "off_topic_over_booking": 0.98,  # rules read a booking type, the classifier says off-topic
    "stop_hint": 0.1,  # a chance of stop at or above this pauses the chat
    "clear_yes": 0.9,  # both readers say yes, but it is not a plain yes
    "stop_in_address": 0.5,  # an address reply looks like a stop. Not re-tested
}
# Row order matters: the same rows in another order give another model.
RECIPE = {"pieces": [2, 4], "inside_words": True, "rare_pieces_count_more": True, "step": 3, "passes": 12}
RECIPE["seed"] = 1
ROMAN = ("en", "hinglish", "tanglish")


def fit(rows: list[tuple[str, str]]) -> dict:
    """rows of (text, label) -> {"acts": labels, "pieces": {piece: [rarity x 1000, weights x 100]}}."""
    step, passes, seed = RECIPE["step"], RECIPE["passes"], RECIPE["seed"]
    labels = sorted({label for _, label in rows})
    index = {label: i for i, label in enumerate(labels)}
    size = len(labels)
    seen = [Counter(pieces(text)) for text, _ in rows]
    df: Counter = Counter()
    for f in seen:
        df.update(f.keys())
    rarity = {g: math.log(1 + len(rows) / n) / 4 for g, n in df.items()}
    ids: dict[str, int] = {}
    data = []
    for f, (_, label) in zip(seen, rows, strict=True):
        keys = sorted(f)
        v = [rarity[g] for g in keys]
        k = 1 / math.sqrt(sum(q * q for q in v) or 1)
        data.append(([ids.setdefault(g, len(ids)) for g in keys], [q * k for q in v], index[label]))
    weights = [[0.0] * size for _ in ids]
    order = random.Random(seed)
    for epoch in range(passes):
        order.shuffle(data)
        s = step / (1 + epoch * 0.3)
        for keys, x, y in data:
            v = [0.0] * size
            used = [weights[g] for g in keys]
            for u, q in zip(used, x, strict=True):
                for i in range(size):
                    v[i] += q * u[i]
            top = max(v)
            p = [math.exp(q - top) for q in v]
            z = sum(p)
            change = [(i, s * (p[i] / z - (i == y))) for i in range(size)]
            change = [(i, g) for i, g in change if abs(g) > 0.005 * s]
            for u, q in zip(used, x, strict=True):
                for i, d in change:
                    u[i] -= d * q
    table = {g: [round(rarity[g] * 1000)] + [round(v * 100) for v in weights[ids[g]]] for g in sorted(ids)}
    return {"acts": labels, "pieces": table}


def _jsonl(path: Path) -> list[dict]:
    with open(path, encoding="utf8") as f:
        return [json.loads(line) for line in f if line.strip()]


def act_rows(fetched: Path) -> list[tuple[str, str]]:
    """The rows of mix.csv, in order. mix.csv holds no text: each line points at a row of one source."""
    if not fetched.exists():
        raise SystemExit(f"{fetched} is missing: run classifier/fetch_open.py first")
    text: dict[tuple[str, int], str] = {}
    act: dict[tuple[str, int], str] = {}
    for source in ("ours", "hint3"):
        for n, row in enumerate(_jsonl(HERE / f"data/{source}/rows.jsonl")):
            text[source, n], act[source, n] = row["text"], row["act"]
    for row in _jsonl(fetched):
        text[row["source"], row["row"]] = row["text"]
    out = []
    with open(HERE / "mix.csv", encoding="utf8", newline="") as f:
        for line in csv.DictReader(f):
            key = line["source"], int(line["row"])
            if key not in text:
                raise SystemExit(f"row {key[1]} of source {key[0]} is missing: run fetch_open.py again")
            if act.get(key, line["act"]) != line["act"]:
                raise SystemExit(f"mix.csv and {key[0]} disagree on the type of row {key[1]}")
            out.append((text[key], line["act"]))
    return out


def language_rows() -> list[tuple[str, str]]:
    """Our own Roman-script rows, labelled with the language they are written in."""
    return [(r["text"], r["lang"]) for r in _jsonl(HERE / "data/ours/rows.jsonl") if r["lang"] in ROMAN]


def data_sources() -> list[dict]:
    sources = json.loads((HERE / "sources.json").read_text(encoding="utf8"))
    return [{"source": k, "rows": v["rows"], "licence": v["licence"]} for k, v in sources.items()]


def build(name: str, model: dict, extra: dict) -> dict:
    head = {
        "format": 1,
        "version": VERSION,
        "built_on": BUILT_ON,
        "python": platform.python_version(),
        "recipe": RECIPE,
        **extra,
        "fingerprint": fingerprint(model["acts"], model["pieces"]),
    }
    return {**head, **model}


def save(path: Path, data: dict) -> None:
    body = json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode()
    with open(path, "wb") as raw, gzip.GzipFile(fileobj=raw, mode="wb", filename="", mtime=0) as z:
        z.write(body)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--check", action="store_true", help="compare with the committed files, write nothing")
    ap.add_argument("--language", action="store_true", help="the language model only")
    ap.add_argument("--fetched", type=Path, default=HERE / "data/fetched/rows.jsonl", help="the fetched rows")
    args = ap.parse_args()
    jobs = []
    if not args.language:
        rows = lambda: act_rows(args.fetched)
        jobs.append(("model.json.gz", rows, {"data": data_sources(), "cutoffs": CUTOFFS}))
    jobs.append(("language.json.gz", language_rows, {"data": [{"source": "ours", "licence": "CC BY 4.0"}]}))
    wrong = 0
    for name, rows_of, extra in jobs:
        rows = rows_of()
        data = build(name, fit(rows), extra)
        print(f"{name}: {len(rows)} rows, {len(data['pieces'])} pieces, fingerprint {data['fingerprint']}")
        path = HERE / name
        if not args.check:
            save(path, data)
            continue
        old = json.loads(gzip.decompress(path.read_bytes()))
        if old["fingerprint"] != data["fingerprint"] or old.get("cutoffs") != data.get("cutoffs"):
            print(f"  DIFFERENT from the committed file ({old['fingerprint']})")
            wrong += 1
        else:
            print("  matches the committed file")
    return 1 if wrong else 0


if __name__ == "__main__":
    sys.exit(main())
