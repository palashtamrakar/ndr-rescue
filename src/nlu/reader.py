"""Reads one customer reply and returns what they asked for. It never writes to the TMS, replies, or calls
an AI company, it keeps no memory, and it never raises.

    Reader().read("evening", asked={"kind": "slot", "day": "FRI"}, chat_language="en")

`asked` is the bot's last question (None if it asked nothing specific):
    {"kind": "choice", "options": [{"act": "request_slot", "day": "TOMORROW", "slot": "evening"}, ...]}
    {"kind": "slot", "day": "FRI"}      {"kind": "day", "slot": "evening"}
    {"kind": "confirm", "pending": {"act": "request_slot", "day": "FRI", "slot": "morning"}}
    {"kind": "address", "missing": ["line1", "landmark", "pincode"]}

The answer is a core.types.Reading. Two readers look at every message: hand-written rules (nlu/rules) and a
small classifier (nlu/classifier). The order of the checks below is part of the behaviour: move code if you
must, do not reorder it.
"""

import hashlib
import logging
import re
import unicodedata
from pathlib import Path

from core.types import LANGS, Asked, Reading

from . import classifier, details, everyday, harmless, silence, validate
from .language import Language
from .rules import base
from .rules import checks as rules

log = logging.getLogger("nlu")

MAX_CHARS = 500  # longer messages go to a person, so a "stop" at the end is not lost


def rules_version(folder: Path) -> str:
    """Changes with every file here, because each of them can change how a message is read. The classifier has its
    own version."""
    files = sorted(folder.rglob("*.py"), key=lambda f: f.relative_to(folder).as_posix())
    return hashlib.sha256(b"".join(f.read_bytes() for f in files)).hexdigest()[:8]


RULES_VERSION = rules_version(Path(__file__).parent)

HARMLESS = {  # a wrong answer to these changes no booking
    "off_topic",
    "delivery_question",
    "ask_human",
    "ask_concession",
    "abuse",
}
BOOKING = {"confirm", "deny", "request_slot", "fix_address", "pay_online", "refuse_delivery"}
REQUESTS = [  # the order the app handles them in
    "ask_human",
    "fix_address",
    "pay_online",
    "request_slot",
    "refuse_delivery",
    "ask_concession",
    "delivery_question",
]


def _w(words: str) -> set[str]:
    return set(words.split())


