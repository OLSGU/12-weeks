from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from bot import planning as p
from bot import service, ui
from bot.clock import today
from bot.handlers.common import TITLE, Ask, find_goal, find_tactic, plan_cycle, read_text, say, show, stale
from bot.handlers.setup import ask_goal
from bot.models import DAYS, DRAFT, ONCE, WEEKLY, Goal
from bot.parsing import parse_metric, parse_number

router = Router()

METRIC_TEXT = (
    "📏 Как измерим результат? Пришлите одной строкой: сейчас, цель и единицу.\n\n"
    "<code>82 77 кг</code>\n<code>0 10 продаж</code>\n\n"
    "Если числа нет, измеряйте готовность в процентах."
)
METRIC_KB = ui.kb([ui.btn("В процентах: 0 → 100", "percent")], [ui.btn("✖️ Отмена", "cancel")])


async def load(event, s, user, state: FSMContext | None = None, goal_id=None):
    """(цикл, цель) по id из кнопки или из незаконченного диалога."""
    cycle = await plan_cycle(event, s, user)
    if cycle is None:
        return None, None
    if state:
        goal_id = (await state.get_data()).get("goal")
    goal = find_goal(cycle, goal_id)
    if goal is None:
        await stale(event)
    return cycle, goal


async def load_tactic(event, s, user, tactic_id):
    cycle = await plan_cycle(event, s, user)
    if cycle is None:
        return None, None, None
    goal, tactic = find_tactic(cycle, tactic_id, user)
    if tactic is None:
        await stale(event)
    return cycle, goal, tactic


def arg(call: CallbackQuery) -> int:
    return int(call.data.split(":")[1])


@router.callback_query(F.data.startswith("goal:"))
async def goal(call: CallbackQuery, state: FSMContext, s, user):
    await state.clear()
    cycle, g = await load(call, s, user, goal_id=arg(call))
    if g:
        await show(call, ui.goal_view(cycle, g, today(user)))


@router.callback_query(F.data == "goaladd")
async def goal_add(call: CallbackQuery, state: FSMContext, s, user):
    if cycle := await plan_cycle(call, s, user):
        if len(cycle.open_goals) >= service.MAX_GOALS:
            await say(call, f"В цикле не больше {service.MAX_GOALS} целей.")
        else:
            await ask_goal(call, state)


@router.message(Ask.goal_title)
async def goal_title(message: Message, state: FSMContext):
    if text := await read_text(message, TITLE):
        await state.update_data(title=text)
        await state.set_state(Ask.goal_metric)
        await message.answer(METRIC_TEXT, reply_markup=METRIC_KB)


async def save_metric(event, state: FSMContext, s, user, metric):
    start, target, unit = metric
    data = await state.get_data()
    if await state.get_state() == Ask.goal_remetric.state:
        cycle, g = await load(event, s, user, state)
        if g:
            g.start_value, g.target_value, g.unit = start, target, unit
            await state.clear()
            await say(event, *ui.goal_view(cycle, g, today(user)))
        return
    cycle = await plan_cycle(event, s, user)
    if cycle is None or len(cycle.open_goals) >= service.MAX_GOALS or "title" not in data:
        await state.clear()
        return
    g = Goal(
        title=data["title"], unit=unit, start_value=start, target_value=target, tactics=[], measurements=[]
    )
    cycle.goals.append(g)
    await s.flush()
    await ask_tactic(event, state, g, first=True)


@router.message(Ask.goal_metric)
@router.message(Ask.goal_remetric)
async def metric_text(message: Message, state: FSMContext, s, user):
    if metric := parse_metric(message.text or ""):
        await save_metric(message, state, s, user, metric)
    else:
        await message.answer(
            "Не разобрал. Нужны два разных числа без пробелов внутри и, если хотите, единица: "
            "<code>0 10000 руб</code>"
        )


@router.callback_query(Ask.goal_metric, F.data == "percent")
@router.callback_query(Ask.goal_remetric, F.data == "percent")
async def metric_percent(call: CallbackQuery, state: FSMContext, s, user):
    await save_metric(call, state, s, user, (0.0, 100.0, "%"))


@router.callback_query(F.data.startswith("goalname:"))
async def goal_name(call: CallbackQuery, state: FSMContext, s, user):
    _, g = await load(call, s, user, goal_id=arg(call))
    if g:
        await state.set_state(Ask.goal_rename)
        await state.set_data({"goal": g.id})
        await say(call, "Новое название цели:", ui.CANCEL)


