"""Экраны бота: функции возвращают (текст, клавиатура)."""

from calendar import Calendar
from datetime import date, timedelta
from html import escape

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup, KeyboardButton, ReplyKeyboardMarkup

from bot import planning as p
from bot.method import GOAL_RULES, PAGES
from bot.models import ACTIVE, DAYS, DRAFT, ONCE, Cycle, Goal, Tactic, User
from bot.service import MAX_GOALS, MAX_TACTICS

MONTH = [
    "Январь",
    "Февраль",
    "Март",
    "Апрель",
    "Май",
    "Июнь",
    "Июль",
    "Август",
    "Сентябрь",
    "Октябрь",
    "Ноябрь",
    "Декабрь",
]
DAY = ["Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс"]
TODAY, WEEK, PROGRESS, GOALS, REVIEW, SETTINGS = MENU = [
    "📋 Сегодня",
    "📅 Неделя",
    "📈 Прогресс",
    "🎯 Цели и действия",
    "📝 Обзор недели",
    "⚙️ Настройки",
]
MENU_KB = ReplyKeyboardMarkup(
    keyboard=[[KeyboardButton(text=t) for t in MENU[i : i + 2]] for i in range(0, 6, 2)], resize_keyboard=True
)


def btn(text: str, data: str) -> InlineKeyboardButton:
    return InlineKeyboardButton(text=text if len(text) <= 60 else text[:59] + "…", callback_data=data)


def kb(*rows) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[list(r) for r in rows if r])


def grid(buttons: list, width: int) -> list[list]:
    return [buttons[i : i + width] for i in range(0, len(buttons), width)]


CANCEL = kb([btn("✖️ Отмена", "cancel")])


def num(x: float) -> str:
    return f"{x:.10g}".replace(".", ",") if abs(x) < 1e10 else f"{x:.0f}"


def dm(d: date) -> str:
    return d.strftime("%d.%m")


def day_date(d: date) -> str:
    return f"{DAY[d.weekday()]}, {dm(d)}"


def week_span(start: date) -> str:
    """С какого по какой день идут недели цикла: «Чт–Ср»."""
    return f"{DAY[start.weekday()]}–{DAY[(start.weekday() + 6) % 7]}"


def calendar_rows(month: date, first: date, last: date) -> list[list]:
    """Сетка месяца: нажать можно только дни от first до last."""
    month = min(max(month, first), last).replace(day=1)
    prev, nxt = month - timedelta(days=1), (month + timedelta(days=31)).replace(day=1)
    blank = btn(" ", "noop")
    rows = [
        [
            btn("◀️", f"cal:{prev:%Y-%m}") if prev >= first else blank,
            btn(f"{MONTH[month.month - 1]} {month.year}", "noop"),
            btn("▶️", f"cal:{nxt:%Y-%m}") if nxt <= last else blank,
        ],
        [btn(name, "noop") for name in DAY],
    ]
    for week in Calendar().monthdatescalendar(month.year, month.month):
        if any(d.month == month.month and first <= d <= last for d in week):
            rows.append(
                [
                    btn(str(d.day), f"start:{d}") if d.month == month.month and first <= d <= last else blank
                    for d in week
                ]
            )
    return rows


def pct(stat: p.Stat) -> str:
    return "нет плана" if stat.percent is None else f"{stat.percent}% ({stat.done} из {stat.planned})"


def bar(percent: int) -> str:
    n = percent // 10
    return "▓" * n + "░" * (10 - n)


def schedule(t: Tactic) -> str:
    if t.kind == ONCE:
        return f"один раз, неделя {t.week}"
    if t.kind == DAYS:
        return "ежедневно" if len(t.days) == 7 else ", ".join(DAY[d] for d in t.days)
    return f"{t.times} р. в неделю"


def metric(g: Goal) -> str:
    return f"{num(p.current_value(g))} → {num(g.target_value)} {escape(g.unit)}".strip()


