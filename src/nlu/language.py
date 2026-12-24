"""Which language to reply in (final approach.md, section 7): the script first, then a small classifier."""

import re

from .classifier import Model

# Letters and vowel signs only. Digits and the full stop of each script say nothing about the language.
HINDI = re.compile("[\u0900-\u0963\u0971-\u097f]")
TAMIL = re.compile("[\u0b80-\u0be5]")
ROMAN = re.compile("[A-Za-z]")
WORD = re.compile(r"[^\W_]+")
# Roman text changes the chat's language only if it is this long and the classifier is this sure.
MIN_WORDS = 3
SURE = 0.8


class Language:
    def __init__(self, model: Model) -> None:
        self.model = model  # learned from our own English, Hinglish and Tanglish rows

    def guess(self, text: str) -> tuple[str | None, float]:
        """-> (language, confidence) of this message alone. (None, 0) if it holds no letters."""
        hindi, tamil = len(HINDI.findall(text)), len(TAMIL.findall(text))
        if hindi or tamil:  # these letters decide it, even with English words mixed in
            return ("hi" if hindi >= tamil else "ta"), 1.0
        if not ROMAN.search(text):
            return None, 0.0
        language, confidence, _ = self.model.classify(text)
        return language, confidence

    def reply(self, text: str, chat_language: str) -> str:
        """The language to answer this message in, given the one the chat is in now."""
        language, confidence = self.guess(text)
        if language in ("hi", "ta"):
            return language
        if language is None or confidence < SURE or len(WORD.findall(text)) < MIN_WORDS:
            return chat_language
        return language
