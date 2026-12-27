"""Numbers nobody here should keep are hidden before a message is saved. All of them are invented."""

import pytest

from core import conversations, private

PHONE = "9" * 5 + "4" * 3 + "10"


@pytest.mark.parametrize("text, hidden", [
    (f"call me on {PHONE}", "call me on ••••4410"),
    (f"+91 {PHONE[:5]} {PHONE[5:]} please", "••••4410 please"),
    ("-".join([PHONE[:2], PHONE[2:4], PHONE[4:6], PHONE[6:8], PHONE[8:]]), "••••4410"),
    ("card 4111 1111 1111 1111 exp 12/27", "card •••••••• exp 12/27"),
    ("my OTP is 482913", "my OTP is ••••"),
    ("otp 4829", "otp ••••"),
    ("ओटीपी है 4829", "ओटीपी है ••••"),
    ("CVV: 123", "CVV: ••••"),
])  # fmt: skip
def test_hidden(text, hidden):
    assert private.hide(text) == hidden


@pytest.mark.parametrize("text", [
    "pincode 560038", "Flat 302, 14 MG Road, 560038", "25/12/2026 evening", "Rs 1,299", "AWB 7700112233441",
    "between 4 and 7", "I got the otp yesterday", "2",
])  # fmt: skip
def test_left_alone(text):
    assert private.hide(text) == text


def test_it_is_hidden_before_it_is_saved(ctx, make_chat):
    from core import messages

    cid = make_chat(ctx)
    with ctx.db.tx() as conn:
        row, _ = messages.save_customer(conn, cid, f"my number is {PHONE}, otp 4829", ctx.clock.now())
        assert row["body"] == "my number is ••••4410, otp ••••"
        assert conversations.get(conn, cid)["last_customer_message_at"]


def test_the_reader_does_not_see_what_is_hidden():
    assert "•" not in private.without(private.hide(f"14 MG Road {PHONE} 560038"))


def test_the_couriers_own_remark_keeps_no_number(make_ctx, make_chat):
    ctx = make_ctx()
    cid = make_chat(ctx, courier_remark=f"called {PHONE}, switched off")
    with ctx.db.tx() as conn:
        assert conversations.ndr_of(conn, cid)["courier_remark"] == "called ••••4410, switched off"
