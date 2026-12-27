# Architecture

**One Python service and one Postgres database. Plain code decides every step, and nothing changes a parcel until the customer says yes.** Only STOP is obeyed at once.

This is the short version. The full one, with every rule and edge case, is the [system design](docs/system-design.md). If the two disagree, the design is right.

*NDR*: a failed delivery attempt. *TMS*: the courier's system. *Desk*: the people who help customers.

## Diagram

```mermaid
flowchart LR
    C["Customer's chat page"] --> CHAT
    T["Test routes<br>/api/eval/conversations"] --> CHAT
    D["Desk console<br>/ops"] --> OPS
    subgraph APP["One service"]
        CHAT["Chat<br>flow, STOP, reminders"]
        READER["Reader<br>what does the message mean?"]
        OPS["Console<br>list, takeover, numbers"]
        COURIER["Courier<br>the only code that calls the TMS"]
        JOBS["Timed jobs"]
        CHAT --> READER
        CHAT --> COURIER
        OPS --> CHAT
        OPS --> COURIER
        JOBS --> CHAT
        JOBS --> COURIER
    end
    COURIER <--> TMS["Dellivery TMS"]
    APP <--> DB[("Postgres")]
```

## One message, step by step

1. The customer's message is saved. STOP is checked first.
2. The **reader** says what it means. It runs inside the app, so no AI company sees the text. It gets no name, phone or shipment number from us.
3. The **chat** decides the next step with fixed rules, and repeats the exact change: "Delivery on Monday 28 December, morning. Shall I book it?"
4. After a yes, the change is saved with its own key, **before** it is sent to the TMS.
5. If the answer gets lost, the app looks at the parcel. It only ever repeats the same key, so nothing is booked twice.
6. If the bot asks again and still does not understand, or the customer wants a person, the chat goes to the desk.

## Data model

```mermaid
erDiagram
    tenant ||--o{ ndr_event : "has failed deliveries"
    ndr_event ||--o{ conversation : "is handled in"
    conversation ||--o{ message : "holds"
    conversation ||--o{ proposal : "asks a yes for"
    proposal |o--o| tms_write : "becomes"
    conversation ||--o{ tms_write : "changes the parcel by"
    conversation ||--o{ handoff : "goes to the desk by"
    conversation ||--o{ event : "is recorded in"
    conversation ||--o{ job : "waits for"
    message ||--o| message_reading : "was understood as"
```

| Table | One row for | What the database itself guarantees |
|---|---|---|
| `ndr_event` | Each failed delivery | Saved once. The full phone number is never stored |
| `conversation` | Each chat, its state and its owner | One live chat for each failed delivery |
| `message` | Each message | In order. A repeated send is saved once |
| `proposal` | Each change the bot repeated | One open proposal per chat |
| `tms_write` | Each change sent to the TMS, with its key and result | One unsettled change per parcel |
| `opt_out` | Each person or parcel that said STOP | |
| `event` | Each step on the timeline | Rows are only added |

All tables are in [db/schema.sql](db/schema.sql), and explained in [section 5 of the design](docs/system-design.md#5-database).

## Trade-offs

| We chose | We gain | We give up |
|---|---|---|
| **Rules and a small model of our own**, not a large language model | Addresses and phone numbers never reach an AI company. No cost per message | It understands less, and asks again more often |
| **Fixed texts**, not live AI text | The bot cannot promise a refund or a discount | A warmer tone |
| **A yes before every change** | A misread message books nothing | One more message for the customer |
| **One process, with jobs in Postgres** | One thing to deploy. Chat, jobs and bookings share a transaction | A crash stops everything until the restart. The work goes on after it |
| **Pages that ask for news every few seconds** | No live connections to manage | A small delay, and a limit of about 100 operators |
| **A web chat**, not WhatsApp | It works today, without approved templates | Customers do not get the link by themselves yet |

More decisions, and when to change each one, are in [decisions.md](docs/decisions.md).

## When something goes wrong

| What | What the app does |
|---|---|
| The TMS is slow or fails | Tries again with the same key. Then the desk gets the case |
| 30 calls a minute are used up | Waits. We stop at 28, counted in the database |
| The app stops in the middle of a change | After the restart, a job looks at the parcel and finishes |
| The TMS forgets to announce a parcel | The app also asks for new ones by itself |

## What we know is weak

- **How well it understands real customers is unknown.** See the [test results](docs/eval-results.md).
- **The desk's login proves nobody's identity.** It needs real sign-on before real customers.
- **No native speaker has checked the texts.**

The full list is under [Known limits](README.md#known-limits).
