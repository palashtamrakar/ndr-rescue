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


def is_thanks(text: str) -> bool:
    return (
        " ".join(re.sub(r"[.!,\s\U0001F300-\U0001FAFF\u2764\ufe0f]+", " ", text).split()).casefold() in THANKS
    )


def roman_language(text: str) -> str | None:
    """Hinglish or Tanglish if the message holds words of just one of them."""
    said = set(re.findall(r"[a-z]+", text.casefold()))
    found = [language for language, words in ROMAN.items() if said & words]
    return found[0] if len(found) == 1 else None
