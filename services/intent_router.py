import re
from datetime import datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

CHISINAU = ZoneInfo("Europe/Chisinau")

# ─── REPORT: точные совпадения с кнопками (регистр важен) ───────────────────
_REPORT_MAP: dict[str, str] = {
    "✅ Сделано":         "done",
    "❌ Не сделано":      "not_done",
    "💰 Расходы сегодня": "expenses_today",
    "📋 Все задачи":      "all_tasks",
    "📊 Отчёт за месяц":  "monthly_report",
}

# ─── Ключевые слова по интентам ──────────────────────────────────────────────
_CANCEL_WORDS = (
    "удали все", "отмени все", "очисти задачи",  # длинные фразы первыми
    "удали задачу", "убери задачу",
    "отмени",
)
_CANCEL_ALL_WORDS = ("все", "все задачи", "удали все", "отмени все", "очисти задачи")

_REMEMBER_WORDS = (
    "запомни", "запомни что", "запомни себе", "сохрани в память",
    "добавь в память", "запиши в память", "запомни факт",
)
_TASK_WORDS = (
    "напомни", "задача", "нужно", "надо", "сделать",
    "не забудь", "поставь задачу", "добавь задачу",
)
_EXPENSE_WORDS = (
    "потратил", "заплатил", "купил", "расход", "трата",
    "стоило", "обошлось", "израсходовал", "списал",
    "оплатил", "потрачено",
)
_TRANSLATE_WORDS = (
    "переведи", "перевод", "translate", "как сказать по-английски",
    "как сказать по-русски", "что значит", "what does mean",
    "на английский", "на русский", "на украинский",
)
_SEARCH_WORDS = (
    "найди", "поищи", "погода", "прогноз", "температура", "дождь", "снег",
    "курс", "валюта", "цена", "стоимость", "сколько стоит", "котировки",
    "новости", "что происходит", "последние события", "актуально",
    "расписание", "когда открыто", "режим работы", "адрес",
    "посмотри", "проверь", "узнай", "что сейчас", "трафик", "пробки",
    "биткоин", "крипта", "акции", "индекс", "рынок", "что такое",
)
_AI_CHAT_WORDS = (
    "посоветуй", "помоги", "как считаешь", "что думаешь",
    "объясни", "что делать", "спроси", "дай совет",
    "как лучше", "что выбрать", "твоё мнение",
    "помоги разобраться", "не понимаю", "объясни просто",
)
_DEEP_TRIGGERS = (
    "проанализируй подробно", "разбери детально", "напиши развёрнуто",
    "глубокий анализ", "подробный разбор", "составь стратегию",
    "напиши план", "объясни подробно", "дай развёрнутый ответ",
    "проанализируй", "разбор", "стратегия", "бизнес-план",
    "сравни подробно", "что лучше выбрать", "плюсы и минусы",
    "оцени риски", "дай экспертное мнение",
)
_QUERY_NOTES_WORDS = (
    "покажи заметки", "покажи мои заметки", "мои заметки", "все заметки",
    "список заметок", "что в заметках", "что у меня в заметках",
    "показать заметки", "заметки покажи", "посмотреть заметки",
)

_QUERY_TASKS_WORDS = (
    "что ты должен мне напомнить",  # длинные фразы первыми
    "что надо сделать",
    "что ты должен",
    "что запомнил",
    "что запланировано",
    "какие напоминания",
    "какие задачи",
    "покажи задачи",
    "список задач",
    "все задачи",
    "все мои задачи",
    "все дела",
    "что сегодня",
    "мои задачи",
    "что не сделано",
    "что у меня",
)

