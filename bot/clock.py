from datetime import UTC, datetime
from zoneinfo import ZoneInfo


def utcnow() -> datetime:
    return datetime.now(UTC)


def local_now(user) -> datetime:
    return utcnow().astimezone(ZoneInfo(user.tz or "Europe/Moscow"))


def today(user):
    return local_now(user).date()
