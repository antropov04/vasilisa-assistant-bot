from datetime import date, datetime
from typing import Optional

from sqlalchemy import func, select

from db.database import AsyncSessionLocal
from db.models import Expense


async def add_expense(
    user_id: int,
    amount: float,
    description: Optional[str] = None,
    category: Optional[str] = None,
) -> Expense:
    """Сохраняет расход в таблицу expenses. Возвращает созданный объект."""
    async with AsyncSessionLocal() as session:
        expense = Expense(
            user_id=user_id,
            amount=amount,
            description=description,
            category=category,
            created_at=datetime.now(),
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
    Сумма расходов за день.

    Возвращает {"total": 150.0, "count": 3, "date": "27.05.2026"}.
    Если target_date не передан — берёт сегодня.
    """
    if target_date is None:
        target_date = date.today()

    day_start = datetime(target_date.year, target_date.month, target_date.day, 0, 0, 0)
    day_end   = datetime(target_date.year, target_date.month, target_date.day, 23, 59, 59)

    async with AsyncSessionLocal() as session:
        result = await session.execute(
            select(
                func.coalesce(func.sum(Expense.amount), 0.0).label("total"),
                func.count(Expense.id).label("count"),
            ).where(
                Expense.user_id == user_id,
                Expense.created_at >= day_start,
                Expense.created_at <= day_end,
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
        target_date = date.today()

    day_start = datetime(target_date.year, target_date.month, target_date.day, 0, 0, 0)
    day_end   = datetime(target_date.year, target_date.month, target_date.day, 23, 59, 59)

    async with AsyncSessionLocal() as session:
        result = await session.execute(
            select(Expense)
            .where(
                Expense.user_id == user_id,
                Expense.created_at >= day_start,
                Expense.created_at <= day_end,
            )
            .order_by(Expense.created_at.asc())
        )
        return list(result.scalars().all())


async def get_period_analytics(user_id: int, days: int = 7) -> dict:
    """Аналитика трат за период: сумма, топ-категории, сравнение с прошлым периодом."""
    from datetime import timedelta
    now = datetime.now()
    if days == 0:
        start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    else:
        start = now - timedelta(days=days)
    prev_start = now - timedelta(days=days * 2)

    async with AsyncSessionLocal() as session:
        cur = await session.execute(
            select(func.coalesce(func.sum(Expense.amount), 0.0)).where(
                Expense.user_id == user_id,
                Expense.created_at >= start,
            )
        )
        cur_total = float(cur.scalar() or 0.0)

        prev = await session.execute(
            select(func.coalesce(func.sum(Expense.amount), 0.0)).where(
                Expense.user_id == user_id,
                Expense.created_at >= prev_start,
                Expense.created_at < start,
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
                Expense.created_at >= start,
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
