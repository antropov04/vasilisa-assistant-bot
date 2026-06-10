import logging
import uuid
from qdrant_client import QdrantClient
from qdrant_client.models import Distance, VectorParams, PointStruct, Filter, FieldCondition, MatchValue

from config import QDRANT_URL
from services.ai_engine import get_embedding

logger = logging.getLogger(__name__)

_COLLECTION = "user_memory"
_DIM = 1536

_client = QdrantClient(url=QDRANT_URL)


def ensure_collection() -> None:
    """Создаёт коллекцию памяти, если её ещё нет."""
    existing = [c.name for c in _client.get_collections().collections]
    if _COLLECTION not in existing:
        _client.create_collection(
            collection_name=_COLLECTION,
            vectors_config=VectorParams(size=_DIM, distance=Distance.COSINE),
        )
        logger.info("Qdrant collection '%s' created", _COLLECTION)


async def save_memory(user_id: int, text: str, kind: str = "note") -> bool:
    """Сохраняет факт в память пользователя. kind: note/fact/preference."""
    vector = await get_embedding(user_id, text)
    if vector is None:
        return False
    try:
        _client.upsert(
            collection_name=_COLLECTION,
            points=[PointStruct(
                id=str(uuid.uuid4()),
                vector=vector,
                payload={"user_id": user_id, "text": text, "kind": kind},
            )],
        )
        return True
    except Exception as e:
        logger.error("save_memory failed: %s", e)
        return False


async def search_memory(user_id: int, query: str, limit: int = 3) -> list[str]:
    """Ищет релевантные воспоминания пользователя по смыслу. Только свои (изоляция)."""
    vector = await get_embedding(user_id, query)
    if vector is None:
        return []
    try:
        result = _client.query_points(
            collection_name=_COLLECTION,
            query=vector,
            query_filter=Filter(must=[FieldCondition(key="user_id", match=MatchValue(value=user_id))]),
            limit=limit,
        )
        return [h.payload["text"] for h in result.points if h.payload]
    except Exception as e:
        logger.error("search_memory failed: %s", e)
        return []

_CORR_COLLECTION = "intent_corrections"


def ensure_corr_collection() -> None:
    existing = [c.name for c in _client.get_collections().collections]
    if _CORR_COLLECTION not in existing:
        _client.create_collection(
            collection_name=_CORR_COLLECTION,
            vectors_config=VectorParams(size=_DIM, distance=Distance.COSINE),
        )
        logger.info("Qdrant collection \%s\ created", _CORR_COLLECTION)


async def save_correction(user_id: int, text: str, wrong_intent: str, right_intent: str) -> bool:
    vector = await get_embedding(user_id, text)
    if vector is None:
        return False
    try:
        ensure_corr_collection()
        _client.upsert(
            collection_name=_CORR_COLLECTION,
            points=[PointStruct(
                id=str(uuid.uuid4()),
                vector=vector,
                payload={"user_id": user_id, "text": text,
                         "wrong_intent": wrong_intent, "right_intent": right_intent},
            )],
        )
        return True
    except Exception as e:
        logger.error("save_correction failed: %s", e)
        return False


async def search_corrections(user_id: int, query: str, limit: int = 3) -> list[dict]:
    vector = await get_embedding(user_id, query)
    if vector is None:
        return []
    try:
        ensure_corr_collection()
        result = _client.query_points(
            collection_name=_CORR_COLLECTION,
            query=vector,
            query_filter=Filter(must=[FieldCondition(key="user_id", match=MatchValue(value=user_id))]),
            limit=limit,
        )
        return [{"text": h.payload["text"], "right_intent": h.payload["right_intent"]}
                for h in result.points if h.payload]
    except Exception as e:
        logger.error("search_corrections failed: %s", e)
        return []
