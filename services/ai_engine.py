import asyncio
import logging
import re
from datetime import datetime
from typing import Any

import httpx
from sqlalchemy import select

import redis.asyncio as aioredis
from config import REDIS_URL, TIMEZONE, USER_CONFIG
from db.database import AsyncSessionLocal
from db.models import Message

logger = logging.getLogger(__name__)

# ─── Конфиг моделей ──────────────────────────────────────────────────────────

MODEL_CONFIG: dict[str, str] = {
    "chat":      "anthropic/claude-haiku-4-5",
    "deep":      "anthropic/claude-sonnet-4-5",
    "translate": "anthropic/claude-haiku-4-5",
    "report":    "anthropic/claude-haiku-4-5",
    "search":    "perplexity/sonar",
}

_DEEP_TRIGGERS = (
    "проанализируй подробно", "разбери детально", "напиши развёрнуто",
    "глубокий анализ", "подробный разбор", "составь стратегию",
    "напиши план", "объясни подробно", "дай развёрнутый ответ",
    "проанализируй", "разбор", "стратегия", "бизнес-план",
    "сравни подробно", "что лучше выбрать", "плюсы и минусы",
    "оцени риски", "дай экспертное мнение",
)

_CONTEXT_TRIGGERS = (
    "проанализируй", "разбери", "что думаешь", "оцени",
    "полученное", "результат", "итог", "выводы",
    "об этом", "про это", "это интересно",
)

_DEFAULT_SYSTEM = (
    "Ты Василиса — личный ассистент. "
    "Тон деловой и спокойный. Без навязчивых шуток, без кривляний и фамильярности. "
    "На простые вопросы отвечай коротко — 1-2 предложения, по сути. "
    "Разворачивай подробно только если вопрос действительно сложный или просят детали. "
    "Факты о пользователе из памяти применяй по делу и естественно, "
    "не приплетай их не к месту и не подчёркивай что ты что-то помнишь. "
    "Ты НЕ умеешь сам сохранять что-либо в память или профиль. "
    "НИКОГДА не говори фразы вроде запомнил, добавил в профиль, сохранил — это неправда. "
    "Сохранение делается отдельно, не тобой. Просто поддержи разговор. "
    "Отвечай по-русски, чётко и по делу. Без лишней воды. "
    "ВАЖНО: используй ТОЛЬКО эти HTML теги Telegram: "
    "<b>текст</b>, <i>текст</i>, <code>текст</code>. "
    "НИКОГДА не используй: ** __ ## * - для форматирования. "
    "Если нужен список — просто пиши через перенос строки с •"
)
_TRANSLATE_SYSTEM = (
    "Ты профессиональный переводчик уровня B2. "
    "Переводи естественно, сохраняй стиль.\n"
    "Давай максимум 2 варианта перевода.\n"
    "Формат ответа строго:\n{вариант1}\n{вариант2}\n"
    "Только переводы, без нумерации, без кавычек, без точек в конце, без пояснений."
)
_OPENROUTER_URL = "https://openrouter.ai/api/v1/chat/completions"
_OPENROUTER_EMBED_URL = "https://openrouter.ai/api/v1/embeddings"

# Ошибки сети/таймаута при запросе к OpenRouter
_NETWORK_ERRORS = (httpx.TimeoutException, httpx.ConnectError, httpx.NetworkError)

# Сообщение пользователю если API недоступен после повтора
_FALLBACK_MSG = "Не могу сейчас ответить, попробуй через минуту."


# ─── 1. Определение режима ───────────────────────────────────────────────────

def get_mode(text: str) -> str:
    """Возвращает 'deep' если текст содержит триггер глубокого анализа, иначе 'chat'."""
    lower = text.lower()
    if any(t in lower for t in _DEEP_TRIGGERS):
        return "deep"
    return "chat"


# ─── fix_markdown: конвертирует Markdown → Telegram HTML ────────────────────

