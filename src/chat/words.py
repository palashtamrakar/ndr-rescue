"""Two small word lists for messages the reader is unsure about. They never decide a booking or a STOP."""

import re

THANKS = {
    "thanks", "thank you", "thank you so much", "thanks a lot", "shukriya", "dhanyavaad", "dhanyavad", "dhanyawad",
    "nandri", "mikka nandri", "romba nandri", "धन्यवाद", "शुक्रिया", "बहुत धन्यवाद", "बहुत शुक्रिया", "நன்றி", "மிக்க நன்றி",
    "ரொம்ப நன்றி",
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


def wants_link(text: str) -> bool:
    """Asks for the payment link, for example once more. The bot has it, so nobody has to look for it."""
    return len(text) <= 120 and bool(LINK.search(text)) and not NO_LINK.search(text.replace("’", "'"))


def asks_why(text: str) -> bool:
    """ "Why was it not delivered?" We know the reason, so the answer says it."""
    return bool(WHY.search(text.replace("’", "'")))


def is_thanks(text: str) -> bool:
    return (
        " ".join(re.sub(r"[.!,\s\U0001F300-\U0001FAFF\u2764\ufe0f]+", " ", text).split()).casefold() in THANKS
    )


def roman_language(text: str) -> str | None:
    """Hinglish or Tanglish if the message holds words of just one of them."""
    said = set(re.findall(r"[a-z]+", text.casefold()))
    found = [language for language, words in ROMAN.items() if said & words]
    return found[0] if len(found) == 1 else None
