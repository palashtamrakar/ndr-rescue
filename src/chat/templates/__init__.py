"""Turns what the engine decided into text and buttons. The words live in one file per language.

Customer text only ever goes in as a value, never as a template. Money words are banned: see the test."""

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import date, time
from functools import partial
from typing import Any

from chat.templates import en, hi, hinglish, ta, tanglish
from core.types import Question, QuestionOption

FILES = {"en": en, "hi": hi, "hinglish": hinglish, "ta": ta, "tanglish": tanglish}
OPTIONS = {"fix_address": "opt_fix_address", "pay_online": "opt_pay_online", "refuse_delivery": "opt_return",
           "ask_human": "opt_human", "confirm": "opt_yes", "deny": "opt_no"}  # fmt: skip

# Lines that promise an answer from a person. The desk's hours follow them, so nobody waits for one all night
HANDOVER = {"holding", "desk_human", "desk_change", "desk_not_allowed", "desk_return", "desk_unclear", "desk_no_slot",
            "desk_unconfirmed", "desk_rejected", "closed_politely"}  # fmt: skip


@dataclass(frozen=True, slots=True)
class Facts:
    """What the texts may say about this parcel."""

    brand: str = ""
    item: str = ""  # empty when the brand hides it
    last4: str = ""
    amount: int | float = 0  # 0: not known, and then no text names one
    cod: bool = True
    tone: str = "formal"
    hours: tuple[time, time] | None = None  # when the desk is open


def render(
    langs: tuple[str, ...], say: Iterable, question: Question | None, facts: Facts
) -> tuple[str, list[dict] | None]:
    """One message. With two languages, for a customer whose language is not known, it is said in both."""
    say = tuple(say)
    text = "\n\n".join(_block(lang, say, question, facts) for lang in langs)
    return text, _buttons(langs, question)


def _block(lang: str, say: tuple, question: Question | None, facts: Facts) -> str:
    lines = [line(lang, s.key, facts, s.params) for s in say]
    if facts.hours and any(s.key in HANDOVER for s in say):
        lines.append(desk_hours(lang, facts.hours))
    if question and _numbered(question):
        lines += [f"{n}. {_label(lang, o, question)}" for n, o in enumerate(question.options, 1)]
        lines.append(FILES[lang].TEXT["reply_yes_no" if _yes_no(question) else "reply_number"])
    elif question and question.kind == "confirm":
        lines.append(FILES[lang].TEXT["reply_yes_no"])
    return "\n".join(lines)


def line(lang: str, key: str, facts: Facts, params: Mapping[str, Any] | None = None) -> str:
    """One template, filled in. Dates, slots and lists are put into words here."""
    t, params = FILES[lang].TEXT, dict(params or {})
    if key in ("opener", "closing"):
        key = f"{key}_{'friendly' if facts.tone == 'friendly' else 'formal'}"
    if "link" in params and not params["link"]:
        key += "_nolink"
    goods = t["goods_item" if facts.item else "goods_brand" if facts.brand else "goods_plain"]
    goods = goods.format(brand=facts.brand, item=facts.item)
    amount = rupees(facts.amount)
    if not facts.amount and f"{key}_plain" in t:
        key += "_plain"
    cash = "parcel_cash" if facts.amount else "parcel_cash_plain"
    parcel = t[cash].format(goods=goods, amount=amount) if facts.cod else goods
    values = {"goods": goods, "parcel": parcel, "amount": amount, "last4": facts.last4}
    return t[key].format(**values, **{k: _word(lang, k, v) for k, v in params.items()})


def handover(lang: str, key: str, hours: tuple[time, time]) -> str:
    """A line about the desk that is sent without the engine, with its hours."""
    return f"{FILES[lang].TEXT[key]}\n{desk_hours(lang, hours)}"


def desk_hours(lang: str, hours: tuple[time, time]) -> str:
    return FILES[lang].TEXT["desk_hours"].format(opens=clock(lang, hours[0]), closes=clock(lang, hours[1]))


