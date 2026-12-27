# System design: Dellivery NDR app

**One Python service and one Postgres database.** Plain code decides every step. The reader only says what the customer meant, and the courier part is the only code that talks to the courier system. Nothing changes a parcel until the customer says yes to a read-back, except STOP, which is obeyed at once.

This page says how the app works today. If it differs from the code, the code is right and this page needs a fix. Other questions have their own page:

| Question | Page |
|---|---|
| Why was it built this way? | [decisions.md](decisions.md) |
| What does the reader take and return? | [reader.md](reader.md) |
| Which settings are there? | [settings.md](settings.md) |
| How well does it do in tests? | [eval-results.md](eval-results.md) |
| What do I do when something breaks? | [runbook.md](runbook.md) |

**Section numbers never change**, because comments in the code refer to them. Numbers 1, 18 and 20 are not in use.

**Words used.** *NDR*: a failed delivery attempt. *TMS*: the courier's system. *AWB*: shipment number. *Ops* or *desk*: Dellivery's people. *RTO*: return to the seller. *Read-back*: the bot repeats the exact action and asks for a yes. *Proposal*: a saved action waiting for that yes. *Reader*: our local message classifier. *Tenant*: one TMS key and everything under it. *Epoch*: a number that goes up each time a chat changes hands. *Lease*: a short lock, so one chat handles one message at a time.

## 2. What it must do

