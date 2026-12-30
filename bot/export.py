"""Выгрузка всех данных пользователя: текст для чтения и JSON для переноса."""

import json
from datetime import date, datetime, time

from sqlalchemy import inspect

from bot import planning as p
from bot import ui
from bot.models import ACTIVE, DRAFT, Cycle, User


def _plain(value):
    return value.isoformat() if isinstance(value, date | time | datetime) else value


def _row(obj) -> dict:
    """Все поля строки и вложенные записи."""
    mapper = inspect(type(obj))
    data = {c.key: _plain(getattr(obj, c.key)) for c in mapper.column_attrs}
    return data | {r.key: [_row(x) for x in getattr(obj, r.key)] for r in mapper.relationships}


def to_json(user: User, cycles: list[Cycle]) -> bytes:
    data = {"user": _row(user), "cycles": [_row(c) for c in cycles]}
    return json.dumps(data, ensure_ascii=False, indent=2).encode()


def _cycle_text(cycle: Cycle, user: User, today: date) -> list[str]:
    status = {ACTIVE: "активный", DRAFT: "настраивается"}.get(cycle.status, "завершён")
    if cycle.start is None:
        return [f"ЦИКЛ ({status})", ""]
    now = p.as_of(cycle, today)
    lines = [f"ЦИКЛ с {cycle.start:%d.%m.%Y} ({status})", ""]
    for title, text in (
        ("Видение", cycle.vision_long),
        ("Видение на 12 недель", cycle.vision_12),
        ("Выводы", cycle.lessons),
    ):
        if text:
            lines += [f"{title}: {text}", ""]
    average = p.average_percent(cycle, user.pauses, now)
    if average is not None:
        lines += [f"Средний процент: {average}%", ""]
    for g in cycle.goals:
        lines.append(f"Цель: {g.title}{' (удалена)' if g.archived else ''}")
        lines.append(f"  {ui.num(g.start_value)} → {ui.num(g.target_value)} {g.unit}".rstrip())
        lines += [f"  неделя {m.week}: {ui.num(m.value)} {g.unit}".rstrip() for m in g.measurements]
        for t in g.tactics:
            lines.append(f"  Действие: {t.title} ({ui.schedule(t)})")
            if t.completions:
                lines.append("    отметки: " + ", ".join(ui.dm(c.day) for c in t.completions))
        lines.append("")
    reviews = {r.week: r for r in cycle.reviews}
    if cycle.status == DRAFT:
        return lines
    for week in range(1, min(p.week_no(cycle, now), p.WEEKS) + 1):
        lines.append(f"Неделя {week}: {ui.pct(p.week_stat(cycle, week))}")
        if r := reviews.get(week):
            lines += [
                f"  Получилось: {r.went_well}",
                f"  Помешало: {r.obstacles}",
                f"  Изменить: {r.changes}",
            ]
    return [*lines, ""]


def to_text(user: User, cycles: list[Cycle], today: date) -> bytes:
    lines = [f"12-недельный год. Выгрузка от {today:%d.%m.%Y}", ""]
    for cycle in cycles:
        lines += ["=" * 40, *_cycle_text(cycle, user, today)]
    # BOM — чтобы Блокнот и телефоны верно показали кириллицу
    return "\n".join(lines).encode("utf-8-sig")
