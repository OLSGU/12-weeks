from datetime import date

from aiogram import F, Router
from aiogram.filters import Command, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from bot import planning as p
from bot import service, support, ui
from bot.clock import local_now, today
from bot.handlers.common import active_cycle, plan_cycle, say, show, stale
from bot.handlers.review import open_review
from bot.handlers.setup import next_step
from bot.models import ACTIVE, DRAFT, FINISHED

router = Router()
fallback = Router()

HELP = (
    "<b>Как это работает</b>\n\n"
    "12 недель — это ваш «год». Вы выбираете 1–3 цели и конкретные действия к ним, "
    "каждый день отмечаете сделанное, а в последний день недели смотрите процент выполнения. "
    f"Ориентир — {p.TARGET_PERCENT}%: при таком исполнении плана цели обычно достижимы.\n\n"
    "📋 Сегодня — действия на день. Стрелками можно вернуться и отметить прошлые дни этой недели.\n"
    "📅 Неделя — план и выполнение по неделям.\n"
    "📈 Прогресс — проценты и движение к целям.\n"
    "🎯 Цели и действия — изменить план.\n"
    "📝 Обзор недели — подвести итоги, с последнего дня недели.\n"
    "📥 /import — загрузить готовый план из таблицы.\n"
    "📚 /history — прошлые циклы, обзоры и выводы.\n"
    "⚙️ Настройки — время сообщений, пауза, выгрузка и удаление данных.\n\n"
    "Неделя начинается в тот день, на который выпал старт цикла: начали в четверг — "
    "значит, недели идут с четверга по среду.\n\n"
    "/cancel прерывает любой ввод."
)


@router.message(CommandStart())
async def start(message: Message, state: FSMContext, s, user):
    await state.clear()
    if await service.get_cycle(s, user.id):
        await message.answer("С возвращением! Меню внизу экрана.", reply_markup=ui.MENU_KB)
        return
    if user.tz is None:
        await message.answer(
            "👋 Это бот «12-недельный год».\n\nВместо планов на год — короткий цикл в 12 недель: "
            "видение, 1–3 цели, конкретные действия и честная оценка каждую неделю.\n\n"
            "Настройка займёт минут десять. Её можно прервать и продолжить командой /start.",
            reply_markup=ui.METHOD_KB,
        )
    await service.start_draft(s, user.id)
    await next_step(message, state, s, user)


@router.message(Command("help"))
async def help_(message: Message):
    await message.answer(HELP, reply_markup=ui.METHOD_KB)


# Незаконченный ввод не сбрасываем: справку удобно читать прямо во время настройки
@router.message(Command("method"))
async def method(message: Message):
    await show(message, ui.method_view(0))


@router.callback_query(F.data.startswith("method:"))
async def method_page(call: CallbackQuery):
    _, *new, page = call.data.split(":")
    # Из приветствия и подсказок открываем новым сообщением, чтобы их не затирать
    await (say(call, *ui.method_view(int(page))) if new else show(call, ui.method_view(int(page))))


@router.message(Command("cancel"))
@router.callback_query(F.data == "cancel")
async def cancel(event, state: FSMContext, s, user):
    await state.clear()
    cycle = await service.get_cycle(s, user.id, DRAFT, ACTIVE)
    if cycle and cycle.status == DRAFT:
        if cycle.goals:
            await show(event, ui.goals_view(cycle, today(user)))
        else:
            await say(event, "Хорошо, прервёмся. Продолжить настройку: /start")
    else:
        await show(event, ("Отменено.", None))


async def send_day(event, s, user, day: date | None = None):
    if not (cycle := await active_cycle(event, s, user)):
        return
    now = today(user)
    if p.week_no(cycle, now) > p.WEEKS:
        await show(event, ui.final_view(cycle, user.pauses, now))
        return
    if day is None or day > now or p.week_no(cycle, day) != p.week_no(cycle, now):
        day = now
    snooze = day == now and local_now(user).time() >= user.evening_at and p.has_urgent(cycle, now)
    await show(event, ui.day_view(cycle, day, now, snooze=snooze))


@router.message(Command("today"))
@router.message(F.text == ui.TODAY)
async def today_(message: Message, state: FSMContext, s, user):
    await state.clear()
    await send_day(message, s, user)


@router.callback_query(F.data.startswith("day:"))
async def day(call: CallbackQuery, s, user):
    await send_day(call, s, user, date.fromisoformat(call.data[4:]))


@router.callback_query(F.data.startswith("mark:"))
async def mark(call: CallbackQuery, s, user):
    _, tactic_id, day_, done = call.data.split(":")
    if not (cycle := await active_cycle(call, s, user)):
        return
    day_ = date.fromisoformat(day_)
    note = support.comeback_note(user, cycle, today(user)) if done == "1" else ""
    if not service.set_mark(cycle, int(tactic_id), day_, done == "1", today(user)):
        await say(call, "Отметить это уже нельзя: неделя закрыта или план изменился. Вот актуальный список.")
        note = ""
    await s.flush()
    await send_day(call, s, user, day_)
    if note:
        await say(call, note)


@router.message(F.text == ui.WEEK)
async def week_menu(message: Message, state: FSMContext, s, user):
    await state.clear()
    if cycle := await active_cycle(message, s, user):
        week = min(max(p.week_no(cycle, today(user)), 1), p.WEEKS)
        await show(message, ui.week_view(cycle, week, p.WEEKS))


@router.callback_query(F.data.startswith("week:"))
async def week_nav(call: CallbackQuery, s, user):
    if cycle := await active_cycle(call, s, user):
        await show(call, ui.week_view(cycle, min(max(int(call.data[5:]), 1), p.WEEKS), p.WEEKS))


@router.message(F.text == ui.PROGRESS)
async def progress(message: Message, state: FSMContext, s, user):
    await state.clear()
    cycle = await service.get_cycle(s, user.id) or await service.get_cycle(s, user.id, FINISHED)
    if cycle:
        await show(message, ui.progress_view(cycle, user.pauses, today(user)))
    else:
        await active_cycle(message, s, user)


@router.message(F.text == ui.GOALS)
@router.callback_query(F.data == "goals")
async def goals(event, state: FSMContext, s, user):
    await state.clear()
    if cycle := await plan_cycle(event, s, user):
        await show(event, ui.goals_view(cycle, today(user)))


@router.message(F.text == ui.REVIEW)
@router.callback_query(F.data == "review")
async def review(event, state: FSMContext, s, user):
    await state.clear()
    if cycle := await active_cycle(event, s, user):
        await open_review(event, state, cycle, user)


@router.message(Command("settings"))
@router.message(F.text == ui.SETTINGS)
@router.callback_query(F.data == "settings")
async def settings(event, state: FSMContext, s, user):
    await state.clear()
    await show(event, ui.settings_view(user, await service.get_cycle(s, user.id)))


@fallback.message()
async def unknown(message: Message, s, user):
    if await service.get_cycle(s, user.id):
        await message.answer(
            "Не понял. Выберите раздел в меню внизу или откройте /help", reply_markup=ui.MENU_KB
        )
    else:
        await message.answer("Нажмите /start, чтобы начать или продолжить настройку.")


@fallback.callback_query()
async def unknown_button(call: CallbackQuery):
    await stale(call)