METHOD_KB = kb([btn("📖 О методике", "method:open:0")])


RULES = btn("🎯 Правила постановки целей", f"method:open:{GOAL_RULES}")


def method_view(page: int):
    page = min(max(page, 0), len(PAGES) - 1)
    title, text = PAGES[page]
    contents = [btn(f"• {name}" if i == page else name, f"method:{i}") for i, (name, _) in enumerate(PAGES)]
    return f"<b>{title}</b>\n\n{text}", kb(*grid(contents, 2))


def snooze_row() -> list:
    return [btn("⏰ Через 30 минут", "snooze:30"), btn("⏰ Через час", "snooze:60")]


def without_snooze(markup: InlineKeyboardMarkup | None) -> InlineKeyboardMarkup | None:
    if markup is None:
        return None
    return kb(*[r for r in markup.inline_keyboard if not (r[0].callback_data or "").startswith("snooze:")])


def day_view(cycle: Cycle, d: date, today: date, header: str = "", snooze: bool = False):
    week = p.week_no(cycle, d)
    if week < 1:
        text = f"Цикл начнётся {day_date(cycle.start)}. Пока можно уточнить цели и действия."
        return text, kb([btn("🎯 Цели и действия", "goals")])
    items = p.day_items(cycle, d)
    title = "Сегодня" if d == today else DAY[d.weekday()]
    lines = [header] if header else []
    lines += [f"<b>{title}, {dm(d)}</b> · неделя {week} из {p.WEEKS}", ""]
    if not items:
        lines.append("На этот день действий нет.")
    rows = []
    for i in items:
        note = ""
        if i.tactic.kind == ONCE:
            note = " <i>(разовое, до конца недели)</i>"
        elif i.tactic.kind != DAYS:
            note = f" <i>({i.week.done} из {i.week.planned} за неделю)</i>"
        lines.append(f"{'✅' if i.done else '▫️'} {escape(i.tactic.title)}{note}")
        data = f"mark:{i.tactic.id}:{d.isoformat()}:{int(not i.done)}"
        rows.append([btn(f"{'✅' if i.done else '▫️'} {i.tactic.title}", data)])
    lines += ["", f"За неделю: {pct(p.week_stat(cycle, week))}"]
    nav = []
    if p.day_index(cycle, d) > 0:
        prev = d - timedelta(days=1)
        nav.append(btn(f"◀️ {DAY[prev.weekday()]}", f"day:{prev.isoformat()}"))
    if d < today and p.day_index(cycle, d) < 6:
        nxt = d + timedelta(days=1)
        nav.append(btn(f"{DAY[nxt.weekday()]} ▶️", f"day:{nxt.isoformat()}"))
    return "\n".join(lines), kb(*rows, nav, snooze_row() if snooze else [])


def week_lines(cycle: Cycle, week: int) -> list[str]:
    lines = []
    for g in cycle.goals:
        stats = [(t, p.tactic_stat(cycle, t, week)) for t in g.tactics]
        stats = [(t, s) for t, s in stats if s.planned]
        if stats:
            lines += ["", f"🎯 <b>{escape(g.title)}</b>"]
            for t, s in stats:
                mark = "✅" if s.done >= s.planned else "▫️"
                lines.append(f"{mark} {escape(t.title)} — {s.done}/{s.planned} <i>({schedule(t)})</i>")
    return lines or ["", "Действий на эту неделю нет."]


