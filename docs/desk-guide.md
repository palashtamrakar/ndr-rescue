# Desk guide

**Start at the top of the list. The bot handles the rest.** For you: chats where the bot is stuck, where somebody asked for a person, or where a message may mean STOP. This page says which buttons to press.

**Open the desk** at `/ops`. Type your work email, which must end in `@dellivery.com`, and the desk password. Your name, taken from the email, shows on everything you do. You are logged out after 12 hours.

**This is a demo login.** Nobody checks that the address is yours, so use invented customers only.

**The desk is open every day from 8 am to 9 pm**, and the bot tells customers so. Waiting times and **Overdue** count only these hours. The hours are [a setting](settings.md#how-the-bot-behaves).

## The list

Chats that need you come first, in this order: **May have said STOP**, **Serious report**, **Change not confirmed**, **Waiting for our answer**, **No delivery time yet**, **Wants a person or a change**, **Other desk cases**, **No reply**. **Nothing to do** needs nothing from you.

**Four buttons above the list choose what you see:**

| Button | It shows |
|---|---|
| **Free** | Cases nobody has taken. Operators start here |
| **Mine** | The chats you have |
| **Unanswered** | Customers who wrote last and wait for an answer |
| **All** | Every chat. Managers start here |

A customer who said STOP and waits for your answer is in all four.

**Start with the first free case.** The button on the empty screen opens it. A red waiting time means that nobody has helped for too long. The page title counts these cases, and a new one makes a sound.

**A quiet chat becomes free again.** If the customer waits and you do nothing in the chat for 15 minutes of desk time, anybody can take it. The customer waits until you write: the bot's "our team will reply" is no answer. A case that needs no reply, such as a wish for a call, stays with you.

Search by shipment number or name: it looks through all chats. **Filters** narrows the list. **Show all** clears both.

**Without the mouse:** `J` opens the next chat, `K` the one before.

## Help a customer

1. Open the chat. Beside it stands what to do, why, and the button for it. "Bot's guess" may be wrong.
2. Press **Take over**. The bot stops writing at once. If a colleague has the chat, the button shows their name and needs a second click.
3. Write to the customer and press **Send**.
4. To change something, use the box under the parcel's label:
   - Pick the change: **New time**, **Address**, **Pay online** or **Return**. For a new time, tick a box in the table.
   - Repeat it to the customer and wait for their yes.
   - Tick **… agreed to exactly this**. If you change anything afterwards, the tick is gone and you ask again.
   - Press the blue button. It says what it will do, such as "Book Monday 28 December, evening". The label turns green only when the courier has confirmed.
   - The words for the customer are then in the reply box. Read them and press **Send**. Nothing is sent without you.
5. Finish: **Hand back to the bot** if something is still open, **Close case** if not. Say what happened. After a hand-back the bot sends the customer one fresh list.

**Work together:**

| Button | What it does |
|---|---|
| **Save**, under **Notes for colleagues** | A note for colleagues. The customer never sees it, and it cannot be changed. Phone numbers in it are hidden |
| **Pass on** | Gives your case to a colleague who logged in during the last 14 days, or to whoever takes it first. Say in the note what is left to do |
| **Open the case again** | For a closed case. Write why. It is then yours. This never works for somebody who said STOP |
| **Show number** | The customer's full number for one minute, once the case is yours. It comes from the courier and is not saved. **Every look is written down with your name** |

**Never promise** a discount, a refund or an exact hour. If your message has such a word, you must press **Send** twice.

## "Serious report"

The customer wrote about danger, fraud, the police or a court, a damaged parcel or lost money. **Answer these first**, and tell your manager.

## "Wants a call before delivery"

The bot has booked the slot. The customer also wants a call first, and the courier system has no field for that. Pass it on to the delivery branch, then take over and press **Close case**. The bot told the customer that it cannot promise the call.

## "Return of a costly parcel"

From ₹10,000 the bot does not record a return by itself. Take over, make sure the customer really wants it, and record it under **Return**. A prepaid parcel has no price in the courier system, so the bot cannot see that it is costly.

## "Change not confirmed"

A change was sent, and we do not know if it arrived. **Do not book again.** Take over, then press **Check with the courier**. It only looks, and sends nothing. If the last try was less than 2 minutes ago, wait first. You cannot close the chat or hand it back before this is settled.

## When a customer says STOP

**STOP is final.** The customer gets one confirmation and then nothing, from the bot or from you. This also happens while you run the chat: you see that the chat is closed, and there is nothing to do.

- **"May have said STOP":** the bot is silent until you have read the last message. If they meant stop, press **Opt out** twice. If not, take over and reply.
- **While the bot is silent,** the customer's page shows one line: "Our team is checking your last message." It is not a message.
- **They say it on a call:** press **Opt out**. In other chats this button is under **More**.
- **A pop-up asks you to choose:** this happens only if a manager has allowed overriding. You have 10 seconds. Press **Opt out and close**. **Override and report** is only for a message that was clearly not a STOP, and a manager sees it with your name. With no click, the customer is opted out. After an override the bot never writes to them again, and handing back or closing opts them out.

**A STOP that was a mistake.** Only a manager can take an opt-out back, and only if the customer asked for it. Open the chat, press **Take the opt-out back**, write why and tick that the customer asked. It frees this one chat for people, never for the bot. The courier system knows no way back, so it still refuses changes to that parcel. Every undo is on the **Overrides** page.

## Calls

A customer can ring the desk from the chat page. It rings for 45 seconds in every open desk.

1. **Answer and take the chat** gives you the call and the chat. **See the chat** only shows it.
2. Allow the microphone if the browser asks. The desk must be open on `https`.
3. Book beside the chat, as always. **Mute** and **End call** are in the call box.

Calls are not recorded. Nobody can ring the customer from here.

## Teach the bot

- Press **Bot got this wrong** on a message that was a mistake, or **Bot read this wrong** on the customer's message. Press **Take it back** if you pressed it by mistake.
- **Check the bot** shows what we asked, the choices, and what the customer answered. Pick what they meant and press **Save**. Then you see what the bot understood.

## If something looks wrong

| You see | Do this |
|---|---|
| "Not connected. Retrying…" | Wait. If it stays, tell the person who runs the app |
| You cannot write or book | The note beside the button says why. Often somebody else has the chat |
| "The customer has just written" | Read the new message, then close or hand back again |
| "You were logged out" | Log in with the same name. You go on where you were, with your half-written message |
| A customer got the wrong slot | Take over and tell the person who runs the app. It is in the [runbook](runbook.md) |

**Admins** see a **People** page. They can block an address, allow it again, and make somebody an admin. A blocked person is logged out at once, and their chats become free. They could type another address, so **change the desk password too**. The first admin's address is [a setting](settings.md#how-the-bot-behaves), and admins log in with the manager password.

**Managers** log in with the manager password. They also see **Overrides**: every override, with name and time, and the switch that allows overriding.
