from difflib import get_close_matches
import json
import redis.asyncio as aioredis
from config import REDIS_URL

from sqlalchemy import select, delete, func, update

from db.database import AsyncSessionLocal
from db.models import Note, NoteItem


async def add_note(user_id: int, text: str) -> Note:
    async with AsyncSessionLocal() as session:
        note = Note(user_id=user_id, text=text)
        session.add(note)
        await session.commit()
        await session.refresh(note)
        return note


async def list_notes(user_id: int, limit: int = 20) -> list[Note]:
    async with AsyncSessionLocal() as session:
        res = await session.execute(
            select(Note).where(Note.user_id == user_id).order_by(Note.created_at.desc()).limit(limit)
        )
        return list(res.scalars().all())


async def search_notes(user_id: int, query: str, limit: int = 20) -> list[Note]:
    async with AsyncSessionLocal() as session:
        res = await session.execute(
            select(Note)
            .where(Note.user_id == user_id, func.lower(Note.text).contains(query.lower()))
            .order_by(Note.created_at.desc())
            .limit(limit)
        )
        return list(res.scalars().all())


async def delete_note(user_id: int, note_id: int) -> bool:
    async with AsyncSessionLocal() as session:
        res = await session.execute(
            delete(Note).where(Note.id == note_id, Note.user_id == user_id)
        )
        await session.commit()
        return res.rowcount > 0


async def create_note(user_id: int, title: str, body: str | None = None, kind: str = 'note', reminder_at=None, scope: str = 'personal') -> Note:
    async with AsyncSessionLocal() as session:
        res = await session.execute(
            select(func.coalesce(func.max(Note.seq_num), 0)).where(Note.user_id == user_id)
        )
        next_seq = res.scalar_one() + 1
        note = Note(user_id=user_id, seq_num=next_seq, title=title, text=(body or title),
                    kind=kind, reminder_at=reminder_at, scope=scope, status='active')
        session.add(note)
        await session.commit()
        await session.refresh(note)
        return note


async def get_by_seq(user_id: int, seq_num: int) -> Note | None:
    async with AsyncSessionLocal() as session:
        res = await session.execute(
            select(Note).where(Note.user_id == user_id, Note.seq_num == seq_num, Note.status == 'active')
        )
        return res.scalar_one_or_none()


async def get_list(user_id: int, kind: str | None = None, limit: int = 50) -> list[Note]:
    async with AsyncSessionLocal() as session:
        q = select(Note).where(Note.user_id == user_id, Note.status == 'active')
        if kind is not None:
            q = q.where(Note.kind == kind)
        q = q.order_by(Note.seq_num.asc()).limit(limit)
        res = await session.execute(q)
        return list(res.scalars().all())


async def update_title(user_id: int, seq_num: int, new_title: str) -> bool:
    async with AsyncSessionLocal() as session:
        res = await session.execute(
            update(Note).where(Note.user_id == user_id, Note.seq_num == seq_num)
            .values(title=new_title)
        )
        await session.commit()
        return res.rowcount > 0


async def delete_by_seq(user_id: int, seq_num: int) -> bool:
    async with AsyncSessionLocal() as session:
        res = await session.execute(
            delete(Note).where(Note.user_id == user_id, Note.seq_num == seq_num)
        )
        await session.commit()
        return res.rowcount > 0


async def set_kind(user_id: int, seq_num: int, new_kind: str) -> bool:
    async with AsyncSessionLocal() as session:
        note_res = await session.execute(
            select(Note).where(Note.user_id == user_id, Note.seq_num == seq_num)
        )
        note = note_res.scalar_one_or_none()
        if note is None:
            return False
        values: dict = {"kind": new_kind}
        if new_kind == "note" and note.kind == "list":
            items_res = await session.execute(
                select(NoteItem).where(NoteItem.note_id == note.id).order_by(NoteItem.position)
            )
            items = list(items_res.scalars().all())
            if items:
                joined = ", ".join(i.text for i in items)
                values["text"] = (note.text + "\n" + joined) if note.text else joined
        await session.execute(
            update(Note).where(Note.user_id == user_id, Note.seq_num == seq_num).values(**values)
        )
        await session.commit()
        return True