# ─── Парсер времени ──────────────────────────────────────────────────────────
_TIME_RE = re.compile(
    r"""
    (?:через\s+(?P<minutes>\d+)\s*мин(?:ут(?:у|ы)?|\.?)?)
    |
    (?:через\s+(?P<hours>\d+)\s*час(?:а|ов)?)
    |
    (?:завтра\s+в\s+(?P<tmr_h>\d{1,2})(?:[-:\.](?P<tmr_m>\d{2}))?\s*(?:час(?:ов|а)?\s+)?(?P<tmr_pm>утра|дня|вечера|ночи)?)
    |
    (?:в\s+(?P<h>\d{1,2})(?:[-:\.](?P<m>\d{2}))?\s*(?:час(?:ов|а)?\s+)?(?P<pm>утра|дня|вечера|ночи)?)
    """,
    re.VERBOSE | re.IGNORECASE,
)


def _apply_pm(hour: int, pm: str) -> int:
    """Конвертирует 12-часовой формат в 24-часовой."""
    pm = pm.lower()
    if pm in ("вечера", "дня") and hour < 12:
        return hour + 12
    if pm == "ночи" and hour < 6:
        return hour + 12
    return hour


def _parse_time(text: str) -> datetime | None:
    """
    Извлекает datetime из текста.
    Возвращает timezone-aware datetime в Europe/Chisinau.
    Возвращает None если время не найдено.
    """
    m = _TIME_RE.search(text)
    if not m:
        return None

    now = datetime.now(tz=CHISINAU)

    if m.group("minutes"):  # через N минут
        return now + timedelta(minutes=int(m.group("minutes")))

    if m.group("hours"):  # через N часов
        return now + timedelta(hours=int(m.group("hours")))

    if m.group("tmr_h"):  # завтра в HH[:.]MM [pm]
        hour   = int(m.group("tmr_h"))
        minute = int(m.group("tmr_m") or 0)
        pm     = m.group("tmr_pm") or ""
        hour   = _apply_pm(hour, pm)
        base   = (now + timedelta(days=1)).replace(second=0, microsecond=0)
        return base.replace(hour=hour, minute=minute)

    if m.group("h"):  # в HH[:.]MM [pm]
        hour   = int(m.group("h"))
        minute = int(m.group("m") or 0)
        pm     = m.group("pm") or ""
        hour   = _apply_pm(hour, pm)
        dt     = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
        if dt <= now:  # время уже прошло в Chisinau → следующий день
            dt += timedelta(days=1)
        return dt

    return None


# ─── Парсер суммы ────────────────────────────────────────────────────────────
_AMOUNT_RE = re.compile(
    r"(\d+(?:[.,]\d+)?)\s*(?:руб(?:лей|ля|ь)?|р\.?|₽|\$|usd|eur|€)?",
    re.IGNORECASE,
)


def _parse_amount(text: str) -> float | None:
    m = _AMOUNT_RE.search(text)
    return float(m.group(1).replace(",", ".")) if m else None


# ─── Очистка текста от триггерных слов ──────────────────────────────────────
_STRIP_CHARS = " ,;:–—-"


def _remove_triggers(text: str, triggers: tuple[str, ...]) -> str:
    result = text
    for word in sorted(triggers, key=len, reverse=True):  # длинные фразы первыми
        result = re.sub(rf"(?i)\b{re.escape(word)}\b", "", result)
    return result.strip(_STRIP_CHARS)


