"""What the customer's page shows besides the messages: the parcel's label, and the ways to answer the open question.
The label is the customer's side of the desk's card. Everything here comes from our own records, so it makes no courier
call. Nothing of it is in a message, so the test hook and any other channel never see it."""

from datetime import date, timedelta

from psycopg import Connection

from chat import engine, questions, templates
from core import dates
from core.clock import IST
from core.types import Question

SILENT = ("no_reply",)  # desk reasons where nobody has promised the customer an answer
HINTS = {f.TEXT[key] for f in templates.FILES.values() for key in ("reply_number", "reply_yes_no")}
NAMES = {"en": "English", "hi": "हिन्दी", "ta": "தமிழ்", "hinglish": "Hinglish", "tanglish": "Tanglish"}  # each in its own words


# ---- The label
def slip(chat, conn: Connection, conv: dict, ndr: dict) -> dict:
    lang, facts = conv["language"], chat._facts(conv, ndr)
    text = templates.FILES[lang].TEXT
    said = text["goods_brand" if facts.brand else "goods_plain"]
    said = said[:1].upper() + said[1:]  # the sentence, never the brand: boAt stays boAt
    goods = f"{facts.brand} {facts.item}".strip() if facts.item else said.format(brand=facts.brand)
    due = facts.cod and facts.amount and conv["outcome"] != "returned" and conv["phase"] != "RETURNING"
    return {
        "goods": goods,
        "number": text["page_number"],
        "last4": facts.last4,
        "due": text["parcel_cash"].format(goods="", amount=f"{facts.amount:,}").lstrip(", ") if due else None,
        "state": _state(chat, conn, conv, ndr, facts),
    }


def _state(chat, conn: Connection, conv: dict, ndr: dict, facts: templates.Facts) -> dict | None:
    """The colour, as on the console, a headline of a few words and one sentence under it. Green only when the courier
    system has confirmed."""
    lang = conv["language"]
    t = templates.FILES[lang].TEXT
    say = lambda key, **params: templates.line(lang, key, facts, params)
    band = lambda colour, headline, line, **more: {"colour": colour, "headline": headline.rstrip(".।"), "text": line, **more}
    if conv["suppressed"]:
        return None  # after a STOP we say nothing more, not even here
    if conv["phase"] == "WRITING":
        return band("amber", t["label_writing"], say("still_writing"))
    if conv["owner"] == "bot" and (conv["stop_check"] or conv["desk_reason"] == "stop_check"):
        # the chat itself stays silent, so at least say who looks at it
        return band("amber", t["label_waiting"], say("status_checking"))
    if conv["outcome"] or conv["phase"] in ("BOOKED", "RETURNING"):
        if conv["outcome"] == "returned" or conv["phase"] == "RETURNING":
            return band("green", say("recorded_return"), t["label_return"])
        known = chat._recorded(conn, conv, conv["shipment"] or {})
        if known is None:
            return band("", "", say("nothing_open"))
        when = templates.when(lang, known["date"], known["slot"])
        return band("green", when, t["label_booked"], steps=_steps(lang, ndr["attempted_at"], known["date"]))
    if conv["owner"] != "bot" or conv["phase"] == "NEEDS_DESK" and conv["desk_reason"] not in SILENT:
        return band("blue", say("desk_human"), templates.desk_hours(lang, facts.hours) if facts.hours else "")
    return band("amber", t["label_waiting"], say(engine.REASONS.get(ndr["reason_code"], "reason_other")))


def _steps(lang: str, failed, next_: date) -> list[dict]:
    """The way of a booked parcel. Nobody tells us when it is delivered, so the last step always stays open."""
    f = templates.FILES[lang]
    short = lambda d: f"{_weekday(f, d)} {d.day}"
    return [
        {"kind": "was", "name": short(failed.astimezone(IST).date()), "text": f.TEXT["track_failed"]},
        {"kind": "next", "name": short(next_), "text": f.TEXT["track_next"]},
        {"kind": "", "name": f.TEXT["track_done"], "text": ""},
    ]


# ---- The messages, without what the page draws itself
def without_list(text: str, options: list[dict] | None) -> str:
    """The page draws the choices as buttons, so it does not print them a second time as lines of text."""
    if not options:
        return text
    drawn = HINTS | {f"{o['send']}. {part}" for o in options for part in o["label"].split(" / ")}
    return "\n".join(line for line in text.split("\n") if line not in drawn)


def without_label(text: str, facts: templates.Facts, ndr: dict) -> str:
    """The first message names the parcel and says why it did not come, and so does the label above it. The page says it
    once, so that the question comes first. The safety sentence stands under the box."""
    keys = ("opener", engine.REASONS.get(ndr["reason_code"], "reason_other"), "safety")
    drawn = {templates.line(lang, key, facts) for lang in templates.FILES for key in keys}
    left = "\n".join(line for line in text.split("\n") if line not in drawn).strip("\n")
    return left or text


