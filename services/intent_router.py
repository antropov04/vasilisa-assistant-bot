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
    "оплатил",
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
    # REPORT — точное совпадение (кнопки)
    if text.strip() in _REPORT_MAP:
        return {"intent": "REPORT", "type": _REPORT_MAP[text.strip()]}

    lower = text.lower()

    # CORRECTION — поправка типа или перенос записи по номеру
    _corr_trig = ("нет это", "не задача", "не заметка", "не список", "это заметка",
                  "это задача", "это список", "должно быть замет", "должно быть задач",
                  "должно быть список", "переброс", "не туда", "в задачи", "в задачу",
                  "это дело", "это надо сделать", "сделать надо", "это напоминание",
                  "перенес", "перенеси", "переведи в", "сделай заметк", "сделай список",
                  "сделай задач", "преврати в")
    _has_corr = any(t in lower for t in _corr_trig)
    if _has_corr:
        _target = None
        # Направление ("в X") проверяем раньше общего вхождения
        if "в заметк" in lower or "заметкой" in lower:
            _target = "note"
        elif "в список" in lower or "списком" in lower:
            _target = "list"
        elif "в задач" in lower or "задачей" in lower:
            _target = "task"
        elif "заметк" in lower:
            _target = "note"
        elif "список" in lower or "покупк" in lower:
            _target = "list"
        elif "задач" in lower or "дело" in lower or "напоминан" in lower or "сделать" in lower:
            _target = "task"
        if _target:
            _ORDINALS = {
                "один": 1, "первый": 1, "первую": 1, "первая": 1, "первой": 1,
                "два": 2, "второй": 2, "вторую": 2, "второго": 2, "второе": 2,
                "три": 3, "третий": 3, "третью": 3, "третьего": 3, "трёх": 3,
                "четыре": 4, "четвёртый": 4, "четвёртую": 4, "четвёртой": 4,
                "пять": 5, "пятый": 5, "пятую": 5, "пятой": 5,
                "шесть": 6, "шестой": 6, "шестую": 6,
                "семь": 7, "седьмой": 7, "седьмую": 7,
                "восемь": 8, "восьмой": 8, "восьмую": 8,
                "девять": 9, "девятый": 9, "девятую": 9,
                "десять": 10, "десятый": 10, "десятую": 10,
            }
            _seq_num = None
            _dm = re.search(r'\b(\d+)\b', lower)
            if _dm:
                _seq_num = int(_dm.group(1))
            else:
                for _w, _n in _ORDINALS.items():
                    if _w in lower:
                        _seq_num = _n
                        break
            return {"intent": "CORRECTION", "target": _target, "seq_num": _seq_num}

    # CANCEL_TASK — отмена/удаление задач
    if any(w in lower for w in _CANCEL_WORDS) and "трат" not in lower and "расход" not in lower:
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

    # EDIT_EXPENSE — правка суммы траты
    _edit_trig = ("измени трат", "измени расход", "исправь трат", "исправь расход",
                  "поправь трат", "поправь расход", "не туда сумм",
                  "изменить трат", "изменить расход", "исправить трат", "исправить расход",
                  "поправить трат", "поправить расход")
    _is_edit = any(t in lower for t in _edit_trig)
    # паттерн "не N а M" / "не N, а M"
    _ne_a = re.search(r"не\s+\d+(?:[.,]\d+)?\s*,?\s*а\s+\d+", lower)
    if _is_edit or _ne_a:
        _nums = re.findall(r"\d+(?:[.,]\d+)?", lower)
        if len(_nums) >= 2 and not any(w in lower for w in ("заметк", "список", "задач")):
            # "трату/рату (номер) N на M" — устойчиво к ASR-опечаткам (срезанная первая буква)
            _seq_pat = re.search(r"(?:трат\w*|рат\w*|затрат\w*|покупк\w*|расход\w*)\s*(?:номер\s*)?(\d+)\s*на\s*(\d+(?:[.,]\d+)?)", lower)
            if not _seq_pat:
                _seq_pat = re.search(r"(?:номер|#)\s*(\d+)\s*на\s*(\d+(?:[.,]\d+)?)", lower)
            if _seq_pat:
                _seq = int(_seq_pat.group(1))
                _new = float(_seq_pat.group(2).replace(",", "."))
                return {"intent": "EDIT_EXPENSE", "day_seq": _seq, "new_amount": _new}
            # старая схема: "не 110 а 100" — по сумме
            _old = float(_nums[0].replace(",", "."))
            _new = float(_nums[1].replace(",", "."))
            return {"intent": "EDIT_EXPENSE", "old_amount": _old, "new_amount": _new}

    # DELETE_EXPENSE — удаление траты по номеру или сумме
    _del_trig = ("удали трат", "удали расход", "удали затрат", "удали покупк",
                 "убери трат", "убери расход", "убери затрат", "убери покупк",
                 "удалить трат", "удалить расход", "удалить затрат", "удалить покупк",
                 "убрать трат", "убрать расход", "сотри трат", "сотри расход",
                 "стереть трат", "стереть расход",
                 "удали рат", "убери рат", "удалить рат", "убрать рат")
    if any(t in lower for t in _del_trig):
        # по номеру: "удали трату номер N" / "удали расход 3"
        _del_seq = re.search(
            r"(?:удал\w*|убер\w*|убрат\w*|сотр\w*|стер\w*)\s+(?:трат\w*|рат\w*|затрат\w*|покупк\w*|расход\w*)\s*(?:номер\s*)?(\d+)",
            lower)
        if not _del_seq:
            _del_seq = re.search(r"(?:номер|#)\s*(\d+)", lower)
        if _del_seq:
            return {"intent": "DELETE_EXPENSE", "day_seq": int(_del_seq.group(1))}
        # старая схема: по сумме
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

    _today = datetime.now(tz=CHISINAU).strftime("%Y-%m-%d")
    _weekday = datetime.now(tz=CHISINAU).strftime("%A")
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
        f"Ты — классификатор намерений русскоязычного ассистента. Прочитай сообщение и верни ОДНУ строку: интент и параметры через \" | \".\n"
        f"Решай по СМЫСЛУ и СТРУКТУРЕ фразы, а не по отдельным словам. Сегодня: {_today} ({_weekday}).\n"
        "\n"
        "Правила (читай сверху вниз, бери первое подходящее):\n"
        "1. ДЕНЬГИ ПОТРАЧЕНЫ (потратил, купил X за N, заплатил) → EXPENSE | сумма | описание | категория. Нет суммы но \"купил <предмет>\" без списка → EXPENSE | 0 | предмет | категория. Категории: продукты, аптека, одежда, бытовая химия, кафе, транспорт, развлечения, прочее — по смыслу, не ясно → прочее. Несколько трат в одной фразе («на сигареты 37 и 5 на такси», «кофе 40 и автобус 15») → несколько строк EXPENSE, каждая своей строкой.\n"
        "2. НАМЕРЕНИЕ КУПИТЬ + предметы (нужно купить, купить, надо взять) → LIST | тема | предмет; предмет; ... Неважно какие предметы, структура решает. Тема 1-2 слова по смыслу, не ясна → покупки.\n"
        "3. ДЕЛО СО СРОКОМ (напомни, не забыть, дата/время) → TASK | YYYY-MM-DD HH:MM | текст (без времени → TASK | - | текст). Несколько дел → несколько строк TASK.\n"
        f"4. ПРОСМОТР «что у меня / покажи» → QUERY | scope | тема | date_from | date_to.\n"
        "   scope выбирай СТРОГО по смыслу:\n"
        "   • tasks — ЛЮБОЕ упоминание задач/дел/планов/напоминаний: «какие задачи», «планы на неделю», «что на сегодня», «дела на завтра», «что запланировано», «мои дела». Слова планы/дела/задачи/напоминания → ВСЕГДА tasks.\n"
        "   • lists — список покупок, что купить\n"
        "   • expenses — сколько потратил, траты, расходы\n"
        "   • notes — заметки\n"
        "   • all — поиск по конкретной ТЕМЕ-ПРЕДМЕТУ («что у меня про врача», «найди про ремонт»). НЕ используй all для слов планы/дела/задачи.\n"
        "   Даты ISO. Правила периода для scope=tasks:\n"
        f"   «на сегодня»/«сегодня» → date_from={_today} date_to={_today}\n"
        "   «на завтра» → обе даты = завтра\n"
        f"   «на неделю»/«на этой неделе»/«ближайшую неделю» → date_from={_today} date_to=ближайшее воскресенье\n"
        "   без периода → date_from и date_to пустые\n"
        "   тема для tasks — всегда пустая (3-й параметр пусто)\n"
        f"какие задачи на сегодня → QUERY | tasks | | {_today} | {_today}\n"
        f"планы на неделю → QUERY | tasks | | {_today} | <ближайшее вс>\n"
        "какие у меня дела → QUERY | tasks | | | \n"
        "что запланировано → QUERY | tasks | | | \n"
        "что у меня про врача → QUERY | all | врача | | \n"
        "5. ОТМЕТИТЬ КУПЛЕННОЕ (купил/взял/отметь — прошедшее время или команда) → CHECK_ITEM | номер_или_пусто | предмет1; предмет2; предмет3.\n"
        "   Несколько предметов перечисляй через ; . Номер пустой если не указан.\n"
        "   СТРОГО ОТЛИЧАЙ от LIST: «купил X, Y» (прошедшее, отметка) → CHECK_ITEM; «нужно купить X, Y» / «надо взять X, Y» (будущее, создание) → LIST.\n"
        "купил колбасу и сыр → CHECK_ITEM | | колбасу; сыр\n"
        "взял хлеб, молоко, яйца → CHECK_ITEM | | хлеб; молоко; яйца\n"
        "отметь масло → CHECK_ITEM | | масло\n"
        "нужно купить молоко и хлеб → LIST | продукты | молоко; хлеб\n"
        "6. ПЕРЕНОС ТИПА (перенеси список N в заметки, это не задача а заметка) → CORRECTION | target=note|list|task | seq_num=N_или_пусто.\n"
        "7. ТРАТА по номеру: удали трату N → DELETE_EXPENSE | day_seq=N; удали N последних трат («удали последние три», «удали последнюю трату»→last=1) → DELETE_EXPENSE | last=N; удали трату на сумму X → DELETE_EXPENSE | amount=X. Удали ВСЕ траты за период → DELETE_EXPENSE | all=ПЕРИОД (форматы периода как в ANALYTICS: today/yesterday/week/days=N/month=НАЗВАНИЕ/range=YYYY-MM-DD:YYYY-MM-DD). Примеры: «удали все траты за сегодня»→all=today; «очисти траты за июнь»→all=month=июнь; «удали все за вчера»→all=yesterday. ВАЖНО: слова ТРАТЫ/расходы → DELETE_EXPENSE, а слова ЗАДАЧИ/дела → CANCEL_TASK — не путать. Различай: «трату 3» / «третью» = day_seq=3; «последние 3» / «три последних» = last=3. Измени трату N на M → EDIT_EXPENSE | day_seq=N | new_amount=M. Номер цифрой или словом.\n"
        "8. ЗАПИСЬ: удали заметку/список N → DELETE_NOTE | N. Переименуй N в X → RENAME_NOTE | N | X. Удали пункт X из списка N → DEL_ITEM | N | X.\n"
        "   ОТКРЫТЬ список для сессии покупок (открой, начни, буду отмечать, я в магазине) → OPEN_LIST | N. ТОЛЬКО для старта отметки покупок, НЕ для просмотра.\n"
        "   ПРОСМОТР содержимого записи без старта сессии (покажи, посмотри, что в списке) → OPEN_LIST | N тоже, НО «покажи список N» без контекста покупок → QUERY | lists | | | .\n"
        "   Номер N — цифра ИЛИ слово: один=1, первый=1, два=2, второй=2, три=3, третий=3, четыре=4, пять=5, шесть=6, семь=7, восемь=8, девять=9, десять=10. Преобразуй в цифру.\n"
        "открой список 1 → OPEN_LIST | 1\n"
        "открой список один → OPEN_LIST | 1\n"
        "открой второй список → OPEN_LIST | 2\n"
        "начни список три → OPEN_LIST | 3\n"
        "покажи список 1 → QUERY | lists | | | \n"
        "что в списке 5 → OPEN_LIST | 5\n"
        "   ЗАКРЫТЬ активный список покупок ЛЮБОЙ формулировкой (закрой/закрываю/закрываем/заверши/всё купил/покупки сделаны/готово со списком/закрывай) → CLOSE_LIST | сумма_если_есть. Если суммы нет — второй параметр пустой. СТРОГО ОТЛИЧАЙ: «закрыть СПИСОК» = CLOSE_LIST, «отменить ЗАДАЧУ/напоминание» = CANCEL_TASK.\n"
        "закрой этот список → CLOSE_LIST | \n"
        "закрываем список → CLOSE_LIST | \n"
        "закрывай потратил 200 → CLOSE_LIST | 200\n"
        "всё купил закрывай → CLOSE_LIST | \n"
        "заверши покупки → CLOSE_LIST | \n"
        "закрою этот список → CLOSE_LIST | \n"
        "закрою список → CLOSE_LIST | \n"
        "буду закрывать → CLOSE_LIST | \n"
        "завершу покупки → CLOSE_LIST | \n"
        "9. ЗАДАЧА выполнена (сделал X, выполнил) → MARK_DONE | текст. Отменить задачу (отмени задачу, отмени все) → CANCEL_TASK | all=true|false.\n"
        "9а. ЗАМЕТКА (запиши/сохрани/сделай/добавь заметку про...) → NOTE | заголовок | текст. Заголовок — 1-3 слова по сути; текст — что сохранить. ОТЛИЧАЙ от REMEMBER: REMEMBER — короткий факт о человеке/жизни в память («запомни что жена Аня»); NOTE — структурная запись с заголовком, которую потом смотрят списком («запиши заметку про пароль вайфая: 1234», «сделай заметку коды подъезда 4571»).\n"
        "10. ЗАПОМНИ явно (запомни что...) → REMEMBER | факт. Факт в разговоре → CHAT_FACT | категория | факт | уверенность.\n"
        "11. ПЕРЕВОД (переведи) → TRANSLATE | текст.\n"
        "12. ВЕБ-ПОИСК (найди в интернете, погугли, погода) → SEARCH | запрос.\n"
        "13. АНАЛИТИКА трат (сколько потратил / проанализируй траты / расходы за период) → ANALYTICS | <период>. Форматы периода: today | yesterday | week | days=N | month=НАЗВАНИЕ (июнь) | month=YYYY-MM | range=YYYY-MM-DD:YYYY-MM-DD. Примеры: «сколько потратил сегодня»→ANALYTICS | today; «траты за вчера»→ANALYTICS | yesterday; «расходы за неделю»→ANALYTICS | week; «сколько за июнь»→ANALYTICS | month=июнь; «траты за последние 3 дня»→ANALYTICS | days=3.\n"
        "14. ОСТАЛЬНОЕ → CHAT | текст.\n"
        "\n"
        "Различай: EXPENSE (деньги ушли) vs LIST (ещё купить); LIST (купить вещи) vs TASK (создать новое дело) vs QUERY scope=tasks (показать существующие); QUERY scope=tasks (планы/дела/задачи) vs QUERY scope=all (конкретная тема-предмет); OPEN_LIST (старт сессии покупок / просмотр конкретной записи по номеру) vs QUERY|lists (обзор всех списков без номера). Одна строка = одно действие, несколько TASK = несколько строк.\n"
        + _corr_block
        + f"\nСообщение: {text}\n\nОтвет:"
    )

    # Haiku с одним retry: пустой ответ или сбой → повтор, и только потом fallback
    import asyncio as _asyncio
    result = ""
    for _attempt in range(2):
        try:
            result = await call_openrouter_raw(
                user_id=user_id,
                messages=[{"role": "user", "content": prompt}],
                model="anthropic/claude-haiku-4-5",
                max_tokens=400,
            )
            if result and result.strip():
                break
        except Exception as _exc:
            print(f"Haiku attempt {_attempt+1} failed: {_exc}")
            if _attempt == 0:
                await _asyncio.sleep(0.5)
                continue
            result = ""
    if not result or not result.strip():
        print(f"FALLBACK to regex (Haiku dead after 2 tries): {text}")
        return classify(text)
    intent = result.strip().upper()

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
        _parts = [p.strip() for p in result.split("|")]
        period = _parts[1].strip() if len(_parts) > 1 else "week"
        if period.isdigit():
            period = f"days={period}"
        return {"intent": "ANALYTICS", "period": period}
    if intent == "SEARCH":
        return {"intent": "SEARCH", "query": text}
    elif intent.startswith("DELETE_EXPENSE"):
        import re as _re
        _parts = [pp.strip() for pp in result.strip().split("|")]
        _all_period = None
        for _p in _parts[1:]:
            _m = _re.search(r"all\s*=\s*(.+)$", _p)
            if _m:
                _all_period = _m.group(1).strip()
                break
        if _all_period:
            return {"intent": "DELETE_EXPENSE", "all_period": _all_period}
        _last = None
        _seq = None
        _amt = None
        for _p in _parts[1:]:
            _m = _re.search(r"last\s*=\s*(\d+)", _p)
            if _m:
                _last = int(_m.group(1))
                break
        if _last is None:
            for _p in _parts[1:]:
                _m = _re.search(r"day_seq\s*=\s*(\d+)", _p)
                if _m:
                    _seq = int(_m.group(1))
                    break
            for _p in _parts[1:]:
                _m = _re.search(r"amount\s*=\s*([0-9.]+)", _p)
                if _m:
                    try:
                        _amt = float(_m.group(1))
                    except ValueError:
                        _amt = None
                    break
            if _seq is None and _amt is None:
                for _p in _parts[1:]:
                    _m = _re.search(r"\d+", _p)
                    if _m:
                        _seq = int(_m.group())
                        break
        if _last is not None:
            return {"intent": "DELETE_EXPENSE", "last": _last}
        if _amt is not None:
            return {"intent": "DELETE_EXPENSE", "amount": _amt}
        if _seq is not None:
            return {"intent": "DELETE_EXPENSE", "day_seq": _seq}
        return classify(text)
    elif intent.startswith("EDIT_EXPENSE"):
        import re as _re
        _parts = [pp.strip() for pp in result.strip().split("|")]
        _seq = None
        _new_amt = None
        for _p in _parts[1:]:
            if _seq is None:
                _m = _re.search(r"day_seq\s*=\s*(\d+)", _p)
                if _m:
                    _seq = int(_m.group(1))
                    continue
            if _new_amt is None:
                _m = _re.search(r"new_amount\s*=\s*([\d.,]+)", _p)
                if _m:
                    _new_amt = float(_m.group(1).replace(",", "."))
                    continue
        if _seq is None:
            _nums = _re.findall(r"\d+", result)
            if len(_nums) >= 2:
                _seq = int(_nums[1])
        if _new_amt is None:
            _floats = _re.findall(r"[\d]+(?:[.,]\d+)?", result)
            if len(_floats) >= 2:
                _new_amt = float(_floats[-1].replace(",", "."))
        if _seq is not None and _new_amt is not None:
            return {"intent": "EDIT_EXPENSE", "day_seq": _seq, "new_amount": _new_amt}
        return classify(text)
    elif intent == "EXPENSE_LIST" or intent.startswith("EXPENSE_LIST"):
        return {"intent": "EXPENSE_LIST"}
    elif intent.startswith("EXPENSE"):
        import re as _re
        expenses = []
        for line in result.strip().splitlines():
            line = line.strip()
            if not line.upper().startswith("EXPENSE"):
                continue
            _parts = [p.strip() for p in line.split("|")]
            if len(_parts) < 2:
                continue
            _amt_str = _parts[1].replace(",", ".")
            try:
                _nums = _re.findall(r"[0-9]+(?:\.[0-9]+)?", _amt_str)
                _amount = float(sum(float(x) for x in _nums)) if _nums else None
            except Exception:
                _amount = None
            if not _amount or _amount <= 0:
                continue
            _desc = _parts[2] if len(_parts) > 2 else None
            _cat = _parts[3] if len(_parts) > 3 and _parts[3] else _guess_category(_desc)
            expenses.append({
                "intent":      "EXPENSE",
                "amount":      _amount,
                "description": _desc,
                "category":    _cat,
            })
        if not expenses:
            return classify(text)  # fallback
        if len(expenses) == 1:
            return expenses[0]
        return {"intent": "MULTI_EXPENSE", "expenses": expenses}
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
            else:
                _ORDINALS_OL = {
                    "один": 1, "первый": 1, "первую": 1, "первого": 1,
                    "два": 2, "второй": 2, "вторую": 2, "второго": 2,
                    "три": 3, "третий": 3, "третью": 3, "третьего": 3,
                    "четыре": 4, "четвёртый": 4, "четвертый": 4,
                    "пять": 5, "пятый": 5,
                    "шесть": 6, "шестой": 6,
                    "семь": 7, "седьмой": 7,
                    "восемь": 8, "восьмой": 8,
                    "девять": 9, "девятый": 9,
                    "десять": 10, "десятый": 10,
                }
                _p1_low = _parts[1].lower()
                for _w, _n in _ORDINALS_OL.items():
                    if _w in _p1_low:
                        _seq = _n
                        break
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
    elif intent.startswith("CORRECTION"):
        import re as _re
        _parts = [pp.strip() for pp in result.strip().split("|")]
        _ctarget = None
        _cseq = None
        for _p in _parts[1:]:
            if _ctarget is None:
                _m2 = _re.search(r"target\s*=\s*(\w+)", _p)
                if _m2:
                    _ctarget = _m2.group(1).lower()
                    continue
            if _cseq is None:
                _m2 = _re.search(r"seq_num\s*=\s*(\d+)", _p)
                if _m2:
                    _cseq = int(_m2.group(1))
        if _ctarget in ("note", "list", "task"):
            return {"intent": "CORRECTION", "target": _ctarget, "seq_num": _cseq}
        print(f"FALLBACK to regex: {text}")
        return classify(text)
    elif intent.startswith("QUERY"):
        import re as _re
        _parts = [pp.strip() for pp in result.strip().split("|")]
        _scope_raw = _parts[1] if len(_parts) > 1 else ""
        _scope_m = _re.search(r"scope\s*=\s*(\w+)", _scope_raw, re.IGNORECASE)
        _scope = _scope_m.group(1).lower() if _scope_m else _scope_raw.lower().strip()
        _query_text = _parts[2] if len(_parts) > 2 else ""
        _date_from = (_parts[3] if len(_parts) > 3 else "") or None
        _date_to = (_parts[4] if len(_parts) > 4 else "") or None
        return {
            "intent": "QUERY",
            "scope": _scope or "all",
            "query": _query_text,
            "date_from": _date_from,
            "date_to": _date_to,
        }
    elif intent.startswith("MARK_DONE"):
        _parts = [pp.strip() for pp in result.strip().split("|")]
        _done_text = _parts[1] if len(_parts) > 1 else text.strip()
        return {"intent": "MARK_DONE", "text": _done_text}
    elif intent.startswith("CANCEL_TASK"):
        import re as _re
        _parts = [pp.strip() for pp in result.strip().split("|")]
        _all_val = _parts[1].lower() if len(_parts) > 1 else ""
        _is_all = "true" in _all_val or "все" in _all_val
        return {"intent": "CANCEL_TASK", "all": _is_all}
    elif intent.startswith("CHECK_ITEM"):
        import re as _re
        _parts = [pp.strip() for pp in result.strip().split("|")]
        _ci_seq = None
        if len(_parts) > 1:
            _m = _re.search(r"\d+", _parts[1])
            if _m:
                _ci_seq = int(_m.group())
        # item может содержать несколько предметов через ";"
        _ci_item = _parts[2] if len(_parts) > 2 else text.strip()
        return {"intent": "CHECK_ITEM", "seq_num": _ci_seq, "item": _ci_item}
    elif intent.startswith("CLOSE_LIST"):
        import re as _re
        _parts = [p.strip() for p in result.strip().split("|")]
        _amount = None
        if len(_parts) > 1 and _parts[1]:
            _m = _re.search(r"[0-9]+(?:[.,][0-9]+)?", _parts[1])
            if _m:
                _amount = float(_m.group(0).replace(",", "."))
        return {"intent": "CLOSE_LIST", "amount": _amount}
    else:
        print(f"FALLBACK to regex: {text}")
        return classify(text)