# Категории трат по корням слов (A+: быстрый словарь без LLM)
_CATEGORY_ROOTS = {
    "продукты": ["хлеб", "молок", "яйц", "сыр", "масл", "мяс", "куриц", "рыб", "овощ", "фрукт",
                 "картош", "помидор", "огурц", "яблок", "банан", "сахар", "соль", "круп", "греч",
                 "рис", "макарон", "колбас", "сосиск", "творог", "кефир", "йогурт", "сметан",
                 "чай", "кофе зерн", "вода", "сок", "печень", "конфет", "шоколад", "продукт",
                 "окороч", "гриль", "пиво", "курин", "говядин", "свинин", "фарш", "пельмен",
                 "пэт", "лагер", "вино", "винц", "водк", "коньяк", "виск", "ром", "алко", "напит", "квас", "лимонад", "минералк", "майонез", "кетчуп",
                 "соус", "специи", "приправ", "мука", "дрожж", "булк", "батон", "лаваш",
                 "пряник", "вафл", "мармелад", "зефир", "пломбир", "морожен", "сгущен",
                 "тушенк", "консерв", "паштет", "икра", "креветк", "семечк", "орех", "чипс",
                 "сухарик"],
    "аптека": ["лекарств", "таблетк", "аптек", "витамин", "сироп", "мазь", "бинт", "пластыр",
               "градусник", "маск медиц", "антибиотик", "капл", "спрей", "пилюл",
               "бад", "анальгин", "парацетамол", "ношпа", "цитрамон"],
    "одежда/обувь": ["футболк", "штан", "джинс", "куртк", "плать", "юбк", "обув", "ботин",
                     "кроссов", "туфл", "носк", "бель", "шапк", "перчатк", "свитер", "рубашк",
                     "пальт", "сапог", "одежд"],
    "бытовая химия": ["порошок", "мыл", "шампун", "гель", "паст зуб", "зубн", "чист", "моющ",
                      "стиральн", "освежител", "губк", "туалетн бумаг", "пакет мусор",
                      "хлорк", "отбеливат", "кондиционер бель",
                      "dalan", "далан", "fairy", "фейри", "доместос", "ваниш", "сорти",
                      "туалетн", "салфетк"],
    "кафе": ["кафе", "ресторан", "кофейн", "обед", "ужин", "завтрак", "бар", "столов",
             "пицц", "суш", "бургер", "латте", "капучино", "кофе"],
    "транспорт": ["такси", "бензин", "метро", "автобус", "маршрутк", "проезд", "билет",
                  "заправк", "топлив", "парковк", "электричк", "поезд", "трамвай", "троллейбус",
                  "каршеринг", "самокат"],
}

def _guess_category(desc: str | None) -> str:
    if not desc:
        return "прочее"
    d = desc.lower()
    for cat, roots in _CATEGORY_ROOTS.items():
        for r in roots:
            if r in d:
                return cat
    return "прочее"


