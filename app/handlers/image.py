import base64
import logging
from aiogram import Router, types

from app.constants import Modes, IMG_FAST_MODEL_ID
from app.db import ensure_user, set_last_prompt
from app.filters import ModeFilter
from app.handlers.common import can_user_send
from app.openrouter import call_openrouter

router = Router()
log = logging.getLogger(__name__)


def _extract_first_image(resp: dict) -> tuple[bytes | None, str | None]:
    """
    Возвращает (image_bytes, image_url).
    - Если это data:image/...;base64, -> вернём bytes
    - Если это обычная ссылка -> вернём url
    """
    try:
        msg = resp["choices"][0]["message"]
    except Exception:
        return None, None

    images = msg.get("images")
    if not isinstance(images, list) or not images:
        return None, None

    item = images[0] if isinstance(images[0], dict) else None
    if not item:
        return None, None

    # Вариант A: { "image_url": { "url": "data:image/png;base64,...." } }
    url = None
    if isinstance(item.get("image_url"), dict):
        url = item["image_url"].get("url")

    # Вариант B: { "url": "..." }
    url = url or item.get("url")

    # Вариант C: { "b64_json": "...." } / { "base64": "...." }
    b64 = item.get("b64_json") or item.get("base64")

    if isinstance(url, str) and url.startswith("data:image/") and "," in url:
        b64part = url.split(",", 1)[1]
        try:
            return base64.b64decode(b64part), None
        except Exception:
            return None, None

    if isinstance(b64, str) and b64.strip():
        try:
            return base64.b64decode(b64.strip()), None
        except Exception:
            return None, None

    if isinstance(url, str) and url.strip():
        return None, url.strip()

    return None, None


@router.message(ModeFilter(Modes.IMAGE))
async def image_handler(message: types.Message):
    uid = message.from_user.id
    await ensure_user(uid)

    prompt = (message.text or "").strip()
    if not prompt:
        return

    ok, reason = await can_user_send(uid)
    if not ok:
        await message.answer(reason)
        return

    await set_last_prompt(uid, prompt)
    progress = await message.answer("Генерирую изображение…")

    try:
        # ВАЖНО: modalities для image-generation моделей OpenRouter
        payload = {
            "model": IMG_FAST_MODEL_ID,
            "modalities": ["image", "text"],
            "messages": [
                {
                    "role": "user",
                    "content": [{"type": "text", "text": prompt}],
                }
            ],
            # небольшие токены под сопроводительный текст, если он будет
            "max_tokens": 200,
        }

        resp = await call_openrouter(payload)

        img_bytes, img_url = _extract_first_image(resp)

        if img_bytes:
            await message.answer_photo(types.BufferedInputFile(img_bytes, filename="image.png"))
            await progress.delete()
            return

        if img_url:
            await message.answer_photo(photo=img_url)
            await progress.delete()
            return

        # Дебаг-лог: что пришло (обрезаем, чтобы не засорять)
        msg = resp.get("choices", [{}])[0].get("message", {})
        log.warning("No image in response. message keys=%s", list(msg.keys()))
        if isinstance(msg.get("content"), str):
            log.warning("Model text content (trunc): %s", msg["content"][:300])

        await progress.edit_text(
            "Не получилось получить изображение от провайдера.\n"
            "Попробуй переформулировать запрос."
        )

    except Exception as e:
        log.exception("Image generation failed: %s", e)
        try:
            await progress.edit_text(f"Ошибка генерации изображения.\n{e}")
        except Exception:
            pass