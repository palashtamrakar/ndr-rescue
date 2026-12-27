"""Every list the bot shows: each line can be chosen by its number, by a number word, by its own words and by a tap,
and all four do the same."""

import pytest

from core.types import LANGS

WORDS = ("one", "two", "three", "four", "five", "six", "seven", "eight", "nine")
LISTS = {  # how to get to it
    "opener": ({}, ()),
    "opener, no cash": ({"reason": "COD_NOT_READY"}, ()),
    "opener, refused": ({"reason": "CUSTOMER_REFUSED"}, ()),
    "days": ({}, ("3",)),
    "times": ({}, ("friday",)),
    "days for a time": ({}, ("afternoon",)),
    "main menu": ({}, ("3", "blue elephant xyz")),
    "no discount": ({}, ("give me a discount",)),
}


def options(c) -> list[dict]:
    with c.ctx.db.tx() as conn:
        sql = "SELECT options FROM message WHERE conversation_id = %s AND sender = 'bot' ORDER BY seq DESC LIMIT 1"
        return conn.execute(sql, (c.cid,)).fetchone()["options"]


@pytest.mark.parametrize("name", LISTS)
def test_every_line_can_be_chosen_in_every_way(customer, name):
    start, before = LISTS[name]
    c = customer(**start)
    c.say(*before)
    lines = options(c)
    assert len(lines) >= 2 and [o["send"] for o in lines] == [str(n) for n in range(1, len(lines) + 1)]
    seen = set()
    for n, line in enumerate(lines, 1):
        assert f"{n}. {line['label']}" in c.heard
        answers = set()
        for how in (str(n), f"option {n}", WORDS[n - 1], line["label"], n):
            c2 = customer(**start)
            c2.say(*before)
            answers.add(c2.tap(how) if isinstance(how, int) else c2.say(how))
        assert len(answers) == 1, (n, answers)
        assert "did not understand" not in (answer := answers.pop()) and answer
        seen.add(answer)
    assert len(seen) == len(lines)  # every line leads somewhere else


@pytest.mark.parametrize("lang", LANGS)
def test_the_main_menu_in_every_language(customer, lang):
    for n in range(1, 6):
        c = customer(lang=lang)
        c.say("3", "blue elephant xyz")
        assert len(options(c)) == 5
        assert c.say(options(c)[n - 1]["label"]) and c.row["unsure_count"] == 0


@pytest.mark.parametrize("said", ["6", "0", "seven"])
def test_a_number_that_is_not_there(customer, said):
    c = customer()
    heard = c.say(said)
    assert "Please send a number from 1 to 3." in heard and "3. Another day or time" in heard
