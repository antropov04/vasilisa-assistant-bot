from datetime import date, datetime
from typing import Optional
from zoneinfo import ZoneInfo

from sqlalchemy import func, select, delete as sa_delete

CHISINAU = ZoneInfo("Europe/Chisinau")

from db.database import AsyncSessionLocal
from db.models import Expense


def _today_chisinau() -> date:
    return datetime.now(tz=CHISINAU).date()


async def add_expense(
    user_id: int,
    amount: float,
    description: Optional[str] = None,
    category: Optional[str] = None,
) -> Expense:
    """Сохраняет расход в таблицу expenses. Возвращает созданный объект с day_seq."""
    today = _today_chisinau()
    async with AsyncSessionLocal() as session:
        res = await session.execute(
            select(func.coalesce(func.max(Expense.day_seq), 0)).where(
                Expense.user_id == user_id,
                Expense.expense_date == today,
            )
        )
        next_seq = (res.scalar() or 0) + 1
        now_chisinau = datetime.now(tz=CHISINAU)
        expense = Expense(
            user_id=user_id,
            amount=amount,
            description=description,
            category=category,
            created_at=now_chisinau.replace(tzinfo=None),
            expense_date=today,
            day_seq=next_seq,
        )
        session.add(expense)
        await session.commit()
        await session.refresh(expense)
        return expense


async def get_daily_total(
    user_id: int,
    target_date: Optional[date] = None,
) -> dict:
    """
    Сумма расходов за день (по expense_date).

    Возвращает {"total": 150.0, "count": 3, "date": "27.05.2026"}.
    """
    if target_date is None:
        target_date = _today_chisinau()

    async with AsyncSessionLocal() as session:
        result = await session.execute(
            select(
                func.coalesce(func.sum(Expense.amount), 0.0).label("total"),
                func.count(Expense.id).label("count"),
            ).where(
                Expense.user_id == user_id,
                Expense.expense_date == target_date,
            )
        )
        row = result.one()
        return {
            "total": float(row.total),
            "count": int(row.count),
            "date":  target_date.strftime("%d.%m.%Y"),
        }


async def get_daily_breakdown(
    user_id: int,
    target_date: Optional[date] = None,
) -> list[Expense]:
    """Список всех расходов за день, отсортированных по времени."""
    if target_date is None:
        target_date = _today_chisinau()

    async with AsyncSessionLocal() as session:
        result = await session.execute(
            select(Expense)
            .where(
                Expense.user_id == user_id,
                Expense.expense_date == target_date,
            )
            .order_by(Expense.created_at.asc())
        )
        return list(result.scalars().all())


_MONTH_NAMES_NOM = ["", "январь", "февраль", "март", "апрель", "май", "июнь",
                     "июль", "август", "сентябрь", "октябрь", "ноябрь", "декабрь"]

_MONTHS_RU = {
    "январь":1,"января":1,"февраль":2,"февраля":2,"март":3,"марта":3,
    "апрель":4,"апреля":4,"май":5,"мая":5,"июнь":6,"июня":6,
    "июль":7,"июля":7,"август":8,"августа":8,"сентябрь":9,"сентября":9,
    "октябрь":10,"октября":10,"ноябрь":11,"ноября":11,"декабрь":12,"декабря":12,
}


