# The reader

**The reader says what a customer's message means. It never acts.** It is hand-written rules plus a small classifier, and it runs inside our own service. When the two do not agree, it says "not sure" and the bot asks again. How well it does with real customers is unknown: no real reply has been tested.

**Words used.** *Rules*: hand-written patterns in `src/nlu/rules/`. *Classifier*: the small trained model in `classifier/`. *Act*: a kind of request, such as `request_slot`. *Read-back*: the bot repeats the exact change and asks for a yes.

If this page and the code differ, the code is right: `src/nlu/reader.py`, and `Asked` and `Reading` in `src/core/types.py`.

## What goes in

`Reader().read(text, asked=None, chat_language="en")`

- `text`: the message.
- `asked`: what the bot last asked. `None` means nothing special.
- `chat_language`: the language the chat is in now.

It never raises an error, remembers nothing between messages, and sees no name, phone number or shipment number of ours.

| `asked["kind"]` | Other keys | The bot asked |
|---|---|---|
| `choice` | `options`: 1 to 9, each with `act`, and maybe `day` and `slot` | "Reply 1 or 2" |
| `slot` | maybe `day` | "Morning, afternoon or evening?" |
| `day` | maybe `slot` | "Which day?" |
| `confirm` | `pending` with `act`. A delivery also needs `day` and `slot` | "Shall I book it?" |
| `address` | maybe `missing`: `line1`, `landmark`, `pincode` | "What is the address?" |

A badly formed question gives `unsure`, but the text is still read for a STOP.

## What comes back

| Field | Meaning |
|---|---|
| `status` | `ok`, `unsure`, `stop` or `pause` (below) |
| `acts` | The requests, most important first. Empty for `unsure` and `pause` |
| `day`, `slot` | Words, not dates: `TODAY`, `TOMORROW`, `DAY_AFTER`, `PLUS_3`, `MON` to `SUN`, `PAST`, `UNCLEAR`, `LATER_THAN_WINDOW`; `morning`, `afternoon`, `evening` |
| `choice` | The number that was picked |
| `address` | `line1`, `landmark`, `pincode`, and a wrong pincode in `rejected` with its `problem` |
| `missing` | What still has to be asked |
| `maybe` | Guesses for the next question. Never acted on |
| `stop_hint` | It may be a STOP, even if `status` is `ok` |
| `language` | The language to reply in |
| `why`, `signals`, `model_version` | For checking later |
| `ai_allowed` | Nothing uses it |

The acts: `confirm`, `deny`, `request_slot`, `fix_address`, `pay_online`, `refuse_delivery`, `opt_out`, `abuse`, `ask_concession`, `ask_human`, `delivery_question`, `off_topic`.

| `status` | Meaning | The chat then |
|---|---|---|
| `ok` | Understood | Goes on. Any change is read back first |
| `unsure` | Not understood | Asks again. The second time in a row, the desk takes over |
| `stop` | A clear STOP | Opts the customer out at once |
| `pause` | Maybe a STOP, or over 500 characters. The chat part then reads a long message piece by piece, and pauses only for a clear STOP in it or a hint at its start or end | Says nothing until a person has looked |

## Examples

| The bot asked | Customer | Result |
|---|---|---|
| Nothing special | "Please come on Friday morning" | `ok`, `request_slot`, `FRI`, `morning` |
| Nothing special | "kal shaam ko bhej do" | `ok`, `request_slot`, `TOMORROW`, `evening`, language `hinglish` |
| 1. Monday morning, 2. pay online | "2" | `ok`, `pay_online`, choice 2 |
| "Friday morning, shall I book it?" | "haan" | `ok`, `confirm` |
| "Friday morning, shall I book it?" | "yes but evening" | `ok`, `request_slot`, `FRI`, `evening`. Not a yes |
| "What is the address?" | "12 MG Road, 411001" | `ok`, `fix_address`, landmark missing |
| Anything | "STOP" | `stop` |
| Nothing special | "please try again" | `unsure`: asked again |

**A yes counts only if** `acts` is exactly `["confirm"]`, the open question is a read-back, its change is still the current one, and the message came after it. The chat checks this, not the reader: "haan" gives `confirm` even when nothing was asked.

## How it decides

Before anything else, `harmless.py` puts plain words in the place of phrases that only look like a STOP, such as "bus stop" or "my phone was off". It also undoes letters that only look like ours. A real STOP in the same message is still found.

Then comes a small list, `silence.py`. "I did not say stop" is no STOP. "Podhum", "leave me", and "do not message me" in Bengali, Telugu, Kannada, Malayalam, Gujarati and Urdu script give `pause`. **No native speaker has checked those words.**