async def add_item(user_id: int, seq_num: int, item_text: str) -> NoteItem | None:
    async with AsyncSessionLocal() as session:
        res = await session.execute(
            select(Note).where(Note.user_id == user_id, Note.seq_num == seq_num, Note.status == 'active')
        )
        note = res.scalar_one_or_none()
        if note is None:
            return None
        pres = await session.execute(
            select(func.coalesce(func.max(NoteItem.position), -1)).where(NoteItem.note_id == note.id)
        )
        next_pos = pres.scalar_one() + 1
        item = NoteItem(note_id=note.id, position=next_pos, text=item_text, checked=False)
        session.add(item)
        await session.commit()
        await session.refresh(item)
        return item


async def get_items(user_id: int, seq_num: int) -> list[NoteItem]:
    async with AsyncSessionLocal() as session:
        nres = await session.execute(
            select(Note.id).where(Note.user_id == user_id, Note.seq_num == seq_num)
        )
        note_id = nres.scalar_one_or_none()
        if note_id is None:
            return []
        ires = await session.execute(
            select(NoteItem).where(NoteItem.note_id == note_id).order_by(NoteItem.position.asc())
        )
        return list(ires.scalars().all())


async def toggle_item(user_id: int, seq_num: int, position: int) -> bool:
    async with AsyncSessionLocal() as session:
        nres = await session.execute(
            select(Note.id).where(Note.user_id == user_id, Note.seq_num == seq_num)
        )
        note_id = nres.scalar_one_or_none()
        if note_id is None:
            return False
        ires = await session.execute(
            select(NoteItem).where(NoteItem.note_id == note_id, NoteItem.position == position)
        )
        item = ires.scalar_one_or_none()
        if item is None:
            return False
        item.checked = not item.checked
        await session.commit()
        return True


async def get_list_with_counts(user_id: int, limit: int = 50) -> list[dict]:
    async with AsyncSessionLocal() as session:
        from sqlalchemy import func as _f
        sub = (
            select(NoteItem.note_id, _f.count().label('cnt'))
            .group_by(NoteItem.note_id)
            .subquery()
        )
        res = await session.execute(
            select(Note, _f.coalesce(sub.c.cnt, 0))
            .outerjoin(sub, sub.c.note_id == Note.id)
            .where(Note.user_id == user_id, Note.status == 'active')
            .order_by(Note.seq_num.asc())
            .limit(limit)
        )
        out = []
        for note, cnt in res.all():
            preview = []
            if cnt:
                ires = await session.execute(
                    select(NoteItem.text)
                    .where(NoteItem.note_id == note.id)
                    .order_by(NoteItem.position.asc())
                    .limit(3)
                )
                preview = [x for x in ires.scalars().all()]
            out.append({
                'seq_num': note.seq_num,
                'title': note.title,
                'kind': note.kind,
                'count': cnt,
                'preview': preview,
                'date': note.created_at.strftime('%d.%m') if note.created_at else '',
            })
        return out


async def toggle_item_by_text(user_id: int, seq_num: int, phrase: str) -> tuple[bool, str | None]:
    async with AsyncSessionLocal() as session:
        nres = await session.execute(
            select(Note.id).where(Note.user_id == user_id, Note.seq_num == seq_num)
        )
        note_id = nres.scalar_one_or_none()
        if note_id is None:
            return (False, None)
        ires = await session.execute(
            select(NoteItem).where(NoteItem.note_id == note_id).order_by(NoteItem.position.asc())
        )
        items = list(ires.scalars().all())
        if not items:
            return (False, None)
        p = phrase.lower()
        best = None
        for it in items:
            w = it.text.lower().strip()
            root = w[:max(4, len(w) - 2)]
            if w in p or root in p:
                best = it
                break
        if best is None:
            return (False, None)
        best.checked = not best.checked
        await session.commit()
        return (True, best.text)


async def delete_item_by_text(user_id: int, seq_num: int, phrase: str) -> tuple[bool, str | None]:
    async with AsyncSessionLocal() as session:
        nres = await session.execute(
            select(Note.id).where(Note.user_id == user_id, Note.seq_num == seq_num)
        )
        note_id = nres.scalar_one_or_none()
        if note_id is None:
            return (False, None)
        ires = await session.execute(
            select(NoteItem).where(NoteItem.note_id == note_id).order_by(NoteItem.position.asc())
        )
        items = list(ires.scalars().all())
        p = phrase.lower()
        target = None
        for it in items:
            w = it.text.lower().strip()
            root = w[:max(4, len(w) - 2)]
            if w in p or root in p:
                target = it
                break
        if target is None:
            return (False, None)
        txt = target.text
        await session.delete(target)
        await session.commit()
        return (True, txt)