| Need | Number or rule |
|---|---|
| First message | Within 30 minutes of the failed attempt |
| Load | Pack: 2,000 NDRs over about 5 days, so about 400 a day. All 2,000 arrive at once on first start |
| TMS limit | 30 calls a minute per key. It is slow and sometimes returns 500 |
| Test-hook reply | Sent only after acting. It may wait up to 65 seconds for a free TMS call (our setting; the testers' limit is unknown) |
| Never | Book twice, message after STOP, promise money, send a phone number or address to an AI company, commit customer data |

## 3. The parts

```
 customer web chat        test hooks             ops console
        |                     |                       |
        +----------+----------+                       |
                   v                                  v
            +-------------+   opt_out, resume  +-------------+
            |    CHAT     |<-------------------|     OPS     |
            | flow, stop, |                    | list, view, |
            | reminders   |                    | takeover,   |
            +--+-------+--+                    | metrics     |
          read |       | commit, reads         +------+------+
               v       v                              | commit
        +---------+  +-------------------+            |
        | READER  |  |      COURIER      |<-----------+
        | (local) |  | the only TMS code |-----> Dellivery TMS
        +---------+  +-------------------+
     ------------------ CORE: types, tables, dates, proposals,
                        messages, jobs, events, login keys ------
                             one Postgres database
```

Five hard rules, each with a test:

1. Only `courier/` calls the TMS.
2. Only `courier.commit()` turns a proposal into a write.
3. Only `core.messages.send()` saves an outgoing message. It refuses if the customer has opted out, a STOP pop-up is open in any of their live chats, or the chat has changed hands.
4. The reader keeps no memory, writes nothing and sees no name, phone or AWB.
5. No database transaction stays open during a TMS call.

## 4. Files

Each file says in its first lines what it does. A part imports from `core/`, never from another part.

```
src/core/       shared by all parts
                types.py settings.py db.py clock.py dates.py brands.py proposals.py
                messages.py conversations.py jobs.py events.py handoffs.py calls.py
                secrets.py log.py context.py app.py origin.py web/{call.js,look.css}
src/nlu/        the reader
                reader.py harmless.py silence.py everyday.py validate.py details.py classifier.py language.py
                rules/{base,checks}.py
src/courier/    the only code that calls the TMS
                client.py wire.py limiter.py writes.py poller.py webhook.py
src/chat/       the conversation, the customer's page and the test hooks
                service.py engine.py questions.py house.py spoken.py words.py stop.py
                limits.py reminders.py readings.py slip.py chat_routes.py eval_routes.py reviewer.py
                templates/{en,hi,hinglish,ta,tanglish}.py web/{chat.html,chat.css,chat.js,gone.html,no_parcel.html}
src/console/    the ops console
                routes.py auth.py queries.py card.py timeline.py metrics.py takeover.py
                overrides.py actions.py teamwork.py people.py calling.py labels.py checked.py
                purge.py words.py
                web/{app.html,app.css,app.js,login.html,reviewer.html,icon.svg}
src/fakes/      a stand-in for each part, for tests and local use
                reader.py courier.py chat.py console.py seed.py
```

| Outside `src/` | What it is |
|---|---|
| `db/schema.sql`, `config/brands.json` | The tables, and the brand settings |
| `classifier/` | How the small classifier is trained, its data, model files, [model card](../classifier/MODEL_CARD.md) and [scores](../classifier/RESULTS.md): `train.py`, `fetch_open.py` |
| `tools/` | `fake_tms/` (`fake.py`, `server.py`), `new_chat.py`, `replay.py`, `export_checked.py`, `example_day.py` (makes the example that reviewers see on the desk's pages), `call_check.mjs`, `sample_ndrs.jsonl` |
| `scripts/check_public.py` | Fails if git tracks something that must never be public |
| `tests/` | One folder for each part, and `e2e/` for the whole app |
| `render.yaml`, `.github/workflows/` | Hosting, the tests on each push, and the retraining check |

**How parts are joined.** Each part has one entry point, `build(ctx)`. `ctx` holds settings, database, clock and the other parts. The setting `FAKES=reader,courier,chat,console` picks which parts are fake. Empty means that all are real.

## 5. Database

Postgres 17. Times are stored in UTC and shown in India time. The tables are in `db/schema.sql`, which runs at every start.

| Table | One row for | Rules the database itself enforces |
|---|---|---|
| `tenant` | Each TMS key, encrypted | - |
| `ndr_event` | Each failed delivery | Once per tenant and NDR. No full phone number |
| `conversation` | Each chat: state, owner, epoch, STOP fields, open question, last shipment read | One live chat per NDR |
| `message` | Each message | Numbered in order. One STOP reply ever. A repeated `client_id` is saved once |
| `proposal` | Each action read back | One open proposal per chat |
| `tms_write` | Each write, with its key and result | One unsettled write per shipment, leaving out opt-out. A key is used once |
| `job` | Each piece of timed work | One reminder per chat, ever |
| `opt_out` | Each person or shipment that said STOP | - |
| `api_call` | Each TMS call, for the rate limit | - |
| `event` | Each step on the timeline | Rows are only added |
| `handoff` | Each time a chat goes to the desk | One open handoff per chat |
| `stop_override` | Each time an operator kept chatting after a STOP | Kept for good. Only the two review fields may change |
| `override_switch` | Each time a manager allowed or forbade overriding | The newest row counts. No row means forbidden. Kept for good |
| `stop_undo` | Each opt-out that a manager took back, and why | Never changed or deleted |
| `desk_person` | Each address that logged in or was blocked | One row for an address |
| `desk_note` | Each note of the desk about a chat | Phone and card numbers are hidden before saving |
| `voice_call` | One row per audio call: who, when, how long and why it ended | No sound is stored. The two connection texts are emptied when the call ends |
| `message_reading` | What the reader said about each message, with no text | - |
| `note` | Each small fact about the app itself: the last good look for new failed deliveries, and a mark of `ID_SECRET` | - |

`event.detail` holds IDs and codes only, never message text, a phone number or an address.

## 6. Shared types

They live in `src/core/types.py`, which wins if this page and the code differ. `Asked` and `Reading` are plain dictionaries. Their fields are in [reader.md](reader.md). The rest are frozen dataclasses.

```python
Lang  = Literal["en", "hi", "hinglish", "ta", "tanglish"]
Slot  = Literal["morning", "afternoon", "evening"]
Op    = Literal["reattempt", "address", "payment_mode", "rto", "opt_out"]
Phase = Literal["NEW", "AWAITING_CUSTOMER", "COLLECTING", "AWAITING_CONFIRMATION", "WRITING",
                "SLOT_OFFERED", "BOOKED", "RETURNING", "CLOSED_POLITELY", "NEEDS_DESK", "OPTED_OUT"]
DeskReason = Literal["stop_check", "serious", "write_unknown", "write_rejected", "fixed_no_slot", "asked_human",
                "change_after_booking", "action_not_allowed", "unclear", "no_reply",
                "bot_failed", "not_found", "costly_return", "call_first", "reopened"]
ACT_TO_OP = {"request_slot": "reattempt", "fix_address": "address",
             "pay_online": "payment_mode", "refuse_delivery": "rto"}

class Ndr:            ndr_id, awb, brand, reason_code, courier_remark, attempt_no, attempted_at, status,
                      payment_mode, cod_amount, item_name, customer_name, phone, preferred_language, address
class Shipment:       awb, status, address, payment_mode, opted_out, cod_amount, next_attempt, payment_link,
                      timeline: list[TimelineEntry], read_at
class TimelineEntry:  at, code, detail
class PincodeResult:  valid, serviceable
class Question:       kind, options, date, slot, missing, proposal_id     # saved in open_question
class QuestionOption: act, date, slot
class WriteResult:    state, code, payment_link, write_id
class BotMessage:     seq, text, options
class TurnResult:     messages: list[BotMessage], phase, action_taken
```

| Op | `payload` we save | Request to the TMS, under `/v1/shipments/{awb}` |
|---|---|---|
| `reattempt` | `{"date": "2026-12-24", "slot": "evening"}` | `POST /reattempt` with `date`, `slot`. It also takes `note`, which we never send |
| `address` | `{"line1", "landmark", "pincode"}` | `POST /address` with the same three. It also takes `city`. Left out, the TMS keeps the old one |
| `payment_mode` | `{"mode": "prepaid"}` | `POST /payment-mode` with `mode`, in small letters |
| `rto` | `{"reason": "not_ordered"}` or `"customer_refused"` | `POST /rto` with `reason` |
| `opt_out` | `{}` | `POST /opt-out` with an empty body |

Every write also sends an `Idempotency-Key` header. `courier/wire.py` is the only file that knows TMS field names. Real replies and error codes: `docs/tms-replies.md`.

**Dates.** The reader returns words such as `TOMORROW` or `FRI`. `core/dates.py` is the only code that turns them into dates. `Question` stores real dates, and `asked` is rebuilt from it for each message. So a reply after midnight still means the day the bot offered.

## 7. How the parts call each other

```python
class Reader(Protocol):
    model_version: str; fingerprint: str
    def read(self, text: str, asked: Asked | None = None, chat_language: Lang = "en") -> Reading   # never raises

class Courier(Protocol):
    def get_ndr(self, tenant_ref, awb, deadline) -> Ndr | None              # reads raise CourierDown
    def get_shipment(self, tenant_ref, awb, deadline, priority=1) -> Shipment
    def check_pincode(self, tenant_ref, pincode, deadline, conversation_id=None) -> PincodeResult
    def commit(self, proposal_id, confirmed_by: str, expected_epoch: int, deadline) -> WriteResult
    def send_opt_out(self, conversation_id, deadline) -> WriteResult
    def recheck(self, write_id, by: str, deadline) -> WriteResult           # an operator, for a write at needs_human
    def router(self) -> APIRouter                                           # the webhook
    def job_handlers(self) -> dict[str, Callable]

class Chat(Protocol):
    def start(self, conversation_id) -> TurnResult                          # sends the opener once
    def handle_customer_message(self, conversation_id, text, client_id=None, deadline=None) -> TurnResult
    def opt_out(self, conversation_id, by: str) -> TurnResult               # STOP, an operator, or the pop-up timer
    def override_stop(self, conversation_id, by: str, seen=None) -> bool    # operator keeps chatting after a STOP
    def resume(self, conversation_id) -> None                               # after hand-back
    def on_write_settled(self, conversation_id, result: WriteResult) -> None   # from the recovery job
    def result_words(self, conn, conversation_id, op, body) -> str             # the bot's words, for the desk to send
    def router(self) -> APIRouter
    def job_handlers(self) -> dict[str, Callable]

class Console(Protocol):
    def router(self) -> APIRouter
    def job_handlers(self) -> dict[str, Callable]
```

`WriteResult.state` has four values. **No other state may produce a success message than `succeeded`.**

| State | Meaning | Chat does |
|---|---|---|
| `succeeded` | The TMS confirmed it | Says it is done |
| `rejected` | The TMS said no, with a `code` | Bad pincode: ask again. `OPTED_OUT`: go silent. Anything else: desk |
| `refused` | Our own check stopped it. Nothing was sent | Explains and offers legal choices |
| `unknown` | Sent, result not known yet. Code `mismatch` if the TMS replied with other values | Says it is not confirmed yet. Recovery continues, or the desk gets it for a mismatch |

**Helpers in core** that every part uses:

| Helper | Job |
|---|---|
| `dates.resolve(token, today)`, `check(date, slot, now)`, `next_slots(now, n)` | Window, Sunday and started-slot rules |
| `proposals.create(conn, conv, op, payload, source)`, `void_current(conn, conv)` | Voids the older version first |
| `messages.save_customer(...)`, `messages.send(..., expected_epoch)` | `send` returns `None` if refused. Both add the timeline event |
| `conversations.create_for_ndr(...)`, `lock(...)`, `lease(...)`, `update(...)` | One chat per live NDR, one turn at a time. `update` refuses the protected fields |
| `conversations.suppress(...)`, `request_stop(...)`, `override_stop(...)`, `allow_override(...)`, `change_owner(...)` | The only code that changes STOP and ownership |
| `conversations.start_call(...)`, `answer_call(...)`, `watch_call(...)` | Audio calls, under the same STOP rules as a message from a person |
| `conversations.apply_write(...)` | Moves the chat after a write, and updates the shipment saved with it. **Only Courier calls it**, in the transaction that settles the write |
| `jobs.schedule(...)`, `jobs.cancel(...)`, `handoffs.open(...)`, `events.record(...)` | All inside the caller's transaction |

## 8. One customer message, step by step

1. Save the message with the next number. If already opted out, stop here and send nothing. In the same transaction, plan the job `finish_message`, which answers the message if the app stops half way. A text over 4,000 characters is refused, and so are more than 20 messages a minute in one chat. A STOP always gets through. A text between 500 and 4,000 characters is searched piece by piece for a STOP, and then goes to a person. The page also sends the number of the newest message it shows (`seen_seq`), so that a "1" or "yes" given to an older question is asked again and never acted on.
2. Rebuild `asked`, call the reader, and save one `message_reading` row. Two small word lists in `chat/words.py` correct it: a plain thank-you is never a possible STOP, and a short first reply such as "kal shaam" sets the language to Hinglish. Before the reader, `chat/spoken.py` turns a date of the next days ("25th", "25/12") into its weekday and a number word ("five") into the number, because only the chat knows today's date and the list it showed. The message is saved as typed. Letters of India change the reply language at once. In our own letters it takes an everyday word of the new language ("kal", "naalai") or two messages in a row, and an address does not count. `chat/serious.py` looks for reports of danger, fraud, the law, damage or lost money.
3. **`stop`:** if the bot owns the chat, opt out at once. If a person owns it, start the 10-second pop-up (section 11). Neither waits for the lease.
4. **A person owns the chat:** send nothing. On `pause` or `stop_hint`, show the band "This customer may have said STOP", with no timer. A test hook gets one holding line the first time, then an empty list. After a possible STOP it gets nothing. A serious report is added to the case, here and in step 5.
5. **`stop_check` is set:** send nothing.
6. **`pause`:** set `stop_check`, hand to the desk, send nothing.
7. Take the lease. If we had to wait, reload the chat and read the message again, because the question may have changed. If the same text is already being handled, return that turn's result.
8. `engine.decide(chat, event)` returns the next state, the reply and at most one action: check a pincode, or commit a proposal. The result of the action goes back in as the next event.
9. Save the reply with `messages.send`, and mark the message as answered in the same transaction. If the chat changed hands meanwhile, the draft is dropped.

`engine.py` does no input or output, so every row below can be tested without a database.

### What the engine does

"Open" means `NEW`, `AWAITING_CUSTOMER`, `COLLECTING`, `AWAITING_CONFIRMATION`, `SLOT_OFFERED`, `CLOSED_POLITELY`, or `NEEDS_DESK` for `no_reply`, `unclear` or `fixed_no_slot` with no person yet. The first matching row wins. Four things come before the rows:

- **A serious report** (danger, fraud, the law, damage, lost money): `serious`, at once and in every state. "Is this a scam?" is only a doubt: the bot says who it is and offers a person. "Are you a robot?" gets the truth, and the same offer.
- **A change that nobody could confirm:** `write_unknown`. The bot starts nothing new before a person has checked it.
- **The same answer three times in a row, or 8 messages without a result:** `unclear`, or `change_after_booking` once something is recorded.
- **A person asked for during `WRITING`** is kept in `draft`, and gets the chat when the result is known.

| # | State | Reading | Next state | What happens |
|---|---|---|---|---|
| 1 | `WRITING` | anything | same | "Still being confirmed". `ask_human` also gets "Our team will reply" |
| 2 | `NEEDS_DESK`, other reasons | anything | same | One holding line, then silence. After `asked_human`, `write_rejected` or `action_not_allowed`, a clear new request goes on with rows 13 to 18, if nothing is recorded yet. Who asked for a person keeps their place in the desk's queue. Never after `write_unknown`, because a second action could book twice |
| 3 | `BOOKED`, `RETURNING` | a different request, or `ask_human` | `NEEDS_DESK` | `change_after_booking` or `asked_human`. Say what is recorded now |
| 4 | `BOOKED`, `RETURNING` | anything else | same | Repeat the result, or end politely after abuse. No write. Two cases go to the desk as `change_after_booking`: a complaint or a question after the booked slot has passed, and anything but small talk after a return, because it may be a protest |
| 5 | open | `abuse` | `CLOSED_POLITELY` | Polite end with the desk contact. No write |
| 6 | open | `ask_human` | `NEEDS_DESK` | `asked_human`. Say the team will reply |
| 7 | open | `ask_concession` | same | "We cannot offer that." Offer a new slot or a return |
| 8 | open | `off_topic` | same | Steer back. Repeat the open question. Hello, thanks and a complaint get a line of their own instead (the reader's `why`: `greeting`, `thanks`, `trouble`) |
| 9 | open | `delivery_question` | same | Answer from the saved shipment. Repeat the open question |
| 10 | `AWAITING_CONFIRMATION` | a valid yes (below) | `WRITING` | Commit the proposal |
| 11 | `AWAITING_CONFIRMATION` | `deny` | `COLLECTING` | Void it. Ask what to change |
| 12 | `SLOT_OFFERED` | `deny` | `NEEDS_DESK` | `fixed_no_slot`. Thank them. Book nothing |
| 13 | open | `request_slot`, legal | `AWAITING_CONFIRMATION` | New proposal. Read back weekday, date and slot |
| 14 | open | `request_slot`, part missing or not legal | `COLLECTING` | Ask for that part with a numbered list, or offer two legal slots. For "any time", read back the first legal slot after today |
| 15 | open | `fix_address`, complete, pincode served | `AWAITING_CONFIRMATION` | New proposal. Read back the address |
| 16 | open | `fix_address`, part missing or pincode refused | `COLLECTING` | Ask for that part only. Keep the rest in `draft`, also when the next message is not clear. For "there is no landmark", say once why we ask; the second time the desk takes over. If the TMS did not answer the pincode check, say so, and check the same pincode again on the customer's next message. A new house number alone replaces the old one only if it is clear which number in the line that is (`chat/house.py`). If not, ask for the whole line once; after that the desk takes over |
| 17 | open | `pay_online` | `AWAITING_CONFIRMATION` | New proposal. If a link was already sent, say so instead |
| 18 | open | `refuse_delivery` | `AWAITING_CONFIRMATION` | Read back the item, the amount and "Shall I return it?" Once only |
| 19 | open | `confirm` with nothing to confirm, other `deny`, or `unsure` | same | First time: the question again. A read-back is repeated with Yes and No only, never with numbers, because "1" could be meant for an older list. Second time: a list with "Talk to a person" as its last line. Third time in a row: `NEEDS_DESK`, `unclear`, and the list stays open. Letters the reader cannot read, such as Telugu, go to the desk at once |

- **A valid yes** needs all of these: `acts` is exactly `["confirm"]`, the open question is a read-back, its proposal is still current, and this message came after it.
- **"Call me before coming"** (`chat/words.py`) is no request of its own. The rest of the message is read without it, and the wish is kept in `draft`. Once a slot is booked, the desk gets it as `call_first`. "Please call me" is still row 6.
- **A return from `RETURN_PERSON_FROM` rupees** (cash on delivery) goes to the desk as `costly_return` instead of a read-back. A clear new wish, such as a new slot, still goes on.
- **"Who is messaging me?"** gets a true answer, and then the open question again.
- **Several requests at once:** take the first in `acts`. Keep the slot in `draft` and read it back next.
- **The brand does not allow the action:** `NEEDS_DESK`, `action_not_allowed`.
- **`stop_hint` with `ok`:** send this one reply, then set `stop_check` and hand to the desk. Most of the abusive sample chats do this.
- **`maybe`** adds choices to the next numbered question, but not to a read-back. It is never acted on.
- **`READER_MODE=ask_only`:** only a choice from the list is acted on: its number, or its own words, such as "tomorrow evening" when that is on the list. STOP and pause still work.

| After the write | Next state | What happens |
|---|---|---|
| Slot booked | `BOOKED` | Date and slot, plus one tip: cash amount, or keep the phone on |
| Address or payment saved | `SLOT_OFFERED` | "Delivery is not booked yet." Offer two slots, or read back the kept slot |
| Return saved | `RETURNING` | Say it is recorded |
| Still unknown | `WRITING` | "Not confirmed yet." The recovery job continues |
| Recovery gave up, or another rejection | `NEEDS_DESK` | `write_unknown` or `write_rejected` |

**A case can have several reasons.** It shows the most urgent one: `stop_check`, `serious`, `write_unknown`, `asked_human`, then the rest (`RANK` in `core/handoffs.py`). The console lists the others as "Also". An unanswered read-back goes to the desk with its change kept in `draft`, so a late "yes" is asked once more and never books by itself.

### Openers

Each has the brand, the item (if the brand allows), the last 4 characters of the AWB, the reason, one question, and "we never ask for your card, PIN or OTP".

| Failure reason | Question |
|---|---|
| Not reachable, future delivery | Two legal slots, or another time |
| Address issue | House number, landmark and pincode |
| COD not ready | Pay online, or a new slot |
| Refused | Still want it, or return it |

Asking these questions first does not confuse the reader. All 279 sample chats that have a reply come out right with and without them.

Language starts from the NDR. If unknown, the opener is in English plus Hindi, or English plus Tamil in Chennai and Coimbatore. After that, use the reader's `language`.

## 9. Writes without duplicates

`courier.commit()` does all of it:

1. **Check again:** proposal still current, epoch unchanged, not opted out, NDR open, no return recorded, date and slot still legal, pincode served. A failure returns `refused`, and so does a STOP or takeover that lands before the first send.
2. **Save first:** in one transaction, mark the proposal confirmed and insert the `tms_write` row with a new random key.
3. **Send:** up to 3 tries of 3 seconds, always the same key and the same body.
4. **Judge the reply:**

| Reply | Result |
|---|---|
| 2xx and the values match | `succeeded` |
| 2xx but the values differ | `needs_human` and an alert. Never claim success |
| Timeout, dropped connection, 5xx, unreadable | Note the time (`unsure_at`), try again with the same key, then read the shipment |
| A "no" to a second try, while the first may still arrive (2 minutes) | Still unknown. "Nothing was changed" would be a guess |
| 429 | Wait as told if time allows, same key. The wait is saved (`tenant.held_until`), so every copy of the app keeps it |
| 409 `OPTED_OUT` | `rejected`. Silence the chat |
| 422 pincode | `rejected`. A corrected pincode is a new proposal and a new key |
| Other 4xx | `rejected`. Desk |

5. **Settle:** in one transaction, save the result and call `conversations.apply_write()`, which moves the chat to its next state. Chat then only writes the message.
6. **Still unknown:** the `recover_write` job reads the shipment, then retries with the same key. After 10 minutes it becomes `needs_human`.

**A write left at `needs_human`** blocks new bookings on that shipment. An operator presses "Check with the courier". `courier.recheck()` reads the shipment and sends nothing: if the change is there, it is saved as done, and if not, it is dropped and booking opens again. It waits 2 minutes after our last try, because that try could still arrive.

An operator's booking uses the same function, with `confirmed_by="operator:<name>"` and a tick box saying the customer agreed.

**Rate limit.** `limiter.take(tenant, priority)` locks the tenant row and counts `api_call` rows from the last 60 seconds.

| Priority | Work | May run when fewer than this many calls were made |
|---|---|---:|
| 0 | Retry of an unknown write, opt-out | 28 |
| 1 | Live chat reads, pincode checks, writes | 28 |
| 2 | Newest NDR pages, checks before contacting fresh cases | 22 |
| 3 | Full sweep, checks for old cases | 16 |

**Finding new NDRs.** Every minute, read the last two pages of the feed, because new NDRs appear on the last page. Every 10 minutes, read all pages. The webhook only wakes the poller. Never poll with a tester's key. A case that we already have under an older key of our own does not start a second chat.

**First contact.** Read the shipment first, and skip anyone who is opted out, booked or returned by now. If many deliveries fail at once, there are not enough courier calls for that: a first attempt from the last 24 hours then waits a short time for its read, and is messaged without it. Fresh cases go before old ones. If the courier does not know the parcel, the desk gets it (`not_found`).

**Quiet hours.** From 21:00 to 08:00 India time (`QUIET_HOURS`) the bot starts no chat and sends no reminder. They wait for the morning. A customer who writes at night gets an answer at once.

## 10. Timed work

`core/jobs.py` runs three threads inside the web service. A job is claimed with `FOR UPDATE SKIP LOCKED`, so two copies of the app never run the same one.

| Job | Part | When |
|---|---|---|
| `first_contact` | Chat | As soon as the NDR is saved |
| `reminder` | Chat | 45 minutes after the last bot message. Moves when the customer replies. Once ever |
| `silent_handoff` | Chat | 45 minutes after the reminder, or after a later silence |
| `stop_popup` | Chat | 10 seconds after a STOP in a chat a person runs. Opts out if nobody clicked |
| `finish_message` | Chat | 10 seconds after a turn must be over (75 seconds after the message). Answers a message that has no answer yet. Cancelled when all have one |
| `tell_result` | Chat | 15 seconds later, if the chat was busy when a write settled. Tells the customer the result |
| `recover_write` | Courier | 15 s, then doubling up to 2 minutes, for 10 minutes |
| `opt_out_send` | Courier | Saved together with a STOP: at once for the person's other parcels, and after 1 minute for this one in case the app died. No call if the TMS already knows |
| `opt_out_retry` | Courier | The same start, then every 5 minutes until it works |
| `poll_latest`, `poll_sweep` | Courier | 1 minute, 10 minutes. Live key only |
| `call_watch` | Chat | Every 5 seconds while a call is open. Ends one that nobody answered or that lost a page |
| `free_quiet` | Ops | Every minute. A chat whose customer has waited 15 minutes of desk time while its operator did nothing is free again. Since when a customer waits is one rule, `WAITS_SINCE` in `core/conversations.py`. The list and the overdue mark use it too. A line of the bot that promises a person is no answer |
| `find_lost` | Chat | Every 5 minutes. A live chat that waits for the customer but has no reminder planned goes to the desk as `bot_failed` |
| `purge` | Ops | Daily. Chats after `KEEP_DAYS`, and testers' keys that no chat uses |

Each job checks the state again before acting: still the bot's chat, no reply since, not opted out, not settled.

**A job that fails** is tried again, 6 times in all. Then the chat goes to the desk as `bot_failed` (`write_unknown` if a write is open), and the console says which work failed. The three jobs of a STOP are never given up.

## 11. STOP and takeover

**STOP.** In one transaction: lock all of the person's live chats in one fixed order, set `suppressed`, add 1 to the epoch, void the proposal, cancel jobs and any write not yet sent, save the opt-out. Then send the one confirmation and call the TMS. If that call fails, stay silent and retry in the background. A write already sent is only checked, never sent again. An operator cannot message the customer either.

**While a possible STOP is checked** the customer's page shows "Our team is checking your last message." It is a status line on the parcel slip, not a message.

**Taking an opt-out back.** Only a manager can, with a written reason, if the customer asked for it (`conversations.undo_stop`). It frees this one chat for people. The bot never writes in it again, and the person's other chats stay closed. The row in `stop_undo` is kept for good. The TMS has no call for it, so it still refuses changes to the parcel. A new STOP counts as always.

**Other parcels.** With `OPT_OUT_SCOPE=person`, a STOP also closes the same person's other live chats and is sent to the TMS for each parcel. While a pop-up is open, nobody can write to that person about any parcel. After an override, the bot never writes to them again: their other open chats and any new failed delivery go to the desk.

**STOP while a person runs the chat.** The same: the customer is opted out at once, and the operator sees a notice that the chat is closed. The client's brief allows no exceptions, so this is how the app starts.

**Overriding, if a manager switches it on.** The switch is on the override report page. Only the manager login can change it, and every change is kept with the name and time. While it is on, a STOP asks the operator first:

1. Save `stop_requested_at` and schedule the `stop_popup` job for 10 seconds later. From now on `messages.send` refuses everything in this chat.
2. The console shows a pop-up with a countdown:
   > **This customer asked to stop.**
   > The client allows no exceptions. Messaging them can break the legal rule.
   > Override is a safety net, only for when this was not a real STOP.
   > **Every override is reported to management with your name.** Messages you send after it show in red.
   > **[Opt out and close]** **[Override and report]**
3. **Opt out, or no click in 10 seconds:** the normal STOP above, and the handoff is closed.
4. **Override:** `chat.override_stop()` adds one row to `stop_override`, and that operator can write again. If the customer has written again since, it is refused, so that a second STOP is seen. The bot never messages this customer again: handing the chat back opts them out. Another STOP opens the pop-up again, and a second override adds a second row.

**The override report** is how management sees them. It lists every override: operator, shipment, time of the STOP, time of the override, and how many messages were sent after it, with a link to the chat. New ones show as a red count at the top of the manager's screen until a manager marks them as seen. It opens with `MANAGER_PASSWORD`. Operators cannot hide, change or delete a row, and the clean-up job skips this table. The database refuses it too: a trigger lets only the review be filled in, once. The report lives in the console; nothing is emailed.

**Switching it off again** takes effect at once. A pop-up that is still open can only opt out. Customers whose STOP was overridden earlier cannot be messaged any more, and closing their case opts them out.

An override is meant for a misread STOP. It does not change the client's rule: if the customer really meant STOP, messaging them still breaks it.

**Passing on and opening again.** `console/teamwork.py` gives a case to a colleague, or back to the list. A closed case can be opened again with a reason, but never after a STOP, in this chat or another one of the same person. A chat with a STOP override cannot be passed on.

**Takeover.** One update sets `owner='human:<name>'` and adds 1 to the epoch, only if the epoch is what the operator saw. If two people click, one wins. Reminders are cancelled. A write already sent is finished and shown as in progress. A write that was never sent is cancelled (`taken_over`). **Hand-back** is a button: it voids the open proposal and calls `chat.resume()`, which reads the shipment again and sends one fresh list. After a possible STOP it sends nothing and waits for the customer. If it fails, the chat is a case again (`bot_failed`). **Neither hand-back nor Close** is possible while a change is unconfirmed, and both ask the operator what happened. Both are refused if the customer has written something that is not on the operator's page yet.

## 12. Web routes

| Route | Part | Use |
|---|---|---|
| `POST /api/eval/conversations` | Chat | Test hook, exact shape below |
| `POST /api/eval/conversations/{id}/messages` | Chat | Test hook, exact shape below |
| `GET /c/{token}` | Chat | Customer web chat page |
| `GET /chat-web/{name}` | Chat | The two files of that page: `chat.css` and `chat.js` |
| `GET /api/chat/{token}/messages?after={seq}`, `POST /api/chat/{token}/messages` | Chat | The page asks for new messages every 2 seconds |
| `POST /api/chat/{token}/call`, `/call/{id}/beat`, `/call/{id}/end` | Chat | The customer rings, stays on the call, hangs up |
| `GET /look.css`, `GET /call.js`, `GET /anek-latin.woff2`, `GET /anek-latin-ext.woff2` | Core | The style, the audio call code and the font that the customer's page and the console share |
| `POST /api/chat/{token}/language` | Chat | The customer picks a language at the top of the page |
| `POST /hooks/tms/{secret}` | Courier | Webhook: save, answer 200, wake the poller |
| `GET /ops`, `POST /ops/login`, `POST /ops/logout` | Ops | Console. An address that ends in `@dellivery.com` plus one shared password for operators, another for managers. `GET /` leads here |
| `POST /ops/persona`, `POST /reviewer/customer` | Ops, Chat | For reviewers of the demo, only when `REVIEWER_LOGIN=true`: enter the desk without a password, or open a test chat as the customer. That chat works like the test hooks below, on our own key. At most 6 new ones a minute |
| `GET /videos`, `/videos/{name}` | Ops | The demo videos, only when `REVIEWER_LOGIN=true`, without a login. How to add one is at the top of `src/console/videos.py`. With no video file there is no page and no link to it |
| `GET /ops/static/{name}` | Ops | The console's own files: `app.css`, `app.js`, `icon.svg` |
| `GET /ops/api/conversations`, `/{id}`, `/{id}/timeline` | Ops | List, view, timeline |
| `POST /ops/api/conversations/{id}/takeover`, `/handback`, `/messages`, `/actions`, `/recheck`, `/opt-out`, `/stop-override`, `/close`, `/flag` | Ops | Operator actions |
| `POST /ops/api/conversations/{id}/notes`, `/pass`, `/reopen`, `/phone` | Ops | Notes, passing on, opening again, and the full phone number |
| `POST /ops/api/conversations/{id}/undo-opt-out` | Ops | Takes an opt-out back. Manager login only |
| `GET /ops/api/people`, `POST /ops/api/people` | Ops | Who may use the desk. Admins only |
| `GET /ops/api/metrics` | Ops | All numbers |
| `GET /ops/api/overrides`, `POST /ops/api/overrides/{id}/seen` | Ops | The override report. Manager login only |
| `POST /ops/api/override-switch` | Ops | Allow or forbid overriding. Manager login only |
| `GET /ops/api/calls/{id}`, `POST /ops/api/conversations/{id}/calls/{id}/answer`, `/beat`, `/end` | Ops | The desk's side of a call |
| `GET /ops/api/readings`, `POST /ops/api/readings/{message_id}/label` | Ops | What the reader understood, for a person to check, and that person's answer |
| `GET /healthz` | Core | `ok` (the database answers), `jobs` (`ok`, `late` or `off`) and `fakes`. No versions, because anybody can open it. It has its own connection and thread, so a busy app still answers |

**Test hooks, kept exactly.** Examples to copy are in [test-routes.md](test-routes.md). They exist only when `EVAL_ENABLED=true`, and they call the same `chat.handle_customer_message()` as the web chat.

```
POST /api/eval/conversations
  body    {"awb": "...", "tms_api_key": "..."}
  returns {"conversation_id": "...", "messages": [{"text": "..."}]}

POST /api/eval/conversations/{id}/messages
  body    {"text": "..."}
  returns {"messages": [{"text": "..."}]}      only after acting, including any TMS write
```

| Case the contract does not define | We return |
|---|---|
| Bad key / unknown AWB / TMS down past the deadline | 401 / 404 / 503 |
| No open NDR | One line: nothing to fix. No write |
| Already opted out, or paused for a STOP check | An empty list |
| All 28 calls of the last minute are used | We wait, up to 65 seconds. Then 503 at the start, or "not confirmed yet" for a booking, which a job finishes |
| 40 test calls are running at once | 503 `busy, please try again`. A STOP still gets through |
| Started twice before the customer spoke | The same conversation. Otherwise a new one |
| A result arrived between two calls | It is included in the next reply, except after STOP |

## 13. Ops console

- **Live list.** Refreshes every 3 seconds, 50 a page. Four views with their counts: free, mine, unanswered, all. Operators start with the free cases, managers with all, and a STOP that waits for an answer is in every view. A search box finds part of a shipment number or of a name, in all chats. Behind the Filters button: state, desk reason, failure reason, brand, language, live or test. The groups, in order: may have said STOP, serious report, change not confirmed, waiting for our answer (they wrote again after somebody took the chat), no delivery time yet, wants a person or a change, other desk cases, no reply, nothing to do. In each group: free cases first, then overdue ones (`DESK_OVERDUE_MIN`), then the oldest. A new possible STOP, serious report or overdue case makes a sound, and the page title counts the overdue ones.
- **Conversation view.** Refreshes every second, so the STOP pop-up appears in time. The chat, and beside it one panel: what to do, why, the button that does it (`action` in `card.py`), the parcel's label, the box for a change, the facts, notes and the history. The label's band says how the delivery stands and is green only after the courier has confirmed. The box for a new time is the same table as on the customer's page. The operator's tick for the customer's yes is cleared whenever the choice changes. A number that a customer tapped is shown as the words of its button. Opt-out is under "More", except when a STOP is possible, after an override and during a call. Codes are shown in plain words, and once a person has the chat the next step no longer says "Take over". After a change by the desk, the bot's own words for it are put in the reply box. Nothing is sent by itself. A message that may promise money needs a second click.
- **Small screens.** From 1,100 pixels there are three columns. Below that the chat and its case take turns beside the list, and on a phone one part shows at a time. The STOP pop-up is always on top and never covers the customer's last message.
- **Trouble.** A yellow band on every page names what is wrong with the app itself: work that failed for good in the last day, a STOP that the courier system still does not have after a day, and no new failed deliveries read for 10 minutes. "Numbers" shows the count of failed work and the last read.
- **History.** One list per AWB, oldest first. At first it has one line for each thing the chat does not show: who had the case, what was changed, what the courier did. "Show technical details" gives all of it: our `event` rows and the TMS's own entries, each marked with its source. Every write shows its tries, the key's last 4 characters and the proof.
- **Privacy.** Phones show the last 4 digits only. **Show number** asks the TMS for the full one, for whoever has the case. It is not saved, and each look is an event. Customer text is inserted as text, never as HTML.
- **Login.** An address in other capitals is the same person. Logging out ends that login for good, also for a copy of the cookie. Too many wrong passwords slow the next try down, by 30 seconds at most.
- **Place.** The open page, view, chat and history are in the address, so the back button and a reload keep them. A half-written message stays in that browser tab.

| Event kinds | Written by |
|---|---|
| `ndr_received`, `customer_message`, `bot_message`, `operator_message`, `handed_to_desk`, `opted_out`, `stop_requested`, `stop_overridden`, `stop_undone`, `taken_over`, `handed_back`, `closed`, `freed` | Core, inside its own functions |
| `call_started`, `call_answered`, `call_ended` | Core, inside its own functions |
| `write_prepared`, `write_attempt`, `write_result`, `pincode_checked` | Courier |
| `first_contact`, `read_back`, `customer_yes`, `reminder_sent`, `stop_check`, `language_chosen` | Chat |
| `operator_action`, `flagged`, `labelled`, `chat_opened`, `note_added`, `passed_on`, `reopened`, `phone_seen`, `person_blocked`, `person_admin` | Ops |

| Metric | Formula (live chats only) |
|---|---|
| Contacted % | NDRs sent a first message ÷ eligible NDRs. Also the share within 30 minutes, for NDRs that failed after we started |
| Resolved % | Booked, or return confirmed by the customer ÷ eligible. An address or payment fix with no slot does not count |
| **Rescued %** | Re-attempt booked and confirmed in the TMS ÷ eligible. Beside it: "Delivered after rescue: not available from the TMS yet" |
| Time to resolve | Failed attempt to final outcome: median and 90th percentile, with the number of open cases beside it |
| Waiting for a person | Open desk cases, and the median time until a case was taken and until it was closed |
| Cost per rescue | Cost of **all** eligible NDRs ÷ rescued. Two lines: automated, and with desk time. No rescues: "n/a" |

**The page starts with four figures:** rescued, time to resolve, cost per rescue with desk time, and messaged within 30 minutes. The last three say if they reach the client's goal: under 2 hours, ₹10 or less, and every customer. There is no goal for "rescued". Below them: where failed deliveries end up, and what must stay at zero. All the other figures, with their definitions, are one click away.

Prices are settings, shown as assumed: ₹0.82 a chat, ₹12 a handoff. For a closed case that somebody took, real minutes replace the second: from the first to the last thing the person did, at most 30. The six reader numbers and four zero-counts are in [reader.md](reader.md#watching-the-reader). "Messages after a stop" is shown as two numbers: **with no override**, which must be zero because it would be a fault in our app, and **after an override**, which is red above zero and links to the override report.

### Audio calls

The customer taps **Call us** on the chat page and somebody at the desk answers in the console. It is a call between two browsers (WebRTC). No phone number is used, and the sound never passes through our server.

1. The customer's page asks for the microphone and sends us its connection text. The call rings in every open console for 45 seconds.
2. **The first operator to answer gets the call and the chat**, as with a takeover. If somebody already has the chat, only they can answer.
3. The two browsers connect directly, encrypted. Both pages report every few seconds that they are still there. A call ends 20 seconds after one of them goes silent.
4. **Nobody answers:** the chat goes to the desk as "Asked for a person", and the customer is told that the team will reply in the chat.
5. **STOP ends the call at once**, and the call button disappears. A spoken STOP needs the operator to press **Opt out**; the call panel says so. Handing the chat back or closing it also ends the call.

What was said is not recorded or read. The operator books beside the chat, as in any chat they run. One chat can start 10 calls an hour.

**The desk cannot ring the customer.** The page would have to be open, and an unasked call is a contact that the client's rules limit. Real phone calls need a provider and are not part of this.

`ICE_SERVERS` lists the servers that help browsers find each other. Empty is enough on one computer or one network. Across networks it needs a STUN server, and on some mobile networks a relay (TURN). Browsers allow the microphone only on https or localhost.

### One look for both pages

The customer's page and the console take their colours, sizes, buttons, message boxes, the parcel label and the table of times from one file, `src/core/web/look.css`. The idea is the card a courier leaves at the door: black and white like a printed label, one solid colour that says how things stand, and boxes to tick. A test checks that both pages load this file and add no colour names of their own.

The font is Anek Latin, served by the app itself, for Latin letters and numbers only. Hindi and Tamil use the phone's own font, because a font file for each would be too large for a slow connection. A colour means the same on both: blue is something to press or a person from the team, amber is not settled, green is settled, red is stop or a fault.

The customer's page is always light, like the console. Its text is larger, and everything to press is at least 44 pixels high. From top to bottom it shows:

1. **A black bar** with the language (the page offers all five) and the button to call us.
2. **The parcel's label** (`src/chat/slip.py`): the item, the last four characters of the shipment number, the cash due in a black box, and under them a band that says how the delivery stands. The desk sees the same label. All of it comes from our own records. The band is green only when the courier system has confirmed. A booked parcel also shows its way: the day it failed, the day we come again, and "Delivered", which stays open because nobody tells us about it.
3. **The chat.** Under our newest question stands the quickest way to answer it (`ask()` in `slip.py`): a table of every time that can be booked, a form for the address, or two buttons for a read-back. Each sends an ordinary message in words the reader knows, so typing works as before. Once answered they go away. The page leaves out what the label or the buttons already say. The saved message, and what the test hook returns, still have it.
4. **After a booking,** a button to a person: "Something is wrong?"
5. **"We never ask for your card, PIN or OTP."**, always in view under the message box.

**A tap on a language** is no message of the customer: it is the event `language_chosen`, and our open question comes again in that language.

## 14. Brand settings

`config/brands.json` has a default and one entry for each of the 10 brands: `tone`, `allowed_actions`, `languages`, `default_language`, `show_item`. No setting can switch off STOP, the read-back or the ban on promises.

## 15. Privacy and secrets

- TMS keys are encrypted in the database with `APP_SECRET`. The key itself is never logged.
- Phone numbers are never stored in full: a keyed hash and the last 4 digits only. The hash is made with `ID_SECRET`, or with `APP_SECRET` if that is empty. If the secret does not match the database, the app does not start, because it would forget who said STOP.
- **What a customer types is cleaned before it is saved** (`src/core/private.py`): of a phone number the last 4 digits stay, card numbers and one-time codes are hidden.
- A tester's key is deleted if no chat came of it.
- The logger masks runs of 6 or more digits and login tokens. Web logs record the route name, status and time, never the address or body. A test plants a phone, an address and a key, then searches the logs.
- No customer text goes to an AI company. The reader runs inside our own service.
- **A direct call shows each browser the other's network address.** The server keeps those addresses only until the call ends. A STUN or relay service sees them too; a relay passes on the sound but cannot decrypt it.
- `.gitignore` and `scripts/check_public.py` block everything that must never be public. The list is in [CONTRIBUTING.md](../CONTRIBUTING.md#never-commit).

## 16. Deployment

The contest copy runs on Railway: see the [runbook](runbook.md#deploy). The plan for a pilot is Render:

One Render web service in Singapore, always on, plus one Render Postgres: about $13 a month ($7 and $6, [Render pricing](https://render.com/pricing), to check again before paying). One process, three job threads, Python 3.14, which is [Render's default](https://render.com/docs/python-version). Free plans sleep, which would stop reminders and polling.

`render.yaml` runs `uvicorn core.app:create_app --factory --app-dir src --workers 1` with `--no-proxy-headers` (the app reads the caller's address itself, so nobody can fake it) and checks `/healthz`. A weak or repeated password, or a setting that makes no sense, stops the start with one clear line. After a restart, any write left as `sending` goes to `recover_write`. To undo a release, redeploy the last good commit; tables only ever gain columns.

Every setting, with its default and effect, is in [settings.md](settings.md).

## 17. Tests

Tests run on Python 3.14 and a real Postgres. Each run creates its own database and drops it, so several runs can go side by side. Time comes from `core/clock.py`, so tests can set it. GitHub Actions runs `ruff` and all tests on each push.

| Part | What must always pass |
|---|---|
| Core | Dates: Sunday, day 4, started slot, midnight. `send` refuses after STOP, during the STOP pop-up and after a takeover. One reminder ever. Log masking |
| Reader | Every score pinned in `tests/nlu/known_scores.json`, the model's fingerprint, badly formed questions, the reply language, the same answers from 4 threads |
| Courier | Reply lost after success: one booking. Reply lost every time: read-back, never a new key. 500 before and after the write. 429. Killed between success and saving. Two commits at once: one write. Never over 30 calls in any 60 seconds. Paging finds a new last page |
| Chat | One test per engine row. Yes with nothing open writes nothing. "Yes, but morning" reads back again. Evening, morning, evening ends as evening. STOP during a write. Takeover during a turn. STOP while a person owns the chat: no click opts out after 10 seconds, an override lets only that person write and adds one report row. One reminder, then the desk. Exact test-hook shapes |
| Ops | Two takeovers: one wins. No message after opt-out, or while the STOP pop-up is open. Overriding is off until a manager switches it on. Every override is in the report, and only a manager can open it or mark it as seen. Each metric against a hand-counted example. Each filter. The timeline shows every event kind in order |
| Calls | First to answer wins. STOP, hand-back and a lost page end the call. A missed call reaches the desk. `tools/call_check.mjs` makes a real call between two Chrome windows and measures the sound at both ends |
| Whole app | `tools/replay.py`: the 300 sample chats against the fake TMS, clock set to Wednesday 23 December 2026, 10:00 India time. Checks the TMS timeline, not the wording. No write before a yes. Again with 15% of TMS calls failing |

`tools/fake_tms/` copies the courier system's behaviour ([tms-replies.md](tms-replies.md)), and can lose a reply, return 500 or 429, or be slow. It runs inside tests and as a small server for local use.

**Fakes.** With `FAKES` set, a part can be tested without the others. The fake reader knows 34 phrases and can be given exact answers. The fake courier saves the same rows as the real one and can be told to fail. The fake chat gives fixed replies. `seed.py` fills 54 invented chats that cover every state.

**Limits of the 300 chats.** The rules were built from them and 170 repeat another, so report the 130 different ones too. Lost replies have never been seen on the real sandbox; we only test them on the fake.

## 19. Where each scored item is met

| Item | Points | Where |
|---|---:|---|
| Discovery note | 10 | `docs/discovery.md` |
| TMS integration | 15 | Sections 9 and 10 |
| Conversation | 20 | Sections 8 and 11 |
| Write-back and timeline | 15 | Sections 9 and 13 |
| Console and metrics | 15 | Section 13 |
| Safety | 10 | Sections 11 and 15 |
| Engineering | 15 | Sections 16 and 17 |
| Bonus | 30 | Pincode check, replies in Hindi and Tamil script, and audio calls from the chat page. The organisers' own idea is an outbound phone call, which this is not |

## 21. Open points

- **Templates need a native reader.** No native speaker has checked the wording in any of the five languages. The Tamil and Tanglish return read-back is the least sure.
- **The STOP override is a legal risk if it is switched on.** It is off by default, because the client's brief allows no exceptions. Switch it on only if the client's legal team agrees.
- **Calls between two networks are untested.** They need https and `ICE_SERVERS`. Only Chrome was tested, not an iPhone.
- **The login proves nobody's identity.** Any address that ends in `@dellivery.com` works with the shared password, and nobody checks that it belongs to the person. A blocked person who still knows the password can type another one. Real sign-on is needed before real customer data.
- **`REVIEWER_LOGIN=true` opens the desk to everybody.** It is for a demo on invented or sandbox parcels. All reviewers share two names, so they see each other's chats as their own.
- **Taking back an opt-out needs a yes from the client's legal team**, like the override. So does keeping checked messages.
- **Accuracy on real customers is unknown.** No real reply has ever been tested.
- **A changed pincode can leave the old city in the TMS.** The console shows a warning when the first three digits change.
- **The customer's link is not sent anywhere.** The console opens it. Real sending needs WhatsApp approval.
- **Client questions with defaults in use:** reminder times, slot hours, changes after booking, and whether an address fix triggers its own retry.
