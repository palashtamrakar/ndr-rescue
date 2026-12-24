"""A stand-in for the courier system, for tests and local use. It copies docs/tms-replies.md, traps included.

In a test:
    tms = FakeTms(now=ctx.clock.now, sleep=ctx.clock.sleep)
    tms.add("DLV1", key="test-tms-key", reason_code="ADDRESS_ISSUE")
    tms.fail("lose_reply", on="reattempt")          # the write is done, the answer never comes
    courier.build(ctx, transport=tms.transport())
    tms.bookings("DLV1"), tms.timeline("DLV1")

As a server: python -m tools.fake_tms --port 8020 --ndrs file.jsonl     (see server.py for its /_fake routes)
"""

from tools.fake_tms.fake import FAULTS, Answer, FakeTms

__all__ = ["FAULTS", "Answer", "FakeTms"]
