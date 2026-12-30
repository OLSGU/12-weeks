from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from bot import planning as p
from bot import service, support, ui
from bot.clock import today
from bot.handlers.common import LONG_TEXT, REVIEW_TEXT, Ask, active_cycle, find_goal, read_text, say, show
from bot.parsing import parse_number

router = Router()
SKIP = ui.kb([ui.btn("Без изменений", "same")])


async def open_review(event, state: FSMContext, cycle, user):
    now = today(user)
    week = p.review_week(cycle, now)
    if week is None:
        first = p.week_days(cycle, 1)[-1]
        await say(
            event, f"Первый обзор — {ui.day_date(first)}, в последний день недели. Тогда неделю и подведём."
        )
        return
    if any(r.week == week for r in cycle.reviews):
        text = f"Обзор недели {week} уже пройден. Можно посмотреть его или пройти заново."
        row = [ui.btn("Посмотреть", f"week:{week}"), ui.btn("Пройти заново", "redo")]
        await say(event, text, ui.kb(row))
        return
    await begin(event, state, cycle, week)


async def begin(event, state: FSMContext, cycle, week: int):
    stat = p.week_stat(cycle, week)
    if stat.percent is None:
        verdict = "На эту неделю действий не было."
    elif stat.percent >= p.TARGET_PERCENT:
        verdict = "Отличное исполнение: вы выше ориентира."
    elif stat.percent >= 60:
        verdict = f"До ориентира в {p.TARGET_PERCENT}% немного не хватило. Посмотрим, что мешает."
    else:
        verdict = "Неделя вышла тяжёлой. Это повод поправить план, а не ругать себя."
    lines = [
        f"📝 <b>Обзор недели {week}</b>",
        f"Выполнено: {ui.pct(stat)}",
        verdict,
        *ui.week_lines(cycle, week),
    ]
    await say(event, "\n".join(lines))
    await state.set_state(Ask.rev_well)
    await state.set_data({"week": week})
    await say(event, "1/3. Что получилось на этой неделе?", ui.CANCEL)


@router.callback_query(F.data == "redo")
async def redo(call: CallbackQuery, state: FSMContext, s, user):
    if cycle := await active_cycle(call, s, user):
        if week := p.review_week(cycle, today(user)):
            await begin(call, state, cycle, week)


@router.message(Ask.rev_well)
async def well(message: Message, state: FSMContext):
    if text := await read_text(message, REVIEW_TEXT):
        await state.update_data(well=text)
        await state.set_state(Ask.rev_obstacles)
        await message.answer("2/3. Что помешало?", reply_markup=ui.CANCEL)


@router.message(Ask.rev_obstacles)
async def obstacles(message: Message, state: FSMContext):
    if text := await read_text(message, REVIEW_TEXT):
        await state.update_data(obstacles=text)
        await state.set_state(Ask.rev_changes)
        await message.answer("3/3. Что измените на следующей неделе?", reply_markup=ui.CANCEL)


@router.message(Ask.rev_changes)
async def changes(message: Message, state: FSMContext, s, user):
    if not (text := await read_text(message, REVIEW_TEXT)):
        return
    cycle = await active_cycle(message, s, user)
    if not cycle:
        await state.clear()
        return
    data = await state.get_data()
    # Обзор сохраняем сразу: если показатели не введут, ответы не пропадут
    service.save_review(cycle, data["week"], data["well"], data["obstacles"], text)
    await s.flush()
    await state.set_state(Ask.rev_value)
    await state.update_data(goals=[g.id for g in cycle.open_goals])
    await ask_value(message, state, cycle, user)


async def ask_value(event, state: FSMContext, cycle, user):
    data = await state.get_data()
    queue = [g for g in map(lambda i: find_goal(cycle, i), data["goals"]) if g]
    if queue:
        g = queue[0]
        await state.update_data(goals=[x.id for x in queue])
        await say(
            event, f"📊 «{ui.escape(g.title)}»: {ui.metric(g)}\nКакое значение сейчас? Пришлите число.", SKIP
        )
        return
    await state.clear()
    week = data["week"]
    note = support.review_note(user, cycle, week)
    if week >= p.WEEKS:
        if p.week_no(cycle, today(user)) > p.WEEKS:
            await say(event, *ui.final_view(cycle, user.pauses, today(user)))
        else:
            await say(
                event,
                "\n\n".join(
                    x for x in (note, "Последняя неделя закрыта! Завтра подведём итоги всего цикла.") if x
                ),
            )
        return
    text = [note, ""] if note else []
    text += [f"Обзор сохранён. <b>План на неделю {week + 1}</b>, с {ui.dm(p.week_start(cycle, week + 1))}:"]
    text += ui.week_lines(cycle, week + 1)
    text += ["", "Если план стоит поправить или добавить разовые действия, сделайте это сейчас."]
    await say(event, "\n".join(text), ui.kb([ui.btn("🎯 Изменить план", "goals")]))


async def store_value(event, state: FSMContext, s, user, number: float | None):
    cycle = await active_cycle(event, s, user)
    if not cycle:
        await state.clear()
        return
    data = await state.get_data()
    g = find_goal(cycle, data["goals"][0])
    if g:
        service.set_value(g, data["week"], p.current_value(g) if number is None else number)
    await state.update_data(goals=data["goals"][1:])
    await ask_value(event, state, cycle, user)


@router.message(Ask.rev_value)
async def value_text(message: Message, state: FSMContext, s, user):
    number = parse_number(message.text or "")
    if number is None:
        await message.answer("Нужно число, например <code>79,5</code>", reply_markup=SKIP)
    else:
        await store_value(message, state, s, user, number)


@router.callback_query(Ask.rev_value, F.data == "same")
async def value_same(call: CallbackQuery, state: FSMContext, s, user):
    if call.message:
        await show(call, ("Без изменений.", None))
    await store_value(call, state, s, user, None)


@router.callback_query(F.data == "lessons")
async def lessons(call: CallbackQuery, state: FSMContext, s, user):
    if await active_cycle(call, s, user):
        await state.set_state(Ask.lessons)
        text = "✍️ Что сработало за эти 12 недель, что нет и что возьмёте в следующий цикл?"
        await say(call, text, ui.CANCEL)


@router.message(Ask.lessons)
async def lessons_text(message: Message, state: FSMContext, s, user):
    if text := await read_text(message, LONG_TEXT):
        cycle = await active_cycle(message, s, user)
        await state.clear()
        if cycle:
            cycle.lessons = text
            await say(message, *ui.final_view(cycle, user.pauses, today(user)))
