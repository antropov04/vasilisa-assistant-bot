"""
services/web_search.py — поиск в интернете через Perplexity/Sonar (OpenRouter).
"""
import logging
import re

import httpx
import redis.asyncio as aioredis

from config import REDIS_URL, USER_CONFIG

logger = logging.getLogger(__name__)

_OPENROUTER_URL = "https://openrouter.ai/api/v1/chat/completions"
_MODEL          = "perplexity/sonar"
_TIMEOUT        = 30.0

_SYSTEM = (
    "Отвечай по-русски чётко и конкретно на заданный вопрос.\n"
    "Используй актуальные данные из интернета.\n"
    "Отвечай именно про то о чём спрашивают — не обобщай и не переключайся на другие темы.\n"
    "Если спрашивают про биткоин или криптовалюту — отвечай про биткоин и крипту с реальными ценами и прогнозами.\n"
    "В конце укажи: 🟢 Высокий / 🟡 Средний / 🔴 Низкий уровень уверенности.\n"
    "Используй только Telegram HTML теги <b> <i>. Никакого Markdown."
)

_FALLBACK_MSG = "Не могу сейчас выполнить поиск, попробуй через минуту."


def _clean_sonar_response(text: str) -> str:
    text = re.sub(r"\[\d+\]", "", text)
    text = re.sub(r"  +", " ", text)
    return text.strip()



async def search_and_verify(user_id: int, query: str) -> str:
    """
    Ищет информацию через Perplexity/Sonar (OpenRouter).

    Возвращает текст ответа.
    При сетевой ошибке — логирует и возвращает _FALLBACK_MSG.
    """
    config = USER_CONFIG.get(user_id)
    if not config:
        raise ValueError(f"No API config for user_id={user_id}")

    # Поддерживаем оба варианта ключа
    api_key: str = config.get("openrouter_key") or config.get("key", "")
    if not api_key:
        raise ValueError(f"No API key for user_id={user_id}")

    payload = {
        "model": _MODEL,
        "messages": [
            {"role": "system", "content": _SYSTEM},
            {"role": "user",   "content": f"Вопрос пользователя: {query}\n\nДай точный ответ именно на этот вопрос."},
        ],
    }
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type":  "application/json",
    }

    logger.info("Search query: user=%s query=%r", user_id, query[:100])
    try:
        async with httpx.AsyncClient(timeout=_TIMEOUT) as client:
            resp = await client.post(_OPENROUTER_URL, headers=headers, json=payload)
    except (httpx.TimeoutException, httpx.ConnectError, httpx.NetworkError) as exc:
        logger.error(
            "Perplexity/Sonar network error: user=%s query=%r error=%r",
            user_id, query[:80], exc,
            exc_info=True,
        )
        return _FALLBACK_MSG

    if resp.status_code != 200:
        logger.error(
            "Perplexity/Sonar API error: status=%s user=%s body=%s",
            resp.status_code, user_id, resp.text[:400],
        )
        return _FALLBACK_MSG

    data   = resp.json()
    answer = data["choices"][0]["message"]["content"].strip()
    answer = _clean_sonar_response(answer)

    logger.info(
        "Search result: user=%s model=%s tokens=%s query=%r preview=%r",
        user_id,
        data.get("model", _MODEL),
        data.get("usage", {}).get("total_tokens", "?"),
        query[:80],
        answer[:100],
    )

    # Сохраняем результат в Redis для контекстных follow-up вопросов
    try:
        _rc = aioredis.from_url(REDIS_URL)
        await _rc.set(f"last_search:{user_id}", answer, ex=1800)
        await _rc.aclose()
        logger.debug("Search cached: user=%s ttl=1800s", user_id)
    except Exception as _re:
        logger.warning("Redis cache failed: user=%s error=%r", user_id, _re)

    return answer
