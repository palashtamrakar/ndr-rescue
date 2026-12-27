"""Every number on the metrics screen, with its definition. Live chats only.

Outcome metrics are in docs/system-design.md section 13. The five reader numbers, their amber and red levels
and the four zero-counts are in docs/reader.md.
"""

import math
from datetime import timedelta

from psycopg import Connection

from console import labels, trouble, words
from core import dates
from core.context import Context
from core.jobs import MAX_TRIES

FEW = 50  # below this many messages a reader number is not judged
DESK_MINUTES = 5  # assumed length of a handoff, which is how ₹12 becomes a price per minute
MOST_MINUTES = 30  # assumed. A case costs no more than this, however long it stayed open
FIRST_30 = timedelta(minutes=30)
# What the client asked for. There is no goal for "rescued", so none is shown
GOAL_RESOLVE_MINUTES = 120  # the client's brief: under 2 hours
GOAL_COST_INR = 10  # the kick-off call: 10 rupees for each rescue


def _percentile(values: list[float], q: float) -> float:
    """Linear between the two nearest values, as Postgres percentile_cont does."""
    values = sorted(values)
    at = q * (len(values) - 1)
    low, high = math.floor(at), math.ceil(at)
    return values[low] + (values[high] - values[low]) * (at - low)


def _span(minutes: float) -> str:
    total = round(minutes)
    if total < 60:
        return f"{total} min"
    if total < 48 * 60:
        return f"{total // 60} h {total % 60} min"
    return f"{total / 1440:.1f} days"


def _item(key: str, label: str, display: str, definition: str, value: float | None = None, **more) -> dict:
    return {
        "key": key,
        "label": label,
        "display": display,
        "value": value,
        "definition": definition,
        **more,
    }


def _share(key: str, label: str, part: int, whole: int, definition: str) -> dict:
    value = part / whole * 100 if whole else None
    display = f"{value:.1f}%" if whole else "n/a"
    return _item(key, label, display, definition, value, counts=f"{part} of {whole}")


def _level(value: float | None, amber: float, red: float) -> str | None:
    if value is None:
        return None
    value = round(value, 1 if amber >= 1 else 2)  # judged as it is shown: "29.0" is red if red starts at 29
    # With few bookings the handoff limit drops to zero or below. No handoffs at all is still fine then.
    return "red" if value >= red and value > 0 else "amber" if value >= amber else "ok"


def _reader_number(
    key: str,
    label: str,
    value: float | None,
    base: int,
    amber: float | None,
    red: float | None,
    unit: str,
    **more,
) -> dict:
    """Judged only with enough to judge. `base` is how many messages (or checked messages) it rests on. Without `amber`
    and `red` it is only shown."""
    definition = more.pop("definition")
    if base < FEW or value is None:
        display, level = "too few to judge", None
    elif amber is None:
        display, level = f"{value:.1f}{unit}", None
    else:
        display, level = f"{value:.{1 if amber >= 1 else 2}f}{unit}", _level(value, amber, red)
    if amber is None:
        return _item(key, label, display, definition, value, level=level, **more)
    levels = f"Amber from {amber:g}, red from {max(0, red):.3g}."
    if red <= amber:  # only the handoff limit can do this, when bookings are few
        levels = (
            f"Red from {max(0, red):.3g}. With this few bookings, red starts before amber ({amber:g}) would."
        )
    return _item(key, label, display, definition, value, level=level, levels=levels, **more)


def _worked(conn: Connection, handoffs: list[dict]) -> dict:
    """Minutes from the first to the last thing a person did in each closed case that somebody took."""
    rows = conn.execute(
        """SELECT h.id, h.taken_at, max(e.at) AS last FROM handoff h
           LEFT JOIN event e ON e.conversation_id = h.conversation_id AND e.at BETWEEN h.taken_at AND h.closed_at
             AND (e.actor LIKE 'human:%%' OR e.actor LIKE 'operator%%')
           WHERE h.id = ANY(%s) AND h.taken_at IS NOT NULL AND h.closed_at IS NOT NULL GROUP BY h.id, h.taken_at""",
        ([h["id"] for h in handoffs],),
    )
    minutes = lambda r: (r["last"] - r["taken_at"]) / timedelta(minutes=1) if r["last"] else 0
    return {r["id"]: min(MOST_MINUTES, minutes(r)) for r in rows}


