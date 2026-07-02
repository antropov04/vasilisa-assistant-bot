from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import and_, case, delete, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from db.database import AsyncSessionLocal
from db.models import Task

CHISINAU = ZoneInfo("Europe/Chisinau")


# ─── helpers ─────────────────────────────────────────────────────────────────

def _status_order():
    """ORDER BY: new → overdue → done."""
    return case(
        (Task.status == "new", 0),
        (Task.status == "overdue", 1),
        else_=2,
    )


def _to_naive_chisinau(dt: datetime | None) -> datetime | None:
    """
    Конвертирует tz-aware datetime в naive Chisinau-локаль для хранения в БД.
    Колонка remind_at — TIMESTAMP WITHOUT TIME ZONE, значит asyncpg требует naive.
    Значения хранятся как local Chisinau time без tzinfo.
    """
    if dt is None:
        return None
    if dt.tzinfo is not None:
        # Переводим в Chisinau-локаль и снимаем tzinfo
        return dt.astimezone(CHISINAU).replace(tzinfo=None)
    return dt  # уже naive — возвращаем как есть


# ─── public API ──────────────────────────────────────────────────────────────

async def create_task(
    user_id: int,
    text: str,
    remind_at: datetime | None = None,
) -> Task:
    """
    Создаёт задачу со статусом 'new'. Возвращает созданный объект Task.
    remind_at принимает как tz-aware (CHISINAU), так и naive datetime.
    В БД сохраняется как naive Chisinau-локаль.
    """
    async with AsyncSessionLocal() as session:
        task = Task(
            user_id=user_id,
            text=text,
            remind_at=_to_naive_chisinau(remind_at),
            status="new",
            created_at=datetime.now(),
        )
        session.add(task)
        await session.commit()
        await session.refresh(task)
        return task


async def get_tasks(
    user_id: int,
    status: str | None = None,
) -> list[Task]:
    """
    Задачи пользователя, опционально фильтрованные по статусу.
    Сортировка: new → overdue → done, внутри группы — created_at DESC.
    """
    async with AsyncSessionLocal() as session:
        q = select(Task).where(Task.user_id == user_id)
        if status is not None:
            q = q.where(Task.status == status)
        q = q.order_by(_status_order(), Task.created_at.desc())
        result = await session.execute(q)
        return list(result.scalars().all())


async def mark_done(user_id: int, task_id: int) -> Task | None:
    """
    Переводит задачу в статус 'done'.
    Возвращает None если задача не найдена / не принадлежит пользователю.
    """
    async with AsyncSessionLocal() as session:
        result = await session.execute(
            select(Task).where(
                and_(Task.id == task_id, Task.user_id == user_id)
            )
        )
        task = result.scalar_one_or_none()
        if task is None:
            return None
        task.completed_at = datetime.now()
        task.status = "done"
        await session.commit()
        await session.refresh(task)
        return task


async def mark_overdue(user_id: int) -> int:
    """
    Переводит все 'new'-задачи с remind_at < now() в статус 'overdue'.
    Сравниваем с naive Chisinau-локалью (так хранится в БД).
    Возвращает количество обновлённых записей.
    """
    async with AsyncSessionLocal() as session:
        now_naive = datetime.now(tz=CHISINAU).replace(tzinfo=None)
        stmt = (
            update(Task)
            .where(
                and_(
                    Task.user_id == user_id,
                    Task.status == "new",
                    Task.remind_at.isnot(None),
                    Task.remind_at < now_naive,
                )
            )
            .values(status="overdue")
            .returning(Task.id)
        )
        result = await session.execute(stmt)
        await session.commit()
        return [r[0] for r in result.fetchall()]


async def get_summary(user_id: int) -> dict[str, int]:
    """
    Возвращает {"new": N, "done": N, "overdue": N, "total": N}.
    """
    from datetime import datetime as _dt
    _today_start = _dt.now().replace(hour=0, minute=0, second=0, microsecond=0)
    async with AsyncSessionLocal() as session:
        result = await session.execute(
            select(Task.status, func.count(Task.id))
            .where(Task.user_id == user_id)
            .group_by(Task.status)
        )
        counts: dict[str, int] = dict(result.all())
        # done считаем только за сегодня (по completed_at)
        done_today = await session.execute(
            select(func.count(Task.id))
            .where(Task.user_id == user_id,
                   Task.status == "done",
                   Task.completed_at >= _today_start)
        )
        done_count = done_today.scalar() or 0
        return {
            "new":     counts.get("new", 0),
            "done":    done_count,
            "overdue": counts.get("overdue", 0),
            "total":   counts.get("new", 0) + done_count + counts.get("overdue", 0),
        }

async def mark_done_by_text(user_id: int, phrase: str) -> tuple[bool, str | None]:
    async with AsyncSessionLocal() as session:
        res = await session.execute(
            select(Task).where(Task.user_id == user_id, Task.status == "new")
        )
        tasks = list(res.scalars().all())
        p = phrase.lower()
        target = None
        for t in tasks:
            w = t.text.lower().strip()
            root = w[:max(4, len(w) - 2)]
            if w in p or root in p or p in w:
                target = t
                break
        if target is None:
            return (False, None)
        target.status = "done"
        target.completed_at = datetime.now()
        await session.commit()
        return (True, target.text)

async def delete_task_by_id(user_id: int, task_id: int) -> bool:
    async with AsyncSessionLocal() as session:
        res = await session.execute(
            delete(Task).where(Task.id == task_id, Task.user_id == user_id)
        )
        await session.commit()
        return res.rowcount > 0

async def delete_all_tasks(user_id: int) -> list[int]:
    """
    Удаляет все задачи пользователя со статусом 'new'.
    Возвращает список id удалённых записей.
    """
    async with AsyncSessionLocal() as session:
        result = await session.execute(
            delete(Task)
            .where(and_(Task.user_id == user_id, Task.status == "new"))
            .returning(Task.id)
        )
        await session.commit()
        return [row[0] for row in result.fetchall()]


async def list_tasks_in_range(
    user_id: int,
    date_from: str | None = None,
    date_to: str | None = None,
) -> list[Task]:
    """
    Возвращает задачи пользователя (статус new/overdue) с фильтрацией по remind_at.
    date_from / date_to — ISO-строки 'YYYY-MM-DD' в Chisinau-локали.
    Если обе None — возвращает все активные (new+overdue), сортировка по remind_at asc.
    """
    from datetime import datetime, timedelta
    async with AsyncSessionLocal() as session:
        q = select(Task).where(
            Task.user_id == user_id,
            Task.status.in_(["new", "overdue"]),
        )
        if date_from:
            df_naive = datetime.strptime(date_from, "%Y-%m-%d").replace(hour=0, minute=0, second=0)
            q = q.where(Task.remind_at >= df_naive)
        if date_to:
            dt_naive = datetime.strptime(date_to, "%Y-%m-%d").replace(hour=23, minute=59, second=59)
            q = q.where(Task.remind_at <= dt_naive)
        q = q.order_by(Task.remind_at.asc().nullslast(), Task.created_at.asc())
        result = await session.execute(q)
        return list(result.scalars().all())
