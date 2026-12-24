"""The only source of the current time, so tests can set it."""

import time
from datetime import UTC, date, datetime, timedelta, timezone

IST = timezone(timedelta(hours=5, minutes=30), "IST")


class Clock:
    def now(self) -> datetime:
        return datetime.now(UTC)

    def today(self) -> date:
        """Today's date in India."""
        return self.now().astimezone(IST).date()

    def sleep(self, seconds: float) -> None:
        time.sleep(seconds)


class FakeClock(Clock):
    def __init__(self, at: datetime | None = None):
        self.at = at or datetime(2026, 12, 23, 10, 0, tzinfo=IST)  # a Wednesday, so days 1 to 3 are all legal

    def now(self) -> datetime:
        return self.at.astimezone(UTC)

    def advance(self, **kw: float) -> None:
        self.at += timedelta(**kw)

    def sleep(self, seconds: float) -> None:
        self.advance(seconds=seconds)