def resolve_period(spec: str, today: "date | None" = None) -> dict:
    """
    Превращает period-спеку в границы дат.
    Возвращает: {"start": date, "end": date (эксклюзивно), "label": str, "kind": str}
    Форматы spec:
      "today", "yesterday", "week", "days=N",
      "month=YYYY-MM" или "month=<название>", "range=YYYY-MM-DD:YYYY-MM-DD"
    При нераспознанном spec — дефолт "days=7".
    """
    from datetime import date, timedelta
    if today is None:
        today = _today_chisinau()
    spec = (spec or "").strip().lower()

    if spec == "today":
        return {"start": today, "end": today + timedelta(days=1), "label": "сегодня", "kind": "day"}
    if spec == "yesterday":
        y = today - timedelta(days=1)
        return {"start": y, "end": today, "label": "вчера", "kind": "day"}
    if spec == "week":
        return {"start": today - timedelta(days=6), "end": today + timedelta(days=1), "label": "за неделю", "kind": "window"}
    if spec.startswith("days="):
        try:
            n = int(spec.split("=", 1)[1])
        except ValueError:
            n = 7
        n = max(1, min(n, 366))
        return {"start": today - timedelta(days=n - 1), "end": today + timedelta(days=1), "label": f"за {n} дн.", "kind": "window"}
    if spec.startswith("month="):
        val = spec.split("=", 1)[1].strip()
        year = today.year
        month = None
        if "-" in val:
            try:
                y_s, m_s = val.split("-")
                year = int(y_s)
                month = int(m_s)
            except ValueError:
                month = None
        elif val in _MONTHS_RU:
            month = _MONTHS_RU[val]
            if month > today.month:
                year = today.year - 1
        if month and 1 <= month <= 12:
            start = date(year, month, 1)
            end = date(year + 1, 1, 1) if month == 12 else date(year, month + 1, 1)
            mname = _MONTH_NAMES_NOM[month]
            return {"start": start, "end": end, "label": f"{mname} {year}", "kind": "month", "year": year, "month": month}
    if spec.startswith("range="):
        try:
            a, b = spec.split("=", 1)[1].split(":")
            start = date.fromisoformat(a)
            end_incl = date.fromisoformat(b)
            return {"start": start, "end": end_incl + timedelta(days=1), "label": f"{a}..{b}", "kind": "range"}
        except (ValueError, IndexError):
            pass
    return {"start": today - timedelta(days=6), "end": today + timedelta(days=1), "label": "за неделю", "kind": "window"}


async def get_period_analytics(user_id: int, days: int = 7) -> dict:
    """Аналитика трат за период: сумма, топ-категории, сравнение с прошлым периодом."""
    from datetime import timedelta
    today = _today_chisinau()
    if days == 0:
        start_date = today
    else:
        start_date = today - timedelta(days=days)
    prev_start_date = today - timedelta(days=days * 2)

    async with AsyncSessionLocal() as session:
        cur = await session.execute(
            select(func.coalesce(func.sum(Expense.amount), 0.0)).where(
                Expense.user_id == user_id,
                Expense.expense_date >= start_date,
            )
        )
        cur_total = float(cur.scalar() or 0.0)

        prev = await session.execute(
            select(func.coalesce(func.sum(Expense.amount), 0.0)).where(
                Expense.user_id == user_id,
                Expense.expense_date >= prev_start_date,
                Expense.expense_date < start_date,
            )
        )
        prev_total = float(prev.scalar() or 0.0)

        _coalesce_cat = func.coalesce(Expense.category, "прочее")
        cats = await session.execute(
            select(
                _coalesce_cat.label("cat"),
                func.sum(Expense.amount).label("sum"),
            ).where(
                Expense.user_id == user_id,
                Expense.expense_date >= start_date,
            ).group_by(_coalesce_cat).order_by(func.sum(Expense.amount).desc())
        )
        categories = [{"category": r.cat, "sum": float(r.sum)} for r in cats]

    if prev_total > 0:
        change_pct = round((cur_total - prev_total) / prev_total * 100)
    else:
        change_pct = None

    return {
        "days": days,
        "total": cur_total,
        "prev_total": prev_total,
        "change_pct": change_pct,
        "categories": categories,
    }


