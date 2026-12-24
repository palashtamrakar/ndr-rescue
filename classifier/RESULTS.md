# Scores by version

A frozen test is scored once per version and logged here. A change made after looking is a new version.

| Version | Fingerprint | 602: answered / right | Stops acted on as something else | Off-topic wrongly acted on |
|---|---|---:|---:|---:|
| 2026.12.24-1 | `b8cb8af06d41528c` | 502 / 497 | 0 of 108 | 152 of 3,026 |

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
