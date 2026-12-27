# Settings

**Seven settings must be filled in. The rest have a default that works.** This is the full list, taken from `src/core/settings.py`. The app reads settings once, when it starts, so every change needs a restart.

**Where they come from:** the environment first, then `.env` in this folder. So a value in a command wins over `.env`. On Render they are set in the dashboard and in `render.yaml`. `.env.example` holds what a new user needs. In `.env`, put a value in quotes if it has ` #` or a quote in it.

**Words used.** *TMS*: the courier's system. *Desk*: the operators.

## Must be filled in

The app does not start without them, and names the ones that are missing.

| Setting | What it is | When to change it |
|---|---|---|
| `DATABASE_URL` | The Postgres address | For a new or a test database |
| `APP_SECRET` | Long random text. It encrypts courier keys, signs logins, and turns phone numbers into the codes that remember a STOP | **Not without reading the [runbook](runbook.md#two-settings-you-must-not-just-change).** The app does not start with a new one until `ID_SECRET` holds the old one |
| `OPS_PASSWORD` | The desk's shared password | When somebody leaves the desk. It logs all operators out |
| `MANAGER_PASSWORD` | Opens the override report and its switch. It must differ from `OPS_PASSWORD`, or nobody is a manager | When a manager leaves. It logs all managers out |
| `HOOK_SECRET` | Random text at the end of the webhook address, `/hooks/tms/...` | If the address got out. Give the courier the new one |
| `TMS_BASE_URL` | The address of the TMS | To use the fake one: `http://127.0.0.1:8020` |
| `TMS_API_KEY` | Our key for the TMS | **Not without reading the [runbook](runbook.md#two-settings-you-must-not-just-change).** Open chats go on with the old key |

**One more secret is optional: `ID_SECRET`.** It makes only the codes that remember a STOP, so that `APP_SECRET` can be changed. Empty, `APP_SECRET` does this. Set it to the old `APP_SECRET` before you change that one, and never change it afterwards.

## Switches

`1`, `true`, `yes` and `on` mean on. **Anything else means off**, also a typing mistake. An empty value means the default.

| Setting | Default | What it does | When to change it |
|---|---|---|---|
| `POLL_ENABLED` | `false` | Looks for new failed deliveries with `TMS_API_KEY`, and starts chats | On, for real work and for the demo |
| `EVAL_ENABLED` | `false` | Opens the two [test routes](test-routes.md) | On, only while somebody tests. Off before real customers |
| `JOBS_ENABLED` | `true` | Runs all timed work: first messages, reminders, polling, and finishing changes that are not confirmed | Off, only for a short time in an emergency |
| `CALLS_ENABLED` | `true` | Shows **Call us** on the customer's page | Off, if nobody can answer or calls do not connect |

## How the bot behaves

| Setting | Default | What it does | When to change it |
|---|---|---|---|
| `READER_MODE` | `normal` | `ask_only`: the bot acts only on picked numbers. STOP still works | If the reader misreads people |
| `REMINDER_MIN` | `45` | Minutes of silence before the one reminder | If the client wants another time |
| `HANDOFF_MIN` | `45` | Minutes of silence after the reminder before the desk gets the chat | The same |
| `DESK_OVERDUE_MIN` | `60` | Minutes until a desk case that nobody has taken, or a customer whose operator does not answer, counts as overdue. A guess of ours | When the client says how fast the desk must be |
| `SLOT_STARTS` | `09:00,13:00,17:00` | India time at which morning, afternoon and evening start. A slot that has started cannot be booked | When the client confirms the real hours. Always give three |
| `OPT_OUT_SCOPE` | `person` | A STOP covers all of a person's parcels. `shipment`: only that one. Test-route chats always use `shipment` | Only if the client's legal team agrees |
| `STOP_POPUP_S` | `10` | Seconds an operator has to answer the STOP pop-up. It appears only if a manager has [switched overriding on](desk-guide.md#when-a-customer-says-stop) | Not expected |
| `AI_FALLBACK` | `off` | **Nothing.** It also accepts `recorded` and `live`, but no code uses it | Leave it |

## Calls, waiting times and costs

| Setting | Default | What it does | When to change it |
|---|---|---|---|
| `ICE_SERVERS` | empty | Servers that help two browsers connect for a call. [Runbook](runbook.md#audio-calls) has the format | For calls between two networks |
| `TURN_DEADLINE_S` | `25` | Seconds one customer message, or one booking by the desk, may take, courier calls included | Not expected |
| `HOOK_DEADLINE_S` | `65` | The same for the test routes. It is long because a tester can use up the 28 calls a minute | If the testers' own limit is shorter |
| `KEEP_DAYS` | `365` | Days before an old chat is deleted. Below 1, nothing is deleted | When the client sets a rule |
| `COST_CHAT_INR` | `0.82` | Assumed price of one chat, on the **Numbers** page | When Finance gives a real price |
| `COST_HANDOFF_INR` | `12` | Assumed price of one chat that goes to the desk | The same |

## For developers

| Setting | Default | What it does |
|---|---|---|
| `FAKES` | empty | Which parts are replaced by a test double: any of `reader,courier,chat,console`. `/healthz` shows them. **Always empty in real use** |
| `APP_VERSION` | `dev` | Shown on `/healthz`, first 12 characters. On Render, `RENDER_GIT_COMMIT` is used instead, and Render sets that itself |

Two more are read by tools, not by the app:

| Setting | Read by | What it does |
|---|---|---|
| `TEST_DATABASE_URL` | The tests and `tools/replay.py` | A Postgres that may create databases. Default: `postgresql://localhost:5432/postgres` |
| `NDR_PRIVATE_DATA` | `scripts/check_public.py` | The folder with the private data, if it is not found by itself |

## If a value is wrong

| Setting | What happens |
|---|---|
| `READER_MODE`, `OPT_OUT_SCOPE`, `AI_FALLBACK`, `FAKES`, `ICE_SERVERS` | The app does not start, and says what it accepts |
| `ID_SECRET`, or `APP_SECRET` without it | The app does not start if the database was made with another one |
| `SLOT_STARTS`, and every number | The app does not start and shows a Python error, such as `could not convert string to float` |
| Any switch | It counts as off, with no warning |
| `SLOT_STARTS` in the wrong order | **No warning.** Check it by eye |
