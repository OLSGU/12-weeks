from datetime import date, timedelta

import pytest

from bot import importer
from bot import planning as p

TODAY = date(2026, 12, 31)


def csv_plan(*rows, head="Готово,Дата,День,Действие,Направление,Минут,Неделя"):
    return "\n".join([head, *(f"FALSE,{d},,{t},{g},10,1" for d, t, g in rows), ""]).encode()


def titles(cycle, day):
    return [i.tactic.title for i in p.day_items(cycle, day)]


def test_every_task_lands_on_its_date():
    start = date(2027, 1, 3)
    expected, rows = {}, []
    for n in range(84):
        d, week = start + timedelta(days=n), n // 7 + 1
        names = ["ежедневно"]
        names += [f"разовое {n}"] if n % 5 == 0 else []
        names += ["с 3 по 9"] if d.weekday() in (0, 2) and 3 <= week <= 9 else []
        names += ["с перерывом"] if d.weekday() == 5 and week not in (5, 6) else []
        expected[d] = sorted(names)
        rows += [(f"{d:%d.%m}", t, "Ц") for t in names]
    plan = importer.parse(csv_plan(*rows, ("28.03", "поздно", "Ц")), TODAY)
    cycle = importer.build(1, plan)
    assert cycle.start == start and plan["late"] == 1 and plan["total"] == len(rows)
    assert {d: sorted(titles(cycle, d)) for d in expected} == expected


def test_year_and_formats():
    parse = importer.parse
    assert parse(csv_plan(("28.12", "а", "Ц"), ("04.01", "б", "Ц")), TODAY)["start"] == "2026-12-28"
    other = "Направление;Действие;Дата\nЦ;Дело, важное;04.01.2027\n".encode("cp1251")
    assert parse(other, TODAY)["tasks"] == [["Ц", "Дело, важное", [0], 1, 1]]
    assert parse(csv_plan(("04.01", "а", "Ц"), ("04.01", "а", "Ц")), TODAY)["duplicates"] == 1


@pytest.mark.parametrize(
    "raw, message",
    [
        ("Дата,Действие\n01.01,а".encode(), "направление"),
        (csv_plan(("32.01", "а", "Ц")), "Строка 2"),
        (csv_plan(("04.01", "", "Ц")), "Строка 2"),
        (csv_plan(("04.01.2020", "а", "Ц")), "04.01.2020"),
        (csv_plan(), "нет задач"),
        (b"", "не хватает"),
        ("Дата,Действие,Направление\n04.01".encode(), "Строка 2"),
        (csv_plan(*[("04.01", f"т{i}", "Ц") for i in range(31)]), "больше 30"),
        (csv_plan(*[("04.01", "т", f"Ц{i}") for i in range(11)]), "больше 10"),
        (csv_plan(("04.01", "т" * 200, "Ц")), "длиннее"),
    ],
)
def test_bad_files(raw, message):
    with pytest.raises(importer.PlanError, match=message):
        importer.parse(raw, TODAY)
