"""A customer who sends only a new number ("house number is 14") corrects one number of the address we already have.
This finds which one. If that is not clear it says so, because a wrong guess sends the driver to the wrong door."""

import re
import unicodedata


def _words(text: str) -> list[str]:
    return [w for w in re.split(r"[\s.,:;#=()/-]+", unicodedata.normalize("NFKC", text).casefold()) if w]


UNITS = {
    word: unit
    for unit, words in {
        "house": "house home h hno door d dno ghar makaan makan veedu veetu veettu मकान घर வீடு வீட்டு கதவு",
        "flat": "flat apartment apartments apt unit फ्लैट फ़्लैट ஃபிளாட் பிளாட்",
        "plot": "plot प्लॉट மனை",
    }.items()
    for word in _words(words)
}
NUMBER_WORDS = {*_words("no num nr number numbers nambar ka ki नंबर नम्बर का की எண் நம்பர்")}
AROUND = {*UNITS, *NUMBER_WORDS, *_words("is hai my the new correct mera naya मेरा नया सही है en என் புதிய")}
# "14", "3B", "14/2", "B-12". Not "5th", and not the width in "100 Feet Road"
NUMBER = re.compile(
    r"\b(?P<block>[a-z][-/]?)?(?P<number>\d+[a-z]?\b(?:[-/]\d+[a-z]?\b)*)(?!\W*(?:feet|foot|ft)\b)", re.I
)


STREET = re.compile(
    r"\b(?:road|rd|street|lane|gali|galli|marg|nagar|colony|layout|avenue|society|apartments?|residency|salai|theru)\b"
    r"|रोड|सड़क|गली|नगर|मार्ग|कॉलोनी|अपार्टमेंट|சாலை|தெரு|ரோடு|நகர்|காலனி",
    re.I,
)


def is_street(text: str) -> bool:
    return bool(STREET.search(text))


def only_number(line: str | None) -> str | None:
    """The number, if the line says nothing else: "14", "flat no 14", "मकान नंबर 14 है"."""
    found = list(NUMBER.finditer(line or ""))
    if len(found) != 1:
        return None
    rest = f"{line[: found[0].start()]} {line[found[0].end() :]}"
    return found[0][0] if AROUND.issuperset(_words(rest)) else None


def unit(text: str) -> str | None:
    """house, flat or plot: what the customer calls it. None if they named none, or more than one."""
    named = {UNITS[w] for w in _words(text) if w in UNITS}
    return named.pop() if len(named) == 1 else None


def swap(line: str, number: str, said: str | None) -> str | None:
    """The line with that one number changed, or None if it is not clear which number is meant."""
    spots = [(m, _label(line[: m.start()])) for m in NUMBER.finditer(line)]
    found = [m for m, label in spots if said and label == said]
    if not found and len(spots) == 1:
        label = spots[0][1]
        # A bare number at the start is the house number. After any other word ("Sector 21") it is not
        if label in UNITS.values() or label is None and said in (None, "house"):
            found = [spots[0][0]]
    if len(found) != 1:
        return None
    at = found[0]
    keep_block = at["block"] and number[0].isdigit()  # "B-12" and "14" make "B-14"
    return line[: at.start("number") if keep_block else at.start()] + number + line[at.end() :]


def _label(before: str) -> str | None:
    """What the word in front of a number makes of it: a unit, "other", or None if there is no such word."""
    words = _words(re.split(r"[,;\n]", before)[-1])
    while words and words[-1] in NUMBER_WORDS:
        words.pop()
    return UNITS.get(words[-1], "other") if words else None