# ---- Ways to answer
def ask(chat, conn: Connection, conv: dict, ndr: dict, facts: templates.Facts) -> dict | None:
    """How the page can answer the newest message: a table of times, a form for the address, or better words on the
    two buttons. Each only sends a text that the customer could have typed. `seq` is the message it belongs to."""
    if conv["suppressed"] or conv["stop_check"] or conv["owner"] != "bot" or not conv["open_question"]:
        return None
    row = conn.execute(
        "SELECT seq, sender, options FROM message WHERE conversation_id = %s ORDER BY seq DESC LIMIT 1", (conv["id"],)
    ).fetchone()
    q, settings = Question.from_json(conv["open_question"]), chat.ctx.settings
    if row is None or row["sender"] != "bot" or settings.reader_mode == "ask_only":  # there only a number counts
        return None
    allowed = chat.ctx.brands.get(ndr["brand"]).allowed_actions
    if q.kind == "address":
        found = _form(conv["language"], q)
    elif q.kind in ("slot", "day") or q.kind == "choice" and any(o.date and o.slot for o in q.options):
        found = _times(conv["language"], q, chat.ctx.clock.now(), settings.slot_starts, row["options"] or [])
    elif q.kind == "confirm" and q.date and row["options"]:
        t = templates.FILES[conv["language"]].TEXT
        return {"seq": row["seq"], "kind": "confirm", "yes": t["page_yes_book"], "no": t["page_no_change"]}
    else:
        return None
    return found and {"seq": row["seq"], **found, "more": _more(conv["language"], q, facts, allowed)}


def _times(lang: str, q: Question, now, starts: questions.Starts, options: list[dict]) -> dict | None:
    """Every time that can be booked now, one row for each day. `instead` are the numbered choices that it replaces."""
    f, days = templates.FILES[lang], dates.table(now, starts)
    if q.kind == "slot":
        days = [d for d in days if d[0] == q.date] or days
    if not days:
        return None
    today = now.astimezone(IST).date()
    rows = [
        {
            "day": f.TEXT["page_today"] if day == today else _weekday(f, day),
            "date": f"{day.day} {_short(f.MONTHS[day.month - 1])}",
            "times": [templates.when(lang, day, slot) if free else None for slot, free in slots.items()],
        }
        for day, slots in days
    ]
    between = range((days[-1][0] - today).days)
    sunday = q.kind != "slot" and any((today + timedelta(days=n)).weekday() == 6 for n in between)
    instead = [str(n) for n, o in enumerate(q.options, 1) if o.act == "request_slot"]
    return {
        "kind": "times",
        "slots": [name[:1].upper() + name[1:] for name in f.SLOTS.values()],
        "rows": rows,
        "passed": f.TEXT["page_passed"],
        "note": f.TEXT["sunday"] if sunday else "",
        "instead": [o["send"] for o in options if o["send"] in instead],
    }


def _weekday(f, day) -> str:
    return getattr(f, "SHORT_DAYS", f.DAYS)[day.weekday()]  # the full Tamil names would break inside a word


def _short(month: str) -> str:
    return month[:3] if month.isascii() else month  # Hindi and Tamil names are short, and must not be cut


def _form(lang: str, q: Question) -> dict:
    """The page sends the parts as "14 MG Road, near Water tank, 411001". The reader takes that apart without a mistake,
    which it does not do with lines or commas alone."""
    f = templates.FILES[lang]
    names = {part: f.PARTS[part] for part in q.missing}
    return {
        "kind": "address",
        "parts": [{"part": k, "label": v[:1].upper() + v[1:]} for k, v in names.items()],
        "button": f.TEXT["page_send_address"],
    }


def _more(lang: str, q: Question, facts: templates.Facts, allowed: tuple[str, ...]) -> list[dict]:
    """Behind "Something else": what the numbered choices do not already offer. "Correct the address" is left out,
    because the reader is not sure of it outside its own menu."""
    t, there = templates.FILES[lang].TEXT, {o.act for o in q.options}
    wishes = (
        ("pay_online", "opt_pay_online", facts.cod and "payment_mode" in allowed),
        ("refuse_delivery", "opt_return", "rto" in allowed),
        ("ask_human", "opt_human", True),
    )
    return [{"label": t[key], "send": t[key]} for act, key, may in wishes if may and act not in there]


def help_after(conv: dict) -> dict | None:
    """After a booking or a return the bot has no question left. One quiet button for whoever sees a mistake. It never
    offers another time, because the courier system refuses every change after a booking."""
    settled = conv["outcome"] in ("booked", "returned") or conv["phase"] in ("BOOKED", "RETURNING")
    if not settled or conv["suppressed"] or conv["stop_check"] or conv["owner"] != "bot" or conv["phase"] == "NEEDS_DESK":
        return None
    t = templates.FILES[conv["language"]].TEXT
    return {"label": t["page_wrong"], "send": t["opt_human"]}


def languages(chat, ndr: dict) -> list[dict]:
    """The languages of this brand, each in its own words."""
    return [{"code": code, "name": NAMES[code]} for code in NAMES if code in chat.ctx.brands.get(ndr["brand"]).languages]
