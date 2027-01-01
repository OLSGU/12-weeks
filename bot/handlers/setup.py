"""Запуск цикла: пояс → дата → видение → перенос целей → цели и действия → старт."""

from datetime import date, timedelta

from aiogram import F, Router
from aiogram.filters import StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from bot import planning as p
from bot import service, ui
from bot.clock import today
from bot.handlers.common import LONG_TEXT, Ask, read_text, say, show, stale
from bot.models import ACTIVE, DRAFT, FINISHED
from bot.parsing import ZONES, parse_date, parse_tz

router = Router()
KEEP = ui.btn("Оставить прежнее", "keep")


async def ask_tz(event, state: FSMContext):
    await state.set_state(Ask.tz)
    buttons = [ui.btn(name, f"tz:{zone}") for name, zone in ZONES.items()]
    text = "🌍 Выберите часовой пояс или пришлите его текстом, например <code>UTC+3</code> или <code>Asia/Almaty</code>."
    await say(event, text, ui.kb(*ui.grid(buttons, 3)))


MAX_START = timedelta(days=90)


def start_view(cycle, now: date, month: date):
    tomorrow = now + timedelta(days=1)
    quick = [
        ui.btn(f"{name}, {ui.day_date(d)}", f"start:{d}")
        for name, d in (("Сегодня", now), ("Завтра", tomorrow))
    ]
    text = (
        "📅 <b>Когда начинаем?</b>\n\nПодойдёт любой день. С него будет начинаться и каждая неделя цикла: "
        "например, при старте в четверг недели идут с четверга по среду, а обзор — по средам.\n\n"
        "Выберите день в календаре или пришлите дату текстом: <code>ДД.ММ</code>."
    )
    cancel = [ui.btn("✖️ Отмена", "cancel")] if cycle.start else []
    return text, ui.kb(quick, *ui.calendar_rows(month, now, now + MAX_START), cancel)


async def ask_start(event, state: FSMContext, cycle, now: date):
    await state.set_state(Ask.start)
    await say(event, *start_view(cycle, now, now))


@router.callback_query(F.data == "noop")
async def noop(call: CallbackQuery):
    """Подписи и пустые клетки календаря."""


@router.callback_query(Ask.start, F.data.startswith("cal:"))
async def calendar_page(call: CallbackQuery, s, user):
    cycle = await service.get_cycle(s, user.id, DRAFT, ACTIVE)
    if cycle is None:
        await stale(call)
        return
    await show(call, start_view(cycle, today(user), date.fromisoformat(call.data[4:] + "-01")))


async def ask_vision(event, state: FSMContext, long: bool, current: str | None):
    await state.set_state(Ask.vision_long if long else Ask.vision_12)
    if long:
        text = (
            "🌅 <b>Долгосрочное видение</b>\n\nКакой вы хотите видеть свою жизнь через 3–5 лет? "
            "Опишите в нескольких предложениях: ради этого всё и затевается."
        )
    else:
        text = "🔭 <b>Видение на 12 недель</b>\n\nЧто должно измениться к концу цикла, чтобы вы сказали: «Это было не зря»?"
    if current:
        text += f"\n\nСейчас записано:\n<i>{ui.escape(current)}</i>"
    await say(event, text, ui.kb([KEEP] if current else []))


async def next_step(event, state: FSMContext, s, user):
    """Продолжить настройку с первого незаполненного шага."""
    await state.clear()
    if user.tz is None:
        await ask_tz(event, state)
        return
    cycle = await service.get_cycle(s, user.id, DRAFT)
    if cycle is None:
        return
    now = today(user)
    old = await service.get_cycle(s, user.id, FINISHED)
    if cycle.start is None:
        await ask_start(event, state, cycle, now)
    elif cycle.vision_long is None:
        await ask_vision(event, state, True, old and old.vision_long)
    elif cycle.vision_12 is None:
        await ask_vision(event, state, False, old and old.vision_12)
    elif not cycle.carry_done and service.carry_candidates(old):
        await state.update_data(carry=[])
        await say(event, *carry_view(old, []))
    elif not cycle.goals:
        await ask_goal(event, state, first=True)
    else:
        await say(event, *ui.goals_view(cycle, now))