ORDINALS = {
    1: _w(
        "1 1st first pehla pehle pehli pahla pahli पहला पहली पहले mudhal muthal mudhalavathu "
        "முதல் முதலாவது முதலாவதாக"
    ),
    2: _w(
        "2 2nd second dusra dusri doosra doosri दूसरा दूसरी rendavathu rendaavathu rendavadhu irandavathu "
        "இரண்டாவது ரெண்டாவது"
    ),
    3: _w("3 3rd third teesra tisra teesri तीसरा तीसरी moonavathu moondravathu மூன்றாவது மூணாவது"),
    4: _w("4 4th fourth chautha chauthi चौथा चौथी naalavathu நான்காவது நாலாவது"),
}
CHOICE_FILL = _w(
    "option options opt number no num one wala wali waala waali वाला वाली please pls plz ok okay the i ill "
    "want choose prefer take ji haan yes sir bhai hai chahiye chalega select go with for is good fine thanks"
)
FILL = _w(
    "ko me mein main la le at in on the around by only hi ke ka ki se wala wali waala waali make it that this "
    "to better good fine would be will is for i its him then so but par lekin aur and also toh to pe hai hain "
    "do day time timing slot kizhamai kilamai கிழமை வாக்கில் मे में को के का की पर लेकिन तो है "
    "mattum than thaan aana ஆனா ஆனால் aagum pothum works work suits ok done instead"
)
YESFILL = FILL | _w(
    "kar karo kardo karna kijiye do dijiye rakho aage badhiye कर करो कर_दो दो दीजिए दीजिये कीजिए आगे बढ़िए "
    "pannunga pannuga pannu pannidunga pnnunga seiyunga பண்ணுங்க செய்யுங்க செய்யுங்கள் அப்படியே "
    "dhan dan தான் தாங்க அது go ahead confirm confirmed proceed everything uh um ah oh hmm g ga nga he h "
    "absolutely sure my me your you"
)
_YES = r"(?:yes|yeah|yep|ok|okay|sure|haan?|ji|theek hai|aama+|seri|sari|हाँ|हां|जी|ठीक है|ஆமா|ஆம்|சரி)"
GO_AHEAD = re.compile(  # "go ahead", "please do", "kar do", "yes. thank you so much". It must be the whole message
    r"^\W*(?:(?:" + _YES + r"|please|pls|thank you|thanks)[\s,.!]+)*"
    r"(?:go ahead|please do|do it|do that|kar ?do|kar dijiye|kar dijie|कर दो|कर दीजिए|कर दीजिये|pann?unga|pann?idunga"
    r"|பண்ணுங்க|பண்ணிடுங்க|" + _YES + r"[\s,.!]+(?:many )?(?:thanks|thank ?you)(?: so much| very much| a lot)?)"
    r"(?:[\s,.!]+(?:please|pls|now|ji|sir|madam|bhai|bhaiya|na|thanks|thank you))*[\s,.!]*$",
    re.I,
)
BOOK_IT = re.compile(  # a yes to a delivery time only, never to a return
    r"^\W*(?:(?:" + _YES + r"|please|pls|thank you|thanks)[\s,.!]+)*"
    r"(?:(?:please )?book (?:it|that|this)|book kar ?(?:do|dijiye)|बुक कर (?:दो|दीजिए|दीजिये)|book pann?(?:unga|idunga)"
    r"|புக் பண்(?:ணுங்க|ணிடுங்க))(?:[\s,.!]+(?:please|pls|now|ji|sir|madam|bhai|bhaiya|thanks|thank you))*[\s,.!]*$",
    re.I,
)
BUT = re.compile(  # "yes but", and the rest comes in the next message, or never. "par" and "aana" have other uses
    r"\b(?:but|however|though|lekin|magar|aanal|aanaal)\b|लेकिन|मगर|ஆனா"
    r"|(?:\b(?:yes|ok|okay|sure|haan?|ji|hai|sahi)|हाँ|हां|जी|है|सही)[\s,.]+(?:par|पर)(?=\W*$|[\s,.]+(?:pehle|पहले)\b)"
    r"|\b(?:yes|ok|okay|aama*|aam|aamaa?m|seri|sari)[\s,.]+aana\b",
    re.I,
)
NOT_THIS = re.compile(  # "book mat karo", "don't book": a no to what was read back, and nothing else in the message
    r"^\W*(?:(?:no|nahi|nahin|wait|hold on|ruko|iru|illa|नहीं|रुको|இல்ல|இருங்க)[\s,.!]+)*"
    r"(?:n|(?:do ?n['’]?o?t|do not) (?:book|do|save|change|return|send|confirm)(?: (?:it|this|that|now|yet))*"
    r"|(?:(?:book|return|save|wapas|abhi) )?mat (?:karo|karna|kijiye|kar)|(?:book |return |save )?pann?a(?:adh?|dh?|th)e+nga"
    r"|book panna (?:vendam|venam)|नो|(?:(?:बुक|वापस) )?मत (?:करो|करना|कीजिए)"
    r"|நோ|(?:(?:புக்|ரிட்டர்ன்) )?பண்ணாதீங்க|புக் பண்ண வேண்டாம்)(?:[\s,.!]+(?:please|pls|ji|sir|abhi|now))*\W*$",
    re.I,
)
MORE_YES = re.compile(  # never a yes to a return: _context looks at that first
    r"^\W*(?:ji|hn|hnji|sariya iru\w*|(?:enaku|enakku) ok(?:ay)?|samm?adham|जी|यस|(?:हाँ|हां|जी) (?:बुक )?(?:करो|कीजिए|कर दीजिए)"
    r"|हो जाएगा,? कर दो|சரியா(?:க)? இருக்கு|யெஸ்|எனக்கு ஓகே|முடிச்சிடுங்க|சம்மதம்)(?:[\s,.!]+(?:ji|sir|please|जी))*\W*$",
    re.I,
)
OTHER_TIME = re.compile(  # "I won't be home then", "time badlo": not this slot, and no other one named
    r"^\W*(?:(?:no|nahi|sorry|ok|illa|नहीं|இல்ல)[\s,.!]+)*(?:(?:please |pls )?(?:change|reschedule)(?: (?:it|the|this|my|time|slot|day|date|delivery))*"
    r"|(?:i|we) (?:want|need) (?:an?other|some other|a different) (?:day|time|slot|date)"
    r"|(?:i|we) (?:will not|won['’]?t|can['’]?t|cannot|am not|are not|['’]m not) (?:be )?(?:(?:at )?home|there|available|free)(?: (?:then|that day|at that time))?"
    r"|(?:that|this|the) (?:time|day|slot|date) (?:does not|doesn['’]?t|is not|isn['’]?t|won['’]?t) (?:suit|work|good|ok|possible|fine)(?: (?:for )?me)?"
    r"|wrong (?:time|day|slot|date)|not (?:this|that) (?:time|day|slot)"
    r"|(?:nahi chahiye (?:ye|yeh) (?:time|din)|(?:ye|yeh|is|us) (?:time|din) nahi(?: chahiye)?|(?:time|din|slot) (?:badlo|badal do|change karo|change kar do)|koi aur (?:din|time)|(?:nahi|nhi) ho (?:payega|paega)|theek nahi hai|(?:main |hum )?ghar (?:pe|par) nahi (?:rahunga|rahungi|rahenge|hoon))"
    r"|(?:indha|andha) (?:time|naal|neram) (?:vendam|venam)|(?:time |neram )?ma+(?:thth|th|tt)unga|(?:naan |naanga )?veetla (?:iruka |irukka )?ma+t+(?:en|om)|(?:idhu |ithu )?(?:enaku )?othu ?varadhu|(?:idhu )?(?:enaku )?ok illa|vera (?:oru )?(?:naal|time)"
    r"|(?:नहीं चाहिए (?:यह|ये) (?:समय|दिन)|(?:समय|दिन|टाइम) (?:बदलो|बदल दो|बदल दीजिए)|(?:मैं |हम )?घर पर नहीं (?:रहूँगा|रहूंगा|रहूँगी|रहेंगे|हूँ)|कोई और (?:दिन|समय))"
    r"|(?:(?:இந்த|அந்த) (?:நேரம்|நாள்) வேண்டாம்|(?:நேரம் |நாள் )?மாத்துங்க|(?:நான் |நாங்க )?வீட்டில் இருக்க மாட்ட(?:ேன்|ோம்)|(?:இது )?ஒத்து வராது|வேற (?:ஒரு )?(?:நாள்|நேரம்)))\W*$",
    re.I,
)
A_TIME = re.compile(
    r"\b(?:time|day|date|slot|home|din|ghar|naal|neram|veetla)\b|समय|टाइम|दिन|घर|நேரம்|நாள்|வீட்ட", re.I
)
BRING = re.compile(  # the parcel should come: no yes to a return, and no yes to a payment link
    r"\b(?:bring|deliver|come|give|keep|le aao|le aana|laa?o|de do|dedo|rakh (?:lo|lunga|lungi|lenge)|aa ?jao"
    r"|kondu ?va\w*|kudunga|kodunga|kudu)\b|ले आओ|लाओ|दे दो|रख (?:लो|लूँ|लूं|लें)|கொண்டு|குடு|கொடு",
    re.I,
)
SENDS = re.compile(r"\b(?:send|bhej\w*|bhe[jz]iye|anuppu\w*|anupu\w*)\b|भेज|அனுப்பு", re.I)
SEND_IT = re.compile(r"\b(?:send|bring|deliver|ship|get) (?:it|this|that|the|my)\b|\b(?:le aao|le aana|kondu ?vaa?nga)\b|ले आओ", re.I)
SPEAK = re.compile(
    r"\b(?:bol\w*|bata\w*|tell|say|speak|sol+u\w*|wait|ruk\w*|but|lekin|par|aana)\b|बोल|बता|रुक|लेकिन|சொல்|ஆனா",
    re.I,
)
OKSET = _w("POLITE GREET SEND COME DELIVER OCLOCK AFTER BEFORE YES CORRECT FUTV WANT NEXT CORR CHANGE PARCEL")
BADSET = _w(
    "DONT STOP NOWANT CANCEL REFUSEW RETURN PAYV ADDR PINW MSG CONTACT UNSUB BUSY REMOVE NUM WHEN WHERE WHY "
    "WHO WHAT HOWMUCH STATUS LATE LIE RUDE CAME NOTCAME PASTV REFUND DISC AB1 AB2"
)
DONTKNOW = re.compile(
    r"\b(pata nahi|pata nhi|nahi pata|nhi pata|maloom nahi|(do ?n['’]?o?t|not) (know|have)|no (landmark|idea)"
    r"|(koi )?landmark (\w+ )?(nahi|nhi|illa|illai|ille)|theriya\w*)\b|पता नहीं|मालूम नहीं|தெரிய(ாது|ல)"
    r"|(लैंडमार्क|लैंड मार्क|जगह)( \S+)? (नहीं|नही)|(லேண்ட்மார்க்|அடையாள\S*)( \S+)? (இல்ல|கிடையா)"
    r"|^\W*(?:none|nothing(?: near(?:by)?)?|(?:kuch|koi)(?: bhi)? (?:nahi|nhi)(?: hai)?|(?:edhuvum|onnum) ill\w*"
    r"|कुछ (?:नहीं|नही)(?: है)?|(?:எதுவும்|ஒன்றும்) இல்ல\S*)\W*$",
    re.I,
)

