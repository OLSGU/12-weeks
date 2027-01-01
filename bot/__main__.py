import asyncio
import logging

from aiogram import Bot
from aiogram.client.default import DefaultBotProperties
from aiogram.client.session.aiohttp import AiohttpSession
from aiogram.types import BotCommand
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from bot import scheduler
from bot.app import build_dispatcher
from bot.config import load_config


async def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    config = load_config()
    if not config.open_access and not config.allowed_ids:
        logging.warning("ALLOWED_IDS пуст: бот никому не доступен. Напишите ему /start, чтобы узнать свой ID")
    engine = create_async_engine(config.database_url, pool_pre_ping=True)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    session = AiohttpSession(proxy=config.proxy)
    bot = Bot(config.token, session=session, default=DefaultBotProperties(parse_mode="HTML"))
    dp = build_dispatcher(sessions, config)
    await bot.set_my_commands(
        [
            BotCommand(command="today", description="План на сегодня"),
            BotCommand(command="settings", description="Настройки"),
            BotCommand(command="import", description="Загрузить план из таблицы"),
            BotCommand(command="history", description="Прошлые циклы"),
            BotCommand(command="method", description="О методике"),
            BotCommand(command="help", description="Как это работает"),
            BotCommand(command="cancel", description="Прервать ввод"),
        ]
    )
    reminders = asyncio.create_task(scheduler.run(bot, sessions, config))
    try:
        await dp.start_polling(bot)
    finally:
        reminders.cancel()
        await engine.dispose()


asyncio.run(main())