async def find_item_in_lists(user_id: int, phrase: str) -> tuple[int, str] | None:
    """Ищет phrase (ILIKE) среди активных списков пользователя.
    Возвращает (seq_num, item_text) первого совпадения или None."""
    from db.database import AsyncSessionLocal
    from db.models import Note, NoteItem
    from sqlalchemy import select
    async with AsyncSessionLocal() as session:
        result = await session.execute(
            select(Note.seq_num, NoteItem.text)
            .join(NoteItem, NoteItem.note_id == Note.id)
            .where(
                Note.user_id == user_id,
                Note.kind == "list",
                Note.status == "active",
                NoteItem.text.ilike(f"%{phrase}%"),
            )
            .limit(1)
        )
        row = result.first()
        return (row.seq_num, row.text) if row else None


async def save_last_action(user_id: int, kind: str, ref: int, text: str) -> None:
    try:
        r = aioredis.from_url(REDIS_URL, decode_responses=True)
        await r.set(f"last_action:{user_id}", json.dumps({"kind": kind, "ref": ref, "text": text}), ex=600)
        await r.aclose()
    except Exception:
        pass

async def get_last_action(user_id: int) -> dict | None:
    try:
        r = aioredis.from_url(REDIS_URL, decode_responses=True)
        raw = await r.get(f"last_action:{user_id}")
        await r.aclose()
        if raw:
            return json.loads(raw)
    except Exception:
        pass
    return None


async def smart_search(user_id: int, keywords: list[str], date_from: str | None = None, date_to: str | None = None) -> dict:
    """Сквозной поиск по заметкам и задачам. keywords — список корней тем. date_from/date_to — ISO-даты или None."""
    from datetime import datetime, timedelta
    from services.task_manager import get_tasks
    df = datetime.strptime(date_from, "%Y-%m-%d") if date_from else None
    dt = datetime.strptime(date_to, "%Y-%m-%d") + timedelta(days=1) if date_to else None
    notes_found = []
    tasks_found = []
    async with AsyncSessionLocal() as session:
        nres = await session.execute(
            select(Note).where(Note.user_id == user_id, Note.status == 'active').order_by(Note.seq_num)
        )
        for n in nres.scalars().all():
            hay = ((n.title or "") + " " + (n.text or "")).lower()
            if keywords and not any(k.lower() in hay for k in keywords):
                continue
            if (df or dt):
                rem = n.reminder_at
                if not rem:
                    continue
                if df and rem < df:
                    continue
                if dt and rem >= dt:
                    continue
            notes_found.append(n)
    all_tasks = await get_tasks(user_id, status="new")
    for t in all_tasks:
        hay = (t.text or "").lower()
        if keywords and not any(k.lower() in hay for k in keywords):
            continue
        if (df or dt) and t.remind_at:
            if df and t.remind_at < df:
                continue
            if dt and t.remind_at >= dt:
                continue
        elif (df or dt) and not t.remind_at:
            continue
        tasks_found.append(t)
    return {"notes": notes_found, "tasks": tasks_found}

async def list_shopping_lists(user_id: int, limit: int = 50) -> list[dict]:
    """Только активные списки (kind='list') с количеством пунктов."""
    rows = await get_list_with_counts(user_id, limit=limit)
    return [r for r in rows if r["kind"] == "list"]


async def list_notes_only(user_id: int, limit: int = 50) -> list[dict]:
    """Только активные заметки (kind='note')."""
    rows = await get_list_with_counts(user_id, limit=limit)
    return [r for r in rows if r["kind"] == "note"]


# ─── Сессия магазина (active_list в Redis) ────────────────────────────────────

_ACTIVE_LIST_TTL = 10800  # 3 часа


async def set_active_list(user_id: int, seq_num: int) -> None:
    r = aioredis.from_url(REDIS_URL, decode_responses=True)
    await r.set(f"active_list:{user_id}", str(seq_num), ex=_ACTIVE_LIST_TTL)
    await r.aclose()


async def get_active_list(user_id: int) -> int | None:
    r = aioredis.from_url(REDIS_URL, decode_responses=True)
    val = await r.get(f"active_list:{user_id}")
    await r.aclose()
    return int(val) if val else None


async def clear_active_list(user_id: int) -> None:
    r = aioredis.from_url(REDIS_URL, decode_responses=True)
    await r.delete(f"active_list:{user_id}")
    await r.aclose()