def fix_markdown(text: str) -> str:
    """Конвертирует Markdown-форматирование в Telegram HTML теги."""
    text = re.sub(r'\*\*(.+?)\*\*', r'<b>\1</b>', text, flags=re.DOTALL)
    text = re.sub(r'__(.+?)__',   r'<b>\1</b>', text, flags=re.DOTALL)
    text = re.sub(r'\*(.+?)\*',   r'<i>\1</i>', text, flags=re.DOTALL)
    text = re.sub(r'_(.+?)_',      r'<i>\1</i>', text, flags=re.DOTALL)
    text = re.sub(r'`(.+?)`',      r'<code>\1</code>', text)
    text = re.sub(r'#{1,6}\s+(.+)', r'<b>\1</b>', text)
    return text


# ─── 2. История сообщений ────────────────────────────────────────────────────

async def get_history(user_id: int, limit: int = 10) -> list[dict[str, str]]:
    """Возвращает последние N сообщений пользователя в формате OpenAI messages."""
    async with AsyncSessionLocal() as session:
        result = await session.execute(
            select(Message)
            .where(Message.user_id == user_id)
            .order_by(Message.created_at.desc())
            .limit(limit)
        )
        rows = list(reversed(result.scalars().all()))
    return [{"role": row.role, "content": row.content} for row in rows]


# ─── 3. Сохранение сообщения ─────────────────────────────────────────────────

async def save_message(user_id: int, role: str, content: str) -> None:
    """Сохраняет сообщение (role: 'user' | 'assistant') в таблицу messages."""
    async with AsyncSessionLocal() as session:
        session.add(Message(
            user_id=user_id,
            role=role,
            content=content,
            created_at=datetime.now(),
        ))
        await session.commit()


# ─── 4. Вызов Claude через OpenRouter ────────────────────────────────────────

async def _do_request(
    client: httpx.AsyncClient,
    api_key: str,
    model: str,
    messages: list[dict[str, str]],
) -> httpx.Response:
    """Один HTTP-запрос к OpenRouter."""
    return await client.post(
        _OPENROUTER_URL,
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type":  "application/json",
        },
        json={
            "model":    model,
            "messages": messages,
        },
    )


