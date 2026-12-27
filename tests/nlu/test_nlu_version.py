"""The saved rules version tells which code read a message, so results of two versions are never mixed."""

import shutil
from pathlib import Path

from nlu import reader


def test_any_change_to_the_reader_gives_a_new_version(tmp_path):
    here = Path(reader.__file__).parent
    copy = shutil.copytree(here, tmp_path / "nlu", ignore=shutil.ignore_patterns("__pycache__"))
    assert reader.rules_version(copy) == reader.rules_version(here) == reader.RULES_VERSION
    files = sorted(copy.rglob("*.py"))
    assert {"reader.py", "details.py", "everyday.py", "base.py", "checks.py"} <= {f.name for f in files}
    seen = {reader.RULES_VERSION}
    for f in files:
        f.write_text(f.read_text() + "\n# changed\n")
        seen.add(reader.rules_version(copy))
    assert len(seen) == len(files) + 1
