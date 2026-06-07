"""
Unit-тесты для services/intent_router.py
Запуск: python -m pytest tests/test_intent_router.py -v
"""
import sys, os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from services.intent_router import CHISINAU, classify

# Все сравнения с временем используют Chisinau TZ,
# т.к. _parse_time() возвращает tz-aware datetime(tz=CHISINAU)


# ── TASK ─────────────────────────────────────────────────────────────────────

def test_task_basic():
    """Базовый триггер задачи без времени."""
    r = classify("запомни купить молоко")
    assert r["intent"] == "TASK"
    assert r["remind_at"] is None
    assert "молоко" in r["text"]


def test_task_with_hhmm():
    """Время в формате HH:MM."""
    r = classify("напомни в 18:00 позвонить маме")
    assert r["intent"] == "TASK"
    assert r["remind_at"] is not None
    assert r["remind_at"].tzinfo is not None          # tz-aware
    assert r["remind_at"].hour == 18
    assert r["remind_at"].minute == 0


def test_task_through_hours():
    """'Через N часов' → datetime ≈ now + N часов."""
    r = classify("через 2 часа позвонить врачу")
    assert r["intent"] == "TASK"
    assert r["remind_at"] is not None
    delta = r["remind_at"] - datetime.now(tz=CHISINAU)
    assert abs(delta.total_seconds() - 7200) < 10  # ±10 сек


def test_task_tomorrow():
    """'Завтра в 10' → следующий день Chisinau, 10:00."""
    r = classify("надо завтра в 10 встретиться")
    assert r["intent"] == "TASK"
    assert r["remind_at"] is not None
    tomorrow = (datetime.now(tz=CHISINAU) + timedelta(days=1)).date()
    assert r["remind_at"].date() == tomorrow
    assert r["remind_at"].hour == 10


# ── EXPENSE ──────────────────────────────────────────────────────────────────

def test_expense_rubles():
    """Сумма с 'рублей'."""
    r = classify("потратил 150 рублей на кофе")
    assert r["intent"] == "EXPENSE"
    assert r["amount"] == 150.0


def test_expense_no_currency():
    """Сумма без единицы валюты."""
    r = classify("заплатил 50")
    assert r["intent"] == "EXPENSE"
    assert r["amount"] == 50.0


def test_expense_description():
    """Описание сохраняется после парсинга суммы."""
    r = classify("купил продукты за 1200 рублей")
    assert r["intent"] == "EXPENSE"
    assert r["amount"] == 1200.0
    assert r["description"] is not None


# ── TRANSLATE ─────────────────────────────────────────────────────────────────

def test_translate():
    """Триггер 'переведи'."""
    r = classify("переведи hello world на русский")
    assert r["intent"] == "TRANSLATE"
    assert "hello world" in r["text"]


# ── SEARCH ───────────────────────────────────────────────────────────────────

def test_search_naydi():
    """Триггер 'найди'."""
    r = classify("найди рецепт борща")
    assert r["intent"] == "SEARCH"
    assert "борща" in r["query"]


def test_search_chto_takoe():
    """Фраза 'что такое' → SEARCH, не AI_CHAT."""
    r = classify("что такое квантовые компьютеры")
    assert r["intent"] == "SEARCH"


# ── REPORT ───────────────────────────────────────────────────────────────────

def test_report_expenses_today():
    r = classify("💰 Расходы сегодня")
    assert r["intent"] == "REPORT"
    assert r["type"] == "expenses_today"


def test_report_all_tasks():
    r = classify("📋 Все задачи")
    assert r["intent"] == "REPORT"
    assert r["type"] == "all_tasks"


# ── AI_CHAT / UNKNOWN ────────────────────────────────────────────────────────

def test_ai_chat_explicit():
    """Явный триггер AI_CHAT."""
    r = classify("посоветуй что почитать")
    assert r["intent"] == "AI_CHAT"


def test_unknown_fallback_to_ai_chat():
    """Текст без триггеров → fallback AI_CHAT."""
    r = classify("привет как дела")
    assert r["intent"] == "AI_CHAT"
    assert r["text"] == "привет как дела"


# ── ПРИОРИТЕТ ────────────────────────────────────────────────────────────────

def test_task_over_ai_chat():
    """TASK имеет приоритет над AI_CHAT."""
    r = classify("помоги мне не забудь позвонить")
    assert r["intent"] == "TASK"


# ── ФОРМАТЫ ВРЕМЕНИ ──────────────────────────────────────────────────────────

def test_time_colon_format():
    """'в 21:15' — двоеточие как разделитель."""
    r = classify("напомни в 21:15 купить хлеб")
    assert r["intent"] == "TASK"
    assert r["remind_at"] is not None
    assert r["remind_at"].hour == 21
    assert r["remind_at"].minute == 15


def test_time_dot_format():
    """'в 21.15' — точка как разделитель."""
    r = classify("напомни в 21.15 купить хлеб")
    assert r["intent"] == "TASK"
    assert r["remind_at"] is not None
    assert r["remind_at"].hour == 21
    assert r["remind_at"].minute == 15