def _desk_span(minutes: float) -> str:
    """Desk time in hours, never in days: a day at the desk has fewer than 24 hours."""
    total = round(minutes)
    return f"{total} min" if total < 60 else f"{total // 60} h {total % 60} min"


def _waiting(ctx: Context, handoffs: list[dict]) -> tuple[list[dict], str]:
    """The open cases, and how much desk time the oldest one has waited."""
    still = [h for h in handoffs if h["closed_at"] is None]
    oldest = min((h["created_at"] for h in still), default=None)
    if not oldest:
        return still, ""
    return still, f", oldest {_desk_span(dates.desk_minutes(oldest, ctx.clock.now(), ctx.settings.desk_hours))}"


def _desk(ctx: Context, conn: Connection) -> list[dict]:
    """How long people wait for a person."""
    handoffs = conn.execute(
        """SELECT h.created_at, h.taken_at, h.taken_by, h.closed_at FROM handoff h
           JOIN conversation c ON c.id = h.conversation_id WHERE c.mode = 'live'"""
    ).fetchall()
    still, oldest = _waiting(ctx, handoffs)
    free = sum(h["taken_by"] is None for h in still)
    hours = ctx.settings.desk_hours
    counted = f"Only desk hours count, {hours[0]:%H:%M} to {hours[1]:%H:%M} every day."
    items = [
        _item(
            "desk_waiting", "Waiting for the desk now", str(len(still)), "Desk cases that are not closed.",
            len(still), counts=f"{free} not taken yet{oldest}",
        )
    ]  # fmt: skip
    for key, label, field, what in (
        ("desk_taken", "Time until a person took it, median", "taken_at", "taken over"),
        ("desk_closed", "Time until closed, median", "closed_at", "closed, by a person or because the change was made"),
    ):
        spans = [dates.desk_minutes(h["created_at"], h[field], hours) for h in handoffs if h[field]]
        value = _percentile(spans, 0.5) if spans else None
        items.append(
            _item(
                key, label, _desk_span(value) if spans else "n/a",
                f"From when the case came to the desk until it was {what}. {counted}",
                value, counts=f"{len(spans)} of {len(handoffs)} cases",
            )
        )  # fmt: skip
    return items


