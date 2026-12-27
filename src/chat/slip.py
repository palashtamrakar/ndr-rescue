"""The parcel slip at the top of the customer's page: which parcel this is and how it stands. It is the customer's
side of the desk's card. Everything on it comes from our own records, so it makes no courier call."""

from psycopg import Connection

from chat import templates

SILENT = ("no_reply",)  # desk reasons where nobody has promised the customer an answer
HINTS = {f.TEXT[key] for f in templates.FILES.values() for key in ("reply_number", "reply_yes_no")}


def slip(chat, conn: Connection, conv: dict, ndr: dict) -> dict:
    lang, facts = conv["language"], chat._facts(conv, ndr)
    text = templates.FILES[lang].TEXT
    said = text["goods_brand" if facts.brand else "goods_plain"]
    said = said[:1].upper() + said[1:]  # the sentence, never the brand: boAt stays boAt
    goods = f"{facts.brand} {facts.item}".strip() if facts.item else said.format(brand=facts.brand)
    due = facts.cod and facts.amount and conv["outcome"] != "returned" and conv["phase"] != "RETURNING"
    colour, key, params = _state(chat, conn, conv)
    return {
        "goods": goods,
        "number": text["page_number"],
        "last4": facts.last4,
        "due": text["parcel_cash"].format(goods="", amount=f"{facts.amount:,}").lstrip(", ") if due else None,
        "state": key and {"colour": colour, "text": templates.line(lang, key, facts, params)},
    }


def _state(chat, conn: Connection, conv: dict) -> tuple[str, str | None, dict]:
    """The colour, as on the console, and one of the sentences the bot also uses."""
    if conv["suppressed"]:
        return "", None, {}  # after a STOP we say nothing more, not even here
    if conv["phase"] == "WRITING":
        return "amber", "still_writing", {}
    if conv["owner"] == "bot" and (conv["stop_check"] or conv["desk_reason"] == "stop_check"):  # the chat itself stays silent, so at least say who looks at it
        return "amber", "status_checking", {}
    if conv["outcome"] or conv["phase"] in ("BOOKED", "RETURNING"):
        if conv["outcome"] == "returned" or conv["phase"] == "RETURNING":
            return "green", "recorded_return", {}
        known = chat._recorded(conn, conv, conv["shipment"] or {})
        if known is None:
            return "", "nothing_open", {}
        return "green", "recorded_booked", {"when": (known["date"], known["slot"])}
    if conv["owner"] != "bot" or conv["phase"] == "NEEDS_DESK" and conv["desk_reason"] not in SILENT:
        return "blue", "desk_human", {}
    return "amber", "status_waiting", {}


def without_list(text: str, options: list[dict] | None) -> str:
    """The page draws the choices as buttons, so it does not print them a second time as lines of text."""
    if not options:
        return text
    drawn = HINTS | {f"{o['send']}. {part}" for o in options for part in o["label"].split(" / ")}
    return "\n".join(line for line in text.split("\n") if line not in drawn)