# ─── Основная функция ────────────────────────────────────────────────────────
def classify(text: str) -> dict[str, Any]:
    """
    Принимает текст сообщения, возвращает словарь с интентом и данными.

    Приоритет: REPORT (exact) → CANCEL_TASK → QUERY_TASKS → TASK → EXPENSE → TRANSLATE → SEARCH → DEEP → AI_CHAT
    Fallback (UNKNOWN) → AI_CHAT
    """
    # SMART_QUERY — сквозной поиск по теме+дате (приоритет выше REPORT/TASK)
    _sq_trig = ("что у меня по", "что по", "покажи всё про", "покажи все про", "найди всё", "найди все",
                "что насчёт", "покупки на", "дела на", "что купить", "что сегодня", "что на завтра",
                "что на сегодня", "по покупк", "что с покупк", "что по делам", "что у меня на",
                "что у меня через", "что через", "что запланировано", "какие планы", "планы на",
                "что в планах", "что предстоит", "мои планы", "что мне нужно")
    _lower_sq = text.lower()
    if any(t in _lower_sq for t in _sq_trig):
        return {"intent": "SMART_QUERY", "raw": text}

    # REPORT — точное совпадение (кнопки)
    if text.strip() in _REPORT_MAP:
        return {"intent": "REPORT", "type": _REPORT_MAP[text.strip()]}

    lower = text.lower()

    # CORRECTION — поправка типа последней записи ("нет, это заметка")
    _corr_trig = ("нет это", "не задача", "не заметка", "не список", "это заметка",
                  "это задача", "это список", "должно быть замет", "должно быть задач",
                  "должно быть список", "переброс", "не туда", "в задачи", "в задачу",
                  "это дело", "это надо сделать", "сделать надо", "это напоминание")
    _has_corr = any(t in lower for t in _corr_trig)
    if _has_corr:
        _target = None
        if "заметк" in lower:
            _target = "note"
        elif "список" in lower or "покупк" in lower:
            _target = "list"
        elif "задач" in lower or "дело" in lower or "напоминан" in lower or "сделать" in lower:
            _target = "task"
        if _target:
            return {"intent": "CORRECTION", "target": _target}

    # QUERY_NOTES — просмотр заметок
    if any(w in lower for w in _QUERY_NOTES_WORDS):
        return {"intent": "QUERY_NOTES"}

    # QUERY_TASKS — запросы о существующих задачах → REPORT all_tasks
    if any(w in lower for w in _QUERY_TASKS_WORDS):
        return {"intent": "REPORT", "type": "all_tasks"}

    # CANCEL_TASK — отмена/удаление задач
    if any(w in lower for w in _CANCEL_WORDS):
        is_all = any(w in lower for w in _CANCEL_ALL_WORDS)
        return {"intent": "CANCEL_TASK", "all": is_all}

    # REMEMBER — сохранить факт в долгосрочную память
    if any(w in lower for w in _REMEMBER_WORDS):
        clean = _remove_triggers(text, _REMEMBER_WORDS)
        return {"intent": "REMEMBER", "text": clean or text.strip()}

    # MARK_DONE — отметить существующую задачу выполненной
    _done_trig = ("сделал", "выполнил", "закрыл задач", "завершил", "сделано задач")
    if any(t in lower for t in _done_trig):
        _clean = text
        for _w in ("сделал", "выполнил", "закрыл", "завершил", "задачу", "задача", "сделано"):
            _clean = _clean.replace(_w, "").replace(_w.capitalize(), "")
        _clean = _clean.strip(" ,.:;")
        return {"intent": "MARK_DONE", "text": _clean}

    # TASK — срабатывает на ключевые слова ИЛИ на временное выражение
    # Исключение: длинный текст с "проанализируй" → DEEP (AI_CHAT)
    _has_time_expr = bool(_TIME_RE.search(lower))
    if any(w in lower for w in _TASK_WORDS) or _has_time_expr:
        # Длинный текст с "проанализируй" → DEEP, не TASK
        if len(text) > 200 and "проанализируй" in lower:
            return {"intent": "AI_CHAT", "text": text.strip()}
        remind_at = _parse_time(lower)
        clean     = _remove_triggers(text, _TASK_WORDS)
        clean     = _TIME_RE.sub("", clean).strip(_STRIP_CHARS)
        return {
            "intent":    "TASK",
            "text":      clean or text.strip(),
            "remind_at": remind_at,
        }

    # DELETE_NOTE — удаление заметки/списка по номеру
    if ("удали" in lower or "убери" in lower or "удалить" in lower) and ("заметк" in lower or "запис" in lower or ("список" in lower and "задач" not in lower)):
        _m = re.search(r"\d+", lower)
        if _m:
            return {"intent": "DELETE_NOTE", "seq_num": int(_m.group())}

    # CHECK_ITEM — отметка пункта купленным/сделанным (раньше EXPENSE, чтобы "хлеб купил в списке" не ушло в траты)
    _check_words = ("купил", "куплено", "готово", "сделал", "сделано", "отметь", "отметить", "вычеркни")
    _list_ref = ("в списк", "в покупк", "пункт", "из списк")
    if any(w in lower for w in _check_words) and any(r in lower for r in _list_ref):
        _seq = None
        _m = re.search(r"\d+", lower)
        if _m:
            _seq = int(_m.group())
        _item = text
        return {"intent": "CHECK_ITEM", "seq_num": _seq, "item": _item or None}

    # EDIT_EXPENSE — правка суммы траты ("не 110 а 100", "измени трату 110 на 100", "исправь трату 110 на 100")
    _edit_trig = ("измени трат", "измени расход", "исправь трат", "исправь расход",
                  "поправь трат", "поправь расход", "не туда сумм")
    _nums = re.findall(r"\d+(?:[.,]\d+)?", lower)
    _is_edit = any(t in lower for t in _edit_trig)
    # паттерн "не N а M" / "не N, а M" (только если есть слово трат/расход/руб поблизости ИЛИ это явная правка)
    _ne_a = re.search(r"не\s+\d+(?:[.,]\d+)?\s*,?\s*а\s+\d+", lower)
    if (_is_edit or _ne_a) and len(_nums) >= 2 and not any(w in lower for w in ("заметк", "список", "задач")):
        _old = float(_nums[0].replace(",", "."))
        _new = float(_nums[1].replace(",", "."))
        return {"intent": "EDIT_EXPENSE", "old_amount": _old, "new_amount": _new}

    # DELETE_EXPENSE — удаление траты ("удали трату 110", "убери расход 110")
    _del_trig = ("удали трат", "удали расход", "убери трат", "убери расход",
                 "удалить трат", "удалить расход", "сотри трат", "сотри расход")
    if any(t in lower for t in _del_trig):
        _amt = _parse_amount(text)
        if _amt is not None:
            return {"intent": "DELETE_EXPENSE", "amount": _amt}

    # EXPENSE
    if any(w in lower for w in _EXPENSE_WORDS):
        amount = _parse_amount(text)
        desc   = _remove_triggers(text, _EXPENSE_WORDS)
        if amount is not None:
            desc = re.sub(
                r"\d+(?:[.,]\d+)?\s*(?:руб(?:лей|ля|ь)?|р\.?|₽|\$|usd|eur|€)?",
                "", desc, count=1, flags=re.IGNORECASE,
            ).strip(_STRIP_CHARS)
        return {
            "intent":      "EXPENSE",
            "amount":      amount,
            "description": desc or None,
            "category":    _guess_category(desc),
        }

    # TRANSLATE
    if any(w in lower for w in _TRANSLATE_WORDS):
        clean = _remove_triggers(text, _TRANSLATE_WORDS)
        return {"intent": "TRANSLATE", "text": clean or text.strip()}

    # SEARCH
    if any(w in lower for w in _SEARCH_WORDS):
        clean = _remove_triggers(text, _SEARCH_WORDS)
        return {"intent": "SEARCH", "query": clean or text.strip()}

    # DEEP — аналитические запросы → AI_CHAT с режимом deep (get_mode подхватит)
    if any(t in lower for t in _DEEP_TRIGGERS):
        return {"intent": "AI_CHAT", "text": text.strip()}

    # AI_CHAT
    if any(w in lower for w in _AI_CHAT_WORDS):
        return {"intent": "AI_CHAT", "text": text.strip()}

    # UNKNOWN → fallback AI_CHAT
    return {"intent": "AI_CHAT", "text": text.strip()}


