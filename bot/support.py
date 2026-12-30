"""Поддержка: видение раз в неделю и короткие фразы по ситуации. Отключается в настройках."""

from datetime import date, timedelta
from html import escape

from bot import planning as p
from bot.models import Cycle, User
from bot.ui import num

VISION_LIMIT = 500
GAP_DAYS = 3  # столько дней подряд без отметок считаем перерывом


def weeks_word(n: int) -> str:
    if n % 10 == 1 and n % 100 != 11:
        return "неделя"
    return "недели" if 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14 else "недель"


def morning_note(user: User, cycle: Cycle, today: date) -> str:
    """В первый день недели: видение, а в начале седьмой ещё и путь, пройденный за полцикла."""
    if not user.support or p.day_index(cycle, today) != 0:
        return ""
    week = p.week_no(cycle, today)
    parts = []
    if week == p.WEEKS // 2 + 1:
        lines = [
            f"• {escape(g.title)}: {num(g.start_value)} → {num(p.current_value(g))} {escape(g.unit)}".rstrip()
            + f", пройдено {p.goal_percent(g)}%"
            for g in cycle.open_goals
        ]
        parts.append("⛰ <b>Половина пути позади.</b> Вот что уже изменилось:\n" + "\n".join(lines))
    # Чередуем: нечётные недели — ради чего всё, чётные — что хотим изменить за цикл
    title, vision = (
        ("Ради чего всё это", cycle.vision_long)
        if week % 2
        else ("К чему идём за 12 недель", cycle.vision_12)
    )
    if vision:
        text = vision if len(vision) <= VISION_LIMIT else vision[: VISION_LIMIT - 1] + "…"
        parts.append(f"🌅 <b>{title}</b>\n<i>{escape(text)}</i>")
    return "\n\n".join(parts)


def review_note(user: User, cycle: Cycle, week: int) -> str:
    """Фраза в конце обзора: по проценту этой недели и предыдущих."""
    if not user.support:
        return ""
    # Недели на паузе и без плана пропускаем: серию они не прерывают
    history = [
        s
        for w in range(1, week + 1)
        if not p.week_paused(cycle, w, user.pauses) and (s := p.week_stat(cycle, w)).planned
    ]
    current = p.week_stat(cycle, week).percent
    if current is None:
        return ""
    streak = 0
    for s in reversed(history):
        if s.percent < p.TARGET_PERCENT:
            break
        streak += 1
    if streak >= 2:
        return f"🔥 {streak} {weeks_word(streak)} подряд на уровне {p.TARGET_PERCENT}% и выше. Так и достигаются цели."
    if streak == 1:
        return "💪 Вы сделали то, что обещали себе. Повторите это на следующей неделе."
    if len(history) > 1 and current - history[-2].percent >= 10:
        return f"📈 Было {history[-2].percent}%, стало {current}%. Вы движетесь в верную сторону."
    if current < 60:
        return "🌱 Одна неделя цикл не решает. Выберите одно действие, которое точно сделаете завтра."
    return "👣 До ориентира недалеко. Подумайте, какое одно действие проще всего не пропустить."


def comeback_note(user: User, cycle: Cycle, today: date) -> str:
    """Фраза на первую отметку после перерыва. Вызывать до сохранения отметки."""
    if not user.support or not cycle.start <= today:
        return ""
    marks = [c.day for t in cycle.tactics for c in t.completions]
    if today in marks:
        return ""
    first = max(marks) + timedelta(days=1) if marks else cycle.start
    gap = [first + timedelta(days=i) for i in range((today - first).days)]
    # Перерыв — это пропущенный план, а не просто свободные дни
    missed = any(i.urgent and not i.done for d in gap for i in p.day_items(cycle, d))
    if len(gap) < GAP_DAYS or not missed:
        return ""
    return "🤝 Вы вернулись, и это главное. Навёрстывать всё не нужно: продолжайте с сегодняшнего дня."
