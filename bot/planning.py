"""Правила метода: недели, план на день, процент выполнения. Без базы и Telegram."""

from dataclasses import dataclass
from datetime import date, timedelta

from bot.models import DAYS, DRAFT, ONCE, WEEKLY, Cycle, Goal, Tactic

WEEKS = 12
TARGET_PERCENT = 85


def next_start(start: date, today: date) -> date:
    """Та же дата старта, а если она прошла — ближайший такой же день недели."""
    return start if start >= today else today + timedelta(days=(start - today).days % 7)


def week_no(cycle: Cycle, d: date) -> int:
    """Номер недели цикла. До старта ≤ 0, после окончания ≥ 13.

    Неделя цикла начинается в тот день недели, на который выпал старт."""
    return (d - cycle.start).days // 7 + 1


def day_index(cycle: Cycle, d: date) -> int:
    """День недели цикла: 0 — первый, 6 — последний (день обзора)."""
    return (d - cycle.start).days % 7


def week_start(cycle: Cycle, week: int) -> date:
    return cycle.start + timedelta(weeks=week - 1)


def week_days(cycle: Cycle, week: int) -> list[date]:
    first = week_start(cycle, week)
    return [first + timedelta(days=i) for i in range(7)]


def as_of(cycle: Cycle, today: date) -> date:
    """Дата, на которую считать прогресс: у завершённого цикла — день завершения."""
    return min(today, cycle.ended) if cycle.ended else today


def last_week(cycle: Cycle, today: date) -> int:
    """Последняя неделя, которая уже началась (от 1 до 12)."""
    return min(max(week_no(cycle, as_of(cycle, today)), 1), WEEKS)


def is_live(t: Tactic, d: date) -> bool:
    return t.since <= d and (t.until is None or d <= t.until)


@dataclass(frozen=True)
class Stat:
    done: int
    planned: int

    @property
    def percent(self) -> int | None:
        # Округляем вниз, чтобы 84,9 % не выглядели достигнутым порогом 85 %
        return self.done * 100 // self.planned if self.planned else None


def tactic_stat(cycle: Cycle, t: Tactic, week: int) -> Stat:
    days = week_days(cycle, week)
    marks = {c.day for c in t.completions}
    if t.kind == ONCE:
        return Stat(int(any(d in marks for d in days)), 1) if t.week == week else Stat(0, 0)
    live = [d for d in days if is_live(t, d)]
    if t.kind == DAYS:
        planned = [d for d in live if d.weekday() in t.days]
        return Stat(sum(d in marks for d in planned), len(planned))
    planned_n = min(t.times, len(live))
    return Stat(min(sum(d in marks for d in live), planned_n), planned_n)


def week_stat(cycle: Cycle, week: int) -> Stat:
    stats = [tactic_stat(cycle, t, week) for t in cycle.tactics]
    return Stat(sum(s.done for s in stats), sum(s.planned for s in stats))


def week_paused(cycle: Cycle, week: int, pauses) -> bool:
    """Неделя целиком на паузе (возможно, несколькими паузами подряд)."""
    return all(
        any(p.start <= d and (p.end is None or d <= p.end) for p in pauses) for d in week_days(cycle, week)
    )


def average_percent(cycle: Cycle, pauses, today: date) -> int | None:
    """Среднее по завершённым неделям без недель на паузе и недель без плана."""
    finished = range(1, min(week_no(cycle, today), WEEKS + 1))
    values = [
        s.done / s.planned
        for w in finished
        if not week_paused(cycle, w, pauses) and (s := week_stat(cycle, w)).planned
    ]
    return int(sum(values) / len(values) * 100 + 1e-9) if values else None


@dataclass(frozen=True)
class DayItem:
    tactic: Tactic
    done: bool
    week: Stat
    urgent: bool  # больше откладывать нельзя: напоминаем вечером


def day_items(cycle: Cycle, d: date) -> list[DayItem]:
    week = week_no(cycle, d)
    if not 1 <= week <= WEEKS:
        return []
    items = []
    days_after = 6 - day_index(cycle, d)
    for t in cycle.tactics:
        stat = tactic_stat(cycle, t, week)
        done = any(c.day == d for c in t.completions)
        if t.kind == ONCE:
            if t.week == week and (done or not stat.done):
                items.append(DayItem(t, done, stat, days_after == 0))
        elif not is_live(t, d):
            continue
        elif t.kind == DAYS:
            if d.weekday() in t.days:
                items.append(DayItem(t, done, stat, True))
        elif t.kind == WEEKLY and (done or stat.done < stat.planned):
            items.append(DayItem(t, done, stat, stat.planned - stat.done > days_after))
    return items


def has_urgent(cycle: Cycle, d: date) -> bool:
    """Остались ли несделанные действия, которые нельзя отложить на другой день."""
    return any(i.urgent and not i.done for i in day_items(cycle, d))


def current_value(goal: Goal) -> float:
    return goal.measurements[-1].value if goal.measurements else goal.start_value


def goal_percent(goal: Goal) -> int:
    total = goal.target_value - goal.start_value
    share = (current_value(goal) - goal.start_value) / total
    return int(max(0.0, min(1.0, share)) * 100 + 1e-9)


@dataclass(frozen=True)
class Edit:
    """С какого момента действуют правки плана."""

    week: int  # первая неделя, которую ещё можно менять
    start: date  # первый день этой недели
    since: date  # дата начала для новых действий


def edit_point(cycle: Cycle, today: date) -> Edit:
    """Правки действуют с текущей недели, а если её обзор уже пройден — со следующей."""
    week = week_no(cycle, today)
    if cycle.status == DRAFT or week < 1:
        return Edit(1, cycle.start, cycle.start)
    if any(r.week == week for r in cycle.reviews):
        nxt = week_start(cycle, week + 1)
        return Edit(week + 1, nxt, nxt)
    return Edit(week, week_start(cycle, week), today)


def editable(goal: Goal, edit: Edit) -> list[Tactic]:
    return [t for t in goal.tactics if t.until is None and (t.kind != ONCE or t.week >= edit.week)]


def scheduled(goal: Goal, edit: Edit) -> int:
    """Сколько ещё действует задач с заданным концом: они загружены из файла и меняются через него."""
    return sum(t.until is not None and t.until >= edit.start for t in goal.tactics)


def has_dates(cycle: Cycle) -> bool:
    """Привязан ли план к датам (загружен из файла): такому циклу нельзя сдвинуть старт."""
    return any(t.until is not None or t.since != cycle.start for t in cycle.tactics)


def review_week(cycle: Cycle, today: date) -> int | None:
    """Какую неделю пора подводить: в последний день недели текущую, в другие дни — прошлую."""
    week = week_no(cycle, today) - (day_index(cycle, today) != 6)
    return min(week, WEEKS) if week >= 1 else None
