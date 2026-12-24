# Runbook

For whoever keeps the app running. Commands assume you are in this folder on a Mac. The app is not deployed yet.

## Is it healthy?

Open `/healthz`. It returns 200 when the database answers.

| Field | Should be |
|---|---|
| `ok` | `true` |
| `model_version` | `2026.12.24-1` |
| `fakes` | `[]`. Anything else means a test double is running |

On the console, open **Numbers**. The boxes under "Must stay at zero" must be zero. In the logs, search for `ALERT`: it marks a change that needs a person.

## Start and stop on a Mac

```bash
LC_ALL=en_US.UTF-8 /opt/homebrew/opt/postgresql@17/bin/pg_ctl -D /opt/homebrew/var/postgresql@17 -w start
```

```bash
.venv/bin/uvicorn core.app:create_app --factory --app-dir src --port 8010 --no-access-log
```

Ctrl+C stops it. Stopping is safe at any moment: unfinished changes and reminders are in the database, and the app picks them up at the next start.

## Deploy

`render.yaml` describes one web service and one database on Render. Neither may be on a free plan, because free plans sleep and reminders would stop.

1. All tests pass, and `python scripts/check_public.py` finds nothing private.
2. Set `OPS_PASSWORD`, `MANAGER_PASSWORD` and `TMS_API_KEY` in Render. It makes the other secrets itself.
3. For audio calls, set `ICE_SERVERS` (below).
4. Deploy, then check `/healthz`.
5. Hold one chat on a sandbox parcel and look at its timeline.
6. Make one call from a phone on mobile data to a console on another network.

**To undo a release**, redeploy the last good commit. Tables only ever gain columns, so old code runs on a new database.

`APP_SECRET` encrypts the stored courier keys. **If it changes, those keys can no longer be read** and everyone must log in again.

## Audio calls

Customers can only call from an https page, and somebody must have the console open in a visible tab. Browsers slow down hidden tabs, so a ring can be missed there.

`ICE_SERVERS` helps two browsers find each other. Without it, calls connect only inside one network. Get a STUN and TURN (relay) address from a provider, and set it on one line:

```
[{"urls": "stun:stun.example.com:3478"}, {"urls": "turn:turn.example.com:3478", "username": "...", "credential": "..."}]
```

Every customer page receives this relay password, so use an account that is only for this and has a spending limit.

**Calls ring but do not connect:** the relay is missing, wrong or used up. Chat still works. `CALLS_ENABLED=false` hides the button.

## Settings for a bad day

| Setting | Effect |
|---|---|
| `READER_MODE=ask_only` | The bot acts only on picked numbers, not on free text. STOP still works. Use it if the reader misreads people |
| `POLL_ENABLED=false` | No new failed deliveries are picked up. Open chats go on |
| `EVAL_ENABLED=false` | Closes the two test routes. Do this before real customers |
| `CALLS_ENABLED=false` | Hides the call button. A call that is already on goes on |
| `JOBS_ENABLED=false` | Stops first messages and reminders, **and also** the job that finishes unconfirmed changes. Use it only for a short time |

Each needs a restart.

## Problems

### The courier system is down

Customers are told that nothing is final. Unconfirmed changes are tried again for 10 minutes with the same key, then go to the desk as "Write unknown". Do not book by hand until the timeline shows the result.

### A chat says "Write unknown"

1. Take over the chat and open **Book**.
2. Press **Check with the courier**. This only looks, so it cannot book twice.
3. If the change is there, it is saved as done. If not, it is dropped, and you can book again.

### A customer got the wrong slot

1. Tell the client: "We booked the wrong slot for this customer. That is our error."
2. Open the **Timeline**. It shows what the customer wrote, what the bot repeated, the yes, and what was sent.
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

### The courier system answers 429

The app counts its own calls and stops at 28 a minute. A 429 means something else uses the same key. Give each program its own key.

### The first start is slow

All 2,000 sandbox cases arrive at once. Fresh first attempts are messaged straight away. The others need one lookup each, at about 13 a minute.

## Personal data

- The database keeps the last 4 digits of a phone and a coded form of the number, never the number itself. It does keep names, addresses and messages.
- Chats are deleted after `KEEP_DAYS` (365). The override report and the history of its switch are kept.
- Never commit the organisers' pack or `.env`. `scripts/check_public.py` checks for this.