@router.message(Ask.goal_rename)
async def goal_rename(message: Message, state: FSMContext, s, user):
    if text := await read_text(message, TITLE):
        cycle, g = await load(message, s, user, state)
        await state.clear()
        if g:
            g.title = text
            await show(message, ui.goal_view(cycle, g, today(user)))


@router.callback_query(F.data.startswith("goalmetric:"))
async def goal_metric(call: CallbackQuery, state: FSMContext, s, user):
    _, g = await load(call, s, user, goal_id=arg(call))
    if g:
        await state.set_state(Ask.goal_remetric)
        await state.set_data({"goal": g.id})
        await say(call, METRIC_TEXT, METRIC_KB)


@router.callback_query(F.data.startswith("goaldel:"))
async def goal_delete(call: CallbackQuery, s, user):
    cycle, g = await load(call, s, user, goal_id=arg(call))
    if not g:
        return
    if cycle.status != DRAFT and len(cycle.open_goals) == 1:
        await say(call, "Это единственная цель. Сначала добавьте другую или завершите цикл в настройках.")
        return
    text = f"Удалить цель «{ui.escape(g.title)}» и её действия? Прошлые недели сохранятся в статистике."
    await show(call, (text, ui.kb([ui.btn("Удалить", f"goaldel2:{g.id}"), ui.btn("Нет", f"goal:{g.id}")])))


@router.callback_query(F.data.startswith("goaldel2:"))
async def goal_delete_yes(call: CallbackQuery, state: FSMContext, s, user):
    cycle, g = await load(call, s, user, goal_id=arg(call))
    if g and (cycle.status == DRAFT or len(cycle.open_goals) > 1):
        await state.clear()
        service.remove_goal(cycle, g, today(user))
        await s.flush()
        await show(call, ui.goals_view(cycle, today(user)))


@router.callback_query(F.data.startswith("value:"))
async def value(call: CallbackQuery, state: FSMContext, s, user):
    cycle, g = await load(call, s, user, goal_id=arg(call))
    if g and cycle.status != DRAFT:
        await state.set_state(Ask.value)
        await state.set_data({"goal": g.id})
        await say(
            call,
            f"«{ui.escape(g.title)}»: {ui.metric(g)}\n\nКакое значение сейчас? Пришлите число.",
            ui.CANCEL,
        )


@router.message(Ask.value)
async def value_text(message: Message, state: FSMContext, s, user):
    number = parse_number(message.text or "")
    if number is None:
        await message.answer("Нужно число, например <code>79,5</code>")
        return
    cycle, g = await load(message, s, user, state)
    await state.clear()
    if g:
        service.set_value(g, max(p.week_no(cycle, today(user)), 1), number)
        await show(message, ui.goal_view(cycle, g, today(user)))


# --- Действия ---


async def ask_tactic(event, state: FSMContext, g: Goal, first=False):
    await state.set_state(Ask.tac_title)
    await state.set_data({"goal": g.id})
    text = f"➕ Какое действие приведёт к цели «{ui.escape(g.title)}»?\n\nКонкретно, чтобы можно было поставить галочку: «Тренировка 40 минут», «5 звонков клиентам»."
    await say(event, ("Цель сохранена.\n\n" if first else "") + text, ui.CANCEL)


@router.callback_query(F.data.startswith("tacadd:"))
async def tactic_add(call: CallbackQuery, state: FSMContext, s, user):
    cycle, g = await load(call, s, user, goal_id=arg(call))
    if not g:
        return
    if len(p.editable(g, p.edit_point(cycle, today(user)))) >= service.MAX_TACTICS:
        await say(call, f"У цели не больше {service.MAX_TACTICS} действий.")
    else:
        await ask_tactic(call, state, g)


@router.message(Ask.tac_title)
async def tactic_title(message: Message, state: FSMContext):
    if text := await read_text(message, TITLE):
        await state.update_data(title=text, days=[])
        await state.set_state(Ask.tac_plan)
        await message.answer("🗓 Как часто?", reply_markup=ui.kind_kb())


@router.callback_query(F.data.startswith("tac:"))
async def tactic(call: CallbackQuery, state: FSMContext, s, user):
    await state.clear()
    _, g, t = await load_tactic(call, s, user, arg(call))
    if t:
        await show(call, ui.tactic_view(g, t))


@router.callback_query(F.data.startswith("tacname:"))
async def tactic_name(call: CallbackQuery, state: FSMContext, s, user):
    _, g, t = await load_tactic(call, s, user, arg(call))
    if t:
        await state.set_state(Ask.tac_rename)
        await state.set_data({"tactic": t.id})
        await say(call, "Новое название действия:", ui.CANCEL)