def _outcomes(ctx: Context, conn: Connection, chats: list[dict]) -> tuple[list[dict], list[dict]]:
    eligible = [c for c in chats if not (c["suppressed"] and c["first_contact_at"] is None)]
    n = len(eligible)
    contacted = [c for c in eligible if c["first_contact_at"]]
    started = min((c["seen_at"] for c in chats), default=None)
    since_start = [c for c in eligible if started and c["attempted_at"] >= started]
    quick = [
        c
        for c in since_start
        if c["first_contact_at"] and c["first_contact_at"] - c["attempted_at"] <= FIRST_30
    ]
    resolved = [c for c in eligible if c["outcome"] in ("booked", "returned")]
    rescued = [c for c in eligible if c["outcome"] == "booked"]
    minutes = [(c["resolved_at"] - c["attempted_at"]) / timedelta(minutes=1) for c in resolved]

    top = [
        _item(
            "eligible",
            "Eligible NDRs",
            str(n),
            "Live failed deliveries, leaving out people who had opted out before we could send a first message.",
            n,
        ),
        _share(
            "contacted",
            "Contacted",
            len(contacted),
            n,
            "NDRs with a first message in their chat ÷ eligible NDRs. This app does not send the link to the "
            "customer's phone yet, so it does not prove that they saw it.",
        ),
        _share(
            "contacted_30",
            "Contacted within 30 minutes",
            len(quick),
            len(since_start),
            "First message within 30 minutes of the failed attempt, out of eligible NDRs that failed after we "
            "started" + (f" ({words.clock_time(started)})." if started else "."),
        ),
        _share(
            "resolved",
            "Resolved",
            len(resolved),
            n,
            "Booked, or a return confirmed by the customer ÷ eligible NDRs. An address or payment fix with no "
            "slot does not count.",
        ),
        _share(
            "rescued",
            "Rescued",
            len(rescued),
            n,
            "Re-attempt booked and confirmed in the courier system (TMS) ÷ eligible NDRs.",
        ),
        _item(
            "delivered",
            "Delivered after rescue (goal: above 70%)",
            "not available from the TMS yet",
            "The courier system has not shown us a delivered status, so this is unknown, not zero. A rescued parcel "
            "may still fail again.",
        ),
        _item(
            "return_rate",
            "Return rate (goal: from 31% to below 24%)",
            "not available from the TMS yet",
            "Parcels that go back to the seller ÷ all parcels. This app sees only the failed ones, so the courier "
            "must measure it.",
        ),
    ]
    ids = {c["id"] for c in eligible}
    handoffs = [
        h
        for h in conn.execute("SELECT id, conversation_id, created_at, taken_at, closed_at FROM handoff")
        if h["conversation_id"] in ids
    ]
    still, oldest = _waiting(ctx, handoffs)
    for key, label, q in (("resolve_median", "median", 0.5), ("resolve_p90", "90th percentile", 0.9)):
        value = _percentile(minutes, q) if minutes else None
        top.append(
            _item(
                key,
                f"Time to resolve, {label}" + (" (goal: under 2 h)" if q == 0.5 else ""),
                _span(value) if minutes else "n/a",
                "Failed attempt to final outcome (booked or returned). Chats that are still open are not in it.",
                value,
                counts=f"{len(minutes)} resolved, {len(still)} cases still open{oldest}",
            )
        )

    price_chat, price_handoff = ctx.settings.cost_chat_inr, ctx.settings.cost_handoff_inr
    per_minute = price_handoff / DESK_MINUTES
    measured = _worked(conn, handoffs)
    desk = sum(measured.values()) * per_minute
    desk += price_handoff * (len(handoffs) - len(measured))
    automated = price_chat * n

    def cost(key: str, label: str, total: float, definition: str) -> dict:
        value = total / len(rescued) if rescued else None
        display = f"₹{value:,.2f}" if rescued else "n/a"
        counts = f"₹{total:,.2f} ÷ {len(rescued)} rescued"
        return _item(key, label, display, definition, value, counts=counts)

    costs = [
        cost(
            "cost_automated",
            "Cost per rescue, automated",
            automated,
            f"All {n} eligible NDRs × ₹{price_chat:g} a chat (assumed) ÷ rescued.",
        ),
        cost(
            "cost_with_desk",
            "Cost per rescue, with desk time",
            automated + desk,
            f"The automated cost plus desk time ÷ rescued. A handoff taken and closed counts the "
            f"minutes from the first to the last thing the person did, at most {MOST_MINUTES}, at ₹{per_minute:g} a minute (assumed: ₹{price_handoff:g} is {DESK_MINUTES} minutes); "
            f"{len(measured)} of {len(handoffs)} do. The others count ₹{price_handoff:g} each (assumed). "
            "Jumping into a chat that was never handed over is not counted.",
        ),
    ]
    return top, costs