NONE = re.compile(
    r"^\W*(?:none|neither)(?: of (?:these|them|those|the (?:two|above)))?\W*$"
    r"|^\W*(?:not (?:these|those|them)|(?:dono|koi(?: bhi)?) (?:nahi|nhi|nahin)|rendum (?:vendam|venam))\W*$"
    r"|^\W*(?:दोनों|कोई) नहीं\W*$|^\W*(?:இரண்டும்|ரெண்டும்) (?:வேண்டாம்|வேணாம்)\W*$",
    re.I,
)
EITHER = re.compile(  # "any one", but not "is any one there?"
    r"\b(?:both|either|dono|any ?thing|any(?: ?one)?|rendu(?:m|me)|koi bhi)\b(?!(?: ?one| ?body)? (?:there|here)\b)"
    r"|दोनों|कोई भी|இரண்டும்|ரெண்டும்|எதுனாலும்",
    re.I,
)
MUMBLE = re.compile(r"\bsame to\b|^\W*h+m+\W*$|^\W*m+h*m+\W*$|ம்ம்|हम्म", re.I)
THINKING = re.compile(
    r"^\W*(?:maybe|may be|perhaps|not sure|shayad)\W*$|\blet me (?:check|see|think|ask)\b"
    r"|\b(?:dekh|soch) ?(?:ta|ti|kar|ke)\b|\byosi\w*|शायद|सोच कर|யோசி",
    re.I,
)
PLACEWORD = re.compile(
    r"\b(?:church|school|college|temple|mandir|masjid|mosque|gurudwara|gurdwara|kovil|koil|hospital|clinic"
    r"|pharmacy|bus stand|station|mall|park|bank|atm|gate|signal|tank|hall|office|market|shop|store|hotel"
    r"|restaurant|theatre|circle|chowk)\b|मंदिर|स्कूल|अस्पताल|கோவில்|பள்ளி|நிலையம்",
    re.I,
)
DATED = re.compile(  # "25th", "25 dec", "on 25". Not a time ("18:30", "5 pm") and not an amount
    r"\b\d{1,2} ?(?:st|nd|rd|th|tar[ei]+kh|thethi|thedhi|jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\b"
    r"|\b\d{1,2} ?(?:तारीख|तारिख|தேதி|ஆம் தேதி|ம் தேதி)|\b\d{1,2}/\d{1,2}\b"
    r"|(?<![\d:.₹])\b(?:1[3-9]|2\d|3[01])\b(?! ?(?:[:.]\d|h\b|hrs|am\b|pm\b|baje|बजे|mani|மணி|rs|rupe|%|min))",
    re.I,
)
SENTENCE = re.compile(  # "it is urgent" is not a landmark
    r"\b(?:i|it|is|am|are|was|we|you|need|want|have|will|hai|hoon|hu|tha|thi|mujhe|irukk\w*|iruk\w*)\b", re.I
)
STOPPISH = _w("STOP DONT ENOUGH UNSUB MSG CONTACT DISTURB SPAM NUM REMOVE LISTW CALL")
SPLIT = re.compile(
    r"(?<!\d)[,.;!\n।]+|[,.;!\n।]+(?!\d)|(?<=\?)"
    r"|\s(?:and|also|aur|plus|but|lekin|magar|और|लेकिन|मगर|மற்றும்|ஆனால்|&)\s",
    re.I,
)

# Words for "I", used to tell "I want it" from "don't want it".
SELF = _w(
    "i we me mujhe mujhko muje mjhe mujhay mereko merko hume humein hamein hamko humko main mai hum naan nan "
    "enaku enakku yenaku yenakku engaluku நான் எனக்கு எங்களுக்கு मुझे मुझको मुझ हमें हमको मेरे मैं हम"
)
# Tamil says "don't want" with another word, so a "no" before these belongs to the bot's question.
TAWANT = re.compile(r"^(?:v[ae]n+um|vendum|ve+num|வேணும்|வேண்டும்)")


def _tokens(t: str) -> list[str]:
    return [x for x in re.split(r"[\s.,!?;:()\"'।#\-]+", details.digits(t).lower()) if x]


def _whole_address(text: str) -> bool:
    """House number, landmark and pincode, and nothing else: "2 Stop Road, near Friday Market, Pune 411001". Its
    words are names, so "stop" and "Friday" mean nothing here. A part that reads like a wish for silence and holds no
    word for a street or a place is looked at in the usual way."""
    if "?" in text or len(text) > 200:
        return False
    said, rest = _only_address(text)
    e = details.extract(said)
    if rest or not (e["line1"] and e["landmark"] and e["pincode"]) or not re.match(r"\W*(?:\w+\W+){0,4}?\S*\d", e["line1"]):
        return False
    return not any(
        rules.predict(q)["act"] in ("opt_out", "refuse_delivery")
        for q in re.split(r"[,;\n]|\.\s", said)
        if q.strip() and not (details.STREET.search(q) or PLACEWORD.search(q) or re.match(r"\W*(?:near|opp|behind)\b", q, re.I))
    )


