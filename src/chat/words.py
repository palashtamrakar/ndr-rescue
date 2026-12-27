"""Two small word lists for messages the reader is unsure about. They never decide a booking or a STOP."""

import re

THANKS = {
    "thanks", "thank you", "thank you so much", "thanks a lot", "shukriya", "dhanyavaad", "dhanyavad", "dhanyawad",
    "nandri", "mikka nandri", "romba nandri", "धन्यवाद", "शुक्रिया", "बहुत धन्यवाद", "बहुत शुक्रिया", "நன்றி", "மிக்க நன்றி",
    "ரொம்ப நன்றி",
}  # fmt: skip
LANGUAGE_NAMES = {
    "en": {"english", "inglish", "angrezi", "अंग्रेजी", "अंग्रेज़ी", "इंग्लिश", "ஆங்கிலம்", "ஆங்கிலத்தில்", "இங்கிலீஷ்"},
    "hi": {"hindi", "हिंदी", "हिन्दी", "ஹிந்தி", "இந்தி"},
    "ta": {"tamil", "tamizh", "तमिल", "தமிழ்", "தமிழில்"},
    "hinglish": {"hinglish"},
    "tanglish": {"tanglish"},
}
LANGUAGE_WORDS = {
    "in", "only", "please", "pls", "plz", "language", "me", "mein", "main", "la", "bhasha", "speak", "talk", "write",
    "reply", "bolo", "boliye", "likho", "likhiye", "pesunga", "sollunga", "में", "भाषा", "बोलो", "बोलिए", "लिखो", "लिखिए", "कृपया",
    "மொழி", "பேசுங்கள்", "எழுதுங்கள்",
}  # fmt: skip
# Everyday words that mean nothing in English. One is enough, but only while the language is not known.
ROMAN = {
    "hinglish": {
        "haan", "haanji", "nahi", "nahin", "kal", "aaj", "parso", "parson", "shaam", "subah", "dopahar", "chahiye",
        "bhej", "bhejo", "bhejna", "bhejiye", "karo", "kardo", "kijiye", "hai", "mujhe", "theek", "thik", "sahi",
        "abhi", "baad", "wapas", "kya", "mera", "paise", "ghar", "ka", "tha", "thi", "galat", "hoon", "raha",
        "karna", "kab", "aap",
    },
    "tanglish": {
        "naalai", "naalaiku", "nalaikku", "inniku", "innaiku", "maalai", "saayangalam", "kaalai", "kaalaila",
        "mathiyam", "aama", "aamaam", "illai", "venum", "vendam", "vendaam", "vaanga", "anuppunga", "pannunga",
        "seri", "enakku",
    },
}  # fmt: skip


LINK = re.compile(r"\blink\b|लिंक|லிங்க்|இணைப்பு", re.I)
NO_LINK = re.compile(r"\b(?:don'?t|do not|no need|stop|mat|vendam|vendaam)\b|मत |नहीं चाहिए|வேண்டாம்", re.I)
WHY = re.compile(
    r"\bwhy\b[^.!?]{0,40}\b(?:not|n't|never|didn'?t|wasn'?t|fail\w*|late)\b|\bwhat (?:happened|went wrong)\b"
    r"|\bkyu?n?\b[^.!?]{0,40}\b(?:nahi|nahin|nhi)\b|\b(?:nahi|nahin|nhi)\b[^.!?]{0,40}\bkyu?n?\b|\bkya hua\b"
    r"|\byen\b[^.!?]{0,40}\b(?:\w*(?:ala|alai|ale)|illa\w*)\b|\benna aachu\b"
    r"|क्यों[^।.!?]{0,40}(?:नहीं|नही)|(?:नहीं|नही)[^।.!?]{0,40}क्यों|क्या हुआ|ஏன்[^.!?]{0,40}(?:இல்லை|வில்லை|ல)|என்ன ஆச்சு",
    re.I,
)