def test_time_morning_suffix():
    """'в 9 утра' — суффикс утра, часы без минут."""
    r = classify("в 9 утра позвонить")
    assert r["intent"] == "TASK"
    assert r["remind_at"] is not None
    assert r["remind_at"].hour == 9
    assert r["remind_at"].minute == 0


def test_time_evening_suffix():
    """'в 6 вечера' → конвертируется в 18:00."""
    r = classify("в 6 вечера встреча")
    assert r["intent"] == "TASK"
    assert r["remind_at"] is not None
    assert r["remind_at"].hour == 18
    assert r["remind_at"].minute == 0


def test_time_past_becomes_tomorrow():
    """Время в прошлом (Chisinau) → переносится на следующий день."""
    r = classify("в 00:01 выпить таблетку")
    assert r["intent"] == "TASK"
    assert r["remind_at"] is not None
    tomorrow = (datetime.now(tz=CHISINAU) + timedelta(days=1)).date()
    assert r["remind_at"].date() == tomorrow
    assert r["remind_at"].hour == 0
    assert r["remind_at"].minute == 1


def test_time_tomorrow_dot_format():
    """'завтра в 15.30' — точка как разделитель."""
    r = classify("завтра в 15.30 встреча с клиентом")
    assert r["intent"] == "TASK"
    assert r["remind_at"] is not None
    tomorrow = (datetime.now(tz=CHISINAU) + timedelta(days=1)).date()
    assert r["remind_at"].date() == tomorrow
    assert r["remind_at"].hour == 15
    assert r["remind_at"].minute == 30


def test_time_dot_without_task_keyword():
    """'в 20.00 позвонить' без ключевого слова → TASK через time_expr."""
    r = classify("в 20.00 позвонить другу")
    assert r["intent"] == "TASK"
    assert r["remind_at"] is not None
    assert r["remind_at"].hour == 20
    assert r["remind_at"].minute == 0


def test_time_through_hours_implicit_task():
    """'через 3 часа' без ключевого слова — всё равно TASK."""
    r = classify("через 3 часа встреча")
    assert r["intent"] == "TASK"
    assert r["remind_at"] is not None
    delta = r["remind_at"] - datetime.now(tz=CHISINAU)
    assert abs(delta.total_seconds() - 10800) < 10  # ≈ 3 часа ± 10 сек


# ── МИНУТЫ (новый формат) ────────────────────────────────────────────────────

def test_time_through_minutes():
    """'через 8 минут' → datetime ≈ now + 8 мин."""
    r = classify("через 8 минут позвонить")
    assert r["intent"] == "TASK"
    assert r["remind_at"] is not None
    delta = r["remind_at"] - datetime.now(tz=CHISINAU)
    assert abs(delta.total_seconds() - 480) < 10  # ≈ 8 мин ± 10 сек


def test_time_through_minutes_short():
    """'через 30 минут' — сокращённая форма."""
    r = classify("через 30 минут выйти из дома")
    assert r["intent"] == "TASK"
    assert r["remind_at"] is not None
    delta = r["remind_at"] - datetime.now(tz=CHISINAU)
    assert abs(delta.total_seconds() - 1800) < 10  # ≈ 30 мин ± 10 сек


def test_remind_at_is_tz_aware():
    """_parse_time() всегда возвращает tz-aware datetime с CHISINAU."""
    r = classify("через 5 минут напомни")
    assert r["remind_at"] is not None
    assert r["remind_at"].tzinfo is not None
    assert str(r["remind_at"].tzinfo) == "Europe/Chisinau"


# ── НОВЫЕ ФОРМАТЫ ВРЕМЕНИ ──────────────────────────────────────────

def test_time_10_vecher():
    """'в 10 вечера' → 22:00."""
    r = classify("в 10 вечера позвонить")
    assert r["intent"] == "TASK"
    assert r["remind_at"] is not None
    assert r["remind_at"].hour == 22


def test_time_10_chasov_vecher():
    """'в 10 часов вечера' → 22:00."""
    r = classify("в 10 часов вечера позвонить")
    assert r["intent"] == "TASK"
    assert r["remind_at"] is not None
    assert r["remind_at"].hour == 22


def test_time_dash_separator():
    """'в 22-00' — дефис вместо двоеточия → 22:00."""
    r = classify("встреча в 22-00")
    assert r["intent"] == "TASK"
    assert r["remind_at"] is not None
    assert r["remind_at"].hour == 22
    assert r["remind_at"].minute == 0


def test_time_22_dot():
    """'в 22.00' → 22:00."""
    r = classify("встреча в 22.00")
    assert r["intent"] == "TASK"
    assert r["remind_at"] is not None
    assert r["remind_at"].hour == 22
    assert r["remind_at"].minute == 0


def test_time_10_utra():
    """'в 10 утра' → 10:00."""
    r = classify("встреча в 10 утра")
    assert r["intent"] == "TASK"
    assert r["remind_at"] is not None
    assert r["remind_at"].hour == 10
    assert r["remind_at"].minute == 0


def test_time_3_dnya():
    """'в 3 дня' → 15:00."""
    r = classify("встреча в 3 дня")
    assert r["intent"] == "TASK"
    assert r["remind_at"] is not None
    assert r["remind_at"].hour == 15
    assert r["remind_at"].minute == 0