async def check_item_in_list(
    user_id: int, seq_num: int, phrase: str
) -> tuple[str, int, int] | None:
    """Отмечает пункт по тексту (нечёткое совпадение) в списке seq_num.
    Возвращает (item_text, checked_count, total_count) или None если не нашёл.
    """
    async with AsyncSessionLocal() as session:
        nres = await session.execute(
            select(Note.id).where(
                Note.user_id == user_id,
                Note.seq_num == seq_num,
                Note.status == "active",
            )
        )
        note_id = nres.scalar_one_or_none()
        if note_id is None:
            return None
        ires = await session.execute(
            select(NoteItem).where(NoteItem.note_id == note_id).order_by(NoteItem.position)
        )
        items = list(ires.scalars().all())
        if not items:
            return None
        p = phrase.lower().strip()
        target = None
        for it in items:
            w = it.text.lower().strip()
            root = w[: max(4, len(w) - 2)]
            if w in p or root in p or p in w:
                target = it
                break
        if target is None:
            item_texts = [it.text.lower().strip() for it in items]
            close = get_close_matches(p, item_texts, n=1, cutoff=0.6)
            if close:
                target = next(it for it in items if it.text.lower().strip() == close[0])
        if target is None:
            return None
        target.checked = True
        await session.commit()
        # пересчитываем после commit
        checked = sum(1 for it in items if it.checked or it is target)
        return (target.text, checked, len(items))


async def format_list_with_checks(user_id: int, seq_num: int) -> str | None:
    """Возвращает отформатированный список с галочками или None если не найден."""
    note = await get_by_seq(user_id, seq_num)
    if note is None or note.kind != "list":
        return None
    items = await get_items(user_id, seq_num)
    if not items:
        return f"📋 <b>{note.title}</b> (№{seq_num}) — пусто"
    lines = [f"{'☑' if it.checked else '☐'} {i+1}. {it.text}" for i, it in enumerate(items)]
    return f"📋 <b>{note.title}</b> (№{seq_num}):\n" + "\n".join(lines)

# ─── Состояние закрытия списка (Redis) ───────────────────────────────────────

_CLOSING_LIST_TTL = 3600  # 1 час


async def set_closing_list(user_id: int, seq_num: int) -> None:
    r = aioredis.from_url(REDIS_URL, decode_responses=True)
    await r.set(f"closing_list:{user_id}", str(seq_num), ex=_CLOSING_LIST_TTL)
    await r.aclose()


async def get_closing_list(user_id: int) -> int | None:
    r = aioredis.from_url(REDIS_URL, decode_responses=True)
    val = await r.get(f"closing_list:{user_id}")
    await r.aclose()
    return int(val) if val else None


async def clear_closing_list(user_id: int) -> None:
    r = aioredis.from_url(REDIS_URL, decode_responses=True)
    await r.delete(f"closing_list:{user_id}")
    await r.aclose()


async def archive_list(user_id: int, seq_num: int) -> str | None:
    """Переводит список в status='archived'. Возвращает заголовок или None."""
    async with AsyncSessionLocal() as session:
        res = await session.execute(
            select(Note).where(Note.user_id == user_id, Note.seq_num == seq_num)
        )
        note = res.scalar_one_or_none()
        if note is None:
            return None
        title = note.title
        await session.execute(
            update(Note)
            .where(Note.user_id == user_id, Note.seq_num == seq_num)
            .values(status="archived")
        )
        await session.commit()
        return title


async def count_archived_lists(user_id: int) -> int:
    """Считает archived списки пользователя."""
    async with AsyncSessionLocal() as session:
        res = await session.execute(
            select(func.count(Note.id)).where(
                Note.user_id == user_id,
                Note.status == "archived",
                Note.kind == "list",
            )
        )
        return res.scalar_one() or 0


async def purge_archived_lists(user_id: int) -> int:
    """Удаляет все archived списки (и их items). Возвращает число удалённых."""
    async with AsyncSessionLocal() as session:
        # Собираем id
        res = await session.execute(
            select(Note.id).where(
                Note.user_id == user_id,
                Note.status == "archived",
                Note.kind == "list",
            )
        )
        ids = [row[0] for row in res.all()]
        if not ids:
            return 0
        await session.execute(
            delete(NoteItem).where(NoteItem.note_id.in_(ids))
        )
        await session.execute(
            delete(Note).where(Note.id.in_(ids))
        )
        await session.commit()
        return len(ids)
