"""Сквозные сценарии: настоящие обработчики и PostgreSQL, вместо Telegram — заглушка.

Нужна пустая тестовая база: TEST_DATABASE_URL=postgresql+asyncpg://user:pass@host/db
Все таблицы в ней пересоздаются!
"""

import json
import os
from datetime import UTC, date, datetime, timedelta
from html.parser import HTMLParser

import pytest
from aiogram import Bot
from aiogram.client.default import DefaultBotProperties
from aiogram.client.session.base import BaseSession
from aiogram.exceptions import TelegramForbiddenError
from aiogram.methods import (
    AnswerCallbackQuery,
    EditMessageReplyMarkup,
    EditMessageText,
    GetFile,
    SendDocument,
    SendMessage,
)
from aiogram.types import CallbackQuery, Chat, Document, File, InlineKeyboardMarkup, Message, Update
from aiogram.types import User as TgUser
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from bot import clock, scheduler, service, ui
from bot import planning as p
from bot.app import build_dispatcher
from bot.config import Config
from bot.models import DRAFT, Base, FsmState, User

URL = os.environ.get("TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(not URL, reason="не задан TEST_DATABASE_URL")
CONFIG = Config("1:x", URL or "", False, frozenset({1, 2}))


class CheckHtml(HTMLParser):
    def __init__(self):
        super().__init__()
        self.stack = []

    def handle_starttag(self, tag, attrs):
        assert tag in ("b", "i", "code"), tag
        self.stack.append(tag)

    def handle_endtag(self, tag):
        assert self.stack.pop() == tag


class FakeTelegram(BaseSession):
    def __init__(self):
        super().__init__()
        self.sent, self.alerts, self.files, self.forbidden = [], [], {}, False
        self.upload = b""

    async def make_request(self, bot, method, timeout=None):
        if isinstance(method, AnswerCallbackQuery):
            self.alerts.append(method.text)
            return True
        if isinstance(method, EditMessageReplyMarkup):
            return True
        if isinstance(method, GetFile):
            return File(file_id="f", file_unique_id="f", file_path="plan.csv")
        if isinstance(method, SendDocument):
            self.files[method.document.filename.rsplit(".")[-1]] = method.document.data
            return Message(message_id=1, date=datetime.now(UTC), chat=Chat(id=1, type="private"))
        assert isinstance(method, SendMessage | EditMessageText), method
        if self.forbidden:
            raise TelegramForbiddenError(method=method, message="blocked")
        assert method.text and len(method.text) <= 4096
        checker = CheckHtml()
        checker.feed(method.text)
        assert not checker.stack
        if isinstance(method.reply_markup, InlineKeyboardMarkup):
            for row in method.reply_markup.inline_keyboard:
                assert row and all(len(b.callback_data.encode()) <= 64 for b in row)
        self.sent.append(method)
        return Message(message_id=len(self.sent), date=datetime.now(UTC), chat=Chat(id=1, type="private"))

    async def close(self):
        pass

    async def stream_content(self, *a, **k):
        yield self.upload


class Client:
    """Пользователь: пишет текст и нажимает только те кнопки, которые видел."""

    def __init__(self, dp, bot, sessions, monkeypatch):
        self.dp, self.bot, self.sessions, self.tg = dp, bot, sessions, bot.session
        self.monkeypatch, self.n = monkeypatch, 0

    def at(self, d: date, hour=12, minute=0):
        now = datetime(d.year, d.month, d.day, hour, minute, tzinfo=UTC) - timedelta(hours=3)
        self.monkeypatch.setattr(clock, "utcnow", lambda: now)

    def message(self, text, uid):
        chat = Chat(id=uid, type="private")
        person = TgUser(id=uid, is_bot=False, first_name="A")
        return Message(message_id=1, date=datetime.now(UTC), chat=chat, from_user=person, text=text)

    async def feed(self, **kw):
        self.n += 1
        before = len(self.tg.sent)
        await self.dp.feed_update(self.bot, Update(update_id=self.n, **kw))
        new = "\n".join(m.text for m in self.tg.sent[before:])
        assert "Что-то пошло не так" not in new
        return new

    async def write(self, text, uid=1):
        return await self.feed(message=self.message(text, uid))

    async def upload(self, text, uid=1, name="plan.csv"):
        self.tg.upload = text.encode()
        document = Document(file_id="f", file_unique_id="f", file_name=name, file_size=len(self.tg.upload))
        message = self.message(None, uid).model_copy(update={"document": document})
        return await self.feed(message=message)

    async def press(self, data, uid=1):
        person = TgUser(id=uid, is_bot=False, first_name="A")
        call = CallbackQuery(
            id="1", from_user=person, chat_instance="1", data=data, message=self.message("x", uid)
        )
        return await self.feed(callback_query=call)

    async def click(self, label, uid=1):
        for m in reversed(self.tg.sent):
            if isinstance(m.reply_markup, InlineKeyboardMarkup):
                for row in m.reply_markup.inline_keyboard:
                    for b in row:
                        if label in b.text:
                            return await self.press(b.callback_data, uid)
        raise AssertionError(f"нет кнопки {label!r}")

    async def cycle(self, *statuses, uid=1):
        async with self.sessions() as s:
            return await service.get_cycle(s, uid, *statuses)

    async def tick(self):
        before = len(self.tg.sent)
        await scheduler.tick(self.bot, self.sessions, CONFIG)
        return [m.text for m in self.tg.sent[before:]]


@pytest.fixture
async def app(monkeypatch):
    engine = create_async_engine(URL, poolclass=NullPool)
    async with engine.begin() as c:
        await c.run_sync(Base.metadata.drop_all)
        await c.run_sync(Base.metadata.create_all)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    # Обработчики — глобальные объекты модулей, в тестах отвязываем их от прошлого диспетчера
    from bot.handlers import goals, history, importing, menu, review, settings, setup

    for r in (
        menu.router,
        menu.fallback,
        setup.router,
        goals.router,
        history.router,
        importing.router,
        review.router,
        settings.router,
    ):
        r._parent_router = None
    bot = Bot("1:x", session=FakeTelegram(), default=DefaultBotProperties(parse_mode="HTML"))
    yield Client(build_dispatcher(sessions, CONFIG), bot, sessions, monkeypatch)
    await engine.dispose()


WED = date(2026, 1, 7)
MON = date(2026, 1, 12)


async def setup_cycle(app, uid=1):
    app.at(WED)
    assert "часовой пояс" in await app.write("/start", uid)
    assert "Когда начинаем" in await app.click("Москва", uid)
    assert "Долгосрочное" in await app.click("12", uid)
    assert "12 недель" in await app.write("Здоровье <и> свобода & покой", uid)
    assert "название цели" in await app.write("Быть в форме", uid)
    assert "измерим" in await app.write("Похудеть <b>", uid)
    assert "Не разобрал" in await app.write("много", uid)
    assert "Какое действие" in await app.write("82 77 кг", uid)
    await app.write("Тренировка", uid)
    await app.click("По дням недели", uid)
    await app.click("Пн", uid)
    await app.click("Ср", uid)
    assert "Пн, Ср" in await app.click("Готово", uid)
    await app.click("Добавить действие", uid)
    await app.write("Бег", uid)
    await app.click("Несколько раз", uid)
    assert "2 р. в неделю" in await app.click("2", uid)
    await app.click("К целям", uid)
    assert "Пн, 12.01, финиш Вс, 05.04" in await app.click("Запустить", uid)


async def test_full_cycle(app):
    await setup_cycle(app)
    assert "начнётся Пн, 12.01" in await app.write(ui.TODAY)
    assert "Первый обзор" in await app.write(ui.REVIEW)
    assert "начнётся" in await app.write(ui.PROGRESS)
    assert await app.tick() == []

    # Понедельник: утро, отметки, вечернее напоминание
    app.at(MON, 7, 59)
    assert await app.tick() == []
    app.at(MON, 8, 0)
    [text] = await app.tick()
    assert "Доброе утро" in text and "Тренировка" in text and "0 из 2 за неделю" in text
    assert await app.tick() == []
    app.at(MON, 21, 0)
    assert "неотмеченные" in (await app.tick())[0]
    text = await app.click("Тренировка")
    assert "✅ Тренировка" in text and "25% (1 из 4)" in text
    assert "▫️ Тренировка" in await app.click("✅ Тренировка")
    await app.click("Тренировка")

    # Вторник: вчерашнее можно посмотреть и отметить, вечером не беспокоим
    app.at(MON + timedelta(days=1), 21, 0)
    assert await app.tick() == []
    await app.write(ui.TODAY)
    assert "Пн, 12.01" in await app.click("◀️ Пн")
    assert "2 из 4" in await app.click("Бег")

    # Воскресенье: обзор
    app.at(MON + timedelta(days=6), 19, 0)
    [text] = await app.tick()
    assert "Неделя 1 заканчивается" in text
    assert "Обзор недели 1" in await app.click("Начать обзор")
    await app.write("Начал")
    await app.write("Лень")
    assert "Похудеть" in await app.write("Раньше вставать")
    text = await app.write("80,5")
    assert "План на неделю 2" in text and "Тренировка" in text

    # План после обзора меняется со следующей недели
    assert "с недели 2" in await app.click("Изменить план")
    await app.click("Похудеть")
    await app.click("Добавить действие")
    await app.write("Купить весы")
    await app.click("Один раз")
    assert "неделя 2" in await app.click("2")
    cycle = await app.cycle()
    assert p.week_stat(cycle, 1) == p.Stat(2, 4) and p.week_stat(cycle, 2) == p.Stat(0, 5)
    text = await app.write(ui.PROGRESS)
    assert "50%" in text and "30%" in text
    assert "Помешало: Лень" in await app.write(ui.WEEK)

    # 13-я неделя: итоги один раз, обзор 12-й, новый цикл с переносом цели
    app.at(MON + timedelta(days=84), 8, 0)
    [text] = await app.tick()
    assert "подводим итоги" in text
    assert await app.tick() == []
    assert "больше не меняется" in await app.write(ui.GOALS)
    await app.write(ui.TODAY)
    await app.click("Обзор 12-й")
    for answer in ("а", "б", "в"):
        await app.write(answer)
    assert "подводим итоги" in await app.click("Без изменений")
    await app.click("Записать выводы")
    assert "Меньше <целей>".replace("<", "&lt;").replace(">", "&gt;") in await app.write("Меньше <целей>")
    assert "Когда начинаем" in await app.click("новый цикл")
    await app.click("Сегодня")
    await app.click("Оставить прежнее")
    assert "незавершённые" in await app.click("Оставить прежнее")
    await app.click("Похудеть")
    text = await app.click("Дальше")
    assert "80,5 → 77 кг" in text and "Бег" in text and "весы" not in text
    assert "Цикл запущен" in await app.click("Запустить")
    assert (await app.cycle()).start == MON + timedelta(days=84)
    assert "неделя 1 из 12" in await app.write(ui.TODAY)


async def test_access_and_isolation(app):
    app.at(WED)
    assert "ID: 99" in await app.write("/start", uid=99)
    assert await app.press("wipe2", uid=99) == ""
    assert "ID: 99" in app.tg.alerts[-1]
    await setup_cycle(app, 1)
    await setup_cycle(app, 2)
    app.at(MON)
    mine, other = await app.cycle(uid=1), await app.cycle(uid=2)
    t = mine.tactics[0]
    assert "уже нельзя" in await app.press(f"mark:{t.id}:{MON}:1", uid=2)
    assert "устарела" in await app.press(f"goaldel2:{mine.goals[0].id}", uid=2)
    assert "устарела" in await app.press(f"tacdel2:{t.id}", uid=2)
    assert p.week_stat(await app.cycle(uid=1), 1) == p.Stat(0, 4)

    # Удаление данных не задевает другого пользователя
    await app.write(ui.SETTINGS, 1)
    await app.click("Удалить все", 1)
    assert "удалены" in await app.click("Удалить навсегда", 1)
    assert await app.cycle(uid=1) is None and (await app.cycle(uid=2)).id == other.id
    async with app.sessions() as s:
        assert await s.scalar(select(func.count()).select_from(User)) == 1
        assert await s.scalar(select(func.count()).select_from(FsmState)) == 0


async def test_pause_blocked_and_downtime(app):
    await setup_cycle(app)
    app.at(MON, 12, 0)  # бот был выключен утром: опоздавший план не шлём
    assert await app.tick() == []
    await app.write(ui.SETTINGS)
    assert "на паузе" in await app.click("Пауза")
    app.at(MON + timedelta(days=1), 8)
    assert await app.tick() == []
    assert "включены" in await app.click("Снять с паузы")
    assert len(await app.tick()) == 1
    # Новое время, которое сегодня уже прошло, начинает действовать завтра
    app.at(MON + timedelta(days=2), 7)
    await app.click("Утро")
    assert "06:30" in await app.write("6:30")
    assert await app.tick() == []
    app.at(MON + timedelta(days=3), 6, 30)
    app.tg.forbidden = True
    assert await app.tick() == []
    app.tg.forbidden = False
    app.at(MON + timedelta(days=4), 6, 30)
    assert await app.tick() == []  # пользователь заблокировал бота
    await app.write(ui.TODAY)
    assert len(await app.tick()) == 1


async def test_edit_plan(app):
    await setup_cycle(app)
    app.at(MON + timedelta(days=7))
    await app.write(ui.GOALS)
    await app.click("Похудеть")
    await app.click("✏️ Тренировка")
    await app.click("Расписание")
    await app.click("По дням недели")
    assert "ежедневно" in await app.click("Каждый день") or "ежедневно" in await app.click("Готово")
    cycle = await app.cycle()
    assert [p.week_stat(cycle, w).planned for w in (1, 2)] == [4, 9]
    await app.click("✏️ Бег")
    await app.click("Удалить")
    assert "Бег" not in await app.click("Удалить")
    cycle = await app.cycle()
    assert [p.week_stat(cycle, w).planned for w in (1, 2)] == [4, 7]
    assert "единственная" in await app.click("Удалить цель")
    await app.click("Обновить текущее")
    assert "сейчас и цель: 79 → 77 кг" in await app.write("79")
    # Меню прерывает незаконченный ввод
    await app.click("Название")
    await app.write(ui.TODAY)
    assert "Не понял" in await app.write("случайный текст")
    await app.write(ui.SETTINGS)
    await app.click("Завершить цикл")
    assert "завершён" in await app.click("Завершить")
    assert "Прошлый цикл" in await app.write(ui.PROGRESS)
    assert "нет активного" in await app.write(ui.TODAY)


async def test_unfinished_setup_survives_restart_and_delay(app):
    app.at(WED)
    await app.write("/start")
    await app.click("Москва")
    assert "Нужна дата" in await app.write("06.01")
    await app.write("12.01")
    assert "нет плана" not in await app.write("Видение")
    assert "прервёмся" in await app.write("/cancel")
    assert "12 недель" in await app.write("/start")
    await app.write("Видение 12")
    await app.write("Цель")
    await app.click("В процентах")
    await app.click("Отмена")
    assert "пока нет плана" in await app.click("Запустить")
    await app.click("Цель")
    await app.click("Добавить действие")
    await app.write("Дело")
    await app.click("Несколько раз")
    await app.click("1")
    await app.write("/start")
    app.at(MON + timedelta(days=3))  # день старта прошёл — берём следующий такой же
    await app.click("Запустить")
    assert (await app.cycle()).start == MON + timedelta(days=7)
    assert await app.cycle(DRAFT) is None


async def test_longest_plan_fits_into_message(app):
    app.at(WED)
    await setup_cycle(app)
    async with app.sessions.begin() as s:
        c = await service.get_cycle(s, 1)
        from bot.models import WEEKLY, Goal

        c.goals.clear()
        for _ in range(service.MAX_GOALS):
            g = Goal(
                title="Ц" * 80, unit="е" * 32, start_value=0, target_value=1e9, tactics=[], measurements=[]
            )
            c.goals.append(g)
            for _ in range(service.MAX_TACTICS):
                service.save_schedule(c, g, None, "Д" * 80, WED, WEEKLY, 3)
        service.save_review(c, 1, "о" * 400, "о" * 400, "о" * 400)
        c.vision_12 = "в" * 1000
    app.at(MON)
    for screen in (ui.TODAY, ui.WEEK, ui.PROGRESS, ui.GOALS):
        assert await app.write(screen)


async def test_start_on_any_day(app):
    await setup_cycle(app)
    # До старта дату можно перенести: сначала на среду, потом на четверг
    await app.write(ui.GOALS)
    await app.click("Изменить дату")
    await app.click("Сегодня, Ср")
    assert (await app.cycle()).start == WED
    assert "неделя 1 из 12" in await app.write(ui.TODAY)
    assert "уже идёт" in await app.press("startask")

    await app.press("finish2")
    await app.click("новый цикл")
    assert "Недели идут Чт–Ср" in await app.click("Завтра, Чт")
    await app.click("Оставить прежнее")
    await app.click("Оставить прежнее")
    await app.click("Похудеть")
    assert "Старт: Чт, 08.01" in await app.click("Дальше")
    await app.click("Изменить дату")
    assert "Недели идут Пт–Чт" in await app.write("09.01")
    assert "обзор недели — в её последний день (Чт)" in await app.click("Запустить")

    friday = WED + timedelta(days=2)
    app.at(friday + timedelta(days=2), 19)  # календарное воскресенье: обзора ещё нет
    assert await app.tick() == []
    app.at(friday + timedelta(days=3))
    await app.write(ui.TODAY)
    await app.click("◀️ Вс")
    await app.click("◀️ Сб")
    text = await app.click("◀️ Пт")
    assert "Пт, 09.01" in text and "Бег" in text
    app.at(friday + timedelta(days=6), 19)
    assert "Неделя 1 заканчивается" in (await app.tick())[0]
    assert "09.01–15.01" in await app.write(ui.WEEK)


async def test_calendar_navigation(app):
    app.at(WED)
    await app.write("/start")
    await app.click("Москва")
    assert await app.click("Январь 2026") == ""
    await app.click("▶️")
    assert app.tg.sent[-1].reply_markup.inline_keyboard[1][1].text == "Февраль 2026"
    assert "Старт: Вс, 15.02" in await app.click("15")
    assert (await app.cycle(DRAFT)).start == date(2026, 2, 15)
    assert "устарела" in await app.press("cal:2026-03")


async def test_method_pages_do_not_interrupt_setup(app):
    from bot.method import PAGES

    app.at(WED)
    await app.write("/start")
    assert "Суть" in await app.click("О методике")
    assert isinstance(app.tg.sent[-1], SendMessage)
    for title, _ in PAGES[1:]:
        assert title in await app.click(title)
        assert isinstance(app.tg.sent[-1], EditMessageText)
    assert "Суть" in await app.write("/method")
    assert "Когда начинаем" in await app.write("UTC+3")
    await app.write("/help")
    assert "Суть" in await app.click("О методике")
    # Правила открываются на шаге цели и не сбивают ввод
    await app.press(f"start:{MON}")
    await app.write("Видение")
    await app.write("Видение 12")
    assert "Срок — 12 недель" in await app.click("Правила постановки")
    assert "измерим" in await app.write("Подтянуться 10 раз")


async def test_support_messages_and_switch(app):
    await setup_cycle(app)
    app.at(MON, 8)
    [text] = await app.tick()
    assert "Ради чего всё это" in text and "свобода &amp; покой" in text and "Тренировка" in text
    app.at(MON + timedelta(days=4), 8)
    [text] = await app.tick()
    assert "Ради чего" not in text
    assert "Вы вернулись" in await app.click("Бег")
    app.at(MON + timedelta(days=6), 19)
    await app.write(ui.REVIEW)
    for answer in ("а", "б", "в"):
        await app.write(answer)
    assert "Одна неделя цикл не решает" in await app.click("Без изменений")
    await app.write(ui.SETTINGS)
    assert "Поддержка: выключена" in await app.click("Выключить поддержку")
    app.at(MON + timedelta(days=7), 8)
    assert "К чему идём" not in (await app.tick())[0]
    assert "Поддержка: включена" in await app.press("support")
    app.at(MON + timedelta(days=42), 8)
    assert "Половина пути" in (await app.tick())[0]


async def test_snooze(app):
    await setup_cycle(app)
    app.at(MON, 21)
    await app.tick()
    assert "Напомню в 21:30" in await app.click("Через 30 минут")
    app.at(MON, 21, 29)
    assert await app.tick() == []
    app.at(MON, 21, 30)
    assert "Остались неотмеченные" in (await app.tick())[0]
    assert await app.tick() == []
    # Отсрочка есть и на экране «Сегодня», а о сделанном больше не напоминаем
    await app.write(ui.TODAY)
    await app.click("Через час")
    await app.click("Тренировка")
    app.at(MON, 22, 30)
    assert await app.tick() == []
    app.at(MON, 23, 30)
    assert "уже завтра" in await app.press("snooze:60")
    # Просроченная отсрочка не всплывает на другой день
    app.at(MON + timedelta(days=2), 21)
    await app.tick()
    await app.press("snooze:60")
    app.at(MON + timedelta(days=3), 0, 30)
    assert await app.tick() == []


async def test_history_and_export(app):
    await setup_cycle(app)
    assert "пока нет" in await app.write("/history")
    app.at(MON)
    await app.write(ui.TODAY)
    await app.click("Тренировка")
    app.at(MON + timedelta(days=6), 19)
    await app.write(ui.REVIEW)
    for answer in ("Бегал <много>", "Дождь", "Зонт", "80,5"):
        await app.write(answer)
    # Досрочное завершение на второй неделе: следующие недели не портят средний процент
    app.at(MON + timedelta(days=8))
    await app.press("finish2")
    app.at(MON + timedelta(days=60))
    text = await app.write(ui.PROGRESS)
    assert "Среднее за завершённые недели: <b>25%</b>" in text and "идёт" not in text
    await app.click("Прошлые циклы")
    text = await app.click("12.01.2026 · 25%")
    assert "12.01.2026–20.01.2026" in text and "80,5 → 77 кг" in text
    assert "Помешало: Дождь" in await app.click("Недели и обзоры")
    assert "Неделя 2" in await app.click("2 ▶️")
    assert [len(r) for r in app.tg.sent[-1].reply_markup.inline_keyboard] == [1, 1]  # дальше листать некуда
    cycle_id = (await app.cycle("finished")).id
    assert "устарела" in await app.press(f"past:{cycle_id}", uid=2)

    # Незаконченная настройка другого пользователя не попадает в чужую выгрузку
    await app.write("/start", 2)
    await app.click("Москва", 2)
    await app.click("Сегодня", 2)
    await app.write("Чужое видение", 2)
    await app.press("export", 2)
    assert "Чужое видение" in app.tg.files["txt"].decode("utf-8-sig")
    await app.press("export")
    text, data = app.tg.files["txt"].decode("utf-8-sig"), json.loads(app.tg.files["json"])
    assert "Бегал <много>" in text and "отметки: 12.01" in text and "неделя 1: 80,5 кг" in text
    assert "Чужое" not in text and "Чужое" not in str(data)
    assert data["user"]["id"] == 1
    assert data["cycles"][0]["goals"][0]["tactics"][0]["completions"][0]["day"] == "2026-01-12"


async def test_import_plan_from_file(app):
    head = "Готово,Дата,День,Действие,Направление,Минут,Неделя\n"
    rows = [f"FALSE,{MON + timedelta(days=7 * w):%d.%m},Пн,Зал <1>,Здоровье,30,{w + 1}\n" for w in range(12)]
    rows += ["FALSE,13.01,Вт,Аренда,Финансы,15,1\n", "FALSE,14.01,Ср,Налог,Финансы,15,1\n"]
    app.at(WED)
    assert "часовой пояс" in await app.upload(head + "".join(rows))
    await app.write("/start")
    await app.click("Москва")
    await app.click("Сегодня")
    await app.write("Моё видение")
    assert "только файлы CSV" in await app.upload("x", name="plan.xlsx")
    assert "Строка 2" in await app.upload(head + "FALSE,99.99,,а,б,1,1")
    # Без подтверждения ничего не меняется
    text = await app.upload(head + "".join(rows))
    assert "Старт: Пн, 12.01.2026" in text and "Здоровье: 12" in text and "Финансы: 2" in text
    assert "настройка удалится" in text and await app.cycle() is None
    await app.click("Отмена")
    assert "устарела" in await app.press("importyes")
    await app.upload(head + "".join(rows))
    assert "План загружен: 14" in await app.click("Загрузить")
    cycle = await app.cycle()
    assert cycle.vision_long == "Моё видение" and await app.cycle(DRAFT) is None
    text = await app.write(ui.GOALS)
    assert "задачи по датам из файла: 2" in text and "Изменить дату" not in str(app.tg.sent[-1].reply_markup)
    assert "изменить нельзя" in await app.press("startask")

    # Обновление плана по ходу цикла сохраняет отметки, показатели и обзоры
    app.at(MON + timedelta(days=1))
    await app.press(f"goalmetric:{cycle.goals[1].id}")
    await app.write("0 22500 AED")
    await app.write(ui.TODAY)
    await app.click("Аренда")
    await app.click("◀️ Пн")
    await app.click("Зал")
    rows[-2] = "FALSE,15.01,Чт,Аренда,Финансы,15,1\n"  # перенесли на другой день: отметка пропадёт
    text = await app.upload(head + "".join(rows))
    assert "обновит текущий план" in text and "Пропадут отметки (1)" in text
    assert p.week_stat(await app.cycle(), 1) == p.Stat(2, 3)
    await app.click("Загрузить")
    cycle = await app.cycle()
    assert p.week_stat(cycle, 1) == p.Stat(1, 3)
    assert cycle.goals[1].target_value == 22500 and cycle.vision_long == "Моё видение"
    assert await app.cycle("finished") is None
    # Другой старт: идущий цикл уходит в историю
    assert "уйдёт в историю" in await app.upload(head + "FALSE,20.01,,Дело,Ц,1,1\n")
    await app.click("Загрузить")
    assert (await app.cycle("finished")).start == MON
    assert (await app.cycle()).start == date(2026, 1, 20)
