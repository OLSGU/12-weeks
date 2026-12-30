from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message, ReplyKeyboardRemove

from bot import service, ui
from bot.clock import local_now, today
from bot.handlers.common import Ask, active_cycle, say, show
from bot.handlers.setup import ask_tz
from bot.parsing import parse_time

router = Router()
TIMES = {"morning": "плана на день", "evening": "вечернего напоминания", "review": "обзора недели"}


async def refresh(event, s, user):
    await show(event, ui.settings_view(user, await service.get_cycle(s, user.id)))


@router.callback_query(F.data == "tzask")
async def tz(call: CallbackQuery, state: FSMContext):
    await ask_tz(call, state)


@router.callback_query(F.data.startswith("time:"))
async def time_ask(call: CallbackQuery, state: FSMContext):
    name = call.data[5:]
    if name in TIMES:
        await state.set_state(Ask.time)
        await state.set_data({"time": name})
        await say(call, f"Время {TIMES[name]}? Например, <code>8:30</code>", ui.CANCEL)


@router.message(Ask.time)
async def time_text(message: Message, state: FSMContext, s, user):
    value = parse_time(message.text or "")
    if value is None:
        await message.answer("Не разобрал. Пример: <code>8:30</code>")
        return
    name = (await state.get_data())["time"]
    setattr(user, f"{name}_at", value)
    now = local_now(user)
    if value <= now.time():  # на сегодня время уже прошло: начнём с завтрашнего дня
        setattr(user, f"last_{name}", now.date())
    await state.clear()
    await refresh(message, s, user)


@router.callback_query(F.data.in_({"pause", "resume"}))
async def pause(call: CallbackQuery, s, user):
    (service.pause if call.data == "pause" else service.resume)(user, today(user))
    await s.flush()
    await refresh(call, s, user)


@router.callback_query(F.data == "support")
async def support(call: CallbackQuery, s, user):
    user.support = not user.support
    await refresh(call, s, user)


@router.callback_query(F.data == "finish")
async def finish(call: CallbackQuery, s, user):
    if await active_cycle(call, s, user):
        row = [ui.btn("Завершить", "finish2"), ui.btn("Нет", "settings")]
        await show(call, ("Завершить цикл сейчас? Вернуться к нему будет нельзя.", ui.kb(row)))


@router.callback_query(F.data == "finish2")
async def finish_yes(call: CallbackQuery, state: FSMContext, s, user):
    if cycle := await active_cycle(call, s, user):
        await state.clear()
        service.finish(cycle, today(user))
        await show(call, ("Цикл завершён.", ui.kb([ui.btn("🚀 Начать новый цикл", "newcycle")])))


@router.callback_query(F.data == "wipe")
async def wipe(call: CallbackQuery):
    row = [ui.btn("Удалить навсегда", "wipe2"), ui.btn("Нет", "settings")]
    await show(
        call, ("Удалить все циклы, цели, отметки и настройки? Восстановить их не получится.", ui.kb(row))
    )


@router.callback_query(F.data == "wipe2")
async def wipe_yes(call: CallbackQuery, state: FSMContext, s, user):
    await service.delete_user(s, user.id)
    await state.clear()
    await show(call, ("Готово.", None))
    await say(call, "Все ваши данные удалены. Начать заново: /start", ReplyKeyboardRemove())
