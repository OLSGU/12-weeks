from aiogram import Router

from bot.handlers import goals, history, importing, menu, review, settings, setup


def build_router() -> Router:
    router = Router()
    # menu — первым: кнопки меню и команды прерывают незаконченный ввод
    # menu.fallback — последним: отвечает на всё неузнанное
    router.include_routers(
        menu.router,
        importing.router,
        setup.router,
        goals.router,
        review.router,
        settings.router,
        history.router,
        menu.fallback,
    )
    return router
