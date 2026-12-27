"""Everyday messages that the two readers do not know or read wrongly: hello, thanks, "any time", "I will pay
cash", "I need help".

`second_look` runs after both readers. It changes nothing when either of them saw a STOP, and it never gives a yes.
The worst a mistake here can do is a wrong question, because every change is read back first."""

import re

from .rules import base
from .rules.checks import NOTCANCEL

_r = lambda p: re.compile(p, re.I)
_TO = r"(?:there|sir|madam|ma'?am|team|bro|bhai\w*|ji|anna|akka|dear|all|dellivery|delhivery)"
GREETING = _r(
    r"^\W*(?:(?:h+i+|he+l+o+|hlo+|hey+|namaste|namaskar\w*|vanakk?am|good (?:morning|afternoon|evening|day)"
    r"|नमस्ते|नमस्कार|हेलो|हैलो|வணக்கம்|ஹலோ|ஹாய்)(?:[\s,!.?]+" + _TO + r")*[\s,!.?]*)+(?:any(?:one|body) there\W*)?$"
)
THANKS = _r(
    r"^\W*(?:(?:ok|okay|great|good|fine|perfect|super|alright|theek hai|thik hai|acch?a|seri|sari|ठीक है|சரி)[\s,!.]+)?"
    r"(?:many thanks|thanks?|thank ?(?:you|u)|thankyou|thx|tq|ty|(?:bahut )?(?:shukriya|dhanyava+d)|(?:romba |mikka )?nand?ri"
    r"|(?:बहुत[- ]?(?:बहुत )?)?(?:शुक्रिया|धन्यवाद)|(?:மிக்க |ரொம்ப )?நன்றி|தேங்க்ஸ்)"
    r"(?:[\s,!.]+(?:so much|very much|a lot|" + _TO + r"))*[\s,!.\U0001F300-\U0001FAFF\u2764\ufe0f]*$"
)
TROUBLE = _r(
    r"\b(?:needed|wanted) (?:this|it|that|the|my)\b.{0,40}\b(?:for|by|before|yesterday|today|last|on)\b"
    r"|\b(?:it'?s|it is|this is|very|bahut|romba) urgent\b|\burgent (?:hai|tha)\b|^\W*urgent\W*$"
    r"|\b(?:disappoint\w*|upset|frustrat\w*|fed up|ridiculous|pathetic|third time|nobody came|no one came)\b|\b(?:been )?waiting (?:for|since) (?:so )?(?:long|days|weeks|a week|many)\b"
)
ANY_TIME = _r(
    r"\bany ?(?:time|day)\b|^\W*whenever\b(?: (?:is|works|you|it'?s|fine|ok\w*|can|want|like|possible))*\W*$"
    r"|\b(?:doesn'?t matter|does not matter|no preference|whichever|earliest|soonest|first available|asap)\b"
    r"|\bas (?:soon|early) as (?:possible|you can)\b|\bkabhi bhi\b|\b(?:jaldi se jaldi|jitna jaldi|jitni jaldi)\b"
    r"|\bepp(?:o|a|adhu|othu)\s*ven\w*lum\b|कभी भी|जल्दी से जल्दी|जितनी? जल्दी|எப்போது வேண்டுமானாலும்|எப்ப(?:ோ)? வேணு?ம?்?னா?ா?லும்"
)
QUESTION = _r(
    r"\?|^\W*(?:can|could|may|do|does|is|are|will|should|kya|what|how)\b|^\W*(?:क्या)|\b(?:mudiyuma|lama)\b|முடியுமா|லாமா"
)
HAS_CASH = _r(
    r"\b(?:ready|have|has|got|arranged?|will|i'?ll|pay\w*|give|giving|only|keep|kept|tay+ar|taiyar|hai|hoga|d(?:o|oo|u)ng[ai]"
    r"|denge|de d\w+|kar(?:unga|ungi|enge)|rakh\w*|iruk\w*|vach\w*|vech\w*|kuduk\w*|tharen|tharuven|panren|on delivery)\b"
    r"|रेडी|तैयार|है|दूंगा|दूँगा|दूंगी|दूँगी|देंगे|दे दूं|रखा|இருக்கு|ரெடி|தயார்|தரேன்|தருகிறேன்|கொடு|குடு"
)
MONEY_READY = _r(r"\b(?:ready|tay+ar|taiyar|arranged?|rakh\w* h\w+|iruk+u\w*)\b|रेडी|तैयार|இருக்கு|ரெடி|தயார்")
NO_CASH = _r(
    r"\b(?:no|do ?n'?t have|do not have|did ?n'?t have|have ?n'?t got|without) (?:any |the |enough |much |ready )?(?:cash|money)\b"
    r"|\bcash (?:is |was )?not (?:ready|available|there|with)\b"
    r"|\b(?:cash|paise|paisa|nakad|panam|kaasu|rokkam) (?:\w+ )?(?:nahi+|nhi|nahin|illa|illai|ille)\b(?! (?:mil|aay|gay|kat|jud|add|rec|vand|var))"
    r"|(?:कैश|नकद|पैसे|पैसा)(?: \S+)? (?:नहीं|नही)(?! मिल)|(?:கேஷ்|பணம்|காசு|ரொக்கம்)(?: \S+)? இல்ல"
)
_KIN = r"(?:mother|mom|mum|father|dad|wife|husband|son|daughter|brother|sister|family|parents|roommate|friend|someone|somebody|he|she|we|i)"
SOMEONE_ORDERED = _r(
    r"\b" + _KIN + r"\b(?: (?:has|had|have|at|home|in|the|my|house|only|is|who))* order(?:ed)\b"
    r"|\b(?:maine|humne|ne)\b(?: \w+)? (?:order|manga)\w*(?: (?:kiya|ki|kari|tha|thi|hai))*\W*$"
    r"|\border pan+(?:aanga|inaanga|anga|aaru|aar|aa|inen|unen|en)\b"
    r"|(?:मैंने|हमने| ने)(?: \S+)? (?:ऑर्डर|मंगाया|मँगाया|मंगवाया)|ஆர்டர் (?:பண்ணா(?:ங்க|ர்|ள்)|பண்ணினா|பண்ணேன்|பண்ணினேன்|போட்டா|செய்தா|செய்தேன்)"
)
OPENING_NO = (
    _r(  # "No, I ordered it", "no wait, I will pay cash": the "no" answers us, it is not part of the sentence
        r"^\W*(?:no+|nope|nahi+|nahin|illai?|नहीं|இல்லை?)"
        r"(?:[\s,.!]+wait\b[\s,.!]*|\s*[,.!]+\s*|\s+(?=(?:i|i'll|we|my|main|mai|maine|humne|naan)\b))"
    )
)
NEEDS_HELP = _r(  # enough alone in a short message. "help me with my homework" is not for us
    r"\b(?:need|want|require|get) (?:\w+ ){0,2}help\b|\bhelp (?:me|us|please)\b|^\W*(?:please )?help\W*$"
    r"|\b(?:some|any)(?: ?one| ?body) (?:please )?help\b"
    r"|\b(?:help|udh?avi) (?:v[ae]n+um|ve+num|vendum|chahiye|kar[oe]\w*|pann?unga|seiyunga)\b"
    r"|(?:உதவி|ஹெல்ப்) (?:வேணும்|வேண்டும்|பண்ணுங்க|செய்யுங்க)"
)
A_PERSON = _r(  # enough alone, however long the message is
    r"\bcall (?:me |us )?back\b|\b(?:any|some) ?(?:one|body) (?:there|here)\b"
    r"|\b(?:raise|file|register|make|have|got|lodge|is) (?:a|my) complaint\b"
    r"|\bcomplain(?:t|ing)?\b.{0,25}\b(?:karna|karni|pann?\w*|panren)\b|\b(?:shikaa?yat|pugaar|pukaar)\b|शिकायत|புகார்"
)
NO_PERSON = _r(
    r"\b(?:no|not|don'?t|do not|without) (?:need |want |have |any |a |more )*(?:help|complain\w*)\b|\bcan'?t help\b"
    r"|\b(?:shikaa?yat|help) (?:nahi|nhi|illa|venda)|शिकायत नहीं|(?:உதவி|புகார்) (?:இல்ல|வேண்டாம்|வேணாம்)"
)
NO_RETURN = _r(r"\bno (?:return|cancel\w*)\b(?! (?:it|this|kar|please))")
KEEP = _r(
    r"^\W*(?:no+|nope|nahi+|nahin)[\s,.!]+(?:please |pls |i(?:'ll| will)? )?keep (?:it|this|the \w+)\W*(?:please|pls)?\W*$"
)
SMALL_WORDS = set(  # words that carry no wish of their own
    (
        "i'll ill ll i'm im m aa ao aao jao jaao aana jana vaa vaanga have has had got ready there here tayar "
        "taiyar taiyaar rakha rakhi irukku iruku vechu kar no not i we me my mine it its this that the a an "
        "is am are to do will would like still really very much just so also and but for at on in of be can "
        "you your us our now yes ok fine good okay then hmm urgent urgently badly one time day earliest "
        "soonest early soon possible whichever first available asap as matter matters preference wedding "
        "mujhe mujhko muje mera meri mere hume hame hai hain ko ka ki ke bhi hi toh wo woh ye yeh jaldi abhi "
        "se jitna enakku enaku engalukku naan en intha indha andha adhu idhu dhaan than thaan kandippa kitta "
        "pas paas मुझे मेरा मेरी मेरे हमें यह वह है को का की भी ही तो से எனக்கு என் இந்த அந்த அது இது தான் "
        "எங்களுக்கு கிட்ட"
    ).split()
)
LEAVE_ALONE = {
    "MSG",
    "CONTACT",
    "DISTURB",
    "SPAM",
    "UNSUB",
    "LISTW",
    "STOP",
    "ENOUGH",
    "NUM",
    "HUMAN",
    "AB1",
    "REFUND",
    "DISC",
}
ASKS = ("WHEN", "WHERE", "WHY", "WHO", "WHAT", "HOWMUCH", "STATUS")
OTHER_WISH = ("ADDR", "PINW", "UPI", "ONLINE", "LINK", "RETURN", "CANCEL", "REFUSEW")


