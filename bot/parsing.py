"""Разбор того, что пользователь вводит текстом. При ошибке — None."""

import math
import re
from datetime import date, datetime, time
from zoneinfo import ZoneInfo, available_timezones

ZONES = {
    "Калининград": "Europe/Kaliningrad",
    "Москва": "Europe/Moscow",
    "Самара": "Europe/Samara",
    "Екатеринбург": "Asia/Yekaterinburg",
    "Омск": "Asia/Omsk",
    "Новосибирск": "Asia/Novosibirsk",
    "Красноярск": "Asia/Krasnoyarsk",
    "Иркутск": "Asia/Irkutsk",
    "Якутск": "Asia/Yakutsk",
    "Владивосток": "Asia/Vladivostok",
    "Магадан": "Asia/Magadan",
    "Камчатка": "Asia/Kamchatka",
}
_BY_NAME = {z.lower(): z for z in available_timezones()} | {k.lower(): v for k, v in ZONES.items()}


def parse_tz(text: str) -> str | None:
    text = text.strip().lower().replace(" ", "_")
    if m := re.fullmatch(r"(?:utc|gmt)?_?([+-])(\d{1,2})(?::?00)?", text):
        hours = int(m[2])
        # В именах Etc/GMT знак обратный: UTC+3 — это Etc/GMT-3
        name = f"Etc/GMT{'-' if m[1] == '+' else '+'}{hours}" if hours else "Etc/UTC"
        return name if name in available_timezones() else None
    name = _BY_NAME.get(text)
    if name:
        ZoneInfo(name)
    return name


def parse_time(text: str) -> time | None:
    m = re.fullmatch(r"(\d{1,2})[:. ](\d{2})|(\d{1,2})", text.strip())
    if not m:
        return None
    try:
        return time(int(m[1] or m[3]), int(m[2] or 0))
    except ValueError:
        return None


def parse_number(text: str) -> float | None:
    text = re.sub(r"[\s\u00a0]", "", text).replace(",", ".")
    if not re.fullmatch(r"[+-]?\d{1,12}(\.\d+)?", text):
        return None
    value = float(text)
    return value if math.isfinite(value) else None


def parse_metric(text: str) -> tuple[float, float, str] | None:
    """«82 77 кг» → (82, 77, «кг»)."""
    parts = text.split(maxsplit=2)
    if len(parts) < 2:
        return None
    start, target = parse_number(parts[0]), parse_number(parts[1])
    unit = parts[2].strip() if len(parts) == 3 else ""
    # «0 10 000 руб»: пробел внутри числа неоднозначен, лучше переспросить
    if start is None or target is None or start == target or len(unit) > 32 or unit[:1].isdigit():
        return None
    return start, target, unit


def parse_date(text: str, today: date) -> date | None:
    text = text.strip()
    for fmt in ("%d.%m.%Y", "%Y-%m-%d"):
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            pass
    if m := re.fullmatch(r"(\d{1,2})\.(\d{1,2})", text):
        for year in (today.year, today.year + 1):
            try:
                d = date(year, int(m[2]), int(m[1]))
            except ValueError:
                continue
            if d >= today:
                return d
    return None


def parse_full_date(text: str, near: date) -> date | None:
    """Дата с годом или без него. Без года берём тот, при котором дата ближе всего к near."""
    for fmt in ("%d.%m.%Y", "%Y-%m-%d", "%d/%m/%Y"):
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            pass
    if not (m := re.fullmatch(r"(\d{1,2})[./](\d{1,2})", text)):
        return None
    options = []
    for year in (near.year - 1, near.year, near.year + 1):
        try:
            options.append(date(year, int(m[2]), int(m[1])))
        except ValueError:
            pass
    return min(options, key=lambda d: abs((d - near).days), default=None)