async def get_month_analytics(user_id: int, year: int, month: int) -> dict:
    """Аналитика трат за календарный месяц: сумма, топ-категории, сравнение с предыдущим месяцем."""
    from datetime import date, timedelta

    start_date = date(year, month, 1)
    if month == 12:
        end_date = date(year + 1, 1, 1)
    else:
        end_date = date(year, month + 1, 1)
    if month == 1:
        prev_start = date(year - 1, 12, 1)
    else:
        prev_start = date(year, month - 1, 1)
    prev_end = start_date  # эксклюзивно

    async with AsyncSessionLocal() as session:
        cur = await session.execute(
            select(func.coalesce(func.sum(Expense.amount), 0.0)).where(
                Expense.user_id == user_id,
                Expense.expense_date >= start_date,
                Expense.expense_date < end_date,
            )
        )
        cur_total = float(cur.scalar() or 0.0)

        prev = await session.execute(
            select(func.coalesce(func.sum(Expense.amount), 0.0)).where(
                Expense.user_id == user_id,
                Expense.expense_date >= prev_start,
                Expense.expense_date < prev_end,
            )
        )
        prev_total = float(prev.scalar() or 0.0)

        _coalesce_cat = func.coalesce(Expense.category, "прочее")
        cats = await session.execute(
            select(
                _coalesce_cat.label("cat"),
                func.sum(Expense.amount).label("sum"),
            ).where(
                Expense.user_id == user_id,
                Expense.expense_date >= start_date,
                Expense.expense_date < end_date,
            ).group_by(_coalesce_cat).order_by(func.sum(Expense.amount).desc())
        )
        categories = [{"category": r.cat, "sum": float(r.sum)} for r in cats]

    if prev_total > 0:
        change_pct = round((cur_total - prev_total) / prev_total * 100)
    else:
        change_pct = None

    return {
        "year": year,
        "month": month,
        "start_date": start_date.isoformat(),
        "end_date": (end_date - timedelta(days=1)).isoformat(),
        "total": cur_total,
        "prev_total": prev_total,
        "change_pct": change_pct,
        "categories": categories,
    }





async def get_range_analytics(user_id: int, start, end, label: str = "", prev_start=None, prev_end=None) -> dict:
    """Аналитика по произвольным границам [start, end). prev_* — предыдущий период для сравнения (опц)."""
    async with AsyncSessionLocal() as session:
        cur = await session.execute(
            select(func.coalesce(func.sum(Expense.amount), 0.0)).where(
                Expense.user_id == user_id,
                Expense.expense_date >= start,
                Expense.expense_date < end,
            )
        )
        cur_total = float(cur.scalar() or 0.0)
        prev_total = 0.0
        if prev_start is not None and prev_end is not None:
            prev = await session.execute(
                select(func.coalesce(func.sum(Expense.amount), 0.0)).where(
                    Expense.user_id == user_id,
                    Expense.expense_date >= prev_start,
                    Expense.expense_date < prev_end,
                )
            )
            prev_total = float(prev.scalar() or 0.0)
        _cc = func.coalesce(Expense.category, "прочее")
        cats = await session.execute(
            select(_cc.label("cat"), func.sum(Expense.amount).label("sum")).where(
                Expense.user_id == user_id,
                Expense.expense_date >= start,
                Expense.expense_date < end,
            ).group_by(_cc).order_by(func.sum(Expense.amount).desc())
        )
        categories = [{"category": r.cat, "sum": float(r.sum)} for r in cats]
    change_pct = round((cur_total - prev_total) / prev_total * 100) if prev_total > 0 else None
    return {"label": label, "total": cur_total, "prev_total": prev_total, "change_pct": change_pct, "categories": categories}

async def list_month_expenses(user_id: int, year: int, month: int) -> list[dict]:
    """Список всех трат за календарный месяц (для снапшота)."""
    from datetime import date
    start_date = date(year, month, 1)
    end_date = date(year + 1, 1, 1) if month == 12 else date(year, month + 1, 1)
    async with AsyncSessionLocal() as session:
        rows = await session.execute(
            select(Expense).where(
                Expense.user_id == user_id,
                Expense.expense_date >= start_date,
                Expense.expense_date < end_date,
            ).order_by(Expense.expense_date.asc(), Expense.created_at.asc())
        )
        items = rows.scalars().all()
    return [{
        "amount": float(e.amount),
        "description": e.description,
        "category": e.category or "прочее",
        "expense_date": e.expense_date.isoformat(),
    } for e in items]

async def list_today_expenses(user_id: int) -> list[dict]:
    """Список трат за сегодня (Chisinau), отсортированных по day_seq."""
    today = _today_chisinau()
    async with AsyncSessionLocal() as session:
        result = await session.execute(
            select(Expense)
            .where(
                Expense.user_id == user_id,
                Expense.expense_date == today,
            )
            .order_by(Expense.day_seq.asc())
        )
        rows = result.scalars().all()
    return [
        {
            "day_seq":     e.day_seq,
            "amount":      e.amount,
            "description": e.description,
            "category":    e.category,
        }
        for e in rows
    ]