1. **A plain answer to the bot's question** wins, if the rules see no STOP in it.
2. **Both see a STOP:** `stop`. **Only one does, or the classifier sees a small chance of it:** `pause`. If both agree on abuse or on asking for a person, it is `ok` with `stop_hint`.
3. **Both agree on anything else:** `ok`.
4. **The classifier alone** may decide only that a message is off-topic, and only when it is sure.
5. **Everything else:** `unsure`.
6. **A second look for everyday messages** (`everyday.py`): hello, thanks, "any time", "I will pay cash". It changes nothing if either saw a STOP, and it never gives a yes.
7. **Letters it cannot read**, such as Telugu or Bengali: `unsure`, with `why` = `unreadable`. The chat then gets a person.
8. **A yes to a return** has a stricter check, because a return cannot be taken back.

The cutoffs travel inside the model file. They are listed in the [model card](../classifier/MODEL_CARD.md#cutoffs).

**Language.** Hindi or Tamil letters decide at once. Text in Roman letters changes the chat's language only if it has at least 3 words and the language model is at least 80% sure. Otherwise the chat keeps its language. The chat corrects a few short replies itself (`src/chat/words.py`).

**Dates.** The chat turns "25th" or "25/12" into a weekday before the reader sees it (`src/chat/spoken.py`), and only `src/core/dates.py` turns day words into dates.

## Watching the reader

The app saves one row for each message in `message_reading`, without the text. The "Numbers" page of the console shows six numbers from it. With too little to count, it says so instead of showing a colour.

| Number | Amber | Red |
|---|---:|---:|
| Chats handed to the desk, per 100 failed deliveries | 30 | (10 × bookings per 100 − 82) ÷ 12 |
| Rules and classifier disagree, per 100 messages | 30 | 45 |
| Pauses for a possible STOP, per 100 messages | 8 | 12 |
| Questions asked again, per chat with a reply | 0.4 | 0.6 |
| Acted on wrongly, per 100 checked by a person | 3 | 5 |
| Asked again or paused without need, per 100 checked by a person | none | none |

The first red level is the point where a rescue costs more than INR 10, at INR 0.82 a chat and INR 12 a handoff.

**These must stay at zero:** messages after a STOP, changes sent to the courier with no yes, reader errors, and answers from an unexpected model version. Messages after a STOP are shown as two numbers, with and without an override.

**What people check** on the "Check the bot" page:

| Messages | Share |
|---|---:|
| Every `stop`, every `pause`, and every message with a stop-like word | 100% |
| Bookings | 100% of the first 234, then 20% |
| A yes to a return, an address or a payment link | 100% of the first 100 of each, then 20% |
| `unsure`, and those the classifier decided alone | 25% |
| All others | 10% |

Anything an operator marked "Bot got this wrong" comes first. These were picked because they looked wrong, so they are not part of the numbers above. The page shows our question and its choices above the answer, and what the bot understood only after the person has answered.

**Checked messages as tests.** `tools/export_checked.py` saves the messages that a person has checked to `private/checked_messages.jsonl`, with what they mean, so the reader can be tested on them. Git ignores that folder.

- Phone and card numbers are hidden. There is no name, no shipment number and no chat number. But a customer may have typed a name or an address, so **the file is still customer data**.
- A message leaves the file 90 days after it was written. The app does that once a day on the computer it runs on. Anywhere else, run the tool with `--forget`.
- **Ask the client before the first export of real messages.** It has only been run on invented ones.

## How it is tested

`tests/nlu/` compares every score with `tests/nlu/known_scores.json`, so any change shows. Some tests need private files and are skipped where these are missing. The scores and what they mean are in [RESULTS.md](../classifier/RESULTS.md).

**Do not write a rule after reading a mistake in a test set.** A set used like that can no longer show whether the reader got better. To train again, follow the [model card](../classifier/MODEL_CARD.md#rebuild).

## What must never be public

| Never in git | Why |
|---|---|
| The client's pack, and anything copied from it. One exception is known: 44 of our training rows are the same as a short sample message ([details](../THIRD_PARTY_DATA.md)) | Customer data |
| Messages from a pilot, masked or not | Customer data |
| Swiggy, CoMuMDR and Customer_support text, and the old model trained on it (`classifier.json.gz`) | Restricted text. It is not ours to publish |
| Rows fetched for training (`classifier/data/fetched/`) | Other people wrote them and keep their rights. `classifier/fetch_open.py` gets them again |
| Research notes, and the folder of the old model | They may quote such text |
| Courier keys, API keys, `.env` | Secrets |

`.gitignore` leaves these out, and `scripts/check_public.py` fails if git tracks one. It cannot know text it has never seen, so look at your changes yourself too. Where the data we do use comes from is in [THIRD_PARTY_DATA.md](../THIRD_PARTY_DATA.md).
