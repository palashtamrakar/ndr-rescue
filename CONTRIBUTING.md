# Changing the code

**Run the three checks, keep the five rules, and change the one document that holds the fact.** Read the [system design](docs/system-design.md) first: it says how everything fits together.

## Before you hand in a change

```bash
.venv/bin/python -m pytest
```

```bash
.venv/bin/ruff check .
```

```bash
.venv/bin/python scripts/check_public.py
```

- **Tests** need Postgres. Each run makes its own database and removes it, so two runs do not disturb each other. For another server, set `TEST_DATABASE_URL`. One folder alone is quicker: `.venv/bin/python -m pytest tests/courier`.
- **No test calls the real courier system.** They use the fake one in `tools/fake_tms/`.
- **Some short chats are marked as expected failures.** If you fix one, pytest reports it. Remove its mark.
- **`check_public.py`** looks at files that git tracks. Run it again after `git add`.
- GitHub runs the first two on each push.

## Five rules that must never break

1. Only `src/courier/` calls the courier system.
2. Only `courier.commit()` changes a parcel, and only after a yes. STOP is the one exception.
3. Only `core.messages.send()` sends a message. It refuses after a STOP.
4. The reader keeps no memory, writes nothing, and gets no name, phone or shipment number of ours.
5. No database transaction stays open during a courier call.

If a change needs one of them to bend, change the design first.

## Where things belong

| Change | Where |
|---|---|
| What the bot does next | `src/chat/engine.py`, and the table in [section 8 of the design](docs/system-design.md#8-one-customer-message-step-by-step) |
| What the bot says | `src/chat/templates/`, in all five languages |
| What a message means | `src/nlu/`. See [the reader](docs/reader.md) |
| Fields and errors of the courier system | `src/courier/wire.py`, and [real replies](docs/tms-replies.md) |
| Tables | `db/schema.sql`. It runs at every start, so every line must be safe to repeat. **Only add columns**, so that an older version still works |
| A setting | `src/core/settings.py`, and [settings](docs/settings.md) |
| Something two parts need | `src/core/`. A part never imports from another part |

- **New wording needs a native speaker** before real customers see it.
- **Do not write a rule after reading a mistake in a test set.** The set is then worthless as a test.

## Each fact has one home

Write a fact once, and link to it from everywhere else.

| Fact | Home |
|---|---|
| How to start | [README.md](README.md) |
| How it works today | [docs/system-design.md](docs/system-design.md) |
| Why we chose it | [docs/decisions.md](docs/decisions.md) |
| Test numbers | [docs/eval-results.md](docs/eval-results.md) |
| What to do when something breaks | [docs/runbook.md](docs/runbook.md) |
| How the desk works | [docs/desk-guide.md](docs/desk-guide.md) |

Section numbers in the design stay as they are, because comments in the code name them.

## Never commit

**Customer data, text we may not publish, or secrets.** Not even once: git keeps old files. The full list, with reasons, is in [the reader's page](docs/reader.md#what-must-never-be-public). In tests and examples, use invented names and numbers.
