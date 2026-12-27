# Settings

**Seven settings must be filled in. The rest have a default that works.** This is the full list, taken from `src/core/settings.py`. The app reads settings once, when it starts, so every change needs a restart.

**Where they come from:** the environment first, then `.env` in this folder. So a value in a command wins over `.env`. On Render they are set in the dashboard and in `render.yaml`. `.env.example` holds what a new user needs. In `.env`, put a value in quotes if it has ` #` or a quote in it.

**Words used.** *TMS*: the courier's system. *Desk*: the operators.

## Must be filled in

The app does not start without them, and names the ones that are missing. Passwords need at least 8 characters, `HOOK_SECRET` 12 and `APP_SECRET` 32.

| Setting | What it is | When to change it |
|---|---|---|
| `DATABASE_URL` | The Postgres address | For a new or a test database |
| `APP_SECRET` | Long random text. It encrypts courier keys, signs logins, and turns phone numbers into the codes that remember a STOP | **Not without reading the [runbook](runbook.md#two-settings-you-must-not-just-change).** The app does not start with a new one until `ID_SECRET` holds the old one |
| `OPS_PASSWORD` | The desk's shared password. With it, any address that ends in `@dellivery.com` may enter | When somebody leaves the desk or is blocked. It logs all operators out |
| `MANAGER_PASSWORD` | Opens the override report and its switch. It must differ from `OPS_PASSWORD`, or the app does not start | When a manager leaves. It logs all managers out |
| `HOOK_SECRET` | Random text at the end of the webhook address, `/hooks/tms/...` | If the address got out. Give the courier the new one |
| `TMS_BASE_URL` | The address of the TMS | To use the fake one: `http://127.0.0.1:8020` |
| `TMS_API_KEY` | Our key for the TMS | **Not without reading the [runbook](runbook.md#two-settings-you-must-not-just-change).** Open chats go on with the old key |

**One more secret is optional: `ID_SECRET`.** It makes only the codes that remember a STOP, so that `APP_SECRET` can be changed. Empty, `APP_SECRET` does this. Set it to the old `APP_SECRET` before you change that one, and never change it afterwards.

## Switches

`1`, `true`, `yes` and `on` mean on. `0`, `false`, `no` and `off` mean off. With anything else the app does not start. An empty value means the default.

| Setting | Default | What it does | When to change it |
|---|---|---|---|
| `POLL_ENABLED` | `false` | Looks for new failed deliveries with `TMS_API_KEY`, and starts chats | On, for real work and for the demo |
| `EVAL_ENABLED` | `false` | Opens the two [test routes](test-routes.md) | On, only while somebody tests. Off before real customers |
| `REVIEWER_LOGIN` | `false` | Shows **Skip login** on the login page. **Anybody with the address can then enter as an operator, a manager or a customer, without a password**, and see every chat. **Numbers** and **Check the bot** show an invented example, marked as one, until there are real messages | On, only for a demo that strangers should try. Never with real customers |
| `JOBS_ENABLED` | `true` | Runs all timed work: first messages, reminders, polling, and finishing changes that are not confirmed. A STOP that waits for its pop-up is carried out even when this is off | Off, only for a short time in an emergency |
| `CALLS_ENABLED` | `true` | Shows **Call us** on the customer's page | Off, if nobody can answer or calls do not connect |

## How the bot behaves

| Setting | Default | What it does | When to change it |
|---|---|---|---|
| `READER_MODE` | `normal` | `ask_only`: the bot acts only on picked numbers. STOP still works | If the reader misreads people |
| `REMINDER_MIN` | `45` | Minutes of silence before the one reminder | If the client wants another time |
| `HANDOFF_MIN` | `45` | Minutes of silence after the reminder before the desk gets the chat | The same |
| `QUIET_HOURS` | `21:00-08:00` | India time in which the bot sends no first message and no reminder. They go out in the morning. Answers go out at once, at any hour. `off`: at any hour | When the client or their legal team wants other hours |
| `DESK_OVERDUE_MIN` | `60` | Minutes of desk time until a desk case that nobody has taken, or a customer whose operator does not answer, counts as overdue. A guess of ours | When the client says how fast the desk must be |
| `DESK_HOURS` | `08:00-21:00` | India time in which the desk works, every day. The bot names these hours when it hands a chat over, and waiting times count only them. A guess of ours | When the client confirms the real hours |
| `OPERATOR_QUIET_MIN` | `15` | Minutes of desk time after which a chat is free again, if its customer waits and its operator does nothing | If operators need longer |
| `RETURN_PERSON_FROM` | `10000` | From this cash amount in rupees, a person confirms a return. `0` switches it off. It cannot work for prepaid parcels, because the TMS gives no price for them. A guess of ours | When the client names an amount |
| `ADMIN_EMAIL` | empty | The first admin of the desk, ending in `@dellivery.com`. Nobody can block this one. **Empty means that there is no admin**, so nobody can block an address | Before the desk is used |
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
| `FAKES` | empty | Which parts are replaced by a test double: any of `reader,courier,chat,console`. `/healthz` shows them, and the log warns. **Always empty in real use.** On Render the app does not start with it |
| `APP_VERSION` | `dev` | Shown to the desk on the **Numbers** page, first 12 characters. On Render, `RENDER_GIT_COMMIT` is used instead, and Render sets that itself |

Two more are read by tools, not by the app:

| Setting | Read by | What it does |
|---|---|---|
| `TEST_DATABASE_URL` | The tests and `tools/replay.py` | A Postgres that may create databases. Default: `postgresql://localhost:5432/postgres` |
| `NDR_PRIVATE_DATA` | `scripts/check_public.py` | The folder with the private data, if it is not found by itself |

## If a value is wrong

| Setting | What happens |
|---|---|
| Any setting that is misspelt, too short or out of range | The app does not start. One line names the setting and says what it accepts |
| `ID_SECRET`, or `APP_SECRET` without it | The app does not start if the database was made with another one |
| A wrong but possible value, such as another courier's address | **No warning.** Check it by eye |
