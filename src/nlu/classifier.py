"""The small classifier: letter pieces, model files and scoring. Training is in classifier/train.py.

A model file is gzipped JSON. `pieces` maps a letter piece to [rarity x 1000, one weight x 100 per type],
all whole numbers, so two builds of the same rows give the same contents on any Python version.
"""

import gzip
import hashlib
import json
import math
import unicodedata
from pathlib import Path

MODEL_DIR = Path(__file__).resolve().parents[2] / "classifier"
SIZES = (2, 3, 4)


def pieces(text: str) -> list[str]:
    """Pieces of 2 to 4 letters, with repeats. A piece never crosses a space, and a space marks each word edge.

    Training and reading both use this, so they cannot drift apart.
    """
    found: list[str] = []
    for word in unicodedata.normalize("NFKC", text).lower().split():
        word = f" {word} "
        found.extend(word[i : i + n] for n in SIZES for i in range(len(word) - n + 1))
    return found


def fingerprint(acts: list[str], table: dict[str, list[int]]) -> str:
    """Identifies the contents of a model. Never compare .gz files, which differ between Python versions."""
    body = {"acts": acts, "pieces": dict(sorted(table.items()))}
    text = json.dumps(body, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(text.encode()).hexdigest()[:16]


class Model:
    def __init__(self, data: dict) -> None:
        self.data = data
        self.acts: list[str] = data["acts"]
        self.table: dict[str, list[int]] = data["pieces"]
        self.version: str = data["version"]
        self.fingerprint: str = data["fingerprint"]
        self.cutoffs: dict[str, float] = data.get("cutoffs", {})
        self._stop = self.acts.index("opt_out") if "opt_out" in self.acts else None

    def scores(self, text: str) -> list[float]:
        """-> one probability per type, in the order of `acts`."""
        hit = [self.table[g] for g in sorted(set(pieces(text))) if g in self.table]
        k = 1 / (100 * math.sqrt(sum(h[0] ** 2 for h in hit) or 1))
        v = [0.0] * len(self.acts)
        for h in hit:
            for i in range(len(v)):
                v[i] += h[0] * h[i + 1]
        v = [k * x for x in v]
        top = max(v)
        e = [math.exp(x - top) for x in v]
        z = sum(e)
        return [x / z for x in e]

    def classify(self, text: str) -> tuple[str, float, float]:
        """-> (type, confidence, chance it is a 'stop')"""
        p = self.scores(text)
        i = p.index(max(p))
        return self.acts[i], p[i], 0.0 if self._stop is None else p[self._stop]


def load(path: Path) -> Model:
    """Refuses a file whose contents do not match the fingerprint written in it."""
    data = json.loads(gzip.decompress(Path(path).read_bytes()))
    if fingerprint(data["acts"], data["pieces"]) != data["fingerprint"]:
        raise ValueError(f"{Path(path).name}: contents do not match the fingerprint")
    return Model(data)