def second_look(text: str, m, out: dict, asked: dict, wants: bool | None) -> dict | None:
    """-> a better reading, or None to leave `out` as it is. `wants`: does the customer say they want the parcel?"""
    kind, acts, unsure = asked.get("kind"), out["acts"], out["status"] == "unsure"
    text = text.replace("’", "'")
    if GREETING.match(text):  # these two must be the whole message
        return _is("off_topic", "greeting")
    if THANKS.match(text) and not (kind == "confirm" and acts == ["confirm"]):
        return _is("off_topic", "thanks")
    if out["status"] in ("stop", "pause") or out.get("stop_hint") or out["why"] == "short_reply":
        return None
    asks = A_PERSON.search(text) or len(m.toks) <= 7 and NEEDS_HELP.search(text)
    lost = unsure or set(acts) <= {"off_topic", "delivery_question"} and out["why"] != "readers_agree"
    if asks and lost and not NO_PERSON.search(text):
        return _is("ask_human", "needs_a_person")
    if not kind or kind == "address" or out.get("choice") or m.all & LEAVE_ALONE:
        return None
    pending = asked["pending"]["act"] if kind == "confirm" else None
    if pending == "refuse_delivery":
        return _about_the_return(text, m, acts)
    if unsure and kind == "choice" and _somebody_ordered(text):
        return _is("request_slot", "wants_parcel", day=None, slot=None)
    trouble = (unsure or acts == ["off_topic"]) and not pending and TROUBLE.search(text)
    if len(m.toks) > 14 or not all(k.c or k.n is not None or k.w in SMALL_WORDS for k in m.toks):
        return _is("off_topic", "trouble") if trouble else None
    day, slot = base._day(m), base._slot(m)
    when = dict(day=None if day == "PAST" else day, slot=slot)
    if unsure or set(acts) <= {"pay_online", "deny", "refuse_delivery", "delivery_question"}:
        rest = OPENING_NO.sub("", text)
        cash = _cash(rest, m if rest == text else base.Msg(rest))
        if cash == "has" and pending in (None, "pay_online"):
            return _is("deny", "keeps_cash") if pending else _is("request_slot", "cash_ready", **when)
        if cash == "asks" and not pending:
            return _is("delivery_question", "cash_question")
        if cash == "none" and pending != "pay_online":
            return _is("pay_online", "no_cash")
    if pending or m.has(*ASKS) or "?" in text:
        return None
    if trouble:
        return _is("off_topic", "trouble")
    if m.has(*OTHER_WISH):
        deliver = wants or m.has("SEND", "COME", "DELIVER", "TAKE")
        carry_on = NOTCANCEL.search(text) or NO_RETURN.search(text) and deliver
        return _is("request_slot", "wants_parcel", **when) if carry_on and not m.has("ADDR", "PINW") else None
    loose = unsure or acts == ["request_slot"] and out.get("day") in (None, "UNCLEAR")
    if loose and ANY_TIME.search(text) and not m.has("NEG", "DONT", "NOWANT", "BUSY"):
        return _is("request_slot", "any_time", **when)
    if wants and (unsure or acts == ["delivery_question"]) and not m.has("CASH", "MONEY", "PAYV"):
        return _is("request_slot", "wants_parcel", **when)
    return None