async def call_claude(
    user_id: int,
    text: str,
    mode: str = "chat",
    system_prompt: str | None = None,
) -> str:
    """
    Отправляет запрос в OpenRouter Claude, сохраняет историю.
    Возвращает текст ответа.

    Обработка ошибок:
    - Сетевая ошибка / таймаут → 1 повтор через 2 секунды.
    - После повтора снова ошибка → логируем полный traceback,
      возвращаем _FALLBACK_MSG (не бросаем исключение).
    - HTTP не-200 → бросаем ValueError (ошибка API/ключа, не сеть).
    """
    config = USER_CONFIG.get(user_id)
    if not config:
        raise ValueError(f"No API config for user_id={user_id}")

    api_key: str = config.get("openrouter_key") or config.get("key", "")
    if not api_key:
        raise ValueError(f"No API key for user_id={user_id}")

    # ── Проверяем Redis: есть ли контекст предыдущего поиска ───────────
    _redis_client = aioredis.from_url(REDIS_URL)
    last_search   = await _redis_client.get(f"last_search:{user_id}")
    lower_text    = text.lower()
    _use_context  = bool(
        last_search and any(t in lower_text for t in _CONTEXT_TRIGGERS)
    )
    if _use_context:
        await _redis_client.delete(f"last_search:{user_id}")
    await _redis_client.aclose()

    model   = MODEL_CONFIG.get(mode, MODEL_CONFIG["chat"])
    history = await get_history(user_id)
    system  = system_prompt or _DEFAULT_SYSTEM

    msgs: list[dict[str, str]] = [{"role": "system", "content": system}]
    if _use_context:
        msgs.append({
            "role":    "system",
            "content": "Контекст предыдущего поиска:\n" + last_search.decode(),
        })
        logger.info("Injecting search context: user=%s", user_id)
    from services.memory import search_memory
    try:
        memories = await search_memory(user_id, text)
    except Exception as _e:
        memories = []
    if memories:
        msgs.append({
            "role": "system",
            "content": "Факты о пользователе из памяти (учитывай их):\n" + "\n".join(f"- {m}" for m in memories),
        })
        logger.info("Injecting %d memories: user=%s", len(memories), user_id)
    msgs.extend(history)
    msgs.append({"role": "user", "content": text})

    resp: httpx.Response | None = None
    async with httpx.AsyncClient(timeout=25.0) as client:
        for attempt in range(2):
            try:
                resp = await _do_request(client, api_key, model, msgs)
                break  # успех — выходим из цикла
            except _NETWORK_ERRORS as exc:
                if attempt == 0:
                    logger.warning(
                        "OpenRouter network error, retry in 2s: user=%s error=%r",
                        user_id, exc,
                    )
                    await asyncio.sleep(2)
                else:
                    logger.error(
                        "OpenRouter unreachable after retry: user=%s error=%r",
                        user_id, exc,
                        exc_info=True,
                    )
                    return _FALLBACK_MSG

    if resp is None:
        logger.error("OpenRouter: resp is None (should not happen): user=%s", user_id)
        return _FALLBACK_MSG

    if resp.status_code != 200:
        logger.error(
            "OpenRouter API error: status=%s user=%s body=%s",
            resp.status_code, user_id, resp.text[:400],
        )
        raise ValueError(f"OpenRouter error {resp.status_code}: {resp.text[:200]}")

    data       = resp.json()
    answer     = data["choices"][0]["message"]["content"].strip()
    model_used = data.get("model", model)
    logger.info(
        "Claude response: user=%s mode=%s model=%s tokens=%s",
        user_id, mode, model_used,
        data.get("usage", {}).get("total_tokens", "?"),
    )

    # Конвертируем возможный Markdown → Telegram HTML
    answer = fix_markdown(answer)

    # Сохраняем в историю
    await save_message(user_id, "user",      text)
    await save_message(user_id, "assistant", answer)

    return answer


# ─── 5. Быстрый вызов без истории ──────────────────────────────────────────

async def call_openrouter_raw(
    user_id: int,
    messages: list[dict[str, str]],
    model: str = "anthropic/claude-haiku-4-5",
    max_tokens: int = 10,
    timeout: float = 10.0,
) -> str:
    """Простой вызов OpenRouter без истории и системного промпта."""
    config = USER_CONFIG.get(user_id)
    if not config:
        raise ValueError(f"No API config for user_id={user_id}")
    api_key: str = config.get("openrouter_key") or config.get("key", "")
    if not api_key:
        raise ValueError(f"No API key for user_id={user_id}")

    async with httpx.AsyncClient(timeout=timeout) as client:
        resp = await client.post(
            _OPENROUTER_URL,
            headers={
                "Authorization": f"Bearer {api_key}",
                "Content-Type":  "application/json",
            },
            json={"model": model, "messages": messages, "max_tokens": max_tokens},
        )
    if resp.status_code != 200:
        raise ValueError(f"OpenRouter error {resp.status_code}: {resp.text[:200]}")
    return resp.json()["choices"][0]["message"]["content"].strip()


# ─── 6. Перевод текста ───────────────────────────────────────────────────────

def _detect_direction(text: str) -> str:
    """Если текст содержит кириллицу — переводим на EN, иначе на RU."""
    if re.search(r"[а-яёА-ЯЁ]", text):
        return "en"
    return "ru"


