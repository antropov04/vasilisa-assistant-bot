import os
from dotenv import load_dotenv

load_dotenv()

BOT_TOKEN: str = os.environ["BOT_TOKEN"]
ALLOWED_USER_IDS: list[int] = [
    int(uid) for uid in os.environ["ALLOWED_USER_IDS"].split(",")
]

POSTGRES_URL: str = os.environ["POSTGRES_URL"]
REDIS_URL: str = os.environ["REDIS_URL"]
QDRANT_URL: str = os.environ["QDRANT_URL"]
TIMEZONE: str = os.getenv("TIMEZONE", "UTC")
S3_BUCKET: str = os.getenv("S3_BUCKET", "")

# Конфиг на каждого пользователя: {user_id: {"key": "sk-or-..."}}
USER_CONFIG: dict[int, dict] = {}
for uid in ALLOWED_USER_IDS:
    env_key = f"OPENROUTER_KEY_{uid}"
    api_key = os.getenv(env_key)
    if api_key:
        USER_CONFIG[uid] = {"key": api_key}
