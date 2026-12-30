from datetime import date, datetime, time

from sqlalchemy import (
    JSON,
    BigInteger,
    Date,
    DateTime,
    Float,
    ForeignKey,
    String,
    Text,
    UniqueConstraint,
    true,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

DRAFT, ACTIVE, FINISHED = "draft", "active", "finished"
ONCE, DAYS, WEEKLY = "once", "days", "weekly"


class Base(DeclarativeBase):
    pass


def children(order_by: str):
    return relationship(
        cascade="all, delete-orphan", passive_deletes=True, lazy="selectin", order_by=order_by
    )


class User(Base):
    __tablename__ = "users"
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=False)
    tz: Mapped[str | None] = mapped_column(String(64))
    morning_at: Mapped[time] = mapped_column(default=time(8, 0))
    evening_at: Mapped[time] = mapped_column(default=time(21, 0))
    review_at: Mapped[time] = mapped_column(default=time(19, 0))
    # Дата последней отправки по часам пользователя: защита от повторов после перезапуска
    last_morning: Mapped[date | None]
    last_evening: Mapped[date | None]
    last_review: Mapped[date | None]
    snooze_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    blocked: Mapped[bool] = mapped_column(default=False)
    support: Mapped[bool] = mapped_column(default=True, server_default=true())
    pauses: Mapped[list["Pause"]] = children("Pause.id")

    @property
    def paused(self) -> bool:
        return any(p.end is None for p in self.pauses)


class Pause(Base):
    """Пауза, обе границы включительно. Открытая пауза — end is None."""

    __tablename__ = "pauses"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    start: Mapped[date]
    end: Mapped[date | None]


class Cycle(Base):
    __tablename__ = "cycles"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    status: Mapped[str] = mapped_column(String(16), default=DRAFT)
    start: Mapped[date | None]
    ended: Mapped[date | None]  # когда цикл завершили, в том числе досрочно
    vision_long: Mapped[str | None] = mapped_column(Text)
    vision_12: Mapped[str | None] = mapped_column(Text)
    lessons: Mapped[str | None] = mapped_column(Text)
    carry_done: Mapped[bool] = mapped_column(default=False)
    final_sent: Mapped[bool] = mapped_column(default=False)
    goals: Mapped[list["Goal"]] = children("Goal.id")
    reviews: Mapped[list["Review"]] = children("Review.week")

    @property
    def open_goals(self) -> list["Goal"]:
        return [g for g in self.goals if not g.archived]

    @property
    def tactics(self) -> list["Tactic"]:
        return [t for g in self.goals for t in g.tactics]


class Goal(Base):
    __tablename__ = "goals"
    id: Mapped[int] = mapped_column(primary_key=True)
    cycle_id: Mapped[int] = mapped_column(ForeignKey("cycles.id", ondelete="CASCADE"), index=True)
    title: Mapped[str] = mapped_column(Text)
    unit: Mapped[str] = mapped_column(String(32), default="")
    start_value: Mapped[float] = mapped_column(Float)
    target_value: Mapped[float] = mapped_column(Float)
    archived: Mapped[bool] = mapped_column(default=False)
    tactics: Mapped[list["Tactic"]] = children("Tactic.id")
    measurements: Mapped[list["Measurement"]] = children("Measurement.week")


class Tactic(Base):
    """Действие. Меняя расписание, старую строку закрываем датой `until` и создаём новую,
    поэтому проценты прошлых недель не пересчитываются."""

    __tablename__ = "tactics"
    id: Mapped[int] = mapped_column(primary_key=True)
    goal_id: Mapped[int] = mapped_column(ForeignKey("goals.id", ondelete="CASCADE"), index=True)
    title: Mapped[str] = mapped_column(Text)
    kind: Mapped[str] = mapped_column(String(16))
    week: Mapped[int | None]  # для once: номер недели 1–12
    days: Mapped[list | None] = mapped_column(JSON)  # для days: 0 = понедельник
    times: Mapped[int | None]  # для weekly: N раз в неделю
    since: Mapped[date] = mapped_column(Date)
    until: Mapped[date | None]
    completions: Mapped[list["Completion"]] = children("Completion.day")


class Completion(Base):
    __tablename__ = "completions"
    __table_args__ = (UniqueConstraint("tactic_id", "day"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    tactic_id: Mapped[int] = mapped_column(ForeignKey("tactics.id", ondelete="CASCADE"))
    day: Mapped[date]


class Measurement(Base):
    __tablename__ = "measurements"
    __table_args__ = (UniqueConstraint("goal_id", "week"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    goal_id: Mapped[int] = mapped_column(ForeignKey("goals.id", ondelete="CASCADE"))
    week: Mapped[int]
    value: Mapped[float] = mapped_column(Float)


class Review(Base):
    __tablename__ = "reviews"
    __table_args__ = (UniqueConstraint("cycle_id", "week"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    cycle_id: Mapped[int] = mapped_column(ForeignKey("cycles.id", ondelete="CASCADE"))
    week: Mapped[int]
    went_well: Mapped[str] = mapped_column(Text)
    obstacles: Mapped[str] = mapped_column(Text)
    changes: Mapped[str] = mapped_column(Text)


class FsmState(Base):
    """Незаконченный диалог: хранится в базе, чтобы пережить перезапуск бота."""

    __tablename__ = "fsm_states"
    key: Mapped[str] = mapped_column(String(128), primary_key=True)
    state: Mapped[str | None] = mapped_column(String(128))
    data: Mapped[dict] = mapped_column(JSON, default=dict)
