import json
import logging
from datetime import datetime
from zoneinfo import ZoneInfo

import boto3
from botocore.exceptions import ClientError

from config import S3_BUCKET, ALLOWED_USER_IDS
from services.task_manager import get_tasks, get_summary
from services.finance import get_daily_breakdown, get_daily_total

CHISINAU = ZoneInfo("Europe/Chisinau")
logger = logging.getLogger(__name__)


async def save_daily_snapshot(user_id: int) -> bool:
    """
    Собирает задачи и расходы пользователя за сегодня,
    формирует JSON и сохраняет в S3.

    Ключ: s3://{S3_BUCKET}/{user_id}/daily/YYYY-MM-DD.json

    Возвращает True если успешно, False если ошибка.
    """
    if not S3_BUCKET:
        logger.warning("S3_BUCKET не задан — snapshot пропущен для user=%s", user_id)
        return False

    now = datetime.now(tz=CHISINAU)
    date_str = now.date().isoformat()          # "2026-05-28"
    generated_at = now.isoformat()             # "2026-05-28T23:00:00+03:00"

    try:
        # ── задачи ────────────────────────────────────────────────────────────
        summary = await get_summary(user_id)
        tasks   = await get_tasks(user_id)

        task_list = [
            {
                "id":        t.id,
                "text":      t.text,
                "status":    t.status,
                "remind_at": t.remind_at.isoformat() if t.remind_at else None,
            }
            for t in tasks
        ]

        # ── расходы ───────────────────────────────────────────────────────────
        daily_total = await get_daily_total(user_id)
        breakdown   = await get_daily_breakdown(user_id)

        expense_list = [
            {
                "id":          e.id,
                "amount":      e.amount,
                "description": e.description,
                "created_at":  e.created_at.isoformat() if e.created_at else None,
            }
            for e in breakdown
        ]

        # ── payload ───────────────────────────────────────────────────────────
        payload = {
            "user_id":      user_id,
            "date":         date_str,
            "generated_at": generated_at,
            "tasks": {
                "total":   summary["total"],
                "done":    summary["done"],
                "overdue": summary["overdue"],
                "new":     summary["new"],
                "list":    task_list,
            },
            "expenses": {
                "total": daily_total.get("total", 0.0),
                "count": len(expense_list),
                "list":  expense_list,
            },
        }

        body = json.dumps(payload, ensure_ascii=False, indent=2)
        s3_key = f"{user_id}/daily/{date_str}.json"

        # ── загрузка в S3 ─────────────────────────────────────────────────────
        s3 = boto3.client("s3")
        s3.put_object(
            Bucket=S3_BUCKET,
            Key=s3_key,
            Body=body.encode("utf-8"),
            ContentType="application/json; charset=utf-8",
        )

        logger.info(
            "Daily snapshot saved: user=%s s3://%s/%s",
            user_id, S3_BUCKET, s3_key,
        )
        return True

    except ClientError as e:
        logger.error(
            "S3 ClientError for user=%s: %s",
            user_id, e.response["Error"]["Message"],
        )
        return False
    except Exception as e:
        logger.error("save_daily_snapshot failed: user=%s error=%s", user_id, e, exc_info=True)
        return False


async def save_monthly_snapshot(user_id: int, year: int, month: int) -> bool:
    """Снапшот итогов месяца в S3: {user_id}/monthly/YYYY-MM.json"""
    from services.finance import get_month_analytics, list_month_expenses

    if not S3_BUCKET:
        logger.warning("S3_BUCKET не задан — monthly snapshot пропущен для user=%s", user_id)
        return False

    try:
        analytics = await get_month_analytics(user_id, year, month)
        expenses = await list_month_expenses(user_id, year, month)
        payload = {
            "user_id": user_id,
            "year": year,
            "month": month,
            "generated_at": datetime.now(tz=CHISINAU).isoformat(),
            "analytics": analytics,
            "expenses": {"total": analytics["total"], "count": len(expenses), "list": expenses},
        }

        body = json.dumps(payload, ensure_ascii=False, indent=2)
        s3_key = f"{user_id}/monthly/{year:04d}-{month:02d}.json"

        s3 = boto3.client("s3")
        s3.put_object(
            Bucket=S3_BUCKET,
            Key=s3_key,
            Body=body.encode("utf-8"),
            ContentType="application/json; charset=utf-8",
        )

        logger.info("Monthly snapshot saved: user=%s s3://%s/%s", user_id, S3_BUCKET, s3_key)
        return True

    except ClientError as e:
        logger.error("Monthly snapshot S3 ClientError: user=%s %s", user_id, e.response["Error"]["Message"])
        return False
    except Exception as e:
        logger.error("save_monthly_snapshot failed: user=%s %s", user_id, e, exc_info=True)
        return False

