from aiogram.exceptions import TelegramBadRequest
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, Message

from bot import planning as p
from bot import service, ui
from bot.clock import today
from bot.models import ACTIVE, DRAFT, Cycle

TITLE, REVIEW_TEXT, LONG_TEXT = 80, 400, 1000


class Ask(StatesGroup):
    tz = State()
    start = State()
    vision_long = State()
    vision_12 = State()
    goal_title = State()
    goal_metric = State()
    goal_rename = State()
    goal_remetric = State()
    tac_title = State()
    tac_plan = State()
    tac_rename = State()
    value = State()
    lessons = State()
    time = State()
    rev_well = State()
    rev_obstacles = State()
    rev_changes = State()
    rev_value = State()


async def say(event: Message | CallbackQuery, text: str, markup=None) -> None:
    """Новое сообщение в чат."""
    if isinstance(event, Message):
        await event.answer(text, reply_markup=markup)
    else:
        await event.bot.send_message(event.from_user.id, text, reply_markup=markup)


async def show(event: Message | CallbackQuery, view) -> None:
    """Обновить экран: на нажатие кнопки правим сообщение, на текст отвечаем новым."""
    text, markup = view
    if isinstance(event, CallbackQuery) and isinstance(event.message, Message):
        try:
            await event.message.edit_text(text, reply_markup=markup)
            return
        except TelegramBadRequest as e:
            if "not modified" in e.message:
                return
    await say(event, text, markup)


async def read_text(message: Message, limit: int) -> str | None:
    text = (message.text or "").strip()
    if not text:
        await message.answer("Пришлите, пожалуйста, текст.")
    elif len(text) > limit:
        await message.answer(
            f"Слишком длинно: {len(text)} символов, а помещается {limit}. Сократите, пожалуйста."
        )
    else:
        return text
    return None


async def stale(event) -> None:
    await say(event, "Эта кнопка устарела. Откройте нужный раздел заново через меню.")


async def no_cycle(event) -> None:
    await say(event, "Сейчас нет активного цикла.", ui.kb([ui.btn("🚀 Начать новый цикл", "newcycle")]))


async def active_cycle(event, s, user) -> Cycle | None:
    if cycle := await service.get_cycle(s, user.id):
        return cycle
    if await service.get_cycle(s, user.id, DRAFT):
        markup = ui.kb([ui.btn("Продолжить настройку", "continue")])
        await say(event, "Цикл ещё не запущен: сначала закончим настройку.", markup)
    else:
        await no_cycle(event)
    return None


async def plan_cycle(event, s, user) -> Cycle | None:
    """Цикл, план которого ещё можно менять: черновик или активный."""
    cycle = await service.get_cycle(s, user.id, DRAFT, ACTIVE)
    if cycle is None:
        await no_cycle(event)
    elif cycle.start is None:
        await say(event, "Сначала выберите дату старта.", ui.kb([ui.btn("Продолжить", "continue")]))
    elif cycle.status == ACTIVE and p.edit_point(cycle, today(user)).week > p.WEEKS:
        await say(
            event, "12 недель пройдены, план этого цикла больше не меняется. Итоги — в разделе «Сегодня»."
        )
    else:
        return cycle
    return None


def find_goal(cycle: Cycle, goal_id):
    return next((g for g in cycle.open_goals if g.id == goal_id), None)


def find_tactic(cycle: Cycle, tactic_id, user):
    edit = p.edit_point(cycle, today(user))
    for g in cycle.open_goals:
        for t in p.editable(g, edit):
            if t.id == tactic_id:
                return g, t
    return None, None
