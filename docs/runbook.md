# Runbook

For whoever keeps the app running. Commands assume you are in this folder on a Mac. The contest copy runs on Railway, in Singapore, with Postgres 18. **A push to `main` deploys it again.**

## Is it healthy?

Open `/healthz`. It returns 200 when the database answers. The reader's version is on the console, under **Numbers**.

| Field | Should be |
|---|---|
| `ok` | `true` |
| `jobs` | `ok`. `late`: first messages, reminders and late bookings are not running, so look in the log. `off`: `JOBS_ENABLED=false` |
| `fakes` | `[]`. Anything else means a test double is running |

On the console, open **Numbers**. The figures under "Must stay at zero" must be zero. In the logs, search for `ALERT`: [each one needs a person](#alerts-in-the-log). Nothing sends alerts to anybody, so look at least once a day.

## Start and stop on a Mac

```bash
LC_ALL=en_US.UTF-8 /opt/homebrew/opt/postgresql@17/bin/pg_ctl -D /opt/homebrew/var/postgresql@17 -w start
```

```bash
.venv/bin/uvicorn core.app:create_app --factory --app-dir src --port 8010 --no-access-log
```

Ctrl+C stops it. Stopping is safe at any moment: unfinished changes and reminders are in the database, and the app picks them up at the next start.

## Deploy

On Railway, the start command, the health check `/healthz` and the settings are in the service's own pages, not in a file. The trial ends about 26 January 2027, and then needs a paid plan.

`render.yaml` describes one web service and one database on Render. Neither may be on a free plan, because free plans sleep and reminders would stop.

1. All tests pass, and `python scripts/check_public.py` finds nothing private.
2. Set `OPS_PASSWORD`, `MANAGER_PASSWORD`, `TMS_API_KEY` and `ADMIN_EMAIL` in Render. It makes the other secrets itself.
3. For audio calls, set `ICE_SERVERS` (below).
4. Deploy, then check `/healthz`.
5. Hold one chat on a sandbox parcel and look at its timeline.
6. Make one call from a phone on mobile data to a console on another network.

**To undo a release**, redeploy the last good commit. Tables only ever gain columns, so old code runs on a new database.

**Never let a new release change `APP_SECRET`, `ID_SECRET` or `TMS_API_KEY`**: [this is why](#two-settings-you-must-not-just-change).

## Audio calls

Customers can only call from an https page, and somebody must have the console open in a visible tab. Browsers slow down hidden tabs, so a ring can be missed there.

`ICE_SERVERS` helps two browsers find each other. Without it, calls connect only inside one network. Get a STUN and TURN (relay) address from a provider, and set it on one line:

```
[{"urls": "stun:stun.example.com:3478"}, {"urls": "turn:turn.example.com:3478", "username": "...", "credential": "..."}]
```

Every customer page receives this relay password, so use an account that is only for this and has a spending limit.

**Calls ring but do not connect:** the relay is missing, wrong or used up. Chat still works. `CALLS_ENABLED=false` hides the button.

## Settings

[settings.md](settings.md) lists every setting. This section holds only what you need in trouble.

### Two settings you must not just change

| Changed setting | What happens |
|---|---|
| `APP_SECRET` | **The app does not start.** The log says `This database was made with another ID_SECRET`. With another secret it would forget who said STOP. Put the old one back, or follow the steps below |
| `TMS_API_KEY` | Nobody gets a second first message, and STOPs still hold. But open chats go on with the **old** key. Once the courier switches it off, their bookings fail |

Both are covered by tests with invented parcels. Neither has been tried on a real server.

- **Keep a copy of `APP_SECRET`** (and of `ID_SECRET`, if you set one) somewhere safe outside Render. If it is lost, the STOP list is lost with it.
- **To get a new `APP_SECRET`**, for example because it got out: first set `ID_SECRET` to the **old** `APP_SECRET`, then set the new `APP_SECRET`, and restart. STOPs still hold. Everyone must log in again, and stored keys other than our own can no longer be read. **From then on never change `ID_SECRET`.**
- **If the courier gives you a new key**, ask them to keep the old one working for some days, so that open chats can finish. Then set the new one and restart. The log says `TMS_API_KEY is new for this database`. A new **sandbox** key brings the same parcel numbers again, so no new chats appear. To start fresh with one, use a new database.

### For a bad day

| Setting | Effect |
|---|---|
| `READER_MODE=ask_only` | The bot acts only on a choice from its list, by number or in the same words, not on free text. STOP still works. Use it if the reader misreads people |
| `POLL_ENABLED=false` | No new failed deliveries are picked up. Open chats go on |
| `EVAL_ENABLED=false` | Closes the two test routes. Do this before real customers |
| `REVIEWER_LOGIN=false` | Closes the way into the desk without a password. Do this before real customers |
| `CALLS_ENABLED=false` | Hides the call button. A call that is already on goes on |
| `JOBS_ENABLED=false` | Stops first messages and reminders, **and also** the job that finishes unconfirmed changes. The jobs of a STOP still run. Use it only for a short time |

Each needs a restart.

## Alerts in the log

Search the log for `ALERT`. To follow one chat, search for `chat=` and the first 8 characters of its number. These are the alerts:

| Line in the log | What it means | What to do |
|---|---|---|
| `ALERT the TMS refused our own key, so no new NDRs are found` | The courier system does not accept `TMS_API_KEY`. No new customers are contacted, and bookings fail too. The app tries again every 10 minutes | Ask the courier's team if the key was switched off. Read the warning above before you set a new one |
| `ALERT 3 unreadable rows on page 40 of the NDR feed` | The courier sent failed deliveries in a shape we do not know. Those customers are **not** contacted. The rest of the page is | Tell the developer. Compare the feed with [tms-replies.md](tms-replies.md). The code to change is `src/courier/wire.py` |
| `ALERT a reattempt write needs a person: gave_up, write ...` | We sent a change and do not know the result. `gave_up`: no clear answer for 10 minutes. `mismatch`: the courier shows something else than we sent. The first word can also be `address`, `payment_mode` or `rto` | In the console, filter by the desk reason "Change not confirmed" and follow [these steps](#a-chat-says-change-not-confirmed) |
| `ALERT job first_contact failed for good, chat ...` | A piece of work, here a first message, failed 6 times. The desk has the chat as "The bot failed" | Tell the developer, with the lines `job ... failed, try` above it. The desk writes to the customer |
| `ALERT no first message in chat ...` | The parcel could not be read, so this customer was not written to. The desk has it as "The bot failed" | The desk writes to the customer |
| `ALERT the NDR feed gives a wrong total` | The courier's list says a wrong number of rows. The app reads it page by page, so nobody is missed | Tell the courier's team |
| `ALERT JOBS_ENABLED is off` | At the start: no first message, reminder or late booking | Switch it on again when you can |
| `ALERT these parts are fake: ...` | At the start: `FAKES` is set. Nothing real happens | Empty `FAKES`. On Render the app does not start with it |
| `ALERT chat ... had no timer` | A chat waited for the customer, but its reminder was gone. The desk has it as "The bot failed" | Tell the developer. It should never happen. The desk writes to the customer |

**The console shows most of this too**, in a yellow band at the top of every page. It also warns when nothing new was read from the courier for 10 minutes. Nothing is sent by email or phone, so somebody must look.

## Problems

### The courier system is down

Customers are told that nothing is final. Unconfirmed changes are tried again for 10 minutes with the same key, then go to the desk as "Change not confirmed". Do not book by hand until the history shows the result.

### A chat says "Change not confirmed"

1. Take over the chat.
2. Press **Check with the courier**. This only looks, so it cannot book twice.
3. If the change is there, it is saved as done. If not, it is dropped, and you can book again.

### A customer got the wrong slot

1. Tell the client: "We booked the wrong slot for this customer. That is our error."
2. Open **Full history** beside the chat and tick **Show technical details**. It shows what the customer wrote, what the bot repeated, the yes, and what was sent.
3. Have the desk call the customer today and correct it with the courier. The TMS has no reschedule call.
4. Check the other bookings with the same kind of message, and give the client the count.
5. Add the message to the tests, fix the cause, and say when the fix is live.
6. Give a time for the next update, not "soon".

Do not blame the customer, the courier or "the AI". Do not offer money.

### A customer says we wrote after a STOP

1. Open **Numbers**. "Messages after a stop, with no override" must be 0. Above 0 is a fault in the app: set `JOBS_ENABLED=false`, then find the message on the timeline.
2. Log in with the manager password and open the override report. It shows who overrode the STOP and what they sent.
   Overriding only works if a manager switched it on. The same page shows who did, and switches it off.
3. Press **Opt out** on the chat, and tell Legal.

### A customer was opted out by mistake

1. Read the chat. **Go on only if the customer asked to be contacted again**, in any channel. If in doubt, do nothing.
2. Log in with the manager password, open the chat, press **Take the opt-out back** and write why.
3. A person may now write in this chat. The bot stays silent, and the person's other chats stay closed.
4. The courier system still has the opt-out, and we know no way to take it back there. Ask its team, or the parcel cannot be changed.

### Somebody leaves the desk

1. An admin opens **People** and blocks the address. That ends the session at once and frees their chats.
2. Change `OPS_PASSWORD` too, and `MANAGER_PASSWORD` if they knew it. The login does not prove who somebody is, so they could type another address.

### The courier system answers 429

The app counts its own calls and stops at 28 a minute. A 429 means something else uses the same key. Give each program its own key.

### The first start is slow

All 2,000 sandbox cases arrive at once. Fresh first attempts are messaged straight away. The others need one lookup each, at about 13 a minute.

## Restoring the database

**Nobody has ever practised this.** Do it once on a copy before real customers. Render's paid databases can go back 3 to 7 days, depending on the plan ([Render's page](https://render.com/docs/postgresql-backups), read on 24 December 2026).

**A restore forgets everything newer than the backup, and STOPs are the worst part.** The app would write to those people again. So:

1. Set `JOBS_ENABLED=false` and `POLL_ENABLED=false` **before** the app starts on the restored database. Then it sends no first messages and no reminders. STOPs are still sent to the courier.
2. Keep the same `APP_SECRET`, and the same `ID_SECRET` if you set one. With another one the app does not start.
3. Find the STOPs and bookings made since the backup. The courier system has them: `opted_out` and `next_attempt` on each parcel. **There is no tool for this yet**, so ask the developer.
4. Press **Opt out** on the chat of everyone who said STOP in that time.
5. Only then switch both settings on again.

These steps come from reading the code. They have not been tried.

## Who to call

> **TO FILL IN before the app goes online.** No phone number or address is known for anyone here. This file will be public, so write down only the names and where the private list is kept.

| For | Who | How to reach them |
|---|---|---|
| Courier system down, key refused, strange answers | Karan (TMS) | **missing** |
| Wrong bookings, and news for the client | Ritu (Ops head) | **missing** |
| The desk's daily work | Fatima | **missing** |
| A message after a STOP | Legal, **no name known** | **missing** |
| The app itself | **nobody named yet** | **missing** |

## Personal data

- The database keeps the last 4 digits of a phone and a coded form of the number, never the number itself. It does keep names, addresses and messages.
- Chats are deleted after `KEEP_DAYS` (365), with the notes of the desk. The override report, the opt-outs taken back and the history of the switch are kept.
- The full phone number is asked from the courier when an operator presses **Show number**. It is not saved. The timeline shows who looked and when.
- Checked messages in `private/` are customer data. [The reader's page](reader.md#watching-the-reader) says when they go.
- Never commit the organisers' pack or `.env`. `scripts/check_public.py` checks for this.
