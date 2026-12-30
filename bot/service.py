from datetime import date, timedelta

from sqlalchemy import delete, select

from bot import planning as p
from bot.models import (
    ACTIVE,
    DAYS,
    DRAFT,
    FINISHED,
    ONCE,
    WEEKLY,
    Completion,
    Cycle,
    Goal,
    Measurement,
    Pause,
    Review,
    Tactic,
    User,
)

MAX_GOALS = 3
MAX_TACTICS = 7


async def get_user(s, user_id: int) -> User:
    user = await s.get(User, user_id)
    if user is None:
        user = User(id=user_id, support=True, pauses=[])
        s.add(user)
        await s.flush()
    return user


async def get_cycle(s, user_id: int, *statuses: str) -> Cycle | None:
    """Последний цикл в одном из статусов (по умолчанию активный), всегда свежий из базы."""
    query = (
        select(Cycle)
        .where(Cycle.user_id == user_id, Cycle.status.in_(statuses or (ACTIVE,)))
        .order_by(Cycle.id.desc())
        .limit(1)
        .execution_options(populate_existing=True)
    )
    return (await s.scalars(query)).first()


async def get_cycles(s, user_id: int, *statuses: str) -> list[Cycle]:
    """Все циклы пользователя, от старых к новым."""
    query = select(Cycle).where(Cycle.user_id == user_id).order_by(Cycle.id)
    if statuses:
        query = query.where(Cycle.status.in_(statuses))
    return list((await s.scalars(query.execution_options(populate_existing=True))).all())


async def start_draft(s, user_id: int) -> Cycle:
    if draft := await get_cycle(s, user_id, DRAFT):
        return draft
    s.add(Cycle(user_id=user_id, goals=[], reviews=[]))
    await s.flush()
    return await get_cycle(s, user_id, DRAFT)


def activate(cycle: Cycle, today: date) -> None:
    if cycle.start < today:  # настройка затянулась, выбранный день прошёл
        cycle.start = p.next_start(cycle.start, today)
    for t in cycle.tactics:
        t.since = cycle.start
    cycle.status = ACTIVE


def set_start(cycle: Cycle, day: date) -> None:
    """Сменить дату старта цикла, который ещё не начался."""
    cycle.start = day
    for t in cycle.tactics:
        t.since = day


def carry_candidates(old: Cycle | None) -> list[Goal]:
    return [g for g in old.open_goals if p.goal_percent(g) < 100] if old else []


def carry_goals(old: Cycle, new: Cycle, goal_ids: list[int]) -> None:
    for g in carry_candidates(old):
        if g.id not in goal_ids or len(new.goals) >= MAX_GOALS:
            continue
        new.goals.append(
            Goal(
                title=g.title,
                unit=g.unit,
                start_value=p.current_value(g),
                target_value=g.target_value,
                measurements=[],
                tactics=[
                    Tactic(
                        title=t.title,
                        kind=t.kind,
                        days=t.days,
                        times=t.times,
                        since=new.start,
                        completions=[],
                    )
                    for t in g.tactics
                    if t.until is None and t.kind != ONCE
                ],
            )
        )


def save_schedule(
    cycle: Cycle, goal: Goal, tactic: Tactic | None, title: str, today: date, kind: str, value
) -> Tactic:
    """Создать действие или сменить расписание существующего, не трогая прошлые недели."""
    edit = p.edit_point(cycle, today)
    plan = {
        "kind": kind,
        "week": value if kind == ONCE else None,
        "days": value if kind == DAYS else None,
        "times": value if kind == WEEKLY else None,
    }
    if tactic is None:
        tactic = Tactic(title=title, since=edit.since, completions=[], **plan)
        goal.tactics.append(tactic)
    elif tactic.kind == ONCE or tactic.since >= edit.start:
        if tactic.kind == ONCE:
            tactic.since = edit.since
        for name, val in plan.items():
            setattr(tactic, name, val)
    else:
        old = tactic
        old.until = edit.start - timedelta(days=1)
        tactic = Tactic(title=old.title, since=edit.start, completions=[], **plan)
        for c in [c for c in old.completions if c.day >= edit.start]:
            old.completions.remove(c)
            tactic.completions.append(Completion(day=c.day))
        goal.tactics.append(tactic)
    return tactic


def remove_tactic(cycle: Cycle, goal: Goal, tactic: Tactic, today: date) -> None:
    edit = p.edit_point(cycle, today)
    if tactic.kind == ONCE:
        if tactic.week >= edit.week:
            goal.tactics.remove(tactic)
    elif tactic.since >= edit.start:
        goal.tactics.remove(tactic)
    else:
        tactic.until = edit.start - timedelta(days=1)


def remove_goal(cycle: Cycle, goal: Goal, today: date) -> None:
    if cycle.status == DRAFT:
        cycle.goals.remove(goal)
        return
    for t in p.editable(goal, p.edit_point(cycle, today)):
        remove_tactic(cycle, goal, t, today)
    goal.archived = True


def set_mark(cycle: Cycle, tactic_id: int, day: date, done: bool, today: date) -> bool:
    """Отметить действие. Разрешены только дни текущей недели не позже сегодняшнего."""
    if day > today or p.week_no(cycle, day) != p.week_no(cycle, today):
        return False
    item = next((i for i in p.day_items(cycle, day) if i.tactic.id == tactic_id), None)
    if item is None:
        return False
    if done and not item.done:
        item.tactic.completions.append(Completion(day=day))
    elif not done:
        for c in [c for c in item.tactic.completions if c.day == day]:
            item.tactic.completions.remove(c)
    return True


def set_value(goal: Goal, week: int, value: float) -> None:
    for m in goal.measurements:
        if m.week == week:
            m.value = value
            return
    goal.measurements.append(Measurement(week=week, value=value))
    goal.measurements.sort(key=lambda m: m.week)


def save_review(cycle: Cycle, week: int, went_well: str, obstacles: str, changes: str) -> None:
    review = next((r for r in cycle.reviews if r.week == week), None)
    if review is None:
        review = Review(week=week)
        cycle.reviews.append(review)
    review.went_well, review.obstacles, review.changes = went_well, obstacles, changes


def pause(user: User, today: date) -> None:
    if not user.paused:
        user.pauses.append(Pause(start=today))


def resume(user: User, today: date) -> None:
    for item in [x for x in user.pauses if x.end is None]:
        if item.start >= today:
            user.pauses.remove(item)
        else:
            item.end = today - timedelta(days=1)


def finish(cycle: Cycle, today: date) -> None:
    cycle.status = FINISHED
    cycle.ended = today


async def delete_user(s, user_id: int) -> None:
    await s.execute(delete(User).where(User.id == user_id))