def _reader(conn: Connection, chats: list[dict]) -> tuple[list[dict], list[dict]]:
    started = {c["id"] for c in chats if c["first_contact_at"]}
    booked = sum(1 for c in chats if c["id"] in started and c["outcome"] == "booked")
    handed = conn.execute(
        """SELECT h.conversation_id, h.reason FROM handoff h JOIN conversation c ON c.id = h.conversation_id
           WHERE c.mode = 'live' ORDER BY h.created_at, h.id"""
    ).fetchall()
    handed = [h for h in handed if h["conversation_id"] in started]
    readings = conn.execute(
        """SELECT r.status, r.rules_act, r.clf_act, r.action_taken, r.label_act, r.label_at, r.reader_right,
             r.sample_prob, """
        + labels.FLAGGED
        + """ AS flagged
           FROM message_reading r JOIN conversation c ON c.id = r.conversation_id JOIN message m ON m.id = r.message_id
           WHERE c.mode = 'live'"""
    ).fetchall()
    replying = conn.execute(
        """SELECT count(DISTINCT m.conversation_id) AS n FROM message m
           JOIN conversation c ON c.id = m.conversation_id WHERE c.mode = 'live' AND m.sender = 'customer'"""
    ).fetchone()["n"]

    total = len(readings)
    per100 = lambda part: part / total * 100 if total else None
    disagree = sum(1 for r in readings if r["rules_act"] and r["clf_act"] and r["rules_act"] != r["clf_act"])
    pauses = [r for r in readings if r["status"] == "pause"]
    checked_pauses = [r for r in pauses if r["label_at"]]
    needless = sum(1 for r in checked_pauses if r["label_act"] != "opt_out")
    again = sum(1 for r in readings if r["action_taken"] == "asked_again")
    # Marked messages were picked because they looked wrong, so they would push the estimate up
    marked = sum(1 for r in readings if r["reader_right"] is not None and r["flagged"])
    checked = [r for r in readings if r["reader_right"] is not None and not r["flagged"]]
    weight = lambda r: 1 / (r["sample_prob"] or 1)
    weighed = sum(map(weight, checked))
    missed = [r for r in checked if not r["reader_right"]]
    asked = lambda r: r["status"] in ("unsure", "pause")  # the bot did nothing that the customer did not say
    share = lambda rows: sum(map(weight, rows)) / weighed * 100 if weighed else None
    wrong, needless_asks = share(r for r in missed if not asked(r)), share(r for r in missed if asked(r))

    handoff_value = len({h["conversation_id"] for h in handed}) / len(started) * 100 if started else None
    bookings = booked / len(started) * 100 if started else 0
    red_handoffs = (10 * bookings - 82) / 12
    reasons: dict[str, set] = {}
    for h in handed:
        reasons.setdefault(h["reason"], set()).add(h["conversation_id"])
    by_reason = [
        {"reason": words.DESK.get(k, k), "chats": len(v)}
        for k, v in sorted(reasons.items(), key=lambda x: -len(x[1]))
    ]

    numbers = [
        _reader_number(
            "handoffs",
            "Handoffs per 100 failed deliveries",
            handoff_value,
            total,
            30,
            red_handoffs,
            "",
            definition="Chats handed to the desk ÷ chats started × 100. Red is (10 × bookings per 100 − 82) ÷ 12, "
            f"with {bookings:.1f} bookings per 100 now.",
            counts=f"{len({h['conversation_id'] for h in handed})} of {len(started)} chats, {total} messages",
        ),
        _reader_number(
            "disagree",
            "Readers disagree, per 100 messages",
            per100(disagree),
            total,
            30,
            45,
            "",
            definition="Messages where the rules and the classifier named different requests.",
            counts=f"{disagree} of {total} messages",
        ),
        _reader_number(
            "pauses",
            "Stop pauses, per 100 messages",
            per100(len(pauses)),
            total,
            8,
            12,
            "",
            definition="Messages the reader paused on as a possible STOP. Needless means a person checked it and it "
            "was not a STOP.",
            counts=f"{len(pauses)} of {total} messages. Needless: {needless} of {len(checked_pauses)} checked",
        ),
        _reader_number(
            "repeats",
            "Repeat questions per replying chat",
            again / replying if replying else None,
            total,
            0.4,
            0.6,
            "",
            definition="Questions the bot had to ask again ÷ chats where the customer replied.",
            counts=f"{again} repeats in {replying} chats, {total} messages",
        ),
        _reader_number(
            "wrong",
            "Acted on wrongly, per 100 checked",
            wrong,
            len(checked),
            3,
            5,
            "",
            definition="The bot understood something else than the customer said. Sum of 1/chance for wrong ones ÷ sum "
            "of 1/chance for all checked × 100, where chance is how likely the message was picked for checking.",
            counts=f"{len(checked)} checked" + (f", {marked} more marked by the desk" if marked else ""),
        ),
        _reader_number(
            "needless",
            "Asked again or paused without need, per 100 checked",
            needless_asks,
            len(checked),
            None,
            None,
            "",
            definition="The bot said it was not sure, or paused, and a person could read the message. Safe, but it costs "
            "a question or a desk case. Counted like the number above.",
            counts=f"{len(checked)} checked",
        ),
    ]
    return numbers, by_reason


