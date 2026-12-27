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