LAST_STOP = re.compile(r"\S\s+(?<!last )(?<!next )(?<!first )(?<!not )(?<!n't )(?:stop|unsubscribe)\W*$", re.I)
LETTER = re.compile(r"[^\W\d_]")
KNOWN_LETTER = re.compile("[A-Za-z\u00c0-\u024f\u0900-\u097f\u0b80-\u0bff]")  # Latin, Hindi and Tamil


def _unreadable(text: str) -> bool:
    """Is most of it in a script that neither reader has ever seen, such as Telugu or Urdu?"""
    letters = LETTER.findall(unicodedata.normalize("NFKC", text))
    return 2 * sum(not KNOWN_LETTER.match(x) for x in letters) > len(letters)


def _when(w: str) -> bool:
    return any(c[:2] in ("D_", "S_") for c in base._concepts(w))


def _swap(t: str) -> str:
    """'evening not morning' -> 'not morning, evening': the rules read 'evening not' as a no to the evening"""
    return re.sub(
        r"\b([a-z]+),? not (?:the |in the |on )?([a-z]+)\b",
        lambda q: f"not {q[2]}, {q[1]}" if _when(q[1].lower()) and _when(q[2].lower()) else q[0],
        t,
        flags=re.I,
    )


_CUT = re.compile(r"([,;!\n।]+|\.(?=\s)|\s(?:and|also|but|aur|lekin|और|लेकिन|மற்றும்|ஆனால்)\s)", re.I)
_WISH = ("COME", "SEND", "DELIVER", "CALL")
_TAIL = _w("D_TODAY D_TOM D_AFT S_M S_A S_E COME SEND DELIVER POLITE FUTV")


def _only_address(text: str) -> tuple[str, str]:
    """-> (the address, the rest). The rest is a delivery wish ("and please come on Friday morning") or says that
    there is no landmark. It must never be saved as part of an address."""
    pieces = _CUT.split(details.without_wish(text))
    kept = rest = ""
    for i in range(0, len(pieces), 2):
        x, before = pieces[i], pieces[i - 1] if i else ""
        m = base.Msg(x)
        place = PLACEWORD.search(x) or m.has("APART", "LANDMARK", "PLACE", "ADDR", "PINW")
        wish = Reader._dayslot(m) or m.has(*_WISH) and not re.search(r"\d", x)
        if DONTKNOW.search(x) and not re.search(r"\d", x) or m.toks and wish and not place:
            rest += f"{x}, "
            continue
        x, tail = _tail(x)
        kept += before * bool(kept) + x
        rest += tail
    return kept, rest


def _tail(x: str) -> tuple[str, str]:
    """'near the temple tomorrow evening' -> ('near the temple', 'tomorrow evening')"""
    words = x.split()
    n = len(words)
    known = lambda w: base._concepts(w.lower().strip(".,!?"))
    while n > 1 and known(words[n - 1]) & _TAIL:
        n -= 1
    if not any(c[:2] in ("D_", "S_") for w in words[n:] for c in known(w)):
        return x, ""
    return " ".join(words[:n]), " ".join(words[n:])


def _timed(x: str) -> bool:
    """Does this part really ask for a delivery time? 'No cash today' does not."""
    k = base.Msg(x)
    return k.has("COME", "SEND", "DELIVER") or not k.has("CASH", "MONEY", "PAYV", "HOME", "BUSY", "OFFICEW")


def _wants(m) -> bool | None:
    """Does the customer say they want the parcel? True, False, or None when it could be read both ways."""
    toks = m.toks
    wanting = [
        i
        for i, k in enumerate(toks)
        if "NOTNEEDTA" not in k.c
        and (
            k.c & {"WANT", "NEEDH"}
            or "TAKE" in k.c  # "I will take it"
            and any(q.w in SELF for q in toks[max(0, i - 3) : i])
        )
    ]
    other = ("STOP", "UNSUB", "MSG", "CONTACT", "SPAM", "DISTURB", "HUMAN", "NUM", "MONEY", "REFUND", "DISC")
    if not wanting or m.has(*other, "CALL"):
        return False
    j = wanting[-1]

    def no(k) -> bool:
        return bool(k.c & {"NEG", "DONT"})

    nos = [i for i in range(j) if no(toks[i])]
    tamil = bool(TAWANT.match(toks[j].w))
    if any(no(k) for k in toks[j + 1 : j + 3]) and not tamil:
        return False  # "chahiye nahi", "zarurat nahi hai"
    if nos and not tamil and not any(k.w in SELF for k in toks[nos[-1] + 1 : j]):  # "don't want"
        verbs = ("want", "wann", "need", "like", "take", "acce", "rece", "coll")
        if toks[j].w.isascii() and toks[j].w[:4] in verbs:
            return False
        # "nahi nahi chahiye" and "nahi bhai order chahiye" are two-sided
        return None if nos[-1] < j - 1 or len(nos) > 1 and nos[-2] == j - 2 else False
    back = [i for i, k in enumerate(toks) if k.c & {"RETURN", "CANCEL", "REFUSEW"}]
    if back and (back[-1] > j or not any(k.w in SELF for k in toks[back[-1] + 1 : j])):
        return False  # "I want to return it", "order cancel karna chahta hu"
    return None if m.has("NOWANT", "NOTNEEDTA", "CANCEL", "RETURN", "REFUSEW") else True


def _yes_to_return(m, text: str) -> bool:
    """May this be a yes to "Shall I return it?" A return cannot be undone, so a question about it, a wish to have
    the parcel ("I will take it", "send it to me") or "cancel the return" is not one."""
    text = text.replace("’", "'")
    if "?" in text or rules.RETURNQ.search(text) or rules.UNDORETURN.search(text) or rules.DENIED.search(text):
        return False
    if m.has("WHY", "WHAT", "WHO", "WHEN", "WHERE", "HOWMUCH", "CHARGE", "NEG", "DONT"):
        return False
    # "Yes, send" says two things here: send it back, or send it to me. Ask once more
    if not m.has("RETURN") and (SENDS.search(text) or BRING.search(text) or SEND_IT.search(text) or m.has("TAKE", "COME", "DELIVER")):
        return False
    if m.has("TAKE") and any(k.w in SELF for k in m.toks):  # "wapas main le lunga"
        return False
    # In Hindi and Tamil "don't want" is also a no to the return itself.
    return not m.has("NOWANT") or m.has("RETURN", "PARCEL", "ORDER")


