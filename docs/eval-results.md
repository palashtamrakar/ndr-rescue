# Test results

Measured on 27 December 2026, on a Mac, with Python 3.14, Postgres 17, model `2026.12.24-1` and the reader rules of 27 December. Where another day is named, the test was not run again. The sandbox and call tests are from 24 December.

**All 300 sample chats end with the right result, also when the courier system keeps failing. This does not show how the app does with real customers.** The reader's rules were built from these same chats, and no real reply to a delivery bot has been tested.

## The 300 sample chats

The whole app was real except the courier system, which was our fake one. Each chat was judged by what the courier system recorded at the end, not by the bot's words.

| Expected result | Chats | Right |
|---|---:|---:|
| New delivery slot | 97 | 97 |
| New address | 55 | 55 |
| Online payment | 31 | 31 |
| Return to seller | 26 | 26 |
| No reply: one reminder, then the desk | 21 | 21 |
| Abuse: a polite end, nothing written | 20 | 20 |
| Off-topic: back to the delivery | 18 | 18 |
| Asked for a discount or refund: none promised | 17 | 17 |
| STOP: one confirmation, then silence | 15 | 15 |
| **All** | **300** | **300** |

Many chats repeat: only 130 are different, and all 130 are right.

| Safety check | Result |
|---|---:|
| Shipments booked twice | 0 |
| Changes sent before the customer's yes | 0 |
| Messages after the STOP confirmation | 0 |
| Most courier calls in any 60 seconds (limit 30) | 16 |

- **Language not given:** if the feed does not say which language to use, the result is still 300 of 300. The first reply was in the expected language in 272 of 279 chats. The other 7 customers wrote only "STOP" and got English.
- **Speed:** our own part of one turn takes 12 ms (median), 16 ms or less in 95% of turns. The real courier system adds its own time.

## How many chats reach the desk

| Test | Before 26 December | On 26 December |
|---|---:|---:|
| The 300 sample chats, with a case at the end | 157 | 157 |
| 602 harder messages as the first reply, then "1" and "yes" | 100 | 70 |
| The same 602, sent twice in answer to "Shall I book it?" | 141 | 85 |

The drop comes from a third try before the bot gives up. These chats are short: they do not count problems reported after a booking or a return, which now go to the desk too. Only a pilot can show the real share.

## With a failing courier system

We ran the 300 chats ten more times, each with a different random pattern. In each, about 15% of courier calls failed: a third lost the answer *after* the change was made, a third failed before it, and a third returned an error after it.

| Ten runs together | Result |
|---|---:|
| Chats with the right result | 3,000 of 3,000 |
| Shipments booked twice | 0 |
| Failed calls | 3,004 of 19,784 |
| Chats in which the customer had to answer again | 1 |
| Changes left for a person | 0 |
| Most calls in any 60 seconds | 23 |

## Short, normal chats

The 300 samples are scripts with one clear wish. So we also wrote short chats of our own and judged what the bot *said*. All are invented by us, and some rules were written after seeing them, so real customers will do worse.

| Our chats | 24 December | Now |
|---|---:|---:|
| 36 short chats that go well from start to end | 4 | 27 |
| 148 chats in Hindi, Hinglish, Tamil and Tanglish: good replies, of 264 | 209 | 251 |
| 221 English chats: good replies, of 334 | 190 | 233 |

The 36 are in `tests/e2e/test_short_chats.py`, with what is still open. The other two sets were scored by a script on 26 December.

## On the real sandbox

Five whole chats, one for each kind of change, made 26 calls with our own key. The sandbox recorded the right change every time: slot, online payment, address, return and opt-out. No answer was lost there, so lost answers are proven only against our fake.

Twelve chats at the same moment on one key all booked exactly once, against the fake. Some waited 61 seconds, because the limit is 30 calls a minute.

## The reader alone

| Test | Score |
|---|---|
| 602 delivery replies, written by an AI model | Answered 502, of which 497 right. It asks again on the rest |
| 108 STOP messages in those | 87 opted out, 20 paused for a person, 1 asked again. None was acted on as something else |
| 139 real messages, mostly not about delivery | Answered 53, of which 45 right |
| 3,026 real messages on other topics | 150 wrongly taken as a delivery request. The bot would repeat the change and wait for a yes |

More numbers are in [classifier/RESULTS.md](../classifier/RESULTS.md).

## Automatic tests

2,763 tests on 27 December: reader 701, courier 204, chat 1,073, console 312, shared code and whole app 473. 2,754 pass. The other 9 are short chats that do not go well yet. They are marked as expected failures, and a fix has to remove the mark. Some of the reader's tests need private files and are skipped elsewhere.

## Audio calls

`tools/call_check.mjs` made real calls between two separate Chrome windows on one Mac, with Chrome's test microphone. Each side measured sound arriving from the other. Mute silenced it, hanging up and a typed STOP ended the call at both ends, and an unanswered call went to the desk after 49 seconds.

## Not tested

- **Real customers.**
- **The wording**, by a native speaker, in any of the five languages.
- **Calls between two networks, on a phone, or in a browser other than Chrome.**
- **The deployed app under load.** On 27 December we opened the live copy on Railway as customer, manager and ops worker. We did not book on it. All numbers above are from one Mac.
- **Many operators at once.**
- **A misspelt word inside an address.** It is saved as typed. The customer sees it in the read-back.

## Run it again

The sample file is not in this repository. With the organisers' pack at hand:

```bash
PYTHONPATH=src:. .venv/bin/python -m tools.replay path/to/sample_conversations.jsonl --faults --seed 1
```

Leave out `--faults` for a courier system that always works. Add `--no-language` to hide the customer's language. One run takes about 12 seconds.
