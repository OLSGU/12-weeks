import asyncio

import pytest
from aiogram import Bot
from aiogram.client.session.aiohttp import AiohttpSession
from aiohttp_socks import ProxyError

from bot.config import load_config


@pytest.fixture
def env(monkeypatch):
    monkeypatch.setenv("BOT_TOKEN", "1:x")
    monkeypatch.setenv("DATABASE_URL", "x")
    return monkeypatch


def test_proxy_setting(env):
    env.setenv("TELEGRAM_PROXY", "")
    assert load_config().proxy is None
    env.setenv("TELEGRAM_PROXY", "user:secret@host:1081")
    with pytest.raises(SystemExit) as e:
        load_config()
    assert "secret" not in str(e.value)


@pytest.mark.parametrize("scheme", ["socks5", "http"])
async def test_telegram_requests_go_through_proxy(env, scheme):
    """Прокси получает имя api.telegram.org: и трафик, и DNS идут через него."""
    seen = []

    async def proxy(reader, writer):
        if scheme == "socks5":
            await reader.read(100)
            writer.write(b"\x05\x00")
        seen.append(await reader.read(300))
        writer.close()

    server = await asyncio.start_server(proxy, "127.0.0.1", 0)
    env.setenv("TELEGRAM_PROXY", f"{scheme}://127.0.0.1:{server.sockets[0].getsockname()[1]}")
    bot = Bot("1:x", session=AiohttpSession(proxy=load_config().proxy))
    with pytest.raises(ProxyError):
        await bot.get_me(request_timeout=5)
    await bot.session.close()
    server.close()
    assert b"api.telegram.org" in seen[0]