def week_view(cycle: Cycle, week: int, last: int, past: bool = False):
    """Неделя цикла; last — последняя неделя, до которой можно листать."""
    prefix = f"pastweek:{cycle.id}" if past else "week"
    days = p.week_days(cycle, week)
    lines = [f"<b>Неделя {week} из {p.WEEKS}</b> · {dm(days[0])}–{dm(days[-1])}"]
    lines += [f"Выполнено: {pct(p.week_stat(cycle, week))}. Ориентир: {p.TARGET_PERCENT}%"]
    lines += week_lines(cycle, week)
    if review := next((r for r in cycle.reviews if r.week == week), None):
        lines += ["", "📝 <b>Обзор</b>"]
        lines += [f"Получилось: {escape(review.went_well)}", f"Помешало: {escape(review.obstacles)}"]
        lines += [f"Изменить: {escape(review.changes)}"]
    nav = []
    if week > 1:
        nav.append(btn(f"◀️ {week - 1}", f"{prefix}:{week - 1}"))
    if week < last:
        nav.append(btn(f"{week + 1} ▶️", f"{prefix}:{week + 1}"))
    return "\n".join(lines), kb(nav, [btn("⬅️ К циклу", f"past:{cycle.id}")] if past else [])


def progress_lines(cycle: Cycle, pauses, today: date) -> list[str]:
    today = p.as_of(cycle, today)
    now = p.week_no(cycle, today)
    lines = []
    for w in range(1, min(now, p.WEEKS) + 1):
        s = p.week_stat(cycle, w)
        if w < now and p.week_paused(cycle, w, pauses):
            lines.append(f"<code>{w:>2}</code> ⏸ пауза")
        elif s.percent is None:
            lines.append(f"<code>{w:>2}</code> нет плана")
        else:
            star = " ✅" if s.percent >= p.TARGET_PERCENT else ""
            tail = " (идёт)" if w == now and cycle.status == ACTIVE else star
            lines.append(f"<code>{w:>2} {bar(s.percent)} {s.percent}%</code>{tail}")
    avg = p.average_percent(cycle, pauses, today)
    if avg is not None:
        lines += ["", f"Среднее за завершённые недели: <b>{avg}%</b>, ориентир {p.TARGET_PERCENT}%"]
    lines += ["", "<b>Цели</b>"]
    for g in cycle.open_goals:
        lines.append(f"🎯 {escape(g.title)}: {metric(g)}, пройдено {p.goal_percent(g)}%")
    return lines


def progress_view(cycle: Cycle, pauses, today: date):
    now = p.week_no(cycle, today)
    if cycle.status != ACTIVE:
        head = f"<b>Прошлый цикл</b>, начат {cycle.start.strftime('%d.%m.%Y')}"
    elif now < 1:
        head = f"<b>Цикл начнётся {dm(cycle.start)}</b>"
    elif now > p.WEEKS:
        head = "<b>Все 12 недель позади</b>"
    else:
        head = f"<b>Идёт неделя {now} из {p.WEEKS}</b>"
    return "\n".join([head, "", *progress_lines(cycle, pauses, today)]), kb(
        [btn("📚 Прошлые циклы", "history")]
    )


def short(text: str, limit: int = 300) -> str:
    return escape(text if len(text) <= limit else text[: limit - 1] + "…")


def history_view(cycles: list[Cycle], pauses, today: date):
    if not cycles:
        return "📚 Завершённых циклов пока нет. Они появятся здесь после первого.", None
    rows = []
    for c in reversed(cycles[-20:]):
        average = p.average_percent(c, pauses, p.as_of(c, today))
        rows.append(
            [
                btn(
                    f"{c.start:%d.%m.%Y} · {'нет данных' if average is None else f'{average}%'}",
                    f"past:{c.id}",
                )
            ]
        )
    return "📚 <b>Прошлые циклы</b>\n\nДата старта и средний процент. Нажмите, чтобы посмотреть.", kb(*rows)


