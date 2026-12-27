# Test routes

**Two addresses let a tester play the customer without the web page.** The same code answers as on the customer's page, and it really writes to the courier system that belongs to your key.

They are open only when `EVAL_ENABLED=true`. Without it, both give 404. The examples use the [demo with the fake courier](../README.md#without-the-real-courier-system), so you can try them without a real key. For the real app, use its address and your own key.

## 1. Start a chat

```bash
curl -s -X POST http://127.0.0.1:8011/api/eval/conversations \
  -H 'Content-Type: application/json' \
  -d '{"awb": "SAMPLE0001", "tms_api_key": "test-tms-key"}'
```

You get the chat's number and the bot's first message:

```json
{"conversation_id": "5f0c...", "messages": [{"text": "Hi! Dellivery here, about a boAt Headphones. ..."}]}
```

## 2. Answer as the customer

Put your `conversation_id` in the address:

```bash
curl -s -X POST http://127.0.0.1:8011/api/eval/conversations/YOUR_ID/messages \
  -H 'Content-Type: application/json' \
  -d '{"text": "1"}'
```

The bot repeats the exact change: "Please check: delivery on Monday 28 December, morning. Shall I book it?" Send `yes` in the same way, and it is booked. The answer comes only after the courier system has replied.

**See what was recorded** on the fake courier: `http://127.0.0.1:8020/_fake/shipments/SAMPLE0001?key=test-tms-key`

## What to expect

| You do | You get |
|---|---|
| Start again before the customer has written | The same chat |
| Start again later | A new chat. If something is booked, it says what |
| Send `STOP` | One confirmation. After that, always `{"messages": []}`, also for a new chat on that shipment |
| Send something that may mean STOP | `{"messages": []}`. The bot waits for a person to look |
| Start on a shipment with no failed delivery open | One line that says so. Nothing is written |
| Send nothing for a long time | Nothing. Reminders go only to real customers' chats |

## Errors

| Code | Text | Meaning |
|---|---|---|
| 401 | `the TMS key was refused` | Wrong key |
| 404 | `no such shipment` | This key has no such shipment number |
| 404 | `no such conversation` | Wrong number, or not a test chat |
| 413 | `too large` | The request is over 64 KB |
| 422 | | A field is missing or too long. A message may have 4,000 characters |
| 429 | `too many messages, please wait a minute` | More than 20 messages in one chat in a minute |
| 503 | `busy, please try again` | 40 test calls are running already. Wait 5 seconds. A STOP always gets through |
| 503 | `the TMS is not answering, please try again` | The courier system did not answer in time |

**Set your timeout above 65 seconds** (`HOOK_DEADLINE_S`). The courier system allows 30 calls a minute for each key. We stop at 28 and wait for a free one, so many chats at once on one key are slow. If a booking is still not confirmed by then, the bot says so and the app keeps trying.
