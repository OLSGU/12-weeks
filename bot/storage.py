from collections.abc import Mapping
from typing import Any

from aiogram.fsm.state import State
from aiogram.fsm.storage.base import BaseStorage, StorageKey

from bot.models import FsmState


class DbStorage(BaseStorage):
    def __init__(self, sessions):
        self.sessions = sessions

    @staticmethod
    def key(key: StorageKey) -> str:
        return f"{key.chat_id}:{key.user_id}"

    async def _put(self, key: StorageKey, **values) -> None:
        async with self.sessions.begin() as s:
            row = await s.get(FsmState, self.key(key))
            if row is None:
                row = FsmState(key=self.key(key), state=None, data={})
                s.add(row)
            for name, value in values.items():
                setattr(row, name, value)
            if row.state is None and not row.data:
                if row in s.new:
                    s.expunge(row)
                else:
                    await s.delete(row)

    async def _row(self, key: StorageKey) -> FsmState | None:
        async with self.sessions() as s:
            return await s.get(FsmState, self.key(key))

    async def set_state(self, key: StorageKey, state=None) -> None:
        await self._put(key, state=state.state if isinstance(state, State) else state)

    async def get_state(self, key: StorageKey) -> str | None:
        row = await self._row(key)
        return row.state if row else None

    async def set_data(self, key: StorageKey, data: Mapping[str, Any]) -> None:
        await self._put(key, data=dict(data))

    async def get_data(self, key: StorageKey) -> dict[str, Any]:
        row = await self._row(key)
        return dict(row.data) if row else {}

    async def close(self) -> None:
        pass