def past_view(cycle: Cycle, pauses, today: date):
    end = min(p.as_of(cycle, today), p.week_days(cycle, p.WEEKS)[-1])
    lines = [f"📚 <b>Цикл {cycle.start:%d.%m.%Y}–{max(end, cycle.start):%d.%m.%Y}</b>"]
    for title, text in (("Видение", cycle.vision_long), ("На 12 недель", cycle.vision_12)):
        if text:
            lines += ["", f"<b>{title}</b>\n<i>{short(text)}</i>"]
    lines += ["", *progress_lines(cycle, pauses, today)]
    if cycle.lessons:
        lines += ["", f"<b>Выводы</b>\n{escape(cycle.lessons)}"]
    return "\n".join(lines), kb(
        [btn("📅 Недели и обзоры", f"pastweek:{cycle.id}:1")], [btn("⬅️ Все циклы", "history")]
    )


def final_view(cycle: Cycle, pauses, today: date):
    lines = ["🏁 <b>13-я неделя: подводим итоги</b>", "", *progress_lines(cycle, pauses, today)]
    if cycle.lessons:
        lines += ["", f"<b>Выводы</b>\n{escape(cycle.lessons)}"]
    rows = []
    if not any(r.week == p.WEEKS for r in cycle.reviews):
        lines += ["", "Обзор 12-й недели ещё не пройден. С него лучше начать: в нём обновляются показатели."]
        rows.append([btn("📝 Обзор 12-й недели", "review")])
    rows.append([btn("✍️ Записать выводы", "lessons")])
    rows.append([btn("🚀 Начать новый цикл", "newcycle")])
    return "\n".join(lines), kb(*rows)


def goals_view(cycle: Cycle, today: date):
    edit = p.edit_point(cycle, today)
    lines = ["🎯 <b>Цели и действия</b>"]
    not_started = cycle.status == DRAFT or p.week_no(cycle, today) < 1
    if not_started:
        start = p.next_start(cycle.start, today)
        lines += ["", f"Старт: {day_date(start)}. Недели идут {week_span(start)}."]
    if cycle.vision_12:
        vision = cycle.vision_12
        lines += ["", f"<i>{escape(vision[:300])}{'…' if len(vision) > 300 else ''}</i>"]
    rows = []
    for g in cycle.open_goals:
        lines += ["", f"<b>{escape(g.title)}</b>: {metric(g)}"]
        tactics = p.editable(g, edit)
        lines += [f"• {escape(t.title)} <i>({schedule(t)})</i>" for t in tactics]
        if count := p.scheduled(g, edit):
            lines.append(f"• <i>и задачи по датам из файла: {count}</i>")
        elif not tactics:
            lines.append("⚠️ Пока нет действий")
        rows.append([btn(f"🎯 {g.title}", f"goal:{g.id}")])
    if len(cycle.open_goals) < MAX_GOALS:
        rows.append([btn("➕ Добавить цель", "goaladd")])
    if not_started and (cycle.status == DRAFT or not p.has_dates(cycle)):
        rows.append([btn("📅 Изменить дату старта", "startask")])
    if cycle.status == DRAFT:
        lines += [
            "",
            "Чтобы изменить цель или добавить действия, нажмите на неё. Когда всё готово, запускайте.",
        ]
        rows.append([btn(f"🚀 Запустить цикл с {dm(start)}", "launch")])
    elif edit.week <= p.WEEKS and p.week_no(cycle, today) >= 1:
        lines += ["", f"Изменения действуют с недели {edit.week}, прошлые проценты не меняются."]
    return "\n".join(lines), kb(*rows)


