# Decisions

**One small service, fixed texts, and a yes before every change.** We chose the simple option wherever it kept the customer safe. This page says what we decided, why, and when to think again. How it works is in [system-design.md](system-design.md).

**Words used.** *Read-back*: the bot repeats the exact change and asks for a yes. *TMS*: the courier's system. *Desk*: Dellivery's operators.

## Rules for the customer

| Decision | Why | Change it when |
|---|---|---|
| **STOP gets one confirmation, then nothing, ever** | The client's sample chats confirm once. Without it, the customer cannot tell whether STOP worked | The client's legal team wants full silence |
| **STOP also works while a person runs the chat** | The client allows no exceptions. If only the bot obeyed, a STOP could go unread | Never. A manager can allow operators to override a STOP that was misread. This is off, and Legal must agree first |
| **Every booking gets a read-back**, even after one tap on a button | The reader can be wrong, and a wrong booking sends a driver for nothing | Never for typed text. For buttons, only if the client accepts a booking without a separate yes |
| **No first message or reminder from 21:00 to 08:00.** Answers go out at once, day and night | A message at night annoys people and brings STOPs | The client names other hours. It is a setting |
| **Who asked for a person can still book with the bot meanwhile** | They get help at once, and keep their place in the desk's queue | The desk wants these chats for itself |
| **An operator may do what a brand forbids the bot**, after a warning. The timeline says so | The desk knows the agreement with the brand better than a setting | A brand wants it blocked for everybody |
| **A STOP on a shared phone number covers every parcel of that number** | We cannot tell two people on one phone apart, and a message after a STOP is worse than a missed one | Legal says otherwise |
| **The bot goes on in some chats that wait for the desk:** no reply, unclear, or an address fixed but no slot chosen | The customer gets help sooner. Nothing is booked without a yes, and the bot stops once a person takes the chat | The desk wants these chats for itself |
| **Changes after a booking go to the desk** | The TMS has no way to move a booking, and we never book a parcel twice | The TMS adds a reschedule call |
| **A return has two reasons:** not ordered, or refused | The reader cannot tell "I changed my mind" from the others | The reader learns to tell them apart |

| **"Stop at the gate" and "I did not say stop" are no STOP.** A wish for silence in a script that the bot does not speak only pauses the chat | A wrong opt-out is final for the customer. A person can tell in a minute | The client's legal team wants every doubt treated as a STOP |
| **A manager can take back a wrong opt-out**, only if the customer asked, with a written reason | Otherwise one misread word shuts a customer out for good. The bot still never writes there again | The client's legal team says no. They must agree before real customers |
| **"Call me before coming" is booked, and the desk gets the wish** | The delivery is what matters. The TMS has no field for a call | The TMS takes delivery notes that drivers see |
| **From ₹10,000 a person confirms a return** | A wrong return costs most there. The number is a guess | The client names an amount, or the TMS gives the price of prepaid parcels |

## What the bot says

| Decision | Why | Change it when |
|---|---|---|
| **Fixed texts, not text written by an AI model** | No wrong promises, no cost per message. We give up a warmer tone | Not planned. A native speaker can rewrite the texts at any time |
| **A brand's tone changes only the opener and the closing lines** | Two full sets in five languages is more text than we can check | Native speakers can check a second set |
| **The reader is hand-written rules plus a small classifier of our own** | Addresses and phone numbers in a message never go to an AI company. It is fast and costs nothing per message. We give up some understanding: it asks again more often | Real chats show too many "unclear" cases, and Legal agrees to an outside model |

## The desk

| Decision | Why | Change it when |
|---|---|---|
| **Login with a work email and one shared password** | Enough to show the product, and an admin can block an address. **It does not prove who somebody is** | Before real customer data. Then it needs real sign-on |
| **Waiting times count desk hours only**, 08:00 to 21:00 | A case that came at night is not late at 8 am | The client confirms other hours |
| **The full phone number only on request, and every look is logged** | The desk must be able to call. Nobody needs a list of numbers | The desk gets a phone system that hides the number |

## Numbers

| Decision | Why | Change it when |
|---|---|---|
| **"Rescued %" is shown with its meaning beside it:** re-attempt booked and confirmed in the TMS | The TMS does not tell us whether the parcel arrived. The word alone would claim too much | The TMS reports deliveries |
| **We count the real TMS calls of the last minute** and stop at 28 | The limit is 30. The usual method, a bucket that refills, let 55 calls through in one minute when we simulated it | The courier changes its limit. The numbers are in `src/courier/limiter.py` |

## How it is built

| Decision | We gain | We give up | Change it when |
|---|---|---|---|
| **One service, one process** | One thing to deploy. Chat, jobs and bookings share a transaction | A crash stops everything until the restart | Customers wait in a queue. Then move the jobs to a second process |
| **Postgres, not SQLite** | Row locks, so one slow TMS call does not block other chats | One install on the laptop, about $6 a month online | Not expected |
| **Pages ask for news every 1 to 3 seconds** | No live connections to manage | A small delay | Over about 100 operators at once |
| **Plain web pages, no framework** | No build step, one language less | Less polish on complex screens | The console grows past a few pages |

## Still open with the client

Reminder times, slot hours and whether an address fix starts a new attempt by itself are our assumptions. The questions are in [discovery.md](discovery.md#questions-for-the-client).
