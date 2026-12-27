"""Two things customers write that need more than the message itself: a calendar date ("25th", "25/12") needs today's
date, and a number word ("five") needs to know that the bot just showed a numbered list. Both are put into words the
reader knows ("friday", "5") before it reads the message."""

import re
from datetime import date, timedelta

from chat.limits import READ_MAX
from chat.templates import hi, ta
from core.dates import WINDOW_DAYS

NUMBERS = {
    word: n
    for n, words in enumerate(
        (
            "one ek onnu ondru onru एक ஒன்று ஒன்னு",
            "two do rendu irandu दो இரண்டு ரெண்டு",
            "three teen moonu moondru munu तीन மூன்று மூணு",
            "four char chaar naalu nalu naangu चार நான்கு நாலு",
            "five paanch panch anju ainthu aindhu पांच पाँच ஐந்து அஞ்சு",
            "six chhe chhah aaru छह छः छे ஆறு",
            "seven saat ezhu yezhu elu सात ஏழு",
            "eight aath ettu आठ எட்டு",
            "nine nau onbadhu onbathu ombadhu नौ ஒன்பது",
        ),
        1,
    )
    for word in words.split()
}
AROUND_A_NUMBER = set(
    "option options opt number num wala wali waala waali please pls plz sir ji bhai वाला वाली".split()
)

MONTHS = ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec")
_HI = "जनवरी|फ़?रवरी|मार्च|अप्रैल|मई|जून|जुलाई|अगस्त|सितंबर|अक्टूबर|नवंबर|दिसंबर|दिसम्बर"
_TA = "ஜனவரி|பிப்ரவரி|மார்ச்|ஏப்ரல்|மே|ஜூன்|ஜூலை|ஆகஸ்ட்|செப்டம்பர்|அக்டோபர்|நவம்பர்|டிசம்பர்"
MONTH = (
    r"(?P<month>jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|sept?(?:ember)?|oct(?:ober)?"
    rf"|nov(?:ember)?|dec(?:ember)?|{_HI}|{_TA})(?![a-z])"
)
DAY = r"(?<![\d/:.₹-])(?P<day>\d{1,2})"
TIME = r"(?=\s*(?:ko|ku|को|on|in|the|,)?\s*(?:the )?(?:morning|afternoon|evening|night|subah|dopahar|dopeher|shaam|sham|kaalai|kalai|madhiyam|mathiyam|maalai|malai|सुबह|दोपहर|शाम|காலை|மதியம்|மாலை))"
ORDINAL = r"(?:st|nd|rd|th)"
DATES = [
    re.compile(p, re.I)
    for p in (
        rf"{DAY}\s*{ORDINAL}?\s*(?:of\s+)?{MONTH}",  # 25 December
        rf"\b(?!may\b){MONTH}\s*{DAY}{ORDINAL}?\b(?!\s*(?:am|pm|baje|:))",  # December 25
        rf"{DAY}/(?P<number>\d{{1,2}})(?:/\d{{2,4}})?(?![\d/])",  # 25/12
        rf"{DAY}[-.](?P<number>\d{{1,2}})[-.]\d{{2,4}}(?!\d)",  # 25-12-2026
        rf"{DAY}\s*(?:tar[ei]+kh|tarik|taarikh|thethi|thedhi|theethi|तारीख|तारिख|(?:ஆம்|ம்|ந்)?\s*தேதி)",
        rf"\b(?:on |by )(?:the )?{DAY}{ORDINAL}\b",  # on the 25th
        rf"{DAY}{ORDINAL}\b",  # 25th
        rf"{DAY}{TIME}",  # 25 evening
        rf"\bon (?:the )?{DAY}\b(?!\s*(?::|am|pm))",  # on 25
        r"^\W*(?P<day>\d{2})\W*$",  # 25, as the whole message
    )
]
SURE = 5  # patterns with a month or the word "date" in them: any day of the month may be meant
NOT_A_DATE = re.compile(
    r"\b(?:road|rd|street|st|cross|main|nagar|flat|house|floor|block|sector|phase|stage|lane|gali|colony|layout|plot|door"
    r"|apartments?|avenue|marg|chowk|salai|theru|society|residency|near|opp|opposite|building|tower|pin ?code|address|rs|rupees?)\b|₹|\b(?!20\d\d\b)\d{4,}|मकान|फ्लैट|गली|रोड|सड़क|पता|पिन|வீட்டு|தெரு|சாலை|முகவரி|பின்",
    re.I,
)
PAST = re.compile(
    r"\b(?:ordered|order(?:ed)? (?:kiya|pann?\w*)|paid|came|was|were|told|received|got|since)\b", re.I
)
LATER = "next month"  # the reader's words for a day we cannot book yet


def option_number(text: str) -> int | None:
    """ "five", "option 5", "paanch": the number it stands for, if the message says nothing else."""
    words = re.findall(r"[^\s.,!()#:]+", text.casefold())
    number = lambda w: NUMBERS.get(w) or (int(w) if re.fullmatch(r"\d", w) else None)
    found = [number(w) for w in words if number(w)]
    alone = all(number(w) or w in AROUND_A_NUMBER for w in words)
    return found[0] if len(found) == 1 and alone else None


def with_weekdays(text: str, today: date, options: int = 0) -> str:
    """ "25th evening" -> "friday evening". A date after the days we can book becomes "next month". Anything that
    is not clearly a date of the next days stays as it is. `options`: how long the list is that we just showed,
    because "2nd" then means the second line."""
    if len(text) > READ_MAX or NOT_A_DATE.search(text):
        return text
    text = " ".join(text.split())  # a long run of spaces made the searches below take seconds
    for n, pattern in enumerate(DATES):
        for m in reversed(list(pattern.finditer(text))):
            word = _word(
                m.groupdict(), today, text, sure=n < SURE, small_is_a_choice=options if n > SURE else 0
            )
            if word:
                text = f"{text[: m.start()]} {word} {text[m.end() :]}"
    return " ".join(text.split())


def _word(found: dict, today: date, text: str, sure: bool, small_is_a_choice: int) -> str | None:
    d = int(found["day"])
    if d <= small_is_a_choice or not 1 <= d <= 31:
        return None
    month = _month(found.get("month")) or int(found.get("number") or 0)
    if month > 12:
        return None
    day = _next(today, d, month)
    if day is None:
        return None
    ahead = (day - today).days
    if ahead <= WINDOW_DAYS:
        names = (
            hi.DAYS
            if re.search(r"[\u0900-\u097f]", text)
            else ta.DAYS
            if re.search(r"[\u0b80-\u0bff]", text)
            else None
        )
        return names[day.weekday()] if names else f"{day:%A}".lower()
    if PAST.search(text):  # "I ordered on the 13th"
        return None
    return LATER if ahead <= (180 if month else 20) and (sure or d > 12) else None


def _month(name: str | None) -> int:
    if not name:
        return 0
    for words in (MONTHS, _HI.replace("फ़?", "फ").split("|"), _TA.split("|")):
        for n, w in enumerate(words, 1):
            if name.lower().startswith(w) or name.replace("फ़", "फ") == w:
                return min(n, 12)
    return 0


def _next(today: date, d: int, month: int) -> date | None:
    """The next day with this number (and month), today included."""
    day = today
    for _ in range(366):
        if day.day == d and month in (0, day.month):
            return day
        day += timedelta(days=1)
    return None
