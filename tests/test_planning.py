from datetime import date, time, timedelta

import pytest

from bot import parsing, service
from bot import planning as p
from bot.models import ACTIVE, DAYS, ONCE, WEEKLY, Completion, Cycle, Goal, Pause, Review, Tactic

START = date(2026, 1, 5)  # понедельник


def day(n: int) -> date:
    """n-й день цикла, с нуля."""
    return START + timedelta(days=n)


def tactic(kind, marks=(), since=START, until=None, **kw):
    return Tactic(
        title="т",
        kind=kind,
        since=since,
        until=until,
        completions=[Completion(day=day(m)) for m in marks],
        **kw,
    )


def cycle(*tactics, reviews=()):
    goal = Goal(title="ц", unit="", start_value=0, target_value=10, tactics=list(tactics), measurements=[])
    return Cycle(start=START, status=ACTIVE, goals=[goal], reviews=[Review(week=w) for w in reviews])


def test_week_numbers():
    c = cycle()
    assert [p.week_no(c, day(n)) for n in (-1, 0, 6, 7, 83, 84)] == [0, 1, 1, 2, 12, 13]
    assert p.next_start(day(0), day(0)) == day(0) and p.next_start(day(9), day(0)) == day(9)
    assert p.next_start(day(0), day(1)) == p.next_start(day(0), day(7)) == day(7)
    assert p.next_start(day(3), day(4)) == day(10)


def test_weekly_overdoing_does_not_exceed_plan():
    c = cycle(tactic(WEEKLY, times=3, marks=[0, 1, 2, 3, 4]), tactic(DAYS, days=[0], marks=[]))
    assert p.week_stat(c, 1) == p.Stat(3, 4)


def test_85_percent_threshold_is_rounded_down():
    assert p.Stat(849, 1000).percent == 84
    assert p.Stat(85, 100).percent == 85
    assert p.Stat(0, 0).percent is None


def test_once_counts_only_in_its_week():
    c = cycle(tactic(ONCE, week=2, marks=[9]))
    assert [p.week_stat(c, w) for w in (1, 2, 3)] == [p.Stat(0, 0), p.Stat(1, 1), p.Stat(0, 0)]


def test_tactic_added_midweek_is_not_penalised_for_past_days():
    c = cycle(tactic(DAYS, days=[0, 2, 4], since=day(3)), tactic(WEEKLY, times=5, since=day(5)))
    assert p.week_stat(c, 1).planned == 1 + 2


def test_schedule_change_keeps_past_weeks_and_current_marks():
    t = tactic(DAYS, days=[0, 1, 2], marks=[0, 1, 7])
    c = cycle(t)
    new = service.save_schedule(c, c.goals[0], t, "т", day(8), WEEKLY, 2)
    assert t.until == day(6)
    assert p.week_stat(c, 1) == p.Stat(2, 3)
    assert p.week_stat(c, 2) == p.Stat(1, 2)
    assert new.title == "т" and p.editable(c.goals[0], p.edit_point(c, day(8))) == [new]


def test_edits_after_review_start_next_week():
    t = tactic(DAYS, days=[0], marks=[0])
    c = cycle(t, reviews=[1])
    service.save_schedule(c, c.goals[0], t, "т", day(6), DAYS, [0, 1])
    added = service.save_schedule(c, c.goals[0], None, "новое", day(6), DAYS, [6])
    assert added.since == day(7)
    assert p.week_stat(c, 1) == p.Stat(1, 1)
    assert p.week_stat(c, 2).planned == 3


def test_remove_tactic_keeps_history():
    t = tactic(DAYS, days=[0], marks=[0])
    c = cycle(t)
    service.remove_tactic(c, c.goals[0], t, day(9))
    assert p.week_stat(c, 1) == p.Stat(1, 1) and p.week_stat(c, 2) == p.Stat(0, 0)
    fresh = tactic(DAYS, days=[0], since=day(8))
    c.goals[0].tactics.append(fresh)
    service.remove_tactic(c, c.goals[0], fresh, day(9))
    assert fresh not in c.goals[0].tactics


def test_average_skips_fully_paused_weeks_only():
    c = cycle(tactic(DAYS, days=[0], marks=[0]))
    # неделя 2 закрыта двумя паузами подряд, неделя 3 — лишь частично
    pauses = [Pause(start=day(6), end=day(9)), Pause(start=day(10), end=day(15))]
    assert p.average_percent(c, [], day(21)) == 33
    assert p.average_percent(c, pauses, day(21)) == 50
    assert p.average_percent(c, pauses, day(3)) is None


