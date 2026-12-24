"""Gets the 477 training rows we may train on but do not republish, into classifier/data/fetched/ (ignored by git).

python classifier/fetch_open.py                  downloads the four pinned files, checks them, picks the rows
python classifier/fetch_open.py --from FOLDER    uses copies already in FOLDER instead of downloading

Each file is pinned to one version and checked against the SHA-256 in sources.json before it is read.
mix.csv says which row of each file to take.
"""

import argparse
import csv
import hashlib
import io
import json
import re
import shutil
import sys
import urllib.request
import zipfile
from pathlib import Path
from xml.etree import ElementTree

HERE = Path(__file__).resolve().parent
NS = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
# Words that fill the gaps in the grocery templates. The choice of word depends only on the row number.
ITEMS = ["ஷூ", "சார்ஜர்", "புக்", "பேக்", "சட்டை", "ஹெட்போன்"]


def mask(x: str) -> str:
    """Hides links, emails, handles and long numbers."""
    x = re.sub(r"https?://\S+|www\.\S+|\S+@\S+\.\S+|(?<!\w)@[\w.\-]+", " ", x)
    return re.sub(r"\s+", " ", re.sub(r"\d(?:[\s\-]?\d){7,}", "<number>", x)).strip()


def sheet(blob: bytes, number: int) -> list[dict[str, str]]:
    """One worksheet of an .xlsx file as a list of {column letter: text}, without the header row."""
    with zipfile.ZipFile(io.BytesIO(blob)) as z:
        shared = []
        if "xl/sharedStrings.xml" in z.namelist():
            for si in ElementTree.fromstring(z.read("xl/sharedStrings.xml")).iter(f"{NS}si"):
                shared.append("".join(t.text or "" for t in si.iter(f"{NS}t")))
        rows = []
        for row in ElementTree.fromstring(z.read(f"xl/worksheets/sheet{number}.xml")).iter(f"{NS}row"):
            cells = {}
            for c in row.iter(f"{NS}c"):
                column = re.match(r"[A-Z]+", c.get("r"))[0]
                value = c.find(f"{NS}v")
                if value is not None:
                    cells[column] = shared[int(value.text)] if c.get("t") == "s" else value.text or ""
                else:
                    cells[column] = "".join(t.text or "" for t in c.iter(f"{NS}t"))
            rows.append(cells)
    return rows[1:]


def fill(template: str, row: int) -> str:
    """Turns a grocery template such as 'where is my <ITEM>' into one sentence."""
    count = [row % 6]

    def word(match: re.Match) -> str:
        count[0] += 1
        gap = match[0]
        if "NUMBER" in gap or "HOURS>" in gap and "DAYS" not in gap:
            return "2"
        if "DAYS" in gap:
            return "நாள்"
        if "DISCOUNT" in gap:
            return "10"
        if "DATE" in gap:
            return "திங்கள்" if count[0] % 2 else "புதன்"
        return ITEMS[count[0] % 6]

    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", word, template)).replace(" and ", " , ").strip()


def texts(source: str, blob: bytes, wanted: set[int]) -> dict[int, str]:
    if source == "everyday":
        rows = sheet(blob, 1)
        return {n: rows[n].get("B", "").strip() for n in wanted}
    if source == "grocery":
        rows = sheet(blob, 2)
        return {n: fill(rows[n]["C"], n) for n in wanted}
    if source == "youtube":
        csv.field_size_limit(10_000_000)
        table = csv.DictReader(io.StringIO(blob.decode("utf8"), newline=""))
        return {n: row["comment"] for n, row in enumerate(table) if n in wanted}
    if source == "tanglish":
        with io.TextIOWrapper(io.BytesIO(blob), encoding="utf8") as lines:
            return {n: json.loads(line)["text"] for n, line in enumerate(lines) if n in wanted}
    raise ValueError(f"unknown source {source}")


def get(url: str, to: Path) -> None:
    request = urllib.request.Request(url, headers={"User-Agent": "fetch-open-rows"})
    with urllib.request.urlopen(request, timeout=60) as response, open(to, "wb") as f:
        shutil.copyfileobj(response, f)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--from", dest="local", type=Path, help="folder holding copies of the files")
    ap.add_argument("--out", type=Path, default=HERE / "data/fetched")
    args = ap.parse_args()
    sources = json.loads((HERE / "sources.json").read_text(encoding="utf8"))
    wanted: dict[str, set[int]] = {}
    with open(HERE / "mix.csv", encoding="utf8", newline="") as f:
        for line in csv.DictReader(f):
            if sources[line["source"]]["kind"] == "fetch":
                wanted.setdefault(line["source"], set()).add(int(line["row"]))
    args.out.mkdir(parents=True, exist_ok=True)
    out = []
    for source, rows in wanted.items():
        info = sources[source]
        if args.local:
            path = args.local / info["local"]
            if not path.exists():
                raise SystemExit(f"{source}: {path} is missing")
        else:
            path = args.out / Path(info["local"]).name
            print(f"{source}: downloading {info['url']}")
            try:
                get(info["url"], path)
            except OSError as error:
                raise SystemExit(f"{source}: download failed ({error}). Try again later") from error
        blob = path.read_bytes()
        if hashlib.sha256(blob).hexdigest() != info["sha256"]:
            raise SystemExit(f"{source}: the file is not the pinned version, so it was not used")
        found = texts(source, blob, rows)
        missing = sorted(rows - set(found))
        if missing:
            raise SystemExit(f"{source}: rows {missing[:5]} are missing from the file")
        out += [{"source": source, "row": n, "text": mask(found[n])} for n in sorted(rows)]
        print(f"{source}: {len(rows)} rows")
    target = args.out / "rows.jsonl"
    target.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in out), encoding="utf8")
    print(f"wrote {len(out)} rows to {target}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
