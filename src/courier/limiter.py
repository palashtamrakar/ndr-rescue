"""At most 28 TMS calls in any 60 seconds for each key, shared by every copy of the app."""

import time
from datetime import timedelta

from core.types import CourierDown

LIMITS = {
    0: 28,  # retry of an unknown write, opt-out
    1: 28,  # live chat: reads, pincode checks, writes
    2: 22,  # newest NDR pages, checks before contacting fresh cases
    3: 16,  # full sweep, checks for old cases
}
WINDOW_S = 61  # one second more than the TMS counts, because a call arrives a little after we count it


class Limited(CourierDown):
    """No call is free before the deadline. `wait` is how many seconds until one is."""

    def __init__(self, wait: float):
        super().__init__("rate_limit")
        self.wait = wait


class Limiter:
    def __init__(self, db, clock, window_s: float = WINDOW_S):
        self.db, self.clock, self.window = db, clock, timedelta(seconds=window_s)

    def take(self, tenant_ref: str, priority: int, deadline: float) -> None:
        """Returns when one call may be made, and counts it. Raises Limited if that is after the deadline."""
        while True:
            wait = self.try_take(tenant_ref, priority)
            if wait <= 0:
                return
            if wait > deadline - time.monotonic():
                raise Limited(wait)
            self.clock.sleep(wait)

    def try_take(self, tenant_ref: str, priority: int) -> float:
        """Counts one call and returns 0, or returns the seconds to wait and counts nothing."""
        with self.db.tx() as conn:
            # Not FOR UPDATE: that would also wait for every open transaction that is saving an NDR.
            row = conn.execute(
                "SELECT held_until FROM tenant WHERE ref = %s FOR NO KEY UPDATE", (tenant_ref,)
            ).fetchone()
            now = self.clock.now()  # after the lock, or a call that waited for it would be dated too early
            if row and row["held_until"] and row["held_until"] > now:
                return (row["held_until"] - now).total_seconds()
            conn.execute(
                "DELETE FROM api_call WHERE tenant_ref = %s AND called_at <= %s",
                (tenant_ref, now - self.window),
            )
            rows = conn.execute(
                "SELECT called_at FROM api_call WHERE tenant_ref = %s ORDER BY called_at", (tenant_ref,)
            ).fetchall()
            limit = LIMITS[priority]
            if len(rows) >= limit:
                free_at = rows[len(rows) - limit]["called_at"] + self.window
                return max(0.001, (free_at - now).total_seconds())
            conn.execute("INSERT INTO api_call (tenant_ref, called_at) VALUES (%s, %s)", (tenant_ref, now))
        return 0

    def hold(self, tenant_ref: str, seconds: float) -> None:
        """The TMS said 429, so it counted calls that we do not know about. No copy of the app makes a call with this
        key until then."""
        until = self.clock.now() + timedelta(seconds=seconds)
        with self.db.tx() as conn:
            conn.execute(
                "UPDATE tenant SET held_until = greatest(held_until, %s) WHERE ref = %s", (until, tenant_ref)
            )
