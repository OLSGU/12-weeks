import asyncio
import logging
from datetime import datetime, timedelta

from aiogram import Bot
from aiogram.exceptions import TelegramForbiddenError, TelegramRetryAfter
from sqlalchemy import select

from bot import planning as p
from bot import service, support, ui
from bot.clock import local_now
from bot.config import Config
from bot.models import ACTIVE, Cycle, User

log = logging.getLogger(__name__)
# Если бот был выключен, опоздавшее больше чем на 3 часа сообщение не шлём
GRACE = timedelta(hours=3)
EVENING = "🌙 Остались неотмеченные действия:\n"


def is_due(now: datetime, at, last) -> bool:
    planned = now.replace(hour=at.hour, minute=at.minute, second=0, microsecond=0)
    return last != now.date() and planned <= now < planned + GRACE


def due_views(user: User, cycle: Cycle, now: datetime) -> list:
    """Что отправить сейчас. Сразу помечает отправленным: лучше пропуск, чем повтор."""
    today, week = now.date(), p.week_no(cycle, now.date())
    views = []
    if week > p.WEEKS:
        if not cycle.final_sent and now.time() >= user.morning_at:
            cycle.final_sent = True
            views.append(ui.final_view(cycle, user.pauses, today))
        return views
    if week < 1:
        return views
    if is_due(now, user.morning_at, user.last_morning):
        user.last_morning = today
        note = support.morning_note(user, cycle, today)
        header = f"☀️ Доброе утро!\n\n{note}\n" if note else "☀️ Доброе утро! План на день:\n"
        views.append(ui.day_view(cycle, today, today, header))
    if p.day_index(cycle, today) == 6 and is_due(now, user.review_at, user.last_review):
        user.last_review = today
        if not any(r.week == week for r in cycle.reviews):
            text = (
                f"📝 Неделя {week} заканчивается: {ui.pct(p.week_stat(cycle, week))}.\n\n"
                "Отметьте всё сделанное и проведите обзор, это займёт пять минут."
            )
            views.append((text, ui.kb([ui.btn("Начать обзор", "review")])))
    if is_due(now, user.evening_at, user.last_evening):
        user.last_evening = today
        if p.has_urgent(cycle, today):
            views.append(ui.day_view(cycle, today, today, EVENING, snooze=True))
    if user.snooze_until and user.snooze_until <= now:
        until, user.snooze_until = user.snooze_until, None
        fresh = now - until < GRACE and until.astimezone(now.tzinfo).date() == today
        if fresh and not views and p.has_urgent(cycle, today):
            views.append(ui.day_view(cycle, today, today, EVENING, snooze=True))
    return views


async def deliver(bot: Bot, user_id: int, view) -> None:
    text, markup = view
    try:
        await bot.send_message(user_id, text, reply_markup=markup)
    except TelegramRetryAfter as e:
        await asyncio.sleep(e.retry_after)
        await bot.send_message(user_id, text, reply_markup=markup)


async def tick(bot: Bot, sessions, config: Config) -> None:
    async with sessions() as s:
        query = select(User.id).join(Cycle, Cycle.user_id == User.id)
        ids = (await s.scalars(query.where(Cycle.status == ACTIVE, User.blocked.is_(False)).distinct())).all()
    for user_id in ids:
        if not config.is_allowed(user_id):
            continue
        try:
            async with sessions.begin() as s:
                user = await s.get(User, user_id)
                cycle = await service.get_cycle(s, user_id)
                if user is None or cycle is None or user.paused:
                    continue
                views = due_views(user, cycle, local_now(user))
            for view in views:
                await deliver(bot, user_id, view)
        except TelegramForbiddenError:
            async with sessions.begin() as s:
                if user := await s.get(User, user_id):
                    user.blocked = True
        except Exception:
            log.exception("Не удалось отправить напоминание")


async def run(bot: Bot, sessions, config: Config) -> None:
    while True:
        try:
            await tick(bot, sessions, config)
        except Exception:
            log.exception("Сбой планировщика, повтор через минуту")
        await asyncio.sleep(60 - datetime.now().second % 60)
