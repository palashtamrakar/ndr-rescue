"""Brand settings. None of them can switch off STOP, the read-back or the ban on promises."""

import json
from dataclasses import dataclass
from pathlib import Path

FILE = Path(__file__).resolve().parents[2] / "config" / "brands.json"


@dataclass(frozen=True, slots=True)
class Brand:
    name: str
    tone: str  # formal | friendly: changes the opener and closing lines only
    allowed_actions: tuple[str, ...]  # op names from core.types
    languages: tuple[str, ...]
    default_language: str
    show_item: bool


class Brands:
    def __init__(self, path: Path = FILE):
        data = json.loads(path.read_text())
        self._default, self._brands = data["default"], data["brands"]

    def get(self, name: str | None) -> Brand:
        d = {**self._default, **self._brands.get(name or "", {})}
        return Brand(
            name=name or "",
            tone=d["tone"],
            allowed_actions=tuple(d["allowed_actions"]),
            languages=tuple(d["languages"]),
            default_language=d["default_language"],
            show_item=d["show_item"],
        )
