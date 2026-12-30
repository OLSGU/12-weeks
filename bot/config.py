import os
from dataclasses import dataclass


@dataclass(frozen=True)
class Config:
    token: str
    database_url: str
    open_access: bool
    allowed_ids: frozenset[int]
    proxy: str | None = None

    def is_allowed(self, user_id: int) -> bool:
        return self.open_access or user_id in self.allowed_ids


def load_config() -> Config:
    mode = os.environ.get("ACCESS_MODE", "allowlist").strip().lower()
    if mode not in ("allowlist", "open"):
        raise SystemExit("ACCESS_MODE должен быть allowlist или open")
    token = os.environ.get("BOT_TOKEN", "").strip()
    url = os.environ.get("DATABASE_URL", "").strip()
    if not token or not url:
        raise SystemExit("Нужны переменные BOT_TOKEN и DATABASE_URL")
    try:
        ids = frozenset(int(x) for x in os.environ.get("ALLOWED_IDS", "").replace(",", " ").split())
    except ValueError:
        raise SystemExit("ALLOWED_IDS: нужны числовые Telegram ID через запятую") from None
    proxy = os.environ.get("TELEGRAM_PROXY", "").strip() or None
    # Сам адрес не печатаем: в нём может быть пароль
    if proxy and not proxy.startswith(("socks5://", "socks4://", "http://")):
        raise SystemExit("TELEGRAM_PROXY должен начинаться с socks5://, socks4:// или http://")
    return Config(token, url, mode == "open", ids, proxy)