@router.message(Ask.tac_rename)
async def tactic_rename(message: Message, state: FSMContext, s, user):
    if text := await read_text(message, TITLE):
        _, g, t = await load_tactic(message, s, user, (await state.get_data()).get("tactic"))
        await state.clear()
        if t:
            t.title = text
            await show(message, ui.tactic_view(g, t))


@router.callback_query(F.data.startswith("tacplan:"))
async def tactic_plan(call: CallbackQuery, state: FSMContext, s, user):
    _, g, t = await load_tactic(call, s, user, arg(call))
    if t:
        await state.set_state(Ask.tac_plan)
        await state.set_data({"goal": g.id, "tactic": t.id, "title": t.title, "days": t.days or []})
        await show(call, (f"🗓 Как часто: «{ui.escape(t.title)}»?", ui.kind_kb()))


@router.callback_query(F.data.startswith("tacdel:"))
async def tactic_delete(call: CallbackQuery, s, user):
    _, g, t = await load_tactic(call, s, user, arg(call))
    if t:
        text = f"Удалить действие «{ui.escape(t.title)}»? Прошлые недели сохранятся в статистике."
        await show(call, (text, ui.kb([ui.btn("Удалить", f"tacdel2:{t.id}"), ui.btn("Нет", f"tac:{t.id}")])))


@router.callback_query(F.data.startswith("tacdel2:"))
async def tactic_delete_yes(call: CallbackQuery, state: FSMContext, s, user):
    cycle, g, t = await load_tactic(call, s, user, arg(call))
    if t:
        await state.clear()
        service.remove_tactic(cycle, g, t, today(user))
        await s.flush()
        await show(call, ui.goal_view(cycle, g, today(user)))


@router.callback_query(Ask.tac_plan, F.data.startswith("kind:"))
async def kind(call: CallbackQuery, state: FSMContext, s, user):
    choice = call.data[5:]
    if choice == DAYS:
        days = (await state.get_data()).get("days", [])
        await show(call, ("По каким дням?", ui.days_kb(days)))
    elif choice == WEEKLY:
        await show(call, ("Сколько раз в неделю? За день засчитывается одна отметка.", ui.times_kb()))
    elif cycle := await plan_cycle(call, s, user):
        await show(call, ("На какой неделе?", ui.weeks_kb(p.edit_point(cycle, today(user)).week)))


@router.callback_query(Ask.tac_plan, F.data.startswith("kday:") | F.data.startswith("kset:"))
async def kind_days(call: CallbackQuery, state: FSMContext):
    name, value_ = call.data.split(":")
    if name == "kset":
        days = [int(x) for x in value_]
    else:
        days = sorted(set((await state.get_data()).get("days", [])) ^ {int(value_)})
    await state.update_data(days=days)
    await show(call, ("По каким дням?", ui.days_kb(days)))


@router.callback_query(Ask.tac_plan, F.data == "kdone")
async def days_done(call: CallbackQuery, state: FSMContext, s, user):
    if days := (await state.get_data()).get("days"):
        await save_plan(call, state, s, user, DAYS, days)
    else:
        await say(call, "Выберите хотя бы один день.")


@router.callback_query(Ask.tac_plan, F.data.startswith("ktimes:"))
async def times_done(call: CallbackQuery, state: FSMContext, s, user):
    await save_plan(call, state, s, user, WEEKLY, min(max(arg(call), 1), 7))


@router.callback_query(Ask.tac_plan, F.data.startswith("kweek:"))
async def week_done(call: CallbackQuery, state: FSMContext, s, user):
    await save_plan(call, state, s, user, ONCE, arg(call))


async def save_plan(call: CallbackQuery, state: FSMContext, s, user, kind_: str, value_):
    data = await state.get_data()
    cycle, g = await load(call, s, user, state)
    if not g:
        return
    now = today(user)
    if kind_ == ONCE and not p.edit_point(cycle, now).week <= value_ <= p.WEEKS:
        await say(call, "Эта неделя уже прошла, выберите другую.")
        return
    t = None
    if "tactic" in data:
        _, t = find_tactic(cycle, data["tactic"], user)
        if t is None:
            await stale(call)
            return
    service.save_schedule(cycle, g, t, data["title"], now, kind_, value_)
    await s.flush()
    await state.clear()
    await show(call, ui.goal_view(cycle, g, now))
