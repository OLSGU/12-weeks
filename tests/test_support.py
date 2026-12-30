from datetime import timedelta

import pytest

from bot import support
from bot.models import DAYS, WEEKLY, Completion, Pause, User
from tests.test_planning import cycle, day, tactic

EVERY_DAY = list(range(7))


def user(on=True, pauses=()):
    return User(id=1, support=on, pauses=list(pauses))


def with_weeks(*done):
    """Цикл с ежедневным действием, где в каждой неделе выполнено done[i] дней из 7."""
    return cycle(
        tactic(DAYS, days=EVERY_DAY, marks=[w * 7 + i for w, n in enumerate(done) for i in range(n)])
    )


@pytest.mark.parametrize(
    "done, expected",
    [((7,), "Повторите"), ((6, 7), "2 недели подряд"), ((7,) * 5, "5 недель подряд"), ((2,), "Одна неделя")]
    + [((2, 4), "Было 28%, стало 57%"), ((5, 5), "недалеко"), ((7, 7, 5), "недалеко")],
)
def test_review_note(done, expected):
    assert expected in support.review_note(user(), with_weeks(*done), len(done))


def test_paused_week_does_not_break_streak():
    c = with_weeks(7, 0, 7)
    pauses = [Pause(start=day(7), end=day(13))]
    assert "2 недели подряд" in support.review_note(user(pauses=pauses), c, 3)
    assert "подряд" not in support.review_note(user(), c, 3)


def test_morning_note_only_on_first_day_and_alternates():
    c = with_weeks(7)
    c.vision_long, c.vision_12 = "Дом <у моря>", "я" * 900
    assert "Дом &lt;у моря&gt;" in support.morning_note(user(), c, day(0))
    second = support.morning_note(user(), c, day(7))
    assert "За 12" not in second and "за 12 недель" in second and len(second) < 600
    assert support.morning_note(user(), c, day(1)) == ""
    assert "Половина пути" not in support.morning_note(user(), c, day(35))
    half = support.morning_note(user(), c, day(42))
    assert "Половина пути" in half and "Дом" in half


def test_comeback_only_after_missed_plan():
    c = with_weeks(2)
    assert support.comeback_note(user(), c, day(4)) == ""
    assert "вернулись" in support.comeback_note(user(), c, day(5))
    c.tactics[0].completions.append(Completion(day=day(5)))
    assert support.comeback_note(user(), c, day(5)) == ""
    # «Раз в неделю»: несколько дней без отметок — это ещё не пропуск
    rare = cycle(tactic(WEEKLY, times=1, marks=[0]))
    assert support.comeback_note(user(), rare, day(6)) == ""


def test_switched_off():
    c = with_weeks(7)
    c.vision_long = "x"
    off = user(on=False)
    assert support.morning_note(off, c, day(0)) == support.review_note(off, c, 1) == ""
    assert support.comeback_note(off, c, day(0) + timedelta(days=20)) == ""
