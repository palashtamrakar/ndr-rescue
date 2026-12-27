"""How much one sender may send. A STOP gets through every one of these limits: ChatService._save looks for it first.
What is refused is not saved, so the page can offer to send it again."""

from fastapi import HTTPException

MAX_TEXT = 4000
READ_MAX = 500  # the reader understands no more than this, and leaves anything longer to a person
PER_MINUTE = 20  # messages in one chat


def too_long() -> HTTPException:
    return HTTPException(422, f"a message may have up to {MAX_TEXT} characters")


def too_many() -> HTTPException:
    return HTTPException(429, "too many messages, please wait a minute", {"Retry-After": "60"})
