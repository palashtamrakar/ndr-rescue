"""A fake reader: about 40 fixed phrases, plus exact answers a test can add with `script`."""

from core.types import ACTS, Asked, Reading


def reading(status: str = "ok", acts: list[str] | None = None, **kw) -> Reading:
    """Builds a full Reading. Tests use it: reading(acts=["request_slot"], day="TOMORROW", slot="evening")."""
    acts = acts or []
    if set(acts) - set(ACTS):
        raise ValueError(f"unknown act in {acts}")
    base: Reading = {
        "status": status, "acts": acts, "day": None, "slot": None, "choice": None, "address": None,
        "missing": [], "maybe": [], "stop_hint": status in ("stop", "pause"), "ai_allowed": False,
        "why": "fake", "language": "en", "model_version": "fake", "signals": {},
    }  # fmt: skip
    if set(kw) - set(base):
        raise ValueError(f"unknown field in {sorted(kw)}")
    return {**base, **kw}  # type: ignore[typeddict-item]


def _slot(day: str | None, slot: str | None, lang: str = "en") -> Reading:
    missing = [n for n, v in (("day", day), ("slot", slot)) if v is None]
    return reading(acts=["request_slot"], day=day, slot=slot, missing=missing, language=lang)


def _address(line1=None, landmark=None, pincode=None, rejected=None, lang="en") -> Reading:
    parts = {"line1": line1, "landmark": landmark, "pincode": pincode}
    return reading(
        acts=["fix_address"],
        address={**parts, "rejected": rejected, "problem": "digits" if rejected else None},
        missing=[k for k, v in parts.items() if not v],
        language=lang,
    )


PHRASES: dict[str, Reading] = {
    "stop": reading("stop", ["opt_out"]),
    "stop bhejna band karo": reading("stop", ["opt_out"], language="hinglish"),
    "stop it": reading("pause"),
    "you are useless idiots": reading(acts=["abuse"]),
    "stop wasting my time": reading(acts=["abuse"], stop_hint=True),
    "talk to a person": reading(acts=["ask_human"]),
    "give me a discount": reading(acts=["ask_concession"]),
    "discount do toh le lunga": reading(acts=["ask_concession"], language="hinglish"),
    "what is the cricket score today?": reading(acts=["off_topic"]),
    "where is my parcel?": reading(acts=["delivery_question"]),
    "i never ordered this. cancel it.": reading(acts=["refuse_delivery"]),
    "maine order hi nahi kiya. cancel karo": reading(acts=["refuse_delivery"], language="hinglish"),
    "can i pay online?": reading(acts=["pay_online"]),
    "upi link bhej do": reading(acts=["pay_online"], language="hinglish"),
    "tomorrow evening": _slot("TOMORROW", "evening"),
    "tomorrow morning": _slot("TOMORROW", "morning"),
    "kal shaam": _slot("TOMORROW", "evening", "hinglish"),
    "parso subah": _slot("DAY_AFTER", "morning", "hinglish"),
    "நாளை மறுநாள் காலை": _slot("DAY_AFTER", "morning", "ta"),
    "நாளை மாலை": _slot("TOMORROW", "evening", "ta"),
    "परसों शाम": _slot("DAY_AFTER", "evening", "hi"),
    "today evening": _slot("TODAY", "evening"),
    "sunday morning": _slot("SUN", "morning"),
    "next month": _slot("LATER_THAN_WINDOW", "morning"),
    "tomorrow": _slot("TOMORROW", None),
    "yes, but morning": _slot("TOMORROW", "morning"),
    "wrong address": _address(),
    "14 example street, near water tank, 560038": _address("14 Example Street", "water tank", "560038"),
    "14 example street, 560038": _address("14 Example Street", None, "560038"),
    "14 example street, near water tank, 56003": _address("14 Example Street", "water tank", None, "56003"),
    "14 example street, near water tank, 999999": _address("14 Example Street", "water tank", "999999"),
    "water tank": _address(landmark="water tank"),
    "560038": _address(pincode="560038"),
    "asdfgh": reading("unsure"),
}
YES = {"yes": "en", "yes, correct": "en", "ok": "en", "haan": "hinglish", "haan sahi hai": "hinglish",
       "हाँ, सही है": "hi", "ஆம், சரி": "ta"}  # fmt: skip
NO = {"no": "en", "nahi": "hinglish", "नहीं": "hi", "இல்லை": "ta"}


class FakeReader:
    model_version = "fake"
    fingerprint = "fake"

    def __init__(self) -> None:
        self.script: dict[str, Reading] = {}
        self.calls: list[tuple[str, Asked | None, str]] = []

    def read(self, text: str, asked: Asked | None = None, chat_language: str = "en") -> Reading:
        self.calls.append((text, asked, chat_language))
        key, asked = str(text or "").strip().lower(), asked or {}
        if key in self.script:
            return self.script[key]
        kind = asked.get("kind")
        if kind == "choice" and key.isdigit():
            n = int(key)
            if not 1 <= n <= len(asked["options"]):
                return reading("unsure", language=chat_language)
            o = asked["options"][n - 1]
            missing = [k for k in ("day", "slot") if o["act"] == "request_slot" and not o.get(k)]
            return reading(acts=[o["act"]], day=o.get("day"), slot=o.get("slot"), choice=n, missing=missing,
                           language=chat_language)  # fmt: skip
        if kind in ("slot", "day") and key in ("morning", "afternoon", "evening"):
            return _slot(asked.get("day"), key, chat_language)
        if key in YES:
            if kind in ("choice", "slot", "day"):
                return reading("unsure", language=YES[key])
            return reading(acts=["confirm"], language=YES[key])  # like the real one, even with no question
        if key in NO:
            return reading(acts=["deny"], language=NO[key])
        return PHRASES.get(key, reading("unsure", language=chat_language))


def build(ctx) -> FakeReader:
    return FakeReader()
