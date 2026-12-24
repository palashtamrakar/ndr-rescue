"""English. Every language file has the same names and the same {fields}. A test checks that."""

SLOTS = {"morning": "morning", "afternoon": "afternoon", "evening": "evening"}
DAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
MONTHS = ("January", "February", "March", "April", "May", "June", "July", "August", "September", "October",
          "November", "December")  # fmt: skip
PARTS = {
    "line1": "house number and street",
    "landmark": "a nearby landmark",
    "pincode": "the 6-digit pincode",
}

TEXT = {
    # how things are put together
    "day": "{weekday} {day} {month}",
    "when": "{date}, {slot}",
    "and": "{a} and {b}",
    "or": "{a} or {b}",
    "parcel_cash": "{goods}, ₹{amount}, cash on delivery",
    "goods_item": "a {brand} {item}",
    "goods_brand": "your {brand} order",
    "goods_plain": "your parcel",
    # the first message
    "opener_formal": "Hello, this is Dellivery, about {goods}. Shipment number ending {last4}.",
    "opener_friendly": "Hi! Dellivery here, about {goods}. Shipment number ending {last4}.",
    "reason_not_reached": "We tried to deliver it but could not reach you.",
    "reason_later": "You asked us to deliver it later.",
    "reason_address": "We could not find your address.",
    "reason_cash": "It was not delivered because the cash was not ready.",
    "reason_refused": "It was not accepted at the door.",
    "reason_other": "We could not deliver it.",
    "safety": "We never ask for your card, PIN or OTP.",
    # questions
    "ask_slot": "Which delivery time suits you?",
    "ask_pay_or_slot": "Would you like to pay online, or choose a new delivery time?",
    "ask_slot_or_return": "I can bring it again, or return it. Which one?",
    "ask_want_or_return": "Do you still want it, or should we return it?",
    "ask_menu": "What would you like to do?",
    "ask_time": "What time on {day}: {slots}?",
    "ask_day": "Which day, in the {slot}: {days}?",
    "ask_day_and_time": "Which day: {days}? And morning, afternoon or evening?",
    "ask_address": "Please send {missing}.",
    "ask_change": "What should I change?",
    "reply_number": "Reply with a number.",
    "reply_yes_no": "Reply Yes or No.",
    # choices
    "opt_another_time": "Another day or time",
    "opt_want_it": "I still want it",
    "opt_fix_address": "Correct the address",
    "opt_pay_online": "Pay online",
    "opt_return": "Return the parcel",
    "opt_human": "Talk to a person",
    "opt_yes": "Yes",
    "opt_no": "No",
    "send_yes": "Yes, correct",
    "send_no": "No",
    # read-backs
    "readback_slot": "Please check: delivery on {when}. Shall I book it?",
    "readback_address": "Please check the address: {line1}, near {landmark}, pincode {pincode}. Shall I save it?",
    "readback_payment": "I will change ₹{amount} from cash to online payment and send you a link. Shall I do that?",
    "readback_return": "This is {parcel}. If someone at home ordered it, tell me and I will arrange delivery. "
    "Shall I return it?",
    "readback_return_again": "This is {parcel}. Shall I return it?",
    "one_at_a_time": "I have noted that. First, this one.",
    "denied": "All right, I have not changed anything.",
    "denied_return": "All right, I will not return it.",
    # results
    "done_slot": "Booked: {when}.",
    "tip_cash": "Please keep ₹{amount} ready.",
    "tip_phone": "Please keep your phone switched on.",
    "done_address": "Your address is updated.",
    "done_payment": "Payment link sent: {link}",
    "done_payment_nolink": "Payment link sent.",
    "not_booked_yet": "Delivery is not booked yet.",
    "done_return": "Your return is recorded. The parcel will go back to the seller.",
    "closing_formal": "Thank you.",
    "closing_friendly": "Thanks a lot!",
    "not_confirmed_yet": "The courier system has not confirmed this yet, so it is not final. I will message you here.",
    "still_writing": "Your last request is still being confirmed. I will message you here.",
    "courier_down": "The courier system is not answering, so nothing is saved yet. Please reply Yes again in a few "
    "minutes.",
    # problems
    "past": "That time has already passed.",
    "too_late": "We can only book up to {last}.",
    "sunday": "We do not deliver on Sundays.",
    "slot_started": "That time has already started.",
    "bad_slot": "We cannot deliver at that time.",
    "pincode_digits": "A pincode has 6 digits, so {pincode} is not right.",
    "pincode_unknown": "We could not find the pincode {pincode}.",
    "pincode_not_served": "We do not deliver to the pincode {pincode}.",
    "pincode_unchecked": "The courier system is not answering, so I could not check the pincode. Nothing is saved "
    "yet. Please try again in a few minutes.",
    "not_understood": "Sorry, I did not understand that.",
    "no_concession": "We cannot offer that.",
    "off_topic": "I can only help with this delivery.",
    "busy": "I am still working on your last message. Please send this again in a minute.",
    # where the parcel is
    "status_waiting": "Your parcel is not delivered yet, and no new delivery is booked.",
    "status_cash": "₹{amount} is due in cash at delivery.",
    "status_link": "Your payment link was already sent: {link}",
    "status_link_nolink": "Your payment link was already sent.",
    "no_cash_due": "No cash is due on this order.",
    "recorded_booked": "Your delivery is booked for {when}.",
    "recorded_return": "Your return is recorded.",
    "nothing_open": "There is nothing to fix on this parcel right now.",
    # a person takes over
    "holding": "Our team has your message and will reply here.",
    "desk_human": "Our team will reply to you here.",
    "desk_change": "Our team will reply here about the change.",
    "desk_not_allowed": "Our team has to do this one. They will reply here.",
    "desk_unclear": "Sorry, I still did not understand. Our team will reply here.",
    "desk_no_slot": "Thank you. No delivery is booked. Our team will message you here.",
    "desk_unconfirmed": "The courier system has not confirmed your request. Our team will check it and reply here.",
    "desk_rejected": "The courier system did not accept this, so nothing was changed. Our team will reply here.",
    "closed_politely": "I am sorry for the trouble. If you need help with this parcel, reply “talk to a person” and "
    "our team will answer here.",
    # reminder and STOP
    "reminder": "We are still waiting for your reply about {goods}, shipment number ending {last4}.",
    "opt_out_done": "Done. We will not message you again.",
    # the chat page itself
    "page_title": "Delivery help",
    "page_type": "Type a message",
    "page_send": "Send",
    "page_failed": "Not sent. Tap to try again.",
}
