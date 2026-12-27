"""Two things that the user decided on 27 December 2026 and that need words of their own.

`denies`: "I did not say stop" is no STOP. Only the plain sentence counts, with "I" before "did": "Didn't I say stop?"
means the opposite. `without_denial` takes it out of a longer message, so a real STOP beside it is still there to find.

`wanted`: "leave me", "enough", and "do not message me" in six scripts that the bot does not speak. They pause the chat
and a person decides, because nobody here can be sure of the words. A native speaker must still check them.
"""

import re

_r = lambda p: re.compile(p, re.I)

_SAID = r"(?:say|said|tell|told|ask(?:ed)?(?: you)?(?: for)?(?: to)?|mean|meant|type|typed|write|wrote|send|sent)"
_NO = r"(?:did ?n'?t|did not|never|have ?n'?t|have not|am not saying|'m not saying)"
_DENIAL = (
    rf"\bi (?:{_NO})(?: {_SAID})?(?: you)?(?: to)? [\"']?stop[\"']?"
    r"|\b(?:mai?ne|main ne|humne) [\"']?stop[\"']? (?:nahi+n?|nhi|nai) (?:bola|kaha|likha|bheja|kiya)(?: (?:tha|hai|h))?"
    r"|\b(?:mai?ne|main ne|humne) (?:nahi+n?|nhi|nai) (?:bola|kaha|likha) [\"']?stop[\"']?"
    r"|(?:मैंने|मैने|हमने) (?:स्टॉप|स्टाप|stop) (?:नहीं|नही) (?:बोला|कहा|लिखा|भेजा|किया)(?: (?:था|है))?"
    r"|\bnaa?n [\"']?stop[\"']?(?:nu|-nu| nu)? (?:sollala|solla ?ve ?illai?|sollavillai|sollale)"
    r"|நான் (?:ஸ்டாப்|stop)(?:னு|ன்னு| என்று)? (?:சொல்லல|சொல்லலை|சொல்லவில்லை|சொல்லவே இல்லை|சொல்லலையே)"
)
# "... for nothing", "... for fun": then they did say it
DENIAL = _r(rf"(?:{_DENIAL})(?!\w)(?!\W*\w*\W*(?:for|just|because|without)\b)")
ALONE = _r(rf"^\W*(?:(?:no|nahi|sorry|but|hey|hello|sir|bhai|illai?|नहीं|இல்லை)\W+)*(?:{_DENIAL})\W*$")


def denies(text: str) -> bool:
    return bool(ALONE.match(text.replace("’", "'")))


def without_denial(text: str) -> str:
    return DENIAL.sub(" ", text.replace("’", "'"))


# ---- "enough" and "no more", only as the whole message: "one house number is enough" is an answer
_ENOUGH = _r(
    r"^\W*(?:(?:please|pls|bhai|sir|ok)\W+)?(?:po(?:dh?|th)um(?:\W+po(?:dh?|th)um)*(?:\W*(?:pa|da|nga|sir|ma))?"
    r"|(?:ab |bas )?aur (?:nahi+n?|nhi)|ab bas|bas ab|no more(?: now| please)?"
    r"|(?:अब |बस )?और (?:नहीं|नही)|अब बस|बस अब|போதும்(?:\W+போதும்)*(?:\W*(?:பா|ங்க|சார்))?)"
    r"(?:\W+(?:please|pls))?\W*$"
)
_LEAVE_ME = _r(r"\benn?ai?(?:ya)? vid(?:unga|ungal|ungo|u(?=\W*$))\b|என்னை? விடு(?:ங்க|ங்கள்)?(?!\S)")
_SMS = {  # script: the word for a message, and the ways to say "do not", in any order that people use
    "bn": (r"মেসেজ|ম্যাসেজ|মেসেজ|এসএমএস|বার্তা|বিরক্ত", r"(?:করবেন|করো|কোরো|কর|পাঠাবেন|পাঠাও|পাঠিও|পাঠাবে|দেবেন|দিবেন|দিও|চাই) ?না|বন্ধ কর"),
    "te": (r"మెసేజ్|మెసేజి|మెసేజ|సందేశ|ఎస్ఎంఎస్", r"వద్దు|(?:చేయ|చెయ్య|పంప|పెట్ట)(?:ొద్దు|కండి|కు)|ఆపండి|ఆపేయండి"),
    "kn": (r"ಮೆಸೇಜ್|ಮೆಸೇಜ|ಸಂದೇಶ|ಎಸ್ಎಂಎಸ್", r"ಬೇಡ|ನಿಲ್ಲಿಸಿ"),
    "ml": (r"മെസേജ്|മെസ്സേജ്|മെസേജ|മെസ്സേജ|സന്ദേശ|എസ്എംഎസ്", r"(?:അയ|ചെയ്യ|അയയ്)\S*രുത്|വേണ്ട|അയക്കണ്ട|നിർത്ത"),
    "gu": (r"મેસેજ|સંદેશ|એસએમએસ", r"(?:ન|ના|નહીં|નહિ|મત) (?:કર|મોકલ)|(?:કર|મોકલ)\S* (?:નહીં|નહિ|નહી)|બંધ કર|નથી જો"),
    "ur": (r"م[یي]س[یي]?ج|پ[یي]غام|ا[یي]س ا[یي]م ا[یي]س", r"(?:ن[ہه]|مت) (?:[کك]ر|ب[ھه][یي]ج|[کك][یي]ج)|ن[ہه][یي]ں چا[ہه]|بند [کك]ر"),
}  # fmt: skip
_SCRIPTS = [_r(rf"(?:{word})[\s\S]{{0,40}}(?:{no})|(?:{no})[\s\S]{{0,15}}(?:{word})") for word, no in _SMS.values()]
# The English word in their own letters, and nothing else
_STOP = _r(r"^\W*(?:স্টপ|స్టాప్|ಸ್ಟಾಪ್|സ്റ്റോപ്പ്|സ്റ്റോപ്|સ્ટોપ|ا?سٹاپ)\W*$")


def wanted(text: str) -> bool:
    if _ENOUGH.match(text) or _LEAVE_ME.search(text):
        return True
    if text.isascii():
        return False
    text = re.sub("[\u200b-\u200d]", "", text)
    return bool(_STOP.match(text)) or any(p.search(text) for p in _SCRIPTS)
