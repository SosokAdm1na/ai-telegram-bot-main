from __future__ import annotations

from aiogram.filters import BaseFilter
from aiogram.types import Message

from app.config import cfg
from app.constants import Modes
from app.db import get_state


class ModeFilter(BaseFilter):
    """Пропускает сообщение только если у пользователя выбран нужный режим."""

    def __init__(self, mode: str):
        self.mode = mode

    async def __call__(self, message: Message) -> bool:
        if not message.from_user:
            return False
        st = await get_state(message.from_user.id)
        cur = st.get("mode") or Modes.CHAT
        return cur == self.mode


class AwaitingBroadcastFilter(BaseFilter):
    """Пропускает сообщение только если:
    - пользователь админ
    - включён режим ожидания текста рассылки
    """

    async def __call__(self, message: Message) -> bool:
        if not message.from_user:
            return False
        uid = message.from_user.id
        if uid not in cfg.ADMIN_IDS:
            return False
        st = await get_state(uid)
        return int(st.get("awaiting_broadcast") or 0) == 1