_BEFORE = (  # "call me before coming" in five languages. A wish for the delivery, and not for a talk now
    r"(?:(?:and|but|also|just|only|aur|lekin|par|bas|aana|\+) )*(?:please |pls |plz |kindly |can you |could you )*"
    r"(?:(?:ask|tell) (?:the |your )?(?:\w+ ){0,2}?(?:boy|guy|man|driver|rider|agent|person|him|them) to )?"
    r"(?:(?:the |your )?(?:delivery )?(?:boy|guy|man|driver|rider|agent) (?:should|must|can|has to|to) )?(?:please )?"
    r"(?:(?:call|phone|ring)(?: me| us)?(?: (?:once|first|on this number))?|give (?:me |us )?a (?:call|ring))"
    r" (?:(?:\d+|ten|five|half an|an|one|some|a few) ?(?:min\w*|hours?|time) )?"
    r"(?:(?:before|when|once|after|as soon as|while)(?: (?:you|u|he|they|the (?:driver|boy|guy|parcel)|it|your boy|is|are|r|have|has)){0,3}"
    r" (?:com(?:e|es|ing)|arriv\w+|reach\w*|deliver(?:y|ing|s)?|leav(?:e|es|ing)|start\w*|near(?:by)?|outside|close|on the way|here|at the gate|downstairs)"
    r"|(?:on|upon) (?:arrival|arriving|reaching|the way)|before (?:the )?delivery)(?: here| home| there| it| at the gate)?",
    r"(?:(?:aur|and|lekin|par|but|please|pls|bas) )*(?:ek baar |mujhe |pehle )*(?:call|phone|fone) (?:kar ?ke|karke|kr ?ke|karkey)"
    r"(?: hi)? (?:aana|ana|aao|aaiye\w*|aaye|aayein|aana|aa jana|bhejna|bhejo|lana|laana|dena)",
    r"(?:(?:aur|and|lekin|par|but|please|pls|bas) )*(?:aane|ane|aanay|pahu[n]?chne|nikalne|delivery) (?:se|ke) (?:pehle|pahle|phle)"
    r"(?: mujhe| ek baar| please| ek)* (?:call|phone|fone)(?: (?:kar ?\w*|kr ?\w*|kijiye\w*))?(?: (?:dena|dijiye\w*|do|lena))?",
    r"(?:(?:और|लेकिन|पर|बस|कृपया|प्लीज़|प्लीज) )*(?:एक बार |मुझे |पहले )*(?:फ़ोन|फोन|कॉल) (?:करके|कर के)(?: ही)?"
    r" (?:आना|आइए\w*|आएं|आएँ|आओ|आ जाना|भेजना|लाना)",
    r"(?:(?:और|लेकिन|पर|बस|कृपया|प्लीज़|प्लीज) )*(?:आने|पहुँचने|पहुंचने|निकलने|डिलीवरी) (?:से|के) पहले(?: मुझे| एक बार| कृपया)*"
    r" (?:फ़ोन|फोन|कॉल)(?: (?:करना|करें|कीजिए\w*|करो|कर))?(?: (?:देना|दीजिए\w*|दें|दो|लेना))?",
    r"(?:(?:please|pls|but|and|aana|mattum) )*(?:oru (?:thadava|vaati|murai) |enakku |munnadi(?:ye)? )*(?:call|phone|fone)"
    r" (?:pann?i(?:ttu|tu|t)?|panni ?ttu)(?: \w+)? ?(?:vaa?ng[ae]\w*|vara\w*|vaa|kondu ?vaa?nga)",
    r"(?:(?:please|pls|but|and|aana) )*(?:vara(?:dhuku|thuku|dhukku|rathukku|radhukku|dhuku)?|varu?radhukku|varum) ?(?:ku )?"
    r"(?:munnadi|munnaadi|munadi|mun|munna|podhu|pothu|bodhu)(?: (?:enakku|oru|please|vaati|thadava))* (?:call|phone|fone)"
    r"(?: (?:pann?\w*|seiy?\w*|adi\w*))?",
    r"(?:(?:ஆனா|தயவுசெய்து|ப்ளீஸ்) )*(?:ஒரு (?:தடவை|முறை) |எனக்கு )*(?:போன்|ஃபோன்|கால்) (?:பண்ணிட்டு|பண்ணி|செய்துவிட்டு|செய்து)"
    r" (?:வாங்க|வாருங்கள்|வரவும்|வரணும்|கொண்டு வாங்க)",
    r"(?:(?:ஆனா|தயவுசெய்து|ப்ளீஸ்) )*(?:வர்றதுக்கு|வருவதற்கு|வரதுக்கு|வரும்|வர) (?:முன்னாடி|முன்பு|முன்|போது)(?: (?:எனக்கு|ஒரு|தடவை|முறை))*"
    r" (?:போன்|ஃபோன்|கால்)(?: (?:பண்ணுங்க|பண்ணவும்|செய்யுங்கள்|செய்யவும்|பண்ணுங்கள்))?",
)
CALL_FIRST = re.compile(rf"(?<!\w)(?:{'|'.join(_BEFORE)})(?![\w\u0900-\u097f\u0b80-\u0bff])", re.I)
NOT_A_WISH = re.compile(  # "why did nobody call before coming?", "do not call me when you reach"
    r"\b(?:why|did|never|nobody|no ?one|not|\w+n'?t|without|bina|stop|band|mat|nahi|nahin|nhi|illa\w*|vend\w*|\w*adh?e+nga)\b"
    r"|^\W*(?:will|do|does|is|kya)\b|नहीं|मत|क्यों|क्या|बिना|வேண்டாம்|இல்ல|ஏன்|பண்ணாதீங்க|பண்ணல",
    re.I,
)