async def ask_goal(event, state: FSMContext, first=False):
    await state.set_state(Ask.goal_title)
    text = "🎯 Напишите название цели, например «Похудеть к лету» или «Запустить сайт»."
    if first:
        text = (
            f"Теперь цели. Их может быть от 1 до {service.MAX_GOALS}: меньше целей — больше шансов дойти.\n\n"
            + text
        )
    await say(event, text, ui.kb([ui.RULES], [] if first else [ui.btn("✖️ Отмена", "cancel")]))


def carry_view(old, selected: list[int]):
    rows = [
        [ui.btn(f"{'✅' if g.id in selected else '▫️'} {g.title} ({p.goal_percent(g)}%)", f"carry:{g.id}")]
        for g in service.carry_candidates(old)
    ]
    text = (
        "🔁 В прошлом цикле остались незавершённые цели. Отметьте, какие перенести: "
        "вместе с ними перейдут повторяющиеся действия, а отсчёт начнётся с текущего значения."
    )
    return text, ui.kb(*rows, [ui.btn("Дальше", "carrydone")])


@router.callback_query(F.data == "continue")
async def continue_(call: CallbackQuery, state: FSMContext, s, user):
    await next_step(call, state, s, user)


@router.callback_query(F.data == "newcycle")
async def new_cycle(call: CallbackQuery, state: FSMContext, s, user):
    cycle = await service.get_cycle(s, user.id)
    if cycle:
        if p.week_no(cycle, today(user)) <= p.WEEKS:
            await say(call, "Текущий цикл ещё идёт. Завершить его досрочно можно в настройках.")
            return
        service.finish(cycle, today(user))
        await s.flush()
    await service.start_draft(s, user.id)
    await next_step(call, state, s, user)


async def save_tz(event, state, s, user, zone: str):
    user.tz = zone
    await state.clear()
    await say(event, f"Часовой пояс: {zone}")
    if await service.get_cycle(s, user.id, DRAFT):
        await next_step(event, state, s, user)


@router.callback_query(F.data.startswith("tz:"))
async def tz_button(call: CallbackQuery, state: FSMContext, s, user):
    if zone := parse_tz(call.data[3:]):
        await save_tz(call, state, s, user, zone)


@router.message(Ask.tz)
async def tz_text(message: Message, state: FSMContext, s, user):
    if zone := parse_tz(message.text or ""):
        await save_tz(message, state, s, user, zone)
    else:
        await message.answer(
            "Не нашёл такой пояс. Пример: <code>UTC+3</code> или <code>Europe/Moscow</code>."
        )


async def save_start(event, state, s, user, day: date | None):
    now = today(user)
    cycle = await service.get_cycle(s, user.id, DRAFT, ACTIVE)
    if not start_editable(cycle, now):
        await state.clear()
        await stale(event)
    elif day is None or not now <= day <= now + MAX_START:
        await say(
            event, f"Нужна дата в ближайшие 90 дней, например <code>{ui.dm(now + timedelta(days=1))}</code>"
        )
    else:
        service.set_start(cycle, day)
        await s.flush()
        await show(event, (f"📅 Старт: {ui.day_date(day)}. Недели идут {ui.week_span(day)}.", None))
        if cycle.status == DRAFT:
            await next_step(event, state, s, user)
        else:
            await state.clear()
            await say(event, *ui.goals_view(cycle, now))


def start_editable(cycle, now: date) -> bool:
    """Дату можно менять, пока цикл не начался и план не привязан к датам из файла."""
    if cycle is None:
        return False
    return cycle.status == DRAFT or (p.week_no(cycle, now) < 1 and not p.has_dates(cycle))


@router.callback_query(F.data == "startask")
async def start_ask(call: CallbackQuery, state: FSMContext, s, user):
    cycle = await service.get_cycle(s, user.id, DRAFT, ACTIVE)
    if start_editable(cycle, today(user)):
        await ask_start(call, state, cycle, today(user))
    else:
        await say(call, "Дату старта изменить нельзя: цикл уже идёт или его даты заданы в загруженном файле.")


