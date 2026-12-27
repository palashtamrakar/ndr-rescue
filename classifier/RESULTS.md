# Scores by version

A frozen test is scored once per version and logged here. A change made after looking is a new version.

| Version | Fingerprint | 602: answered / right | Stops acted on as something else | Off-topic wrongly acted on |
|---|---|---:|---:|---:|
| 2026.12.24-1 | `b8cb8af06d41528c` | 502 / 497 | 0 of 108 | 152 of 3,026 |
| 2026.12.24-1, rules of 26 December | the same model | 502 / 497 | 0 of 108 | 150 of 3,026 |

## Rules of 26 December

The model did not change. The rules around it did: menu numbers above 4, addresses in parts, named dates, a Tamil
"no", and everyday messages (`src/nlu/everyday.py`). Each change was tried on the tests below before it was kept, so
these are no longer untouched test sets.

- **Same as before, to the last message:** all STOP counts, all yes counts, the 602 replies, the four case files, the
  176 Tamil messages and the organisers' chats.
- **Better:** gaming messages wrongly acted on 74 -> 72, off-topic messages 152 -> 150, real messages right 44 -> 45
  of 53. A named date is no longer replaced by the day we asked about, and "Thank you" on its own is no longer
  taken for a yes when nothing is there to confirm.

### Phrases that only look like a STOP, 27 December

`src/nlu/harmless.py` takes phrases such as "bus stop" or "my phone was off" out of the way before the two readers
look. The model did not change. All pinned counts stay the same but one: 304 instead of 305 real yes replies are
accepted for a return. The one that is lost is not taken as a yes.

### A yes to a return, 26 December

A return cannot be taken back, so a yes to "Return it to the seller?" now has its own, stricter check (`_yes_to_return`
in `src/nlu/reader.py`). Three kinds of reply changed. Nothing changed where no question is open, and no STOP count moved.

- **Not a yes to a return any more:** "why return", "refund first", "cancel the return", and any reply that asks,
  doubts or adds something. The bot asks again.
- **Not a refusal any more:** "I did not refuse it", "I never said I don't want it", in all five languages.
- **Not a plain yes any more:** "yes but after 6", "yes, only by ten o'clock". The bot asks for a slot. An open "yes but",
  "haan lekin" or "ஆமா ஆனா" is no yes to any question.

The old count "wrongly read as a yes" used one question, "Shall I book it?". Now each of the four questions that can
change something has its own count, because the same words can be a yes to one and not to another. A refusal is left
out for "return it?", where it is a yes.

| Question | Wrongly read as a yes, before | Now | Real yes replies accepted |
|---|---:|---:|---:|
| Book it? | 16 of 8,188 | 15 of 8,188 | 305 of 335 |
| Is this address right? | 14 of 8,188 | 14 of 8,188 | 305 of 335 |
| Send a payment link? | 14 of 8,188 | 14 of 8,188 | 305 of 335 |
| Return it to the seller? | 34 of 7,851 | 20 of 7,851 | 305 of 335 |

The 20 that are left are replies such as "ok thanks" or "I want to return", which mean yes in most chats.

### Asking for a person, yes words and unknown letters, 26 December

Rules in `src/nlu/everyday.py` and `src/nlu/reader.py`. No STOP count moved, and nothing is newly read as something else.

- **A person:** "I need help", "is anyone there" and the same in the other languages are now `ask_human`. Five lines of the
  off-topic set, such as "I need some help", now read as `ask_human` too. That costs a desk case, not a wrong change.
- **Yes:** a few more everyday words for a plain yes, only as the answer to a read-back.
- **Unknown letters:** a message in a script the model never learnt is `unsure` with `unreadable`, so the chat
  can hand over at once. Before, it was `unsure` like any unclear message.
- **Address:** "near Town Hall" lost its first letters ("wn Hall"), and "12 K.R. Road" got a comma. Both stay as written.

## 2026.12.24-1

Measured on 24 December 2026 with Python 3.14. "In CI" tests need only files in the repository. "Laptop" tests
need files that may not be published.

| Test | Score | Where |
|---|---:|---|
| 602 delivery replies: answered / right | 502 / 497 | CI |
| Booking-type mistakes in the 602 | 1 | CI |
| 602: paused | 32 | CI |
| 108 stops: opted out / paused / asked again / something else | 87 / 20 / 1 / 0 | CI |
| Cases right: dev, test, fresh, landmark | 100 of 101, 97 of 99, 45 of 45, 28 of 30 | CI |
| 922 HINT3 gaming messages wrongly acted on | 74 | CI |
| Reply language on the 602 | 600 of 602 (99.7%) | CI |
| 139 real messages: answered / right | 53 / 44 | Laptop |
| 176 Tamil messages: answered / right | 113 / 108 | Laptop |
| 3,026 off-topic messages wrongly acted on | 152 | Laptop |
| Replies wrongly read as a yes | 16 of 8,188 | Laptop |
| Real yes replies accepted | 305 of 335 | Laptop |
| Organisers' chats with a reply, right | 279 of 279 | Laptop |
| The same, with an opening question by failure reason | 279 of 279 | Laptop |

The 139 "real" messages are mostly about things other than delivery. No real reply to a delivery bot has been
tested.