def _call_first(text: str) -> re.Match | None:
    m = CALL_FIRST.search(text)
    if not m or len(text) > 500:
        return None
    start = max(text.rfind(c, 0, m.start()) for c in ".!?,\n।") + 1  # the part of the message that holds the wish
    end = min([i for c in ".!?,\n।" if (i := text.find(c, m.end())) >= 0] or [len(text)])
    return None if NOT_A_WISH.search(text[start:end].replace("’", "'")) else m


def wants_call_first(text: str) -> bool:
    """ "Call me before coming." The desk gets it as a task. "Please call me" is a wish for a person, and not this."""
    return _call_first(" ".join(text.split())) is not None


def without_call_first(text: str) -> str:
    """The rest of the message, for the reader."""
    text = " ".join(text.split())
    m = _call_first(text)
    if not m:
        return text
    rest = f"{text[: m.start()].rstrip()} {text[m.end() :].lstrip()}".strip()
    rest = re.sub(r"(?:[\s,.;]|\b(?:and|but|also|aur|lekin|par|aana|please|pls)\b)+$", "", rest, flags=re.I)
    return re.sub(r"^(?:[\s,.;!]|\b(?:and|but|also|aur|lekin|par|aana|please|pls|thanks)\b)+", "", rest, flags=re.I)


def wants_link(text: str) -> bool:
    """Asks for the payment link, for example once more. The bot has it, so nobody has to look for it."""
    return len(text) <= 120 and bool(LINK.search(text)) and not NO_LINK.search(text.replace("’", "'"))


def asks_why(text: str) -> bool:
    """ "Why was it not delivered?" We know the reason, so the answer says it."""
    return bool(WHY.search(text.replace("’", "'")))


def named_language(text: str) -> str | None:
    """A message that only names a language, like "Hindi please", is a wish for it. The reader is not made for that, and
    takes "हिंदी" for a possible STOP. One word more that we do not know, and the reader decides."""
    said = re.sub(r"[^\w\s\u0900-\u097f\u0b80-\u0bff]+", " ", text.casefold()).split()
    found = {language for language, names in LANGUAGE_NAMES.items() if names & set(said)}
    known = LANGUAGE_WORDS.union(*LANGUAGE_NAMES.values())
    return found.pop() if len(found) == 1 and len(said) <= 5 and set(said) <= known else None


def is_thanks(text: str) -> bool:
    return (
        " ".join(re.sub(r"[.!,\s\U0001F300-\U0001FAFF\u2764\ufe0f]+", " ", text).split()).casefold() in THANKS
    )


def roman_language(text: str) -> str | None:
    """Hinglish or Tanglish if the message holds words of just one of them."""
    said = set(re.findall(r"[a-z]+", text.casefold()))
    found = [language for language, words in ROMAN.items() if said & words]
    return found[0] if len(found) == 1 else None