def _is(act: str, why: str, **more) -> dict:
    return dict(status="ok", acts=[act], why=why, **more)


def _about_the_return(text: str, m, acts: list[str]) -> dict | None:
    """The answer to "Shall I return it?". Only ever turns into a no: then nothing is changed."""
    if acts in (["confirm"], ["deny"]) or "?" in text:
        return None
    if KEEP.match(text) or NO_RETURN.search(text):
        return _is("deny", "keep_the_parcel")
    return _is("deny", "somebody_ordered_it") if _somebody_ordered(text) else None


def _somebody_ordered(text: str) -> bool:
    m = base.Msg(OPENING_NO.sub("", text))
    against = ("NEG", "DONT", "NOWANT", "CANCEL", "RETURN", "REFUSEW", "WRONG", *ASKS)
    return bool(SOMEONE_ORDERED.search(text)) and not m.has(*against)


def _cash(text: str, m) -> str | None:
    """'has' the cash, has 'none', or 'asks' about it. None if this is not about cash, or also about paying online."""
    if not m.has("CASH", "MONEY") or m.has("UPI", "ONLINE", "LINK", "BANK", "CHANGE", "HOWMUCH", *OTHER_WISH):
        return None
    if QUESTION.search(text):
        return "asks" if m.has("CASH") and not m.has("NEG", "DONT") else None
    if NO_CASH.search(text):
        return "none" if not m.has("COME", "SEND", "DELIVER") else None
    if m.has("NEG", "DONT", "NOWANT"):
        return None
    if m.has("CASH"):
        return "has" if HAS_CASH.search(text) or len(m.toks) == 1 else None
    return "has" if MONEY_READY.search(text) else None
