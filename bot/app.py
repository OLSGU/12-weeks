import logging

from aiogram import BaseMiddleware, Dispatcher
from aiogram.fsm.storage.memory import SimpleEventIsolation
from aiogram.types import CallbackQuery, ErrorEvent, Message

from bot import service
from bot.config import Config
from bot.handlers import build_router
from bot.storage import DbStorage

log = logging.getLogger(__name__)


class Context(BaseMiddleware):
    """Проверка доступа, транзакция на одно событие и данные пользователя."""

    def __init__(self, sessions, config: Config):
        self.sessions, self.config = sessions, config

    async def __call__(self, handler, event: Message | CallbackQuery, data):
        person = event.from_user
        chat = event.chat if isinstance(event, Message) else event.message and event.message.chat
        if person is None or (chat and chat.type != "private"):
            return None
        if not self.config.is_allowed(person.id):
            text = f"Бот работает по приглашениям. Передайте владельцу ваш ID: {person.id}"
            await event.answer(text, **({"show_alert": True} if isinstance(event, CallbackQuery) else {}))
            return None
        if isinstance(event, CallbackQuery):
            await event.answer()
        async with self.sessions.begin() as s:
            user = await service.get_user(s, person.id)
            user.blocked = False
            return await handler(event, data | {"s": s, "user": user})


async def on_error(event: ErrorEvent) -> bool:
    log.error("Ошибка обработки сообщения", exc_info=event.exception)
    source = event.update.message or event.update.callback_query
    if source:
        try:
            await source.bot.send_message(
                source.from_user.id, "Что-то пошло не так. Попробуйте ещё раз или /start"
            )
        except Exception:
            log.exception("Не удалось сообщить об ошибке")
    return True


def build_dispatcher(sessions, config: Config) -> Dispatcher:
    # Изоляция: события одного пользователя обрабатываются по очереди, двойные нажатия безопасны
    dp = Dispatcher(storage=DbStorage(sessions), events_isolation=SimpleEventIsolation())
    context = Context(sessions, config)
    dp.message.outer_middleware(context)
    dp.callback_query.outer_middleware(context)
    dp.errors.register(on_error)
    dp.include_router(build_router())
    return dp
