"""Finds new failed deliveries. New ones appear on the last page of the feed, which is not sorted by time.

- `poll_latest`, every minute: the last page and the one before it.
- `poll_sweep`, every 10 minutes: all pages, from the last to the first. Backwards, because a booking removes
  a row and moves the later rows one place forward: they move into pages still to be read, so none is missed.

Neither makes a call for each shipment: 2,000 NDRs take 40 calls.
"""

import logging
import time
from datetime import datetime, timedelta

from psycopg import Connection

from core import conversations, notes
from core.secrets import ensure_tenant
from core.types import CourierDown, Ndr, NotFound
from courier import wire
from courier.client import Client
from courier.limiter import Limited

log = logging.getLogger("courier")

LATEST_EVERY = timedelta(minutes=1)
SWEEP_EVERY = timedelta(minutes=10)
BAD_KEY_WAIT = timedelta(minutes=10)
WAKE_GAP = timedelta(seconds=10)  # many webhooks at once cause one extra poll in this time
RUN_S = 45  # start no new page after this. The job runner allows 90 s
PAGE_S = 8
MOST_PAGES = 20  # in one run of poll_latest


class Poller:
    def __init__(self, ctx, client: Client):
        self.ctx, self.client = ctx, client
        self._last: dict[str, int] = {}  # the last page number seen
        self._sweep: dict[str, tuple[int, datetime]] = {}  # the next page of a sweep under way, and its start
        self._polled: dict[str, datetime] = {}
        self._odd: set[str] = set()  # the feed gives no usable total, so we go from page to page

    # ---- the jobs
    def poll_latest(self, job: dict) -> datetime | None:
        ref, began = job["tenant_ref"], self.ctx.clock.now()
        if not self._allowed(ref):
            return None
        self._polled[ref] = began
        try:
            page, done = self._last.get(ref) or 1, set()
            while page not in done and len(done) < MOST_PAGES:  # one or two, unless the total is odd
                done.add(page)
                page = self._page(ref, page, priority=2)
            if page > 1 and page - 1 not in done:
                self._page(ref, page - 1, priority=2, newest=False)
        except Limited as e:
            return self.ctx.clock.now() + min(LATEST_EVERY, timedelta(seconds=e.wait))
        except NotFound:
            return self._bad_key()
        except CourierDown as e:
            log.warning("polling the newest pages failed: %s", e)
        else:
            with self.ctx.db.tx() as conn:  # the console says so when this gets old
                notes.save(conn, "last_poll", "", began)
        return began + LATEST_EVERY

    def poll_sweep(self, job: dict) -> datetime | None:
        """Runs in pieces: when no call is free it gives the thread back and goes on from the same page."""
        ref, stop_at = job["tenant_ref"], time.monotonic() + RUN_S
        if not self._allowed(ref):
            return None
        try:
            if ref not in self._sweep:
                began = self.ctx.clock.now()
                self._sweep[ref] = (self._last.get(ref) or self._page(ref, 1, priority=3), began)
            page, began = self._sweep[ref]
            top = page
            while page >= 1:
                if time.monotonic() > stop_at:
                    return self.ctx.clock.now()
                last = self._page(ref, page, priority=3)
                if ref in self._odd and last > top:  # there is more: first to the end, then back
                    page = top = last
                else:
                    page = min(page - 1, last)  # the feed may have become shorter
                self._sweep[ref] = (page, began)
        except Limited as e:
            return self.ctx.clock.now() + timedelta(seconds=e.wait)
        except NotFound:
            return self._bad_key()
        except CourierDown as e:
            log.warning("the full sweep stopped for now: %s", e)
            return self.ctx.clock.now() + timedelta(seconds=30)
        del self._sweep[ref]
        return max(began + SWEEP_EVERY, self.ctx.clock.now())

    def _bad_key(self) -> datetime:
        log.error("ALERT the TMS refused our own key, so no new NDRs are found")
        return self.ctx.clock.now() + BAD_KEY_WAIT

    def _allowed(self, tenant_ref: str) -> bool:
        """Only our own key, and only when polling is on. Never a tester's key."""
        if not self.ctx.settings.poll_enabled:
            return False
        with self.ctx.db.tx() as conn:
            return self._ours(conn, tenant_ref)

    def _ours(self, conn: Connection, tenant_ref: str) -> bool:
        t = conn.execute("SELECT mode, poll FROM tenant WHERE ref = %s", (tenant_ref,)).fetchone()
        return bool(t and t["poll"] and t["mode"] == "live")

    # ---- one page
    def _page(self, ref: str, page: int, priority: int, newest: bool = True) -> int:
        """Reads and saves one page. Returns the number of the last page now, as far as we know it."""
        path, params = wire.feed(page)
        # A short deadline: a job thread should not sleep until a call is free
        rows, total, after = self.client.read(
            ref, path, params, wire.read_feed, time.monotonic() + PAGE_S, priority=priority
        )
        last = self._last_page(ref, page, bool(rows), total, after)
        if newest or total is not None:
            self._last[ref] = last
        ndrs, unreadable = [], 0
        for row in rows:
            try:
                ndrs.append(wire.read_ndr(row))
            except KeyError, TypeError, ValueError, AttributeError, OverflowError:
                unreadable += 1
        if unreadable:
            log.error("ALERT %d unreadable rows on page %d of the NDR feed", unreadable, page)
        self._save(ref, [n for n in ndrs if n.status == "open"])
        return last

    def _last_page(self, ref: str, page: int, rows: bool, total: int | None, after: int | None) -> int:
        """From the total. If that makes no sense, or `next_page` knows of more, we go on from page to page."""
        if total is not None and wire.last_page(total) >= (after or 1):
            self._odd.discard(ref)
            return wire.last_page(total)
        if ref not in self._odd:
            log.error("ALERT the NDR feed gives a wrong total, so it is read page by page")
            self._odd.add(ref)
        return after or (page if rows or page == 1 else page - 1)

    def _save(self, ref: str, ndrs: list[Ndr]) -> None:
        # A chat this old is deleted by the clean-up, so its parcel must not look new again
        oldest = self.ctx.clock.now() - timedelta(days=max(1, self.ctx.settings.keep_days))
        ndrs = [n for n in ndrs if n.attempted_at > oldest]
        with self.ctx.db.tx() as conn:
            known = conn.execute(
                """SELECT e.ndr_id, e.awb FROM ndr_event e JOIN conversation c ON c.ndr_event_id = e.id AND c.mode = 'live'
                   WHERE e.tenant_ref IN (SELECT ref FROM tenant WHERE mode = 'live') AND e.ndr_id = ANY(%s)""",
                ([n.ndr_id for n in ndrs],),
            ).fetchall()  # also those found with an older key of ours, or a new key would message everybody again
            seen = {(r["ndr_id"], r["awb"]) for r in known}
        for n in ndrs:
            if (n.ndr_id, n.awb) in seen:
                continue
            try:
                with self.ctx.db.tx() as conn:  # each by itself: a bad row must not lose the page, nor hold up a STOP
                    conversations.create_for_ndr(
                        conn, self.ctx.box, n, ref, "live", "poll", self.ctx.clock.now(),
                        self.ctx.settings.opt_out_scope,
                    )  # fmt: skip
            except Exception:
                log.exception("one NDR could not be saved")

    # ---- starting and waking
    def start(self, conn: Connection) -> None:
        if not self.ctx.settings.poll_enabled:
            return
        ref = ensure_tenant(conn, self.ctx.box, self.ctx.settings.tms_api_key, "live", poll=True)
        if not self._ours(conn, ref):
            raise RuntimeError(
                "POLL_ENABLED is true, but TMS_API_KEY is saved as a key that may not be polled. No new failed "
                "deliveries would be found."
            )
        # Only the newest key looks for new ones, or a chat could start with a key that is about to be switched off
        if conn.execute("UPDATE tenant SET poll = false WHERE poll AND ref <> %s", (ref,)).rowcount:
            log.warning(
                "TMS_API_KEY is new for this database. Open chats go on with the old key. A failed delivery that was "
                "found with the old key gets no second chat"
            )
        notes.first(conn, "last_poll", "", self.ctx.clock.now())
        for kind, priority in (("poll_latest", 1), ("poll_sweep", 4)):
            # There is one row for each, ever. It may be left `done` from a time when polling was off
            conn.execute(
                """INSERT INTO job (id, tenant_ref, kind, priority, run_at)
                   VALUES (gen_random_uuid(), %s, %s, %s, %s)
                   ON CONFLICT (tenant_ref, kind) WHERE kind IN ('poll_latest','poll_sweep') DO UPDATE
                   SET state = 'waiting', run_at = excluded.run_at, tries = 0
                   WHERE job.state <> 'running'""",
                (ref, kind, priority, self.ctx.clock.now()),
            )

    def wake(self) -> None:
        """A webhook came: read the newest pages soon, not in a minute."""
        if not self.ctx.settings.poll_enabled:
            return
        ref = self.ctx.box.tenant_ref(self.ctx.settings.tms_api_key)
        now = self.ctx.clock.now()
        at = max(now, self._polled.get(ref, now - WAKE_GAP) + WAKE_GAP)
        with self.ctx.db.tx() as conn:
            conn.execute(
                """UPDATE job SET run_at = %s WHERE kind = 'poll_latest' AND tenant_ref = %s AND state = 'waiting'
                   AND run_at > %s""",
                (at, ref, at),
            )
