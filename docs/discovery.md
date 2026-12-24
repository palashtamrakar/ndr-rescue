# Discovery note: NDR rescue pilot

**Build a chat that fixes a failed delivery before the courier marks it for return, and let the desk step in anywhere.** The largest group of failures, 38%, is customers nobody reached. The bot can message them within minutes. Today the desk reaches about 35%, usually too late.

*NDR* means a failed delivery attempt. *RTO* means return to the seller. *TMS* is the courier's system. Sources: Ritu's brief, the kick-off call and the pack of 2,000 failed deliveries.

## Who is involved

| Person | Needs |
|---|---|
| **Customer** | A message in their own language, and a quick fix. Many write Hinglish. Tamil Nadu mostly writes Tamil. Older customers in UP and Bihar write Hindi script |
| **Fatima's desk**, 40 people | One screen with every chat, and only the cases that need a person |
| **Ritu**, Ops head | How many were rescued, and the cost of each |
| **Karan**, TMS | No more than 30 calls a minute, and never a double booking |
| **Brands** | Fewer returns, and no promised discounts |
| **Legal** | STOP obeyed. No phone numbers or addresses in outside AI logs |

## Today

1. A delivery fails, and the TMS lists it.
2. The desk calls from a spreadsheet and reaches about 35%.
3. By then the courier has usually marked the parcel for return. Each return costs the brand INR 150 to 200.

## What the pack shows

| Failure reason | Share of 2,000 | What the chat does |
|---|---:|---|
| Not reachable | 38% | Offers two delivery slots |
| Address issue | 23% | Collects house number, landmark and pincode, and checks the pincode |
| Asked for later | 14% | Offers two slots |
| Refused | 13% | Asks once: still want it, or return it |
| Cash not ready | 12% | Offers online payment or a slot |

- **Half (51%) had already failed twice.** The brief speaks of first attempts, so ask which cases the pilot covers.
- **31% have no language on file.** The first message is then in two languages, and the reply decides.
- The pack spans about five days, so roughly 400 cases a day.

## How we measure success

| Goal in 4 weeks | How the app measures it |
|---|---|
| RTO rate from 31% to below 24% | **It cannot yet.** The TMS has not shown us a delivered status |
| Re-attempt success above 70% | The same gap. We show re-attempts booked and confirmed |
| Median time to resolve under 2 hours | Failed attempt to final outcome |
| First contact within 30 minutes | Share of new cases messaged in time |
| Cost per rescue under INR 10 | All chat and desk cost, divided by bookings |

**The cost depends on the desk, not the bot.** With assumed prices of INR 0.82 a chat and INR 12 a handoff, and an assumed 50 rescues per 100 cases, cost per rescue stays under INR 10 only while fewer than about 35 of the 100 go to the desk.

## Scope

| In | Out, and why |
|---|---|
| Web chat in English, Hindi, Hinglish, Tamil and Tanglish | Live WhatsApp: needs approved templates and customer consent |
| Slot, address, online payment, return, STOP | Open questions: a wrong change costs more than a stiff reply |
| Changes after a booking go to the desk | Automatic rebooking: the TMS has no reschedule call |
| One reminder after 45 minutes, then the desk | More reminders: "We don't spam" |
| Desk screen, takeover, timeline, numbers | Phone calls to customers: regulated, and not needed for the pilot |
| Audio calls from the chat page to the desk, when the customer taps the button | Recording or reading what was said |

## Risks

| Risk | What we do |
|---|---|
| **A parcel is booked twice** | Every change has its own key, saved before it is sent. A lost answer is looked up, never sent as a new request |
| **The bot misreads someone** | It repeats the exact change and waits for a yes |
| **Accuracy on real customers is unknown** | The 300 sample chats all come out right, but no real reply has been tested. Start with one brand and read every chat in week 1 |
| **Wording in five languages** | No native speaker has checked it yet. This must happen before real customers see it |
| **A STOP is misread** | The customer is opted out anyway, because the brief allows no exceptions. A manager can switch on an override for the desk, with every use reported by name. It is **off by default, and Legal must agree first** |
| **The TMS is down** | The customer is told that nothing is final. The app keeps trying for 10 minutes, then alerts the desk |

## Questions for the client

1. **What does 31% measure?** The brief says 18% of cash orders fail the first attempt, and also gives a 31% RTO rate. Both cannot be shares of the same parcels. We assume 31% of *failed* deliveries are returned.
2. Can the TMS tell us when a parcel is delivered or returned? Without it, nobody can prove the pilot worked.
3. Does an address fix start a new attempt by itself, or must a slot be booked too? We assume a slot is needed.
4. Is 45 minutes right for the reminder, and what hours do the three slots cover?
5. Who sends the customer the chat link in the pilot?

## Week 1

One brand, one city, with the desk watching. Check daily: every booking against what the customer wrote, every STOP, every case sent to the desk, and the cost per rescue.