def goal_view(cycle: Cycle, g: Goal, today: date):
    tactics = p.editable(g, p.edit_point(cycle, today))
    lines = [
        f"🎯 <b>{escape(g.title)}</b>",
        f"Было {num(g.start_value)}, сейчас и цель: {metric(g)}, пройдено {p.goal_percent(g)}%",
        "",
    ]
    lines += [f"• {escape(t.title)} <i>({schedule(t)})</i>" for t in tactics] or ["Действий пока нет."]
    if count := p.scheduled(g, p.edit_point(cycle, today)):
        lines += ["", f"Ещё задач по датам: {count}. Их меняют в таблице: /import"]
    rows = [[btn(f"✏️ {t.title}", f"tac:{t.id}")] for t in tactics]
    if len(tactics) < MAX_TACTICS:
        rows.append([btn("➕ Добавить действие", f"tacadd:{g.id}")])
    if cycle.status == ACTIVE and p.week_no(cycle, today) >= 1:
        rows.append([btn("📊 Обновить текущее значение", f"value:{g.id}")])
    rows.append([btn("Название", f"goalname:{g.id}"), btn("Показатель", f"goalmetric:{g.id}")])
    rows.append([btn("🗑 Удалить цель", f"goaldel:{g.id}"), btn("⬅️ К целям", "goals")])
    return "\n".join(lines), kb(*rows)


def tactic_view(g: Goal, t: Tactic):
    text = f"<b>{escape(t.title)}</b>\n{schedule(t)}\n\nЦель: {escape(g.title)}"
    return text, kb(
        [btn("Название", f"tacname:{t.id}"), btn("Расписание", f"tacplan:{t.id}")],
        [btn("🗑 Удалить", f"tacdel:{t.id}"), btn("⬅️ Назад", f"goal:{g.id}")],
    )


def settings_view(user: User, cycle: Cycle | None):
    text = (
        "⚙️ <b>Настройки</b>\n\n"
        f"Часовой пояс: {escape(user.tz or 'не выбран')}\n"
        f"План на день: {user.morning_at:%H:%M}\n"
        f"Вечернее напоминание: {user.evening_at:%H:%M}\n"
        f"Обзор в последний день недели: {user.review_at:%H:%M}\n"
        f"Напоминания: {'⏸ на паузе' if user.paused else 'включены'}\n"
        f"Поддержка: {'включена' if user.support else 'выключена'}\n\n"
        "Поддержка — это ваше видение в первый день недели и короткие фразы по ситуации.\n"
        "Пауза отключает сообщения бота, но не сдвигает 12 недель. "
        "Неделя, целиком прошедшая на паузе, не входит в средний процент."
    )
    rows = [
        [btn("Утро", "time:morning"), btn("Вечер", "time:evening"), btn("Обзор", "time:review")],
        [btn("🌍 Часовой пояс", "tzask")],
        [btn("▶️ Снять с паузы", "resume") if user.paused else btn("⏸ Пауза", "pause")],
    ]
    rows.append([btn("💬 Выключить поддержку" if user.support else "💬 Включить поддержку", "support")])
    if cycle and cycle.status == ACTIVE:
        rows.append([btn("🌅 Видение", "vision"), btn("🏁 Завершить цикл", "finish")])
    rows.append([btn("📥 Загрузить план из файла", "import")])
    rows.append([btn("📦 Выгрузить мои данные", "export")])
    rows.append([btn("🗑 Удалить все мои данные", "wipe")])
    return text, kb(*rows)


def kind_kb():
    return kb(
        [btn("По дням недели", "kind:days")],
        [btn("Несколько раз в неделю, в любые дни", "kind:weekly")],
        [btn("Один раз", "kind:once")],
        [btn("✖️ Отмена", "cancel")],
    )


def days_kb(selected: list[int]):
    days = [btn(f"{'✅ ' if d in selected else ''}{name}", f"kday:{d}") for d, name in enumerate(DAY)]
    return kb(
        days[:4],
        days[4:],
        [btn("Каждый день", "kset:0123456"), btn("Будни", "kset:01234")],
        [btn("✖️ Отмена", "cancel"), btn("Готово", "kdone")],
    )


def times_kb():
    return kb(*grid([btn(str(n), f"ktimes:{n}") for n in range(1, 8)], 4), [btn("✖️ Отмена", "cancel")])


def weeks_kb(first: int):
    return kb(
        *grid([btn(str(w), f"kweek:{w}") for w in range(first, p.WEEKS + 1)], 4), [btn("✖️ Отмена", "cancel")]
    )