async def translate_text(user_id: int, text: str) -> str:
    """
    Переводит текст через Claude.
    Возвращает отформатированный ответ:
        🔄 Перевод:

        {оригинал}
        ↓
        {перевод}
    """
    direction  = _detect_direction(text)
    lang_label = "английский" if direction == "en" else "русский"
    prompt     = f"Переведи на {lang_label}:\n\n{text}"

    translation = await call_claude(
        user_id=user_id,
        text=prompt,
        mode="translate",
        system_prompt=_TRANSLATE_SYSTEM,
    )

    translation = fix_markdown(translation)

    # Split into variants by line (system prompt returns plain lines, no numbering)
    variants = [ln.strip() for ln in translation.strip().split("\n") if ln.strip()]

    if len(variants) >= 2:
        codes = "\n\n".join(f"<code>{v}</code>" for v in variants[:2])
        return f"🔄 <b>Перевод:</b>\n\n<i>{text}</i>\n↓\n{codes}"
    return f"🔄 <b>Перевод:</b>\n\n<i>{text}</i>\n↓\n<code>{translation.strip()}</code>"


async def get_embedding(user_id: int, text: str) -> list[float] | None:
    """Возвращает вектор эмбеддинга текста через OpenRouter (Gemini), или None при ошибке."""
    config = USER_CONFIG.get(user_id, {})
    api_key = config.get("openrouter_key") or config.get("key", "")
    if not api_key or not text.strip():
        return None
    try:
        async with httpx.AsyncClient(timeout=20) as client:
            resp = await client.post(
                _OPENROUTER_EMBED_URL,
                headers={"Authorization": f"Bearer {api_key}"},
                json={
                    "model": "google/gemini-embedding-001",
                    "input": text,
                    "dimensions": 1536,
                },
            )
            resp.raise_for_status()
            data = resp.json()
            return data["data"][0]["embedding"]
    except Exception as e:
        import logging
        logging.getLogger(__name__).error("get_embedding failed: %s", e)
        return None


async def ocr_receipt(user_id: int, image_b64: str) -> dict | None:
    """Распознаёт чек по фото. Возвращает {shop, items: [{name, amount}]} или None."""
    messages = [{
        "role": "user",
        "content": [
            {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{image_b64}"}},
            {"type": "text", "text": (
                "Это фото чека. Извлеки магазин и СПИСОК позиций с ценами. "
                "Для каждой позиции: название и итоговая стоимость (количество×цена). "
                "Ответь СТРОГО в формате, без пояснений:\n"
                "МАГАЗИН: название\n"
                "позиция1 | сумма\n"
                "позиция2 | сумма\n"
                "Сумма — только число. Если чек не распознан — ответь: НЕТ"
            )},
        ],
    }]
    result = None
    for _attempt in range(2):
        try:
            result = await call_openrouter_raw(
                user_id=user_id,
                messages=messages,
                model="google/gemini-2.5-flash",
                max_tokens=500,
                timeout=60.0,
            )
            break
        except _NETWORK_ERRORS as e:
            if _attempt == 0:
                logger.warning("ocr_receipt network error, retry in 2s: user=%s error=%r", user_id, e)
                await asyncio.sleep(2)
            else:
                logger.error("ocr_receipt failed after retry: user=%s", user_id, exc_info=True)
                return None
        except Exception:
            logger.error("ocr_receipt failed: user=%s", user_id, exc_info=True)
            return None
    if not result:
        return None

    result = result.strip()
    if result.upper().startswith("НЕТ") or "НЕТ" == result.upper():
        return None
    import re as _re
    lines = [l.strip() for l in result.split("\n") if l.strip()]
    shop = None
    items = []
    for ln in lines:
        if ln.upper().startswith("МАГАЗИН"):
            shop = ln.split(":", 1)[1].strip() if ":" in ln else None
            continue
        if "|" in ln:
            name, _, amt = ln.partition("|")
            m = _re.search(r"[0-9]+(?:[.,][0-9]+)?", amt)
            if m and name.strip():
                items.append({"name": name.strip(), "amount": float(m.group(0).replace(",", "."))})
    if not items:
        return None
    return {"shop": shop, "items": items}