def _zeros(ctx: Context, conn: Connection) -> list[dict]:
    one = lambda sql, *args: conn.execute(sql, args).fetchone()["n"]
    # After the opt-out, or while a STOP waits for an answer. The one STOP reply is allowed.
    after_stop = one(
        """SELECT count(*) AS n FROM message m JOIN conversation c ON c.id = m.conversation_id
           WHERE c.mode = 'live' AND m.sender <> 'customer' AND m.template_id IS DISTINCT FROM 'opt_out_done'
             AND (c.suppressed AND m.created_at > coalesce(
                    (SELECT max(e.at) FROM event e WHERE e.conversation_id = c.id AND e.kind = 'opted_out'),
                    '-infinity')
               OR EXISTS (SELECT 1 FROM event e WHERE e.conversation_id = c.id AND e.kind = 'opted_out'
                    AND e.at < m.created_at AND NOT EXISTS (SELECT 1 FROM event u WHERE u.conversation_id = c.id
                      AND u.kind = 'stop_undone' AND u.at BETWEEN e.at AND m.created_at))
               OR EXISTS (SELECT 1 FROM ndr_event mine JOIN ndr_event same ON same.phone_hash = mine.phone_hash
                    JOIN conversation o ON o.ndr_event_id = same.id AND o.mode = 'live' AND o.id <> c.id
                    JOIN event e ON e.conversation_id = o.id AND e.kind = 'opted_out'
                    WHERE mine.id = c.ndr_event_id AND m.created_at > e.at AND NOT EXISTS (
                      SELECT 1 FROM event u JOIN conversation w ON w.id = u.conversation_id
                        JOIN ndr_event n ON n.id = w.ndr_event_id
                      WHERE n.phone_hash = mine.phone_hash AND w.mode = 'live' AND u.kind = 'stop_undone'
                        AND u.at BETWEEN e.at AND m.created_at))
               OR c.stop_requested_at IS NOT NULL AND m.created_at > c.stop_requested_at
               OR m.sender = 'bot' AND EXISTS (SELECT 1 FROM stop_override o
                    WHERE o.conversation_id = c.id AND m.created_at > o.override_at))"""
    )
    after_override = one(
        """SELECT count(*) AS n FROM message m JOIN conversation c ON c.id = m.conversation_id
           WHERE c.mode = 'live' AND m.sender LIKE 'human:%%' AND EXISTS (SELECT 1 FROM stop_override o
             WHERE o.conversation_id = c.id AND m.created_at > o.override_at)"""
    )
    unseen_stop = one(
        """SELECT count(*) AS n FROM message_reading r JOIN conversation c ON c.id = r.conversation_id
           WHERE c.mode = 'live' AND r.label_act = 'opt_out' AND r.status NOT IN ('stop', 'pause')"""
    )
    no_yes = one(
        """SELECT count(*) AS n FROM tms_write w JOIN conversation c ON c.id = w.conversation_id
           LEFT JOIN proposal p ON p.id = w.proposal_id
           WHERE c.mode = 'live' AND w.op <> 'opt_out' AND NOT coalesce(
             p.confirmed_by LIKE 'operator:%%' OR EXISTS (SELECT 1 FROM message m
               WHERE m.conversation_id = w.conversation_id AND m.sender = 'customer'
                 AND p.confirmed_by = 'message:' || m.seq AND m.seq > coalesce(p.readback_seq, 0)
                 AND NOT EXISTS (SELECT 1 FROM message_reading r WHERE r.message_id = m.id
                   AND (r.status IN ('stop', 'pause') OR r.acts = ARRAY['deny'] OR r.label_act = 'deny'))), false)
             OR c.mode = 'live' AND w.op = 'reattempt' AND (w.body->>'date', w.body->>'slot')
                  IS DISTINCT FROM (p.payload->>'date', p.payload->>'slot')"""
    )
    live = "FROM message_reading r JOIN conversation c ON c.id = r.conversation_id WHERE c.mode = 'live'"
    errors = one(f"SELECT count(*) AS n {live} AND r.why = 'reader_error'")
    version = ctx.reader.model_version
    odd = one(
        f"""SELECT count(*) AS n {live} AND r.model_version IS DISTINCT FROM %s AND r.created_at >=
              (SELECT coalesce(min(created_at), 'infinity') FROM message_reading WHERE model_version = %s)""",
        version,
        version,
    )
    answered = one("SELECT count(*) AS n FROM message_reading WHERE model_version = %s", version)

    def zero(key: str, label: str, n: int, definition: str, **more) -> dict:
        return _item(key, label, str(n), definition, n, level="red" if n else "ok", **more)

    return [
        zero(
            "after_stop",
            "Messages after a stop, with no override",
            after_stop,
            "Sent after an opt-out or while the STOP pop-up was waiting. Anything above zero is a fault in our app.",
        ),
        zero(
            "after_override",
            "Messages after a stop, after an override",
            after_override,
            "Sent by operators after they chose to override a STOP. Each is in the override report.",
            report=True,
        ),
        zero(
            "missed_stops",
            "STOPs the reader missed",
            unseen_stop,
            'Messages that a person marked as "wants us to stop" on the page Check the bot, and the reader did not.',
        ),
        zero(
            "writes_no_yes",
            "TMS writes with no yes",
            no_yes,
            "Changes sent to the courier without the customer's yes after a read-back and without an operator's tick, "
            "or for another day or slot than the one read back.",
        ),
        zero("reader_errors", "Reader errors", errors, "Messages the reader failed on."),
        zero(
            "odd_version",
            "Answers from an unexpected model version",
            odd,
            f"Answers from a version other than {version}, since that version first answered."
            + ("" if answered else " It has not answered yet."),
        ),
    ]