def _ok(act: str, why: str, **more) -> dict:
    return dict(status="ok", acts=[act], why=why, **more)


def _address_and_time(rest: str) -> dict:
    m = base.Msg(rest)
    day, slot = base._day(m), base._slot(m)
    day = None if day in ("PAST", "UNCLEAR") else day
    if not day:
        return _ok("fix_address", "address_answer")
    return dict(status="ok", acts=["fix_address", "request_slot"], why="address_and_time", day=day, slot=slot)


def _unsure(why: str) -> dict:
    return dict(status="unsure", acts=[], why=why)


class Reader:
    def __init__(self, model_dir: Path = classifier.MODEL_DIR) -> None:
        """Loads both model files. Raises if one does not match its fingerprint."""
        self.model = classifier.load(Path(model_dir) / "model.json.gz")
        self.language = Language(classifier.load(Path(model_dir) / "language.json.gz"))
        self.model_version = self.model.version
        self.fingerprint = self.model.fingerprint
        cut = self.model.cutoffs
        self.sure = cut["off_topic_alone"]
        self.over = cut["off_topic_over_booking"]
        self.stop_hint = cut["stop_hint"]
        self.yes_sure = cut["clear_yes"]
        self.stop_in_address = cut["stop_in_address"]

    def classify(self, text: str) -> tuple[str, float, float]:
        """-> (type, confidence, chance it is a 'stop')"""
        return self.model.classify(text)

    # ---- the outer check. Nothing that comes in may make read() raise.
    def read(self, text: str, asked: Asked | None = None, chat_language: str = "en") -> Reading:
        language = "en"
        try:
            if chat_language in LANGS:
                language = chat_language
            if text is None:
                text = ""
            if not isinstance(text, str):
                return self._nothing("unsure", "bad_text", language)
            text = harmless.plain(text)
            language = self.language.reply(text[:MAX_CHARS], language)
            if len(text) > MAX_CHARS:
                return self._nothing("pause", "too_long", language)
            if validate.bad_question(asked):
                # A bad question must never hide a STOP, so the text is still read, as if nothing was asked.
                out = self._answer(text, {}, language)
                if out["status"] in ("stop", "pause"):
                    return out
                return self._nothing("unsure", "bad_question", language, out["signals"])
            return self._answer(text, asked or {}, language)
        except Exception as error:
            log.error("reader error: %s", type(error).__name__)  # never the text
            return self._nothing("unsure", "reader_error", language)

    def _nothing(self, status: str, why: str, language: str, signals: dict | None = None) -> Reading:
        """A Reading that asks for nothing."""
        return {
            "status": status,
            "acts": [],
            "day": None,
            "slot": None,
            "choice": None,
            "address": None,
            "missing": [],
            "maybe": [],
            "stop_hint": status in ("stop", "pause"),
            "ai_allowed": False,
            "why": why,
            "language": language,
            "model_version": self.model_version,
            "signals": signals or {},
        }

    # ---- the reader
    def _answer(self, text: str, asked: dict, language: str) -> Reading:
        kind = asked.get("kind")
        calm = harmless.calm(silence.without_denial(text)) if silence.DENIAL.search(text) else harmless.calm(text)
        clean = _swap(calm)
        m = base.Msg(clean)
        p = rules.predict(clean)
        c = self.classify(clean)
        out, threat = None, False
        if harmless.asks_who(text):
            out = _ok("off_topic", "who_are_you")
        elif silence.denies(text):  # "I did not say stop"
            out = _ok("off_topic", "not_a_stop")
        elif not (threat := harmless.threat(text) or silence.wanted(text)):
            if _whole_address(text):
                out = _ok("fix_address", "whole_address")
            elif kind:
                out = self._context(text, clean, m, p, c, asked)
            if out is None and kind != "confirm" and OTHER_TIME.match(text) and A_TIME.search(text):
                out = _ok("request_slot", "another_time", day="UNCLEAR")
        if out is None:
            out = self._open(clean, m, p, c)
            if out["status"] not in ("stop", "pause") and threat:
                out = dict(status="pause", acts=[], why="stop_hint")
            # Asked something, and a short reply of known words with no stop word in it:
            # ask again instead of pausing.
            if calm != text and out["status"] == "pause" and p["act"] != "opt_out" and not m.all & STOPPISH:
                out = _unsure("harmless_words")  # what looked like a STOP was "bus stop" or "my phone was off"
            if (
                kind
                and not threat
                and out["status"] == "pause"
                and p["act"] != "opt_out"
                and (c[0] != "opt_out" or THINKING.search(text))
                and not m.all & STOPPISH
                and (THINKING.search(text) or len(m.toks) <= 8 and all(k.c or k.w in FILL for k in m.toks))
            ):
                out = _unsure("short_reply")
            # A yes can lead to a booking, so only _yes() may give one: every word must be understood.
            # The only other way is both readers agreeing, the classifier very sure,
            # and no question, change, time or number.
            if (
                kind == "confirm"
                and out["acts"] == ["confirm"]
                and not (
                    c[1] >= self.yes_sure
                    and "?" not in text
                    and not SPEAK.search(text)
                    and not MUMBLE.search(text)
                    and not any(x.isdigit() for x in text)
                    and not m.has("WHO", "WHAT", "WHY", "WHEN", "WHERE", "HOWMUCH")
                    and not m.has("NEG", "DONT", "NOWANT", "WRONG", "CHANGE", "LATE", "STATUS", "AFTER", "BEFORE")
                    and not any(c2[:2] in ("D_", "S_") for c2 in m.all)
                )
            ):
                out = _unsure("not_a_clear_yes")
        if out["acts"] == ["confirm"] and kind == "confirm" and BUT.search(text):
            out = _unsure("yes_with_condition")
        pending = asked.get("pending", {}).get("act") if kind == "confirm" else None
        if out["acts"] == ["confirm"] and pending == "pay_online" and BRING.search(text):
            out = _unsure("keep_or_return")
        returning = pending == "refuse_delivery"
        if out["acts"] == ["confirm"] and returning and not _yes_to_return(m, text):
            out = _unsure("keep_or_return")
        if "opt_out" not in (p["act"], c[0]) and out["why"] not in ("who_are_you", "not_a_stop") and out["status"] != "pause":
            out = everyday.second_look(clean, m, out, asked, _wants(m)) or out
        # One known word in it, such as "ok", says little. An address is read back, so that may stay.
        if out["status"] in ("ok", "unsure") and "fix_address" not in out["acts"] and _unreadable(text):
            out = _unsure("unreadable")
        signals = {
            "rules_act": p["act"],
            "clf_act": c[0],
            "clf_conf": round(c[1], 4),
            "clf_stop": round(c[2], 4),
            **{f"rules_{k}": p[k] for k in ("day", "slot") if p[k]},  # for the desk, if we were not sure
            "rules_version": RULES_VERSION,
        }
        return self._finish(text, m, out, asked, language, signals)

    # ---- small parsers that must explain the whole message
    @staticmethod
    def _choice(text: str, n: int) -> int | None:
        """-> option number, 0 if a number is given that cannot be used, None if this is not a plain choice"""
        hit = set()
        rest = []
        for x in _tokens(text):
            k = next((k for k, s in ORDINALS.items() if x in s), None)
            if k:
                hit.add(k)
            elif x == "last":
                hit.add(n)
            elif x.isdigit():
                hit.add(int(x))
            else:
                rest.append(x)
        if not hit or any(x not in CHOICE_FILL for x in rest):
            return None
        return hit.pop() if len(hit) == 1 and max(hit, default=99) <= n else 0

    @staticmethod
    def _dayslot(m, neg: bool = False) -> tuple[str | None, str | None] | None:
        """-> (day, slot) if the message holds nothing but a day or a slot"""
        for k in m.toks:
            d = {c for c in k.c if c[:2] in ("D_", "S_") and c not in ("D_PAST", "D_WEEKEND")}
            if d or k.w in FILL or k.n is not None and k.n <= 23 or neg and "NEG" in k.c:
                continue
            if k.c & BADSET or not k.c & OKSET:
                return None
        if neg and m.has("NEG") and m.has("COME", "SEND", "DELIVER"):
            return None
        d, s = base._day(m), base._slot(m)
        d = None if d in ("PAST", "UNCLEAR") else d
        return (d, s) if d or s else None

    @staticmethod
    def _yes(m, text: str, pend: str | None) -> bool:
        ok = _w("YES CORRECT SAMEW POLITE") | (
            {"ADDR", "PINW"}
            if pend == "fix_address"
            else {"SEND", "LINK", "PAYV", "UPI", "ONLINE"}
            if pend == "pay_online"
            else {"RETURN", "SEND", "TAKE"}
            if pend == "refuse_delivery"
            else {"SEND", "COME", "DELIVER"}
        )
        return (
            "?" not in text
            and not MUMBLE.search(text)
            and m.has("YES", "CORRECT", "SAMEW")
            and all(k.c & ok or k.w in YESFILL for k in m.toks)
            and not m.has("NEG", "DONT", "WRONG", "CHANGE", "STOP")
        )

    @staticmethod
    def _no(m, text: str, vendam: bool = False) -> bool:
        """`vendam`: Tamil "don't want" is a plain no too. It is not when we ask about sending the parcel back."""
        no = {"NEG", "NOWANT"} if vendam else {"NEG"}
        return (
            "?" not in text
            and m.has(*no)
            and all(k.c & {*no, "POLITE"} or k.w in FILL for k in m.toks)
            and not m.has("YES")
        )

    # ---- answers that only make sense because of what the bot asked
    def _context(self, text, clean, m, p, c, asked) -> dict | None:
        kind = asked["kind"]
        act = p["act"]
        pend = asked.get("pending")
        pend = pend if isinstance(pend, dict) else {}
        if kind == "confirm" and NOT_THIS.match(text):
            return _ok("deny", "plain_no")
        if kind == "confirm" and pend.get("act") not in (None, "refuse_delivery") and MORE_YES.match(text):
            return _ok("confirm", "plain_yes")
        if pend.get("act") == "request_slot" and OTHER_TIME.match(text):
            return _ok("deny", "another_time")
        if act == "opt_out":
            return None
        if kind in ("slot", "day") and NONE.search(text):
            return _ok("request_slot", "another_time", day="UNCLEAR") if kind == "slot" else _unsure("none_of_the_days")
        if kind in ("slot", "day") and EITHER.search(text) and len(m.toks) <= 6 and not m.all & STOPPISH:
            return _unsure("either_is_fine")
        if kind == "choice":
            options = asked["options"]
            n = self._choice(text, len(options))
            if n:
                picked = options[n - 1]
                return _ok(
                    picked["act"],
                    "picked_option",
                    day=picked.get("day"),
                    slot=picked.get("slot"),
                    choice=n,
                    said="",
                )
            if n == 0:
                return _unsure("bad_option_number")
            if NONE.search(text):
                return _ok("deny", "none_of_the_options")
            if EITHER.search(text) and len(m.toks) <= 6 and not m.all & STOPPISH:
                return _unsure("either_is_fine")
            if self._yes(m, text, None):
                if options[0] == {"act": "request_slot"} and options[1:] == [{"act": "refuse_delivery"}]:
                    return _ok("request_slot", "still_wants_it", choice=1)
                return _unsure("yes_to_which_one")
            if self._no(m, text):
                return _ok("deny", "none_of_the_options")
            q = re.match(
                r"^\W*(?:option )?(\d)\W*\s(?:but|and|also|lekin|par|aur)\s+(.+)$", details.digits(text), re.I
            )
            if q and 1 <= int(q[1]) <= len(options):
                r = self._open(q[2], base.Msg(q[2]), rules.predict(q[2]), self.classify(q[2]))
                o = options[int(q[1]) - 1]
                if r["status"] != "ok" or set(r["acts"]) & {"refuse_delivery", "request_slot"}:
                    return r if r["status"] in ("stop", "pause") else _unsure("choice_plus_unclear")
                return dict(
                    r,
                    said=q[2],
                    acts=[o["act"]] + r["acts"],
                    day=o.get("day"),
                    slot=o.get("slot"),
                    choice=int(q[1]),
                    why="option_and_more",
                )
        ds = None if DATED.search(details.digits(text)) else self._dayslot(m, neg=kind == "confirm")
        if kind == "slot" and not ds:
            toks = _tokens(text)
            h = [int(x) for x in toks if x.isdigit()]
            if len(h) == 1 and 1 <= h[0] <= 12 and all(x.isdigit() or x in FILL | CHOICE_FILL for x in toks):
                ds = (None, "morning" if 9 <= h[0] < 12 else "evening" if 5 <= h[0] < 9 else "afternoon")
        if kind == "confirm":
            if pend.get("act") == "refuse_delivery":
                denied = text.replace("’", "'")
                if rules.NOTCANCEL.search(denied) or rules.DENIED.search(denied):
                    return None if p["day"] else _ok("deny", "keep_the_parcel")
                w = _wants(m)
                if (
                    w
                    and act in ("refuse_delivery", "deny", "unclear", "request_slot", "delivery_question")
                    and not p["day"]
                    and not p["slot"]
                    and all(k.c or k.w in FILL | SELF for k in m.toks)
                ):
                    return _ok("deny", "wants_parcel")
                if w is not False and act in ("refuse_delivery", "deny", "unclear"):
                    return _unsure("keep_or_return")
                if act == "refuse_delivery":
                    if (m.has("YES", "RETURN") or m.has("NOWANT", "NOTNEEDTA")) and not m.has("NEG", "DONT"):
                        return _ok("confirm", "repeats_return")
                    return _unsure("cancel_what") if m.has("CANCEL") else None
            booking = pend.get("act") == "request_slot"
            if self._yes(m, text, pend.get("act")) or GO_AHEAD.match(text) or booking and BOOK_IT.match(text):
                return _ok("confirm", "plain_yes")
            if self._no(m, text, vendam=pend.get("act") != "refuse_delivery"):
                return _ok("deny", "plain_no")
            if ds and pend.get("act") == "request_slot":
                if (
                    m.has("YES", "CORRECT")
                    and ds[0] in (None, pend.get("day"))
                    and ds[1] in (None, pend.get("slot"))
                ):
                    # The courier stores a day and a slot, no hour: "yes, but after 8 pm" would lose the condition.
                    if m.has("AFTER", "BEFORE", "OCLOCK") or any(k.n is not None for k in m.toks):
                        return _unsure("yes_with_condition")
                    return _ok("confirm", "yes_same_time")
                return _ok(
                    "request_slot",
                    "changes_time",
                    day=ds[0] or pend.get("day"),
                    slot=ds[1] or pend.get("slot"),
                )
            if "?" in text and self._yes(m, text.replace("?", ""), pend.get("act")):
                return _unsure("question_not_yes")
            if (  # the street, sent after we had read the address back without it
                pend.get("act") == "fix_address"
                and c[0] not in ("opt_out", "refuse_delivery", "abuse")
                and "?" not in text
                and len(m.toks) <= 8
                and not ds
                and not m.has("NEG", "NOWANT", "CANCEL", "DONT", "YES", "RETURN")
                and any(details.extract(text)[k] for k in ("street", "landmark"))
            ):
                return _ok("fix_address", "street")
        if kind == "address":
            miss = asked.get("missing") or ["line1", "landmark", "pincode"]
            if LAST_STOP.search(clean):  # "..., Pune 411001 stop". Never save it, and never go on as if it was not said
                return dict(status="pause", acts=[], why="stop_hint")
            said, rest = _only_address(text)
            e = details.extract(said)
            if DONTKNOW.search(text) and not (e["pincode"] or e["line1"]):
                return _ok("deny", "part_unknown")
            part = e["pincode"] or e["rejected"] or e["problem"] or e["line1"] or e["landmark"] or e["street"]
            # A misspelt "stop" or a refusal must never be saved as part of an address.
            if re.match(r"\W*(how|what|why|when|who|where)\b", text, re.I):
                return None
            place = (
                PLACEWORD.search(clean)
                and len(m.toks) <= 5
                and not m.all & (STOPPISH | {"RETURN", "CANCEL", "NOWANT", "NEG", "SEND"})
                and act != "opt_out"
            )
            if not place and (
                c[0] == "opt_out"
                and (c[1] >= self.stop_in_address or not part)
                or not part
                and (c[2] >= self.stop_hint or c[0] == "refuse_delivery")
            ):
                return None
            if (
                act in ("fix_address", "unclear", "off_topic", "deny", "request_slot", "delivery_question")
                and (e["pincode"] or e["rejected"] or e["problem"])
                or act == "fix_address"
            ):
                return _address_and_time(rest)
            asks = "?" in text or m.has("WHEN", "WHERE", "WHY", "WHO", "WHAT", "HOWMUCH")
            if (
                (place or act in ("unclear", "off_topic", "deny", "request_slot"))
                and not asks
                and not ds
                and len(m.toks) <= 8
                and not m.has("NEG", "NOWANT", "CANCEL", "DONT", "YES", "SAMEW")
                and not all(k.c & {"GREET", "POLITE"} for k in m.toks)
                and (
                    len(miss) == 1
                    and miss[0] != "pincode"
                    or e["line1"]
                    or e["landmark"]
                    or e["street"]
                    or "landmark" in miss
                    and "line1" not in miss
                    and not SENTENCE.search(text)
                )
            ):
                return _address_and_time(rest)
        elif ds and kind != "confirm":
            d, s = ds
            if kind == "choice":
                fits = [
                    (i, o)
                    for i, o in enumerate(asked["options"], 1)
                    if o["act"] == "request_slot"
                    and (o.get("day") or o.get("slot"))
                    and d in (None, o.get("day"))
                    and s in (None, o.get("slot"))
                ]
                if len(fits) == 1:
                    i, o = fits[0]
                    return _ok(
                        "request_slot", "described_option", day=o.get("day"), slot=o.get("slot"), choice=i
                    )
                if fits:
                    return _unsure("fits_several_options")
            else:
                d, s = d or asked.get("day"), s or asked.get("slot")
            return _ok("request_slot", "names_time", day=d, slot=s)
        if kind in ("slot", "day", "choice") and self._yes(m, text, None):
            return _unsure("yes_to_which_one")
        return None

    # ---- what the two readers make of the message by itself
    def _open(self, text, m, p, c) -> dict:
        a, b = p["act"], c[0]
        parts = [x.strip() for x in SPLIT.split(text) if x and len(x.split()) > 1 or x and len(x.strip()) > 3]
        sides = []  # (what the rules say, what the classifier says) about each part of the message
        if len(parts) > 1:
            sides = [
                (q, self.classify(x))
                for x in parts
                for q in [rules.predict(x)]
                if (q["act"] != "request_slot" or _timed(x))
                and (len(x.split()) > 1 or q["act"] not in ("delivery_question", "ask_human"))
            ]
        if a == b == "opt_out":
            return dict(status="stop", acts=["opt_out"], why="both_say_stop")
        if (
            a == "opt_out"
            or b == "opt_out"
            or c[2] >= self.stop_hint
            or any(r["act"] == "opt_out" for r, _ in sides)
        ):
            if a == b and a in ("abuse", "ask_human"):
                # one reply, then silence until a person checks
                return _ok(a, "agree_with_stop_hint", stop_hint=True)
            return dict(status="pause", acts=[], why="stop_hint")
        if "refuse_delivery" in (a, b) and rules.UNDORETURN.search(text):
            return _unsure("cancel_what")
        denied = rules.DENIED.search(text) or rules.NOTTHATDAY.search(text)
        wants = _wants(m) is not False and not rules.NOTCANCEL.search(text)
        if "refuse_delivery" in (a, b) and (denied or wants):
            return dict(status="unsure", acts=[], maybe=["request_slot"], why="may_want_parcel")
        firm = {r["act"] for r, q in sides if r["act"] == q[0]} & set(REQUESTS)
        hint = {r["act"] for r, q in sides if r["act"] != q[0]} & set(REQUESTS)
        if a == b != "unclear":
            acts = {a} | (firm if a not in ("confirm", "deny") or firm else set())
            why = "readers_agree"
        elif len(firm) > 1 and {a, b} <= firm:
            acts = firm
            why = "readers_agree_on_parts"
        # Only off-topic may be settled by the classifier alone, with a stricter cutoff
        # when the rules read a booking type.
        elif b == "off_topic" and c[1] >= (self.sure if a == "unclear" else self.over if a in BOOKING else 2):
            acts = {b}
            why = "classifier_alone"
        else:
            return dict(
                status="unsure",
                acts=[],
                maybe=sorted({a, b, *firm} - {"unclear"}),
                why="readers_disagree" if a != b else "readers_lost",
            )
        if len(acts) > 1:
            acts -= {"confirm", "deny", "off_topic", "abuse"}
        if "refuse_delivery" in acts and (len(acts) > 1 or "request_slot" in hint | firm):
            return dict(status="unsure", acts=[], maybe=sorted(acts), why="refuses_and_asks")
        day, slot = p["day"], p["slot"]
        if "request_slot" in acts and not day and not slot:
            for r, _ in sides:
                if r["act"] == "request_slot":
                    day, slot = day or r["day"], slot or r["slot"]
        if (
            "request_slot" not in acts
            and day not in (None, "PAST", "UNCLEAR")
            and a in ("fix_address", "pay_online", "ask_concession")
            and m.has("COME", "SEND", "DELIVER")
        ):
            hint.add("request_slot")
        return dict(
            status="ok",
            acts=sorted(acts, key=lambda x: REQUESTS.index(x) if x in REQUESTS else -1),
            day=day,
            slot=slot,
            maybe=sorted(hint - acts - {"delivery_question"}),
            why=why,
        )

    def _finish(self, text, m, out, asked, language, signals) -> Reading:
        status, acts, maybe = out["status"], out["acts"], out.get("maybe", [])
        day, slot = out.get("day"), out.get("slot")
        missing: list[str] = []
        address = None
        if "request_slot" not in acts + maybe:
            day = slot = None
        if "request_slot" in acts:
            if DATED.search(details.digits(text)) and day in (None, "UNCLEAR"):
                day = "UNCLEAR"  # they named a date: ask, do not put the day we asked about in its place
            elif asked.get("kind") == "slot" and day in (None, "UNCLEAR"):
                day = asked.get("day")
            if asked.get("kind") == "day" and not slot:
                slot = asked.get("slot")
            missing = [k for k, v in (("day", day), ("slot", slot)) if v in (None, "UNCLEAR", "PAST")]
        if "fix_address" in acts:
            said, _ = _only_address(
                out.get("said", text)
            )  # the number of a menu choice is not a house number
            e = details.extract(said)
            w = asked.get("missing") if asked.get("kind") == "address" else None
            plain = re.sub(r"\s+", " ", said).strip(" .,")
            if (
                w
                and len(w) == 1
                and not e["pincode"]
                and not e["rejected"]
                and not e[w[0]]
                and (w[0] == "landmark" or w[0] == "line1" and any(x.isdigit() for x in plain))
            ):
                e.update(line1=None, landmark=None)
                e[w[0]] = plain or None
                e["street"] = None
            elif (
                w
                and "landmark" in w
                and "line1" not in w
                and not (e["pincode"] or e["rejected"] or e["landmark"] or e["street"])
            ):
                e.update(line1=None, landmark=plain or None)
            address = {k: e[k] for k in ("line1", "landmark", "pincode", "rejected", "problem", "street")}
            missing += [k for k in w or ("line1", "landmark", "pincode") if not e[k]]
        # Anything that might hold an address or phone number stays on our server.
        ai_allowed = (
            status == "unsure"
            and asked.get("kind") != "address"
            and len(text) <= 160
            and not any(x.isdigit() for x in text)
            and not m.has("ADDR", "PINW", "APART", "LANDMARK", "PLACE")
        )
        return {
            "status": status,
            "acts": acts,
            "day": day,
            "slot": slot,
            "choice": out.get("choice"),
            "address": address,
            "missing": missing,
            "maybe": maybe,
            "stop_hint": status in ("stop", "pause") or out.get("stop_hint", False),
            "ai_allowed": ai_allowed,
            "why": out["why"],
            "language": language,
            "model_version": self.model_version,
            "signals": signals,
        }
