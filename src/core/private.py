"""What a customer types and nobody here should keep: phone numbers, card numbers and one-time codes. They are hidden
before a message is saved. Of a phone number the last 4 digits stay, so that a person can compare it."""

import re

_GAP = r"[\s.–-]{0,3}"  # people split a number in any way: 987 654 3210, 98-76-54-32-10, 98765 - 43210
PHONE = re.compile(
    rf"(?<!\d)(?:\+|00)?(?:91{_GAP})?[6-9६-९௬-௯](?:{_GAP}\d){{9}}(?!\d)"  # an Indian mobile starts with 6 to 9
    rf"|(?<!\d)[0०௦]{_GAP}\d(?:{_GAP}\d){{9}}(?!\d)"  # with 0 in front, also a landline
    rf"|\+\d(?:{_GAP}\d){{7,14}}(?!\d)"  # another country
    r"|(?<!\d)\d{5}[\s-]?\d{5}(?!\d)"  # any other 10 digits. Pincodes, dates and prices are left alone
)
CARD = re.compile(r"(?<![\d\w-])\d(?:[ -]?\d){12,18}(?![\d\w-])")
CODE = re.compile(
    r"((?:\b(?:otp|cvv|cvc|upi pin|atm pin|card pin|password|one[ -]time (?:code|password))\b|ओटीपी|ஓடிபி|பாஸ்வேர்ட்)"
    r"(?:\s*(?:is|was|no|number|code|hai|he|=|:|-|है|dhan|thaan)){0,2}\s*[:=-]?\s*)(\d(?:[ -]?\d){2,7})(?!\d)",
    re.I,
)
HIDDEN = re.compile(r"\s*•{4,}\d{0,4}")


def _a_card(digits: str) -> bool:
    """The check that every card number passes, so a shipment number is left alone."""
    total = 0
    for n, d in enumerate(reversed(digits)):
        x = int(d) * (2 if n % 2 else 1)
        total += x - 9 if x > 9 else x
    return total % 10 == 0


def hide_phones(text: str) -> str:
    return PHONE.sub(lambda m: "••••" + re.sub(r"\D", "", m.group())[-4:], text)


def hide(text: str) -> str:
    text = CARD.sub(lambda m: "••••••••" if _a_card(re.sub(r"\D", "", m[0])) else m[0], text)
    return hide_phones(CODE.sub(r"\1••••", text))


def without(text: str) -> str:
    """For the reader: what we hid is no part of an address and says nothing."""
    return HIDDEN.sub(" ", text)
