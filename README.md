# NDR rescue

**A chat that fixes failed deliveries.** When a parcel cannot be delivered, the app messages the customer in their language, agrees a new slot, address, online payment or return, and writes it to the courier system. The help desk sees every chat and can take over any of them.

It was built for the Dellivery pilot in the India AI Open hackathon. *NDR* means a failed delivery attempt.

> **Status:** works, and tested on one Mac. Not deployed yet, so there is no live link. Some faults must be fixed before it goes online: see [Known limits](#known-limits).

## Results

| Check | Result |
|---|---|
| 300 sample chats, whole app | 300 right, 130 of 130 different ones |
| 36 short, normal chats of our own | **Only 27 go well from start to end** |
| The same with about 15% of courier calls failing, ten times | 3,000 of 3,000 right, **no parcel booked twice** |
| Five whole chats on the real sandbox | 5 right |
| Automatic tests | All pass, except 9 of those short chats, which are marked as known failures |
| A real call between two Chrome windows | Sound measured both ways |

**Accuracy with real customers is unknown.** The rules were built from the sample chats, and no real reply has been tested. Exact counts and dates are in [docs/eval-results.md](docs/eval-results.md).

## How it works

```
 failed delivery ──> first message ──> customer replies ──> reader: what do they mean?
                                                                    │
 courier system <── one safe write <── customer says yes <── bot repeats the exact change
```

- **Nothing changes without a yes.** The bot repeats the exact change first. Only STOP is obeyed at once.
- **No double bookings.** Each change is saved with its own key before it is sent. If the answer is lost, the app looks at the parcel and only ever repeats the same key.
- **STOP is final.** One confirmation, then silence, for all of that person's parcels.
- **No AI company sees customer text.** The reader is a set of rules and a small model that run inside the app.
- **The bot cannot promise money.** Every message is a fixed template.

It handles English, Hindi, Hinglish, Tamil and Tanglish.

## Run it on a Mac

You need Python 3.14 and Postgres 17 (`brew install postgresql@17`).

```bash
LC_ALL=en_US.UTF-8 /opt/homebrew/opt/postgresql@17/bin/pg_ctl -D /opt/homebrew/var/postgresql@17 -w start
```

```bash
/opt/homebrew/opt/postgresql@17/bin/createdb ndr_dev
```

```bash
python3.14 -m venv .venv && .venv/bin/pip install -r requirements.txt
```

```bash
cp .env.example .env
```

Fill in `.env`. The app names any setting that is missing. For `APP_SECRET` and `HOOK_SECRET`, use long random text. A sandbox key for `TMS_API_KEY` comes from `POST /v1/sandbox/tenants` on the courier sandbox, and the demo below needs none. Every setting is explained in [docs/settings.md](docs/settings.md). Then start the app:

```bash
.venv/bin/uvicorn core.app:create_app --factory --app-dir src --port 8010 --no-access-log
```

| Address | What it is |
|---|---|
| `http://localhost:8010/ops` | The desk's console. Log in with any address that ends in `@dellivery.com` and `OPS_PASSWORD`, or `MANAGER_PASSWORD` for the override report and its switch |
| `http://localhost:8010/healthz` | Health check |
| `POST /api/eval/conversations` | The organisers' test routes, open when `EVAL_ENABLED=true`. Examples: [docs/test-routes.md](docs/test-routes.md) |

With `POLL_ENABLED=true`, the app loads failed deliveries from the courier system and starts chats. Each chat has a link, "Open the customer page", where you can answer as the customer. **Call us** on that page rings the console.

### Without the real courier system

This demo uses a fake courier with five invented parcels, one for each failure reason. It has its own database, so test parcels never reach the real sandbox. `.env` must exist with its two passwords and two secrets filled in. The values in the command win over `.env`, so leave the rest as it is.

```bash
/opt/homebrew/opt/postgresql@17/bin/createdb ndr_demo
```

```bash
PYTHONPATH=. .venv/bin/python -m tools.fake_tms --port 8020 --ndrs tools/sample_ndrs.jsonl
```

In a second terminal, in the same folder:

```bash
DATABASE_URL=postgresql://localhost:5432/ndr_demo TMS_BASE_URL=http://127.0.0.1:8020 TMS_API_KEY=test-tms-key POLL_ENABLED=true EVAL_ENABLED=true QUIET_HOURS=off \
  .venv/bin/uvicorn core.app:create_app --factory --app-dir src --port 8011 --no-access-log
```

1. Open `http://localhost:8011/ops` and log in. Five chats are waiting.
2. Pick the one ending in 0001, press **Open the customer page**, and answer as the customer: `1`, then `yes`.
3. See what the courier recorded: `http://127.0.0.1:8020/_fake/shipments/SAMPLE0001?key=test-tms-key`

**For another chat, as often as you like**, run this in a third terminal. It adds an invented parcel and opens its customer page, which can take a minute:

```bash
.venv/bin/python -m tools.new_chat
```

Choose the case with `--why` (`unreachable`, `address`, `later`, `cash` or `refused`), `--language` (`en`, `hi`, `hinglish`, `ta` or `tanglish`) and `--count` (up to 10).

To see how the app copes with a bad courier system, add `--errors 0.07` to the first command: 7% of calls then fail. Afterwards, press Ctrl+C in both terminals and remove the database:

```bash
/opt/homebrew/opt/postgresql@17/bin/dropdb ndr_demo
```

## Test it

```bash
.venv/bin/python -m pytest
```

It makes its own database and removes it afterwards. The reader's tests take about a minute.

`tools/call_check.mjs` makes a real audio call between two test Chrome windows, with the app running on invented data. How to start it is at the top of the file.

## What is where

| Folder | Holds |
|---|---|
| `src/core` | Tables, dates, messages, timed jobs. The one place that can send a message |
| `src/nlu` | The reader: what a message means |
| `src/courier` | The only code that talks to the courier system |
| `src/chat` | The conversation, templates and customer page |
| `src/console` | The desk's console and the numbers |
| `classifier` | The small model, its training rows and script |
| `tools` | The fake courier system with five sample parcels, the script that starts more demo chats, the replay of the sample chats and the call check |

## Documents

| To learn | Read |
|---|---|
| The problem, scope, risks and open questions | [Discovery note](docs/discovery.md) |
| How it works today | [System design](docs/system-design.md) |
| Why it is built this way | [Decisions](docs/decisions.md) |
| What the reader takes and returns | [Reader](docs/reader.md) |
| How good it is | [Test results](docs/eval-results.md), the [model card](classifier/MODEL_CARD.md) and the [classifier's scores](classifier/RESULTS.md) |
| Every setting | [Settings](docs/settings.md) |
| How to deploy, and what to do when something breaks | [Runbook](docs/runbook.md) |
| How the desk works | [Desk guide](docs/desk-guide.md) |
| How to call the test routes | [Test routes](docs/test-routes.md) |
| What the courier system answers | [Real replies](docs/tms-replies.md) |
| How to change the code | [Contributing](CONTRIBUTING.md) |

## Known limits

### Fix before it goes online

Each of these was checked in the code on 27 December 2026 and is still open.

- **Some harmless messages may still look like a STOP.** "Don't call me, I am in a meeting" gets no reply until a person looks. The common ones, such as "why am I getting this message", are fixed.
- **Nobody is told outside the console when something breaks.** The console shows failed work at the top of every page, but nothing is sent by email or phone.

### Other limits

- **No native speaker has checked the wording** in any of the five languages.
- **Overriding a STOP is off by default.** The client's brief allows no exceptions. A manager can switch it on as a safety net for a misread STOP, and each use is reported. Their legal team should agree first.
- **"Rescued" means booked, not delivered.** The courier system has not shown us a delivered status.
- **Costs use assumed prices:** ₹0.82 a chat and ₹12 a handoff.
- **Customers do not get the link by themselves.** Real sending needs an approved WhatsApp account. So "Contacted" on the numbers page counts messages that nobody may have seen.
- **Audio calls were tested on one computer only.** Between two networks they need https and a relay service (see the [runbook](docs/runbook.md)). They are not phone calls: the customer must have the chat page open.
- **All operators share one password.** The name in a report is the name they typed.
- **Some limits inside the reader were chosen partly on held-back rows** from two datasets we may not publish, so its scores on those rows look better than they are.

## Licences

The code is MIT. The model files and data have their own licences, listed in [THIRD_PARTY_DATA.md](THIRD_PARTY_DATA.md).