def clock(lang: str, at: time) -> str:
    """8 am, and in the other languages the part of the day with it."""
    f, hour = FILES[lang], f"{at.hour % 12 or 12}" + (f":{at.minute:02}" if at.minute else "")
    part = f.DAY_PARTS[(at.hour >= 12) + (at.hour >= 16) + (at.hour >= 20)]
    return f.TEXT["clock"].format(hour=hour, part=part)


def rupees(amount: float) -> str:
    """1,00,000 as it is written in India, and paise only if there are any."""
    whole, _, paise = f"{amount:.2f}".partition(".")
    head, tail = whole[:-3], whole[-3:]
    while len(head) > 2:
        head, tail = head[:-2], f"{head[-2:]},{tail}"
    text = f"{head},{tail}" if head else tail
    return text if paise == "00" else f"{text}.{paise}"


def _word(lang: str, name: str, value: Any) -> Any:
    f = FILES[lang]
    if name == "when":
        return when(lang, *value)
    if name == "missing":
        return _join(f.TEXT["and"], [f.PARTS[p] for p in value])
    if name == "slot":
        return f.SLOTS.get(value, value)
    return day(lang, value) if isinstance(value, date) else value


def _join(last: str, words: list[str]) -> str:
    return last.format(a=", ".join(words[:-1]), b=words[-1]) if len(words) > 1 else "".join(words)


def day(lang: str, d: date) -> str:
    f = FILES[lang]
    return f.TEXT["day"].format(weekday=f.DAYS[d.weekday()], day=d.day, month=f.MONTHS[d.month - 1])


def when(lang: str, d: date, slot: str) -> str:
    return FILES[lang].TEXT["when"].format(date=day(lang, d), slot=FILES[lang].SLOTS[slot])


def _numbered(q: Question) -> bool:
    return bool(q.options)


def _yes_no(q: Question) -> bool:
    """A read-back is answered with a word. Its list, if it has one, holds only "Talk to a person"."""
    return q.kind == "confirm" and "confirm" not in {o.act for o in q.options}


def _label(lang: str, o: QuestionOption, q: Question) -> str:
    if o.act == "ask_human":
        return FILES[lang].TEXT["opt_human"]
    if q.kind == "slot":
        return FILES[lang].SLOTS[o.slot].capitalize()
    if o.date and (q.kind == "day" or not o.slot):
        return day(lang, o.date)
    if o.date:
        return when(lang, o.date, o.slot)
    if o.act in OPTIONS:
        return FILES[lang].TEXT[OPTIONS[o.act]]
    only_two = [x.act for x in q.options] == ["request_slot", "refuse_delivery"]
    return FILES[lang].TEXT["opt_want_it" if only_two else "opt_another_time"]


def _buttons(langs: tuple[str, ...], q: Question | None) -> list[dict] | None:
    """A tap sends `send`, which is the same text a customer could type."""
    if q is None:
        return None
    both = lambda say: " / ".join(dict.fromkeys(say(lang) for lang in langs))
    first = FILES[langs[0]]
    listed = [{"label": both(partial(_label, o=o, q=q)), "send": str(n)} for n, o in enumerate(q.options, 1)]
    if not _yes_no(q):
        return listed or None
    t = first.TEXT
    return [
        {"label": t["opt_yes"], "send": t["send_yes"]}, {"label": t["opt_no"], "send": t["send_no"]}, *listed
    ]  # fmt: skip


def option_number(text: str, q: Question | None) -> int | None:
    """A customer who types the words of a choice, in any of our languages, means that choice."""
    if q is None or not _numbered(q):
        return None
    plain = lambda s: " ".join(s.casefold().split()).strip(" .,!।")
    for n, o in enumerate(q.options, 1):
        if plain(text) in {plain(_label(lang, o, q)) for lang in FILES}:
            return n
    return None
