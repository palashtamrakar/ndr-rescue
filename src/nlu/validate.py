"""Which bot questions are badly formed (final approach.md, section 4)."""

from core.types import ACTS, SLOTS

KINDS = ("choice", "slot", "day", "confirm", "address")
DAYS = (
    "TODAY", "TOMORROW", "DAY_AFTER", "PLUS_3", "MON", "TUE", "WED", "THU", "FRI", "SAT", "SUN",
    "PAST", "UNCLEAR", "LATER_THAN_WINDOW",
)  # fmt: skip
PARTS = ("line1", "landmark", "pincode")
MAX_OPTIONS = 9


def bad_question(asked: object) -> bool:
    """None, {} and a question with no kind all mean that nothing specific was asked."""
    if asked is None:
        return False
    if not isinstance(asked, dict):
        return True
    kind = asked.get("kind")
    if kind is None:
        return False
    if kind not in KINDS:
        return True
    if kind == "choice":
        options = asked.get("options")
        if not isinstance(options, list | tuple) or not 1 <= len(options) <= MAX_OPTIONS:
            return True
        return any(_bad_booking(o) for o in options)
    if kind == "slot":
        return not _known(asked.get("day"), DAYS)
    if kind == "day":
        return not _known(asked.get("slot"), SLOTS)
    if kind == "confirm":
        pending = asked.get("pending")
        if _bad_booking(pending):
            return True
        # A delivery cannot be read back, so cannot be agreed to, without its day and slot.
        return pending["act"] == "request_slot" and (
            pending.get("day") is None or pending.get("slot") is None
        )
    missing = asked.get("missing")
    if missing is None:
        return False
    return not isinstance(missing, list | tuple) or any(part not in PARTS for part in missing)


def _known(value: object, allowed: tuple[str, ...]) -> bool:
    return value is None or value in allowed


def _bad_booking(item: object) -> bool:
    """An option, or the action waiting for a yes: a known act, and a known day and slot if it has any."""
    return (
        not isinstance(item, dict)
        or item.get("act") not in ACTS
        or not _known(item.get("day"), DAYS)
        or not _known(item.get("slot"), SLOTS)
    )
