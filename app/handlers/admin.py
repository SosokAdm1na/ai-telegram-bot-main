import asyncio
from datetime import datetime
from zoneinfo import ZoneInfo

from aiogram import Router, types
from aiogram.exceptions import TelegramRetryAfter, TelegramForbiddenError, TelegramBadRequest

from app.config import cfg
from app.db import ensure_user, get_state, set_broadcast_state, get_stats, get_user_ids
from app.filters import AwaitingBroadcastFilter
from app.keyboards import broadcast_kb
from app.services.cleanup import upsert_panel

router = Router()

try:
    TZ = ZoneInfo("Europe/Riga")
except Exception:
    TZ = ZoneInfo("UTC")


def _today_key() -> str:
    return datetime.now(TZ).date().isoformat()


def broadcast_info_text(stats: dict, pending: str | None) -> str:
    base = (
        " **Broadcast (админ)**\n\n"
        f" Всего пользователей: **{stats['total_users']}**\n"
        f"⚡ Активных сегодня: **{stats['active_today']}**\n\n"
        "Как это работает:\n"
        "1) Нажми **«Ввести текст»** → затем отправь обычным сообщением текст рассылки.\n"
        "2) Нажми **«Предпросмотр»** — увидишь, как пост будет выглядеть.\n"
        "3) Нажми **«Отправить всем»** — начнётся рассылка.\n\n"
    )
    if pending:
        base += "✅ Текст рассылки **подготовлен**.\n"
    else:
        base += "⚠️ Текст рассылки **ещё не задан**.\n"
    return base


@router.callback_query(lambda c: (c.data or "").startswith("admin:"))
async def admin_callbacks(cb: types.CallbackQuery):
    await cb.answer()
    uid = cb.from_user.id
    await ensure_user(uid)

    if uid not in cfg.ADMIN_IDS:
        return

    action = (cb.data or "").split(":", 1)[1]
    st = await get_state(uid)

    if action == "broadcast":
        stats = await get_stats(_today_key())
        await upsert_panel(
            bot=cb.message.bot,
            chat_id=cb.message.chat.id,
            user_id=uid,
            text=broadcast_info_text(stats, st.get("pending_broadcast_text")),
            reply_markup=broadcast_kb(),
        )
        return

    if action == "bc_set":
        await set_broadcast_state(uid, awaiting=1, pending_text=st.get("pending_broadcast_text"))
        stats = await get_stats(_today_key())
        await upsert_panel(
            bot=cb.message.bot,
            chat_id=cb.message.chat.id,
            user_id=uid,
            text=broadcast_info_text(stats, st.get("pending_broadcast_text"))
            + "\n\n **Жду текст рассылки.**\nОтправь следующим сообщением текст поста.",
            reply_markup=broadcast_kb(),
        )
        return

    if action == "bc_preview":
        pending = (st.get("pending_broadcast_text") or "").strip()
        stats = await get_stats(_today_key())
        if not pending:
            await upsert_panel(
                bot=cb.message.bot,
                chat_id=cb.message.chat.id,
                user_id=uid,
                text=broadcast_info_text(stats, None) + "\n\n⚠️ Сначала задай текст через **«Ввести текст»**.",
                reply_markup=broadcast_kb(),
            )
            return

        await upsert_panel(
            bot=cb.message.bot,
            chat_id=cb.message.chat.id,
            user_id=uid,
            text=" **Предпросмотр рассылки**\n\n" + pending,
            reply_markup=broadcast_kb(),
        )
        return

    if action == "bc_send":
        pending = (st.get("pending_broadcast_text") or "").strip()
        stats = await get_stats(_today_key())

        if not pending:
            await upsert_panel(
                bot=cb.message.bot,
                chat_id=cb.message.chat.id,
                user_id=uid,
                text=broadcast_info_text(stats, None) + "\n\n⚠️ Нечего отправлять.\nСначала задай текст.",
                reply_markup=broadcast_kb(),
            )
            return

        user_ids = await get_user_ids()
        total = len(user_ids)
        sent = 0
        failed = 0

        await upsert_panel(
            bot=cb.message.bot,
            chat_id=cb.message.chat.id,
            user_id=uid,
            text=f" Запускаю рассылку…\n\nПолучателей: **{total}**",
            reply_markup=broadcast_kb(),
        )

        for i, user_id in enumerate(user_ids, start=1):
            try:
                await cb.message.bot.send_message(user_id, pending)
                sent += 1
            except TelegramForbiddenError:
                failed += 1
            except TelegramBadRequest:
                failed += 1
            except TelegramRetryAfter as e:
                await asyncio.sleep(float(e.retry_after) + 0.5)
                try:
                    await cb.message.bot.send_message(user_id, pending)
                    sent += 1
                except Exception:
                    failed += 1
            except Exception:
                failed += 1

            if i % 25 == 0:
                await asyncio.sleep(0.2)

        stats = await get_stats(_today_key())
        await upsert_panel(
            bot=cb.message.bot,
            chat_id=cb.message.chat.id,
            user_id=uid,
            text=(
                "✅ **Рассылка завершена**\n\n"
                f"Отправлено: **{sent}**\n"
                f"Ошибок/недоступно: **{failed}**\n\n"
                f" Всего пользователей: **{stats['total_users']}**\n"
                f"⚡ Активных сегодня: **{stats['active_today']}**\n"
            ),
            reply_markup=broadcast_kb(),
        )
        return


@router.message(AwaitingBroadcastFilter())
async def admin_broadcast_text_catcher(message: types.Message):
    """Ловит текст рассылки ТОЛЬКО когда реально ждём его."""
    uid = message.from_user.id
    await ensure_user(uid)

    text = (message.text or "").strip()
    if not text:
        await message.answer("Пришли текстом, не файлом 🙂")
        return

    await set_broadcast_state(uid, awaiting=0, pending_text=text)
    stats = await get_stats(_today_key())
    await upsert_panel(
        bot=message.bot,
        chat_id=message.chat.id,
        user_id=uid,
        text=broadcast_info_text(stats, text) + "\n\n✅ Текст сохранён.\nМожешь сделать предпросмотр или отправить всем.",
        reply_markup=broadcast_kb(),
    )