async def delete_last_expenses(user_id: int, n: int) -> dict:
    """Удаляет N последних трат за сегодня по day_seq. Возвращает {deleted, count, empty}."""
    items = await list_today_expenses(user_id)
    if not items:
        return {"deleted": [], "count": 0, "empty": True}
    if n < 1:
        n = 1
    to_delete = items[-n:] if n < len(items) else items[:]
    deleted = []
    for it in to_delete:
        ok, desc = await delete_expense_by_seq(user_id, it["day_seq"])
        if ok:
            deleted.append({"day_seq": it["day_seq"], "desc": desc, "amount": it["amount"]})
    return {"deleted": deleted, "count": len(deleted), "empty": False}


async def delete_expenses_in_period(user_id: int, start, end) -> int:
    """Удаляет все траты в [start, end). Возвращает число удалённых."""
    async with AsyncSessionLocal() as session:
        result = await session.execute(
            sa_delete(Expense).where(
                Expense.user_id == user_id,
                Expense.expense_date >= start,
                Expense.expense_date < end,
            ).returning(Expense.id)
        )
        await session.commit()
        return len(result.fetchall())


async def count_expenses_in_period(user_id: int, start, end) -> dict:
    """Считает траты в периоде для превью подтверждения. {count, total}."""
    async with AsyncSessionLocal() as session:
        r = await session.execute(
            select(func.count(Expense.id), func.coalesce(func.sum(Expense.amount), 0.0)).where(
                Expense.user_id == user_id,
                Expense.expense_date >= start,
                Expense.expense_date < end,
            )
        )
        row = r.one()
        return {"count": row[0], "total": float(row[1])}


async def find_expenses_today(user_id: int, amount: float) -> list[Expense]:
    """Ищет расходы за сегодня по сумме."""
    today = _today_chisinau()
    async with AsyncSessionLocal() as session:
        result = await session.execute(
            select(Expense).where(
                Expense.user_id == user_id,
                Expense.amount == amount,
                Expense.expense_date == today,
            ).order_by(Expense.created_at.desc())
        )
        return list(result.scalars().all())


async def edit_expense_by_seq(
    user_id: int, day_seq: int, new_amount: float
) -> "tuple[bool, float | None]":
    """Ищет трату по day_seq за сегодня (Chisinau), меняет amount."""
    today = _today_chisinau()
    async with AsyncSessionLocal() as session:
        result = await session.execute(
            select(Expense).where(
                Expense.user_id == user_id,
                Expense.day_seq == day_seq,
                Expense.expense_date == today,
            )
        )
        exp = result.scalar_one_or_none()
        if not exp:
            return (False, None)
        old_amount = exp.amount
        exp.amount = new_amount
        await session.commit()
        return (True, old_amount)


async def delete_expense_by_seq(
    user_id: int, day_seq: int
) -> "tuple[bool, str | None]":
    """Удаляет трату по day_seq за сегодня (Chisinau)."""
    today = _today_chisinau()
    async with AsyncSessionLocal() as session:
        result = await session.execute(
            select(Expense).where(
                Expense.user_id == user_id,
                Expense.day_seq == day_seq,
                Expense.expense_date == today,
            )
        )
        exp = result.scalar_one_or_none()
        if not exp:
            return (False, None)
        desc = exp.description
        await session.execute(
            sa_delete(Expense).where(Expense.id == exp.id)
        )
        await session.commit()
        return (True, desc)


async def delete_expense(user_id: int, expense_id: int) -> bool:
    """Удаляет расход по id (с проверкой user_id)."""
    async with AsyncSessionLocal() as session:
        result = await session.execute(
            sa_delete(Expense).where(Expense.id == expense_id, Expense.user_id == user_id)
        )
        await session.commit()
        return result.rowcount > 0


async def update_expense(user_id: int, expense_id: int, new_amount: float) -> bool:
    """Меняет сумму расхода по id (с проверкой user_id)."""
    async with AsyncSessionLocal() as session:
        result = await session.execute(
            select(Expense).where(Expense.id == expense_id, Expense.user_id == user_id)
        )
        exp = result.scalar_one_or_none()
        if not exp:
            return False
        exp.amount = new_amount
        await session.commit()
        return True
