from datetime import timedelta

from aiogram import F, Router
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.types import BufferedInputFile, CallbackQuery, Message

from bot import export, service, ui
from bot import planning as p
from bot.clock import local_now, today
from bot.handlers.common import active_cycle, say, show, stale
from bot.models import FINISHED

router = Router()
SNOOZE = {"30": "через 30 минут", "60": "через час"}


@router.message(Command("history"))
@router.callback_query(F.data == "history")
async def history(event, state: FSMContext, s, user):
    await state.clear()
    cycles = await service.get_cycles(s, user.id, FINISHED)
    await show(event, ui.history_view(cycles, user.pauses, today(user)))


async def past_cycle(call: CallbackQuery, s, user, cycle_id: int):
    cycles = await service.get_cycles(s, user.id, FINISHED)
    cycle = next((c for c in cycles if c.id == cycle_id), None)
    if cycle is None:
        await stale(call)
    return cycle


@router.callback_query(F.data.startswith("past:"))
async def past(call: CallbackQuery, s, user):
    if cycle := await past_cycle(call, s, user, int(call.data[5:])):
        await show(call, ui.past_view(cycle, user.pauses, today(user)))


@router.callback_query(F.data.startswith("pastweek:"))
async def past_week(call: CallbackQuery, s, user):
    _, cycle_id, week = call.data.split(":")
    if cycle := await past_cycle(call, s, user, int(cycle_id)):
        last = p.last_week(cycle, today(user))
        await show(call, ui.week_view(cycle, min(max(int(week), 1), last), last, past=True))


@router.callback_query(F.data == "export")
async def export_(call: CallbackQuery, s, user):
    cycles = await service.get_cycles(s, user.id)
    now = today(user)
    name = f"12-weeks-{now}"
    files = [(f"{name}.txt", export.to_text(user, cycles, now), "Ваши данные: этот файл удобно читать.")]
    files.append(
        (f"{name}.json", export.to_json(user, cycles), "А этот — полный, для переноса в другие программы.")
    )
    for filename, content, caption in files:
        await call.bot.send_document(user.id, BufferedInputFile(content, filename), caption=caption)


@router.callback_query(F.data.startswith("snooze:"))
async def snooze(call: CallbackQuery, s, user):
    minutes = call.data[7:]
    if minutes not in SNOOZE or not await active_cycle(call, s, user):
        return
    now = local_now(user)
    until = now + timedelta(minutes=int(minutes))
    if until.date() != now.date():
        await say(
            call, "Это будет уже завтра. Сегодняшнее можно отметить и потом: «Сегодня» → стрелка назад."
        )
        return
    user.snooze_until = until
    if isinstance(call.message, Message):
        # Убираем только кнопки отсрочки, список действий остаётся
        try:
            await call.message.edit_reply_markup(reply_markup=ui.without_snooze(call.message.reply_markup))
        except TelegramBadRequest:
            pass
    await say(call, f"⏰ Напомню в {until:%H:%M}, если что-то останется неотмеченным.")
