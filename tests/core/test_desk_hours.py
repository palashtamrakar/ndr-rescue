"""Waiting times count only while the desk is open: 08:00 to 21:00, every day."""

from datetime import datetime, time, timedelta

import pytest

from core import dates, settings
from core.clock import IST

HOURS = (time(8), time(21))
at = lambda day, hour, minute=0: datetime(2026, 12, day, hour, minute, tzinfo=IST)


@pytest.mark.parametrize(
    "start, end, minutes",
    [
        (at(23, 10), at(23, 11), 60),
        (at(23, 20, 30), at(24, 8, 30), 60),  # the night does not count
        (at(23, 22), at(24, 7), 0),
        (at(26, 20), at(28, 9), 60 + 13 * 60 + 60),  # a Sunday counts like every day
        (at(1, 20), at(20, 9), 60 + 18 * 13 * 60 + 60),
        (at(23, 10), at(23, 9), 0),
    ],
)
def test_desk_minutes(start, end, minutes):
    assert dates.desk_minutes(start, end, HOURS) == minutes


@pytest.mark.parametrize("now", [at(23, 10), at(23, 8, 20), at(23, 3), at(23, 21), at(23, 23, 50), at(23, 8)])
@pytest.mark.parametrize("minutes", [15, 60, 1000])
def test_walking_back_agrees_with_counting(now, minutes):
    then = dates.desk_minutes_ago(now, minutes, HOURS)
    assert dates.desk_minutes(then, now, HOURS) == minutes
    assert dates.desk_minutes(then + timedelta(minutes=1), now, HOURS) < minutes


def test_the_setting(good_env):
    env = good_env
    assert settings.load(env).desk_hours == HOURS
    assert settings.load({**env, "DESK_HOURS": "09:30 - 18:00"}).desk_hours == (time(9, 30), time(18))
    for bad in ("9-18", "21:00-08:00", "08:00", "08:00-08:00", "all day"):
        with pytest.raises(SystemExit, match="DESK_HOURS"):
            settings.load({**env, "DESK_HOURS": bad})


def test_the_limit_for_a_return(good_env):
    env = good_env
    assert settings.load(env).return_person_from == 10_000
    assert settings.load({**env, "RETURN_PERSON_FROM": "0"}).return_person_from == 0
    with pytest.raises(SystemExit, match="RETURN_PERSON_FROM"):
        settings.load({**env, "RETURN_PERSON_FROM": "10,000"})