def classify_multiple(text: str) -> list[dict]:
    """
    Ищет все временные выражения в тексте.
    Если 2+ совпадений -> возвращает список TASK-dict с разными remind_at.
    Если 0-1 -> возвращает [classify(text)].
    """
    matches = list(_TIME_RE.finditer(text.lower()))
    if len(matches) < 2:
        return [classify(text)]

    clean = _TIME_RE.sub("", text).strip(_STRIP_CHARS)
    clean = _remove_triggers(clean, _TASK_WORDS).strip(_STRIP_CHARS)

    result = []
    for m in matches:
        remind_at = _parse_time(m.group(0))
        result.append({
            "intent":    "TASK",
            "text":      clean or text.strip(),
            "remind_at": remind_at,
        })
    return result


async def smart_classify(text: str, user_id: int) -> dict:
    """Использует Claude Haiku для умной классификации интента.
    При ошибке API — fallback к regex classify().
    """
    from services.ai_engine import call_openrouter_raw
    from services.memory import search_corrections

    _now = datetime.now(tz=CHISINAU).strftime("%Y-%m-%d %H:%M (%A)")
    _corr_block = ""
    try:
        _corrs = await search_corrections(user_id, text, limit=5)
        if _corrs:
            _lines = "\n".join(f'"{c["text"]}" → {c["right_intent"]}' for c in _corrs)
            _corr_block = (
                "\nПользователь РАНЕЕ ПОПРАВЛЯЛ классификацию этих похожих фраз. Если текущая фраза похожа на пример ниже по смыслу — ОБЯЗАТЕЛЬНО используй тот же интент, что в поправке, даже если по общим правилам решил бы иначе. Поправки пользователя важнее общих правил:\n"
                + _lines + "\n"
            )
    except Exception:
        _corr_block = ""
    prompt = (
        "Классифицируй сообщение. Сейчас: " + _now + ".\n"
        "Ответь СТРОГО одним из вариантов:\n"
        "SEARCH\n"
        "EXPENSE | итоговая сумма числом | описание | категория\n"
        "TRANSLATE\n"
        "CHAT\n"
        "REMEMBER | текст факта\n"
        "CHAT_FACT | категория | факт дословно | уверенность 0-1\n"
        "NOTE | короткий заголовок (2-4 слова) | полный текст заметки\n"
        "LIST | заголовок | пункт1; пункт2; пункт3 (список покупок/дел с пунктами через точку с запятой)\n"
        "OPEN_LIST | номер (открыть/показать конкретный список или заметку по номеру)\n"
        "DELETE_NOTE | номер (удалить заметку или список по номеру)\n"
        "RENAME_NOTE | номер | новый заголовок (переименовать заметку/список)\n"
        "DEL_ITEM | номер | что удалить из списка (удалить пункт из списка)\n"
        "Для аналитики трат за период: ANALYTICS | число_дней (неделя=7, месяц=30)\n"
        "Для задачи/напоминания: TASK | YYYY-MM-DD HH:MM | чистый текст без слов-команд\n"
        "Если время не указано: TASK | - | текст\n"
        "Примеры:\n"
        "поставь задачу на 2 часа дня 10 минут выпить воды -> TASK | 2026-05-29 14:10 | выпить воды\n"
        "напомни завтра в 10 позвонить врачу -> TASK | 2026-05-30 10:00 | позвонить врачу\n"
        "позвонить маме -> TASK | - | позвонить маме\n"
        "потратил 18 + 37 рублей на кофе -> EXPENSE | 55 | кофе | кафе\n"
        "купил хлеб за 89р -> EXPENSE | 89 | хлеб | продукты\n"
        "запомни что я не ем мясо -> REMEMBER | я не ем мясо\n"
        "сколько я потратил за неделю -> ANALYTICS | 7\n"
        "расходы за месяц -> ANALYTICS | 30\n"
        "CHAT_FACT — если в обычной фразе (без слова запомни) есть устойчивый факт О ПОЛЬЗОВАТЕЛЕ: предпочтение, личные данные, отношения, здоровье, решение. Факт извлекай ДОСЛОВНО близко к словам пользователя, НИЧЕГО не додумывай и не приукрашивай. Категория: предпочтение/личное/отношения/здоровье/решение. Оценивай уверенность ЧЕСТНО: устойчивый полезный факт (ограничение, предпочтение, здоровье, отношения, решение) = высокая 0.8-0.95. Сиюминутное (настроение, сегодняшнее состояние) или абсурд/шутка = верни CHAT, НЕ CHAT_FACT. Если сомневаешься — CHAT.\n"
        "завтра встречаюсь с братом Игорем -> CHAT_FACT | отношения | у пользователя есть брат Игорь | 0.9\n"
        "что-то устал сегодня -> CHAT\n"
        "я не пью бензин -> CHAT\n"
        "я сегодня в хорошем настроении -> CHAT\n"
        "я вообще не пью кофе -> CHAT_FACT | предпочтение | не пьёт кофе | 0.85\n"
        "NOTE — мысль, идея, напоминание-размышление ИЛИ покупка/вещь, которую надо не забыть, БЕЗ конкретного времени и НЕ факт о пользователе. Покупки без цены и без времени (купить лампочки, нужны батарейки) — это NOTE, а НЕ TASK. TASK только если есть конкретное время. Если справка о пользователе (пароль, предпочтение) — REMEMBER/CHAT_FACT. Заголовок — короткая суть (2-4 слова), текст — что пользователь сказал полностью. Если явно назвал тему (про дачу, заметка о работе) — это заголовок.\n"
        "заметка развить инструмент торговли -> NOTE | инструмент торговли | развить инструмент торговли\n"
        "идея для проекта добавить тёмную тему -> NOTE | идея для проекта | добавить тёмную тему\n"
        "сделай заметку про дачу посадить яблони починить забор -> NOTE | дача | посадить яблони, починить забор\n"
        "надо обдумать стратегию найма -> NOTE | стратегия найма | обдумать стратегию найма\n"
        "купить лампочки -> NOTE | купить лампочки\n"
        "нужны батарейки -> NOTE | нужны батарейки\n"
        "купить молоко завтра в 10 -> TASK | 2026-06-04 10:00 | купить молоко\n"
        "LIST — несколько вещей/дел ПЕРЕЧИСЛЕНИЕМ в одном сообщении (через запятую/и) ИЛИ явный список. Один предмет — это NOTE, перечисление двух и более — LIST. Заголовок придумай короткий по смыслу.\n"
        "список покупок: молоко, хлеб, яйца -> LIST | покупки | молоко; хлеб; яйца\n"
        "список огурцы помидоры лук -> LIST | покупки | огурцы; помидоры; лук\n"
        "купить молоко хлеб и сыр -> LIST | покупки | молоко; хлеб; сыр\n"
        "дела на выходные: убраться, позвонить маме, оплатить счета -> LIST | дела на выходные | убраться; позвонить маме; оплатить счета\n"
        "OPEN_LIST — открыть конкретную запись по её номеру для просмотра содержимого. Примеры: открой/покажи список или заметку с номером.\n"
        "открой список 10 -> OPEN_LIST | 10\n"
        "покажи список 3 -> OPEN_LIST | 3\n"
        "что в списке 5 -> OPEN_LIST | 5\n"
        "открой заметку 2 -> OPEN_LIST | 2\n"
        "удали заметку 5 -> DELETE_NOTE | 5\n"
        "удали список 10 -> DELETE_NOTE | 10\n"
        "убери запись 3 -> DELETE_NOTE | 3\n"
        "переименуй заметку 3 в идеи на отпуск -> RENAME_NOTE | 3 | идеи на отпуск\n"
        "измени заголовок списка 10 на продукты на неделю -> RENAME_NOTE | 10 | продукты на неделю\n"
        "удали сыр из списка 11 -> DEL_ITEM | 11 | сыр\n"
        "убери молоко из списка 10 -> DEL_ITEM | 10 | молоко\n"
        + _corr_block
        + f"\nСообщение: {text}\n\nОтвет:"
    )

    try:
        result = await call_openrouter_raw(
            user_id=user_id,
            messages=[{"role": "user", "content": prompt}],
            model="anthropic/claude-haiku-4-5",
            max_tokens=400,
        )
        intent = result.strip().upper()
    except Exception:
        return classify(text)

    if intent.startswith("TASK"):
        tasks = []
        for line in result.strip().splitlines():
            line = line.strip()
            if not line.upper().startswith("TASK"):
                continue
            parts = [p.strip() for p in line.split("|")]
            if len(parts) < 3:
                continue
            when_raw, task_text = parts[1], parts[2] or text
            when = None
            if when_raw and when_raw != "-":
                try:
                    when = datetime.strptime(when_raw, "%Y-%m-%d %H:%M").replace(tzinfo=CHISINAU)
                except ValueError:
                    when = None
            tasks.append({"intent": "TASK", "text": task_text, "remind_at": when})
        if not tasks:
            return classify(text)
        if len(tasks) == 1:
            return tasks[0]
        return {"intent": "MULTI_TASK", "tasks": tasks}
    if intent.startswith("ANALYTICS"):
        _days = 7
        _parts = [p.strip() for p in result.split("|")]
        if len(_parts) > 1:
            import re as _re
            _m = _re.search(r"[0-9]+", _parts[1])
            if _m:
                _days = int(_m.group(0))
        return {"intent": "ANALYTICS", "days": _days}
    if intent == "SEARCH":
        return {"intent": "SEARCH", "query": text}
    elif intent.startswith("EXPENSE"):
        _parts = [p.strip() for p in result.strip().split("|")]
        if len(_parts) >= 2:
            import re as _re
            _amt_str = _parts[1].replace(",", ".")
            try:
                _nums = _re.findall(r"[0-9]+(?:\.[0-9]+)?", _amt_str)
                _amount = float(sum(float(x) for x in _nums)) if _nums else None
            except Exception:
                _amount = None
            if _amount and _amount > 0:
                return {
                    "intent":      "EXPENSE",
                    "amount":      _amount,
                    "description": _parts[2] if len(_parts) > 2 else None,
                    "category":    _guess_category(_parts[2] if len(_parts) > 2 else None),
                }
        return classify(text)  # fallback
    elif intent == "TRANSLATE":
        clean = _remove_triggers(text, _TRANSLATE_WORDS)
        return {"intent": "TRANSLATE", "text": clean or text.strip()}
    elif intent.startswith("NOTE"):
        _parts = [pp.strip() for pp in result.strip().split("|")]
        _title = _parts[1] if len(_parts) > 1 else text.strip()
        _body = _parts[2] if len(_parts) > 2 else _title
        return {"intent": "NOTE", "title": _title, "text": _body}
    elif intent.startswith("LIST"):
        _parts = [pp.strip() for pp in result.strip().split("|")]
        _title = _parts[1] if len(_parts) > 1 else "список"
        _items = []
        if len(_parts) > 2:
            _items = [x.strip() for x in _parts[2].split(";") if x.strip()]
        return {"intent": "LIST", "title": _title, "items": _items}
    elif intent.startswith("OPEN_LIST"):
        _parts = [pp.strip() for pp in result.strip().split("|")]
        _seq = None
        if len(_parts) > 1:
            import re as _re
            _m = _re.search(r"\d+", _parts[1])
            if _m:
                _seq = int(_m.group())
        return {"intent": "OPEN_LIST", "seq_num": _seq}
    elif intent.startswith("DELETE_NOTE"):
        _parts = [pp.strip() for pp in result.strip().split("|")]
        _seq = None
        if len(_parts) > 1:
            _m = re.search(r"\d+", _parts[1])
            if _m:
                _seq = int(_m.group())
        return {"intent": "DELETE_NOTE", "seq_num": _seq}
    elif intent.startswith("RENAME_NOTE"):
        _parts = [pp.strip() for pp in result.strip().split("|")]
        _seq = None
        _newt = None
        if len(_parts) > 1:
            _m = re.search(r"\d+", _parts[1])
            if _m:
                _seq = int(_m.group())
        if len(_parts) > 2:
            _newt = _parts[2]
        return {"intent": "RENAME_NOTE", "seq_num": _seq, "title": _newt}
    elif intent.startswith("DEL_ITEM"):
        _parts = [pp.strip() for pp in result.strip().split("|")]
        _seq = None
        _it = None
        if len(_parts) > 1:
            _m = re.search(r"\d+", _parts[1])
            if _m:
                _seq = int(_m.group())
        if len(_parts) > 2:
            _it = _parts[2]
        return {"intent": "DEL_ITEM", "seq_num": _seq, "item": _it}
    elif intent.startswith("CHAT_FACT"):
        _parts = [pp.strip() for pp in result.strip().split("|")]
        _fact = _parts[2] if len(_parts) > 2 else text.strip()
        try:
            _conf = float(_parts[3]) if len(_parts) > 3 else 0.0
        except Exception:
            _conf = 0.0
        return {"intent": "CHAT_FACT", "text": _fact, "confidence": _conf}
    elif intent.startswith("REMEMBER"):
        _parts = [pp.strip() for pp in result.strip().split("|")]
        fact_text = _parts[1] if len(_parts) > 1 else text.strip()
        return {"intent": "REMEMBER", "text": fact_text}
    else:
        return {"intent": "AI_CHAT", "text": text}
