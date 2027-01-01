import re
from collections import Counter
from datetime import date
from io import BytesIO

from aiogram import F, Router
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

from bot import importer, service, ui
from bot import planning as p
from bot.clock import today
from bot.handlers.common import say, show, stale
from bot.models import ACTIVE, DRAFT

router = Router()

HOWTO = (
    "📥 <b>План из таблицы</b>\n\n"
    "Пришлите мне файл CSV. В первой строке нужны столбцы <b>Дата</b>, <b>Действие</b> и <b>Направление</b>, "
    "остальные я пропущу. Одна строка — одна задача на один день.\n\n"
    "<code>Дата,Действие,Направление\n04.01,Тренировка,Здоровье\n05.01,5 звонков,Продажи</code>\n\n"
    "Первая дата в файле станет началом цикла. В Google Таблицах: Файл → Скачать → CSV.\n\n"
    "Сначала покажу, что получилось, и ничего не изменю без вашего подтверждения."
)


@router.message(Command("import"))
@router.callback_query(F.data == "import")
async def howto(event, state: FSMContext):
    await state.clear()
    await say(event, HOWTO)


def too_long(cycle) -> int | None:
    """Номер недели, которая не поместится в одно сообщение."""
    for week in range(1, p.WEEKS + 1):
        if len(re.sub(r"<[^>]+>", "", "\n".join(ui.week_lines(cycle, week)))) > importer.MAX_WEEK_CHARS:
            return week
    return None


@router.message(F.document)
async def upload(message: Message, state: FSMContext, s, user):
    await state.clear()
    if user.tz is None:
        await message.answer("Сначала выберите часовой пояс: /start. Потом пришлите файл ещё раз.")
        return
    file = message.document
    if not (file.file_name or "").lower().endswith(".csv"):
        await message.answer(
            "Понимаю только файлы CSV. В Google Таблицах: Файл → Скачать → CSV. Подробнее: /import"
        )
        return
    if (file.file_size or 0) > importer.MAX_BYTES:
        await message.answer("Файл слишком большой, помещается до 1 МБ.")
        return
    buffer = BytesIO()
    await message.bot.download(file, destination=buffer)
    now = today(user)
    try:
        plan = importer.parse(buffer.getvalue(), now)
        new = importer.build(user.id, plan)
        if week := too_long(new):
            raise importer.PlanError(
                f"Неделя {week} не помещается в сообщение: сократите названия или число задач."
            )
    except importer.PlanError as e:
        await message.answer(f"⚠️ {ui.escape(str(e))}\n\nНичего не изменено. Какой нужен файл: /import")
        return

    old = await service.get_cycle(s, user.id, DRAFT, ACTIVE)
    lines = ["📥 <b>Проверьте план</b>", ""]
    lines.append(f"Старт: {ui.day_date(new.start)}.{new.start.year}, недели идут {ui.week_span(new.start)}")
    lines.append(f"Задач за {p.WEEKS} недель: {plan['total']}")
    counts = Counter()
    for name, _, days, first, last in plan["tasks"]:
        counts[name] += len(days) * (last - first + 1)
    lines += ["", *(f"🎯 {ui.escape(name)}: {n}" for name, n in counts.items())]
    if plan["late"]:
        lines += ["", f"Не войдут {plan['late']}: они позже 12-й недели, а бот считает только 12."]
    if plan["duplicates"]:
        lines += ["", f"Пропущу повторы в один день: {plan['duplicates']}."]
    if old:
        action = importer.fate(old, new.start, now)
        if action == "update":
            lost = importer.inherit(old, new)
            text = "Это обновит текущий план: видение, показатели, обзоры и отметки сохранятся."
            if lost:
                text += f" Пропадут отметки ({lost}) у задач, которых в новом файле нет на те же даты."
        elif action == "finish":
            text = "Текущий цикл завершится и уйдёт в историю."
        elif old.status == DRAFT:
            text = "Незаконченная настройка удалится, видение сохранится."
        else:
            text = "Прежний цикл ещё не начался и не имеет отметок: он удалится, видение сохранится."
        lines += ["", f"⚠️ {text}"]
    await state.set_data({"import": plan, "old": old.id if old else None})
    await message.answer(
        "\n".join(lines),
        reply_markup=ui.kb([ui.btn("✅ Загрузить", "importyes"), ui.btn("✖️ Отмена", "cancel")]),
    )


@router.callback_query(F.data == "importyes")
async def confirm(call: CallbackQuery, state: FSMContext, s, user):
    data = await state.get_data()
    plan = data.get("import")
    old = await service.get_cycle(s, user.id, DRAFT, ACTIVE)
    if plan is None or data["old"] != (old.id if old else None):
        await stale(call)
        return
    await importer.apply(s, user.id, old, plan, today(user))
    await state.clear()
    await show(call, (f"✅ План загружен: {plan['total']} задач.", None))
    start = date.fromisoformat(plan["start"])
    text = (
        f"Старт {ui.day_date(start)}. План на день буду присылать в {user.morning_at:%H:%M}.\n\n"
        "Дальше задайте результат для каждого направления: «🎯 Цели и действия» → направление → «Показатель». "
        "Пока везде 0 → 100%. Видение — в настройках.\n\n"
        "Чтобы изменить план, поправьте таблицу и пришлите файл снова: отметки у неизменившихся задач сохранятся."
    )
    await say(call, text, ui.MENU_KB)