def _app(ctx: Context, conn: Connection) -> list[dict]:
    """Does the app itself work?"""
    now = ctx.clock.now()
    failed, poll = len(trouble.failed(conn, now)), trouble.last_poll(ctx, conn)
    late = poll is not None and now - poll > trouble.POLL_LATE
    return [
        _item(
            "last_poll",
            "Last look for new failed deliveries",
            f"{_span((now - poll) / timedelta(minutes=1))} ago" if poll else "off",
            "When the courier system last gave us its newest failed deliveries. Red after "
            f"{trouble.POLL_LATE.seconds // 60} minutes.",
            level="red" if late else "ok" if poll else None,
        ),
        _item(
            "failed_jobs",
            "Failed work in the last 24 hours",
            str(failed),
            f"Work for one chat that failed {MAX_TRIES} times, such as sending the first message. The desk gets each chat.",
            failed,
            level="red" if failed else "ok",
        ),
        _item(
            "versions",
            "Versions",
            f"app {ctx.settings.app_version}, reader {ctx.reader.model_version}",
            f"What runs right now. The reader's fingerprint is {ctx.reader.fingerprint}.",
        ),
    ]


def _top(items: list[dict]) -> list[dict]:
    """The four figures that answer "how many did we rescue, and what does one cost?", each with its goal if it has one.
    A figure we cannot know yet has no verdict."""
    known = {i["key"]: i for i in items}
    met = {
        "resolve_median": lambda v: v < GOAL_RESOLVE_MINUTES,
        "cost_with_desk": lambda v: v <= GOAL_COST_INR,
        "contacted_30": lambda v: v >= 100,
    }
    names = {
        "rescued": ("Rescued", None),
        "resolve_median": ("Time to resolve, median", f"Goal: under {GOAL_RESOLVE_MINUTES // 60} h"),
        "cost_with_desk": ("Cost per rescue, with desk time", f"Goal: ₹{GOAL_COST_INR} or less"),
        "contacted_30": ("Messaged within 30 minutes", "Goal: every customer"),
    }
    return [
        {
            "key": key, "label": label, "goal": goal, "display": known[key]["display"], "counts": known[key].get("counts"),
            "met": met[key](known[key]["value"]) if key in met and known[key]["value"] is not None else None,
        }
        for key, (label, goal) in names.items()
    ]  # fmt: skip


def _flow(chats: list[dict]) -> list[tuple[str, int]]:
    """Where failed deliveries end up, from all of them to the rescued ones. The same counts as in `_outcomes`."""
    eligible = [c for c in chats if not (c["suppressed"] and c["first_contact_at"] is None)]
    return [
        ("Failed deliveries", len(eligible)),
        ("Messaged", sum(c["first_contact_at"] is not None for c in eligible)),
        ("Settled", sum(c["outcome"] in ("booked", "returned") for c in eligible)),
        ("Rescued", sum(c["outcome"] == "booked" for c in eligible)),
    ]


def metrics(ctx: Context, conn: Connection) -> dict:
    chats = conn.execute(
        """SELECT c.id, c.suppressed, c.first_contact_at, c.outcome, c.resolved_at, e.attempted_at, e.seen_at
           FROM conversation c JOIN ndr_event e ON e.id = c.ndr_event_id WHERE c.mode = 'live'"""
    ).fetchall()
    outcomes, costs = _outcomes(ctx, conn, chats)
    reader, by_reason = _reader(conn, chats)
    return {
        "at": ctx.clock.now().isoformat(),
        "top": _top([*outcomes, *costs]),
        "flow": _flow(chats),
        "outcomes": outcomes,
        "desk": _desk(ctx, conn),
        "costs": costs,
        "reader": reader,
        "handoffs_by_reason": by_reason,
        "zeros": _zeros(ctx, conn),
        "app": _app(ctx, conn),
    }