@router.callback_query(Ask.start, F.data.startswith("start:"))
async def start_button(call: CallbackQuery, state: FSMContext, s, user):
    await save_start(call, state, s, user, date.fromisoformat(call.data[6:]))


@router.message(Ask.start)
async def start_text(message: Message, state: FSMContext, s, user):
    await save_start(message, state, s, user, parse_date(message.text or "", today(user)))


@router.callback_query(F.data == "vision")
async def vision(call: CallbackQuery, state: FSMContext, s, user):
    if cycle := await service.get_cycle(s, user.id):
        await ask_vision(call, state, True, cycle.vision_long)


async def save_vision(event, state: FSMContext, s, user, text: str | None):
    """text=None — оставить прежнее видение (этого цикла или прошлого)."""
    cycle = await service.get_cycle(s, user.id, DRAFT, ACTIVE)
    if cycle is None:
        await stale(event)
        return
    field = "vision_long" if await state.get_state() == Ask.vision_long.state else "vision_12"
    if text is None:
        source = cycle if cycle.status == ACTIVE else await service.get_cycle(s, user.id, FINISHED)
        text = source and getattr(source, field)
        if not text:
            await stale(event)
            return
    setattr(cycle, field, text)
    if cycle.status == DRAFT:
        await next_step(event, state, s, user)
    elif field == "vision_long":
        await ask_vision(event, state, False, cycle.vision_12)
    else:
        await state.clear()
        await say(event, "Видение сохранено.")


@router.callback_query(StateFilter(Ask.vision_long, Ask.vision_12), F.data == "keep")
async def vision_keep(call: CallbackQuery, state: FSMContext, s, user):
    await save_vision(call, state, s, user, None)


@router.message(StateFilter(Ask.vision_long, Ask.vision_12))
async def vision_text(message: Message, state: FSMContext, s, user):
    if text := await read_text(message, LONG_TEXT):
        await save_vision(message, state, s, user, text)


@router.callback_query(F.data.startswith("carry"))
async def carry(call: CallbackQuery, state: FSMContext, s, user):
    cycle = await service.get_cycle(s, user.id, DRAFT)
    old = await service.get_cycle(s, user.id, FINISHED)
    if cycle is None or old is None or cycle.carry_done or cycle.start is None:
        await stale(call)
        return
    selected = (await state.get_data()).get("carry", [])
    if call.data == "carrydone":
        service.carry_goals(old, cycle, selected)
        cycle.carry_done = True
        await s.flush()
        await next_step(call, state, s, user)
        return
    goal_id = int(call.data.split(":")[1])
    selected = [x for x in selected if x != goal_id] if goal_id in selected else [*selected, goal_id]
    await state.update_data(carry=selected)
    await show(call, carry_view(old, selected))


@router.callback_query(F.data == "launch")
async def launch(call: CallbackQuery, state: FSMContext, s, user):
    cycle = await service.get_cycle(s, user.id, DRAFT)
    if cycle is None or cycle.start is None:
        await stale(call)
        return
    empty = [g for g in cycle.goals if not g.tactics]
    if not cycle.goals or empty:
        name = f"«{ui.escape(empty[0].title)}»" if empty else "цикла"
        await say(call, f"Для {name} пока нет плана: добавьте цель и хотя бы одно действие к ней.")
        return
    service.activate(cycle, today(user))
    await state.clear()
    text = (
        f"🚀 Цикл запущен! Старт {ui.day_date(cycle.start)}, финиш {ui.day_date(cycle.start + timedelta(days=83))}.\n\n"
        f"План на день буду присылать в {user.morning_at:%H:%M}, вечернее напоминание — в {user.evening_at:%H:%M}, "
        f"обзор недели — в её последний день ({ui.DAY[(cycle.start.weekday() + 6) % 7]}) в {user.review_at:%H:%M}. Время меняется в настройках. Подробнее: /help"
    )
    await say(call, text, ui.MENU_KB)
