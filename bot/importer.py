"""Загрузка готового плана из CSV: одна строка — одна задача на конкретную дату."""

import csv
import io
from collections import defaultdict
from datetime import date, timedelta

from bot import planning as p
from bot.models import ACTIVE, DAYS, DRAFT, FINISHED, Completion, Cycle, Goal, Measurement, Review, Tactic
from bot.parsing import parse_full_date

MAX_BYTES = 1_000_000
MAX_ROWS, MAX_GOALS, MAX_TITLE, MAX_PER_DAY = 2000, 10, 150, 30
MAX_WEEK_CHARS = 2700  # с обзором неделя должна поместиться в одно сообщение Telegram (4096)


class PlanError(Exception):
    """Текст ошибки показывается пользователю."""


def _decode(raw: bytes) -> str:
    for encoding in ("utf-8-sig", "cp1251"):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            continue
    raise PlanError("Не удалось прочитать файл. Сохраните таблицу как CSV в кодировке UTF-8.")


def parse(raw: bytes, today: date) -> dict:
    """CSV → {"start", "tasks": [[направление, действие, дни, первая неделя, последняя]], ...}.

    Результат состоит из простых типов: он хранится в базе до подтверждения.
    """
    text = _decode(raw)
    first_line = text.partition("\n")[0]
    delimiter = max(",;\t", key=first_line.count)
    reader = csv.DictReader(io.StringIO(text), delimiter=delimiter)
    columns = {(name or "").strip().lower(): name for name in reader.fieldnames or []}
    missing = [c for c in ("дата", "действие", "направление") if c not in columns]
    if missing:
        raise PlanError("В первой строке файла не хватает столбцов: " + ", ".join(missing) + ".")

    rows, seen, duplicates = [], set(), 0
    for number, raw_row in enumerate(reader, start=2):
        day, title, goal = ((raw_row[columns[c]] or "").strip() for c in ("дата", "действие", "направление"))
        if not day and not title:
            continue
        if not (day and title and goal):
            raise PlanError(f"Строка {number}: нужны дата, действие и направление.")
        when = parse_full_date(day, rows[0][0] if rows else today)
        if when is None:
            raise PlanError(f"Строка {number}: не понял дату «{day[:30]}». Нужен вид 31.01 или 31.01.2027.")
        if max(len(title), len(goal)) > MAX_TITLE:
            raise PlanError(f"Строка {number}: текст длиннее {MAX_TITLE} символов.")
        if (when, goal, title) in seen:
            duplicates += 1
            continue
        seen.add((when, goal, title))
        rows.append((when, goal, title))
        if len(rows) > MAX_ROWS:
            raise PlanError(f"В файле больше {MAX_ROWS} задач.")
    if not rows:
        raise PlanError("В файле нет задач.")

    start = min(r[0] for r in rows)
    if not -p.WEEKS * 7 < (start - today).days <= 90:
        raise PlanError(
            f"План начинается {start:%d.%m.%Y}. Нужна дата в пределах 12 недель назад и 90 дней вперёд."
        )
    inside = [r for r in rows if (r[0] - start).days < p.WEEKS * 7]
    if len({g for _, g, _ in inside}) > MAX_GOALS:
        raise PlanError(f"В файле больше {MAX_GOALS} направлений.")
    per_day = defaultdict(int)
    for when, _, _ in inside:
        per_day[when] += 1
    busy = max(per_day, key=per_day.get)
    if per_day[busy] > MAX_PER_DAY:
        raise PlanError(f"На {busy:%d.%m} больше {MAX_PER_DAY} задач, столько не уместить в сообщение.")
    return {
        "start": start.isoformat(),
        "tasks": _group(inside, start),
        "total": len(inside),
        "late": len(rows) - len(inside),
        "duplicates": duplicates,
    }


def _group(rows, start: date) -> list[list]:
    """Склеить повторы: одинаковые дни недели в идущих подряд неделях — одно действие."""
    weeks = {}
    for when, goal, title in rows:
        by_weekday = weeks.setdefault((goal, title), defaultdict(list))
        by_weekday[when.weekday()].append((when - start).days // 7 + 1)
    result = []
    for (goal, title), by_weekday in weeks.items():
        same = defaultdict(list)
        for weekday, numbers in by_weekday.items():
            same[tuple(sorted(numbers))].append(weekday)
        for numbers, days in same.items():
            first = last = numbers[0]
            for week in numbers[1:]:
                if week != last + 1:
                    result.append([goal, title, sorted(days), first, last])
                    first = week
                last = week
            result.append([goal, title, sorted(days), first, last])
    return result


def build(user_id: int, plan: dict) -> Cycle:
    start = date.fromisoformat(plan["start"])
    goals: dict[str, Goal] = {}
    for name, title, days, first, last in plan["tasks"]:
        goal = goals.setdefault(
            name, Goal(title=name, unit="%", start_value=0, target_value=100, tactics=[], measurements=[])
        )
        # Повтор до конца цикла оставляем открытым: его можно менять кнопками
        until = None if last == p.WEEKS and first < last else start + timedelta(days=last * 7 - 1)
        since = start + timedelta(weeks=first - 1)
        goal.tactics.append(
            Tactic(title=title, kind=DAYS, days=days, since=since, until=until, completions=[])
        )
    return Cycle(
        user_id=user_id, status=ACTIVE, start=start, carry_done=True, goals=list(goals.values()), reviews=[]
    )


def has_marks(cycle: Cycle) -> bool:
    return any(t.completions for t in cycle.tactics)


def fate(old: Cycle, start: date, today: date) -> str:
    """Что будет с прежним циклом: update — обновить план, drop — удалить, finish — в историю."""
    if old.status == ACTIVE and old.start == start:
        return "update"
    if old.status == DRAFT or (old.start >= today and not has_marks(old)):
        return "drop"
    return "finish"


def inherit(old: Cycle, new: Cycle) -> int:
    """Перенести в обновлённый план видение, показатели, обзоры и отметки.

    Возвращает число отметок, для которых в новом плане не нашлось задачи."""
    new.vision_long, new.vision_12, new.lessons = old.vision_long, old.vision_12, old.lessons
    if old.status == DRAFT:
        return 0
    new.final_sent = old.final_sent
    new.reviews = [
        Review(week=r.week, went_well=r.went_well, obstacles=r.obstacles, changes=r.changes)
        for r in old.reviews
    ]
    previous = {g.title: g for g in old.open_goals}
    for goal in new.goals:
        if same := previous.get(goal.title):
            goal.unit, goal.start_value, goal.target_value = same.unit, same.start_value, same.target_value
            goal.measurements = [Measurement(week=m.week, value=m.value) for m in same.measurements]
    places = {}
    for goal in new.goals:
        for t in goal.tactics:
            for n in range(p.WEEKS * 7):
                day = new.start + timedelta(days=n)
                if p.is_live(t, day) and day.weekday() in t.days:
                    places[goal.title, t.title, day] = t
    lost = 0
    for goal in old.goals:
        for t in goal.tactics:
            for c in t.completions:
                if target := places.pop((goal.title, t.title, c.day), None):
                    target.completions.append(Completion(day=c.day))
                else:
                    lost += 1
    return lost


async def apply(s, user_id: int, old: Cycle | None, plan: dict, today: date) -> Cycle:
    new = build(user_id, plan)
    if old:
        action = fate(old, new.start, today)
        if action == "finish":
            old.status, old.ended = FINISHED, today
        else:
            inherit(old, new)
            await s.delete(old)
            await s.flush()
    s.add(new)
    await s.flush()
    return new