def test_resume_same_day_leaves_no_pause():
    from bot.models import User

    u = User(id=1, pauses=[])
    service.pause(u, day(1))
    service.resume(u, day(1))
    assert u.pauses == []
    service.pause(u, day(1))
    service.resume(u, day(3))
    assert (u.pauses[0].start, u.pauses[0].end) == (day(1), day(2))


def test_marks_only_in_current_week_and_not_in_future():
    t = tactic(DAYS, days=[0, 1, 2, 3, 4, 5, 6])
    t.id = 1
    c = cycle(t)
    assert service.set_mark(c, 1, day(7), True, day(9))
    assert not service.set_mark(c, 1, day(6), True, day(9))
    assert not service.set_mark(c, 1, day(10), True, day(9))
    assert not service.set_mark(c, 99, day(9), True, day(9))
    service.set_mark(c, 1, day(7), True, day(9))
    assert len(t.completions) == 1
    service.set_mark(c, 1, day(7), False, day(9))
    assert t.completions == []


def test_day_items_urgency():
    c = cycle(tactic(WEEKLY, times=2, marks=[0]), tactic(ONCE, week=1), tactic(DAYS, days=[4]))
    assert [i.urgent for i in p.day_items(c, day(4))] == [False, False, True]
    assert [i.urgent for i in p.day_items(c, day(6))] == [True, True]
    assert p.day_items(c, day(84)) == []


def test_goal_percent_works_for_decreasing_goals():
    g = Goal(start_value=82, target_value=77, measurements=[])
    assert p.goal_percent(g) == 0
    service.set_value(g, 1, 79.5)
    assert p.goal_percent(g) == 50
    service.set_value(g, 2, 90)
    assert p.goal_percent(g) == 0


@pytest.mark.parametrize(
    "n, week", [(0, None), (5, None), (6, 1), (7, 1), (12, 1), (13, 2), (84, 12), (100, 12)]
)
def test_review_week(n, week):
    assert p.review_week(cycle(), day(n)) == week


def test_parsing():
    assert parsing.parse_metric("82 77,5 кг") == (82, 77.5, "кг")
    assert parsing.parse_metric("0 10 000 руб") is None
    assert parsing.parse_metric("5 5") is None
    assert parsing.parse_metric("nan 5") is None
    assert parsing.parse_tz("UTC+3") == "Etc/GMT-3"
    assert parsing.parse_tz("-5") == "Etc/GMT+5"
    assert parsing.parse_tz("asia/almaty") == "Asia/Almaty"
    assert parsing.parse_tz("москва") == "Europe/Moscow"
    assert parsing.parse_tz("+25") is None
    assert parsing.parse_time("8:30") == time(8, 30)
    assert parsing.parse_time("24:00") is None
    assert parsing.parse_date("05.01", date(2026, 12, 30)) == date(2027, 1, 5)
    assert parsing.parse_date("31.02", START) is None


def test_week_can_start_on_any_day():
    thursday = date(2026, 1, 8)
    t = tactic(DAYS, days=[0, 3], since=thursday)  # Пн и Чт
    t.id = 1
    c = cycle(t)
    c.start = thursday
    monday, wednesday = date(2026, 1, 12), date(2026, 1, 14)
    assert p.week_no(c, wednesday) == 1 and p.week_no(c, date(2026, 1, 15)) == 2
    # Во вторник доступен четверг прошлой календарной, но этой же недели цикла
    assert service.set_mark(c, 1, thursday, True, date(2026, 1, 13))
    assert service.set_mark(c, 1, monday, True, wednesday)
    assert not service.set_mark(c, 1, monday, True, date(2026, 1, 15))
    assert p.week_stat(c, 1) == p.Stat(2, 2)
    assert p.review_week(c, date(2026, 1, 11)) is None
    assert p.review_week(c, wednesday) == 1


def test_calendar_offers_every_allowed_day_once():
    from bot import ui

    first, last = date(2026, 12, 30), date(2027, 3, 30)
    month, seen = first, []
    while month:
        rows = ui.calendar_rows(month, first, last)
        assert all(len(r) == 7 for r in rows[1:])
        for row in rows[2:]:
            for weekday, b in enumerate(row):
                if b.callback_data != "noop":
                    d = date.fromisoformat(b.callback_data.removeprefix("start:"))
                    assert d.weekday() == weekday and b.text == str(d.day)
                    seen.append(d)
        nxt = rows[0][2].callback_data
        month = None if nxt == "noop" else date.fromisoformat(nxt[4:] + "-01")
    assert seen == [first + timedelta(days=i) for i in range(91)]
    assert ui.calendar_rows(first, first, last)[0][0].callback_data == "noop"
    assert ui.calendar_rows(last, first, last)[0][0].callback_data == "cal:2027-02"
