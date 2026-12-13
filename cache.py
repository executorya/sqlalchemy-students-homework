import json
import os

from redis import Redis
from redis.exceptions import RedisError


client = Redis.from_url(
    os.getenv("REDIS_URL", "redis://localhost:6379/0"),
    decode_responses=True,
    socket_connect_timeout=1,
    socket_timeout=1,
)
CACHE_TTL = 60


def get_cached(key: str) -> dict | list | None:
    try:
        value = client.get(key)
    except RedisError:
        return None

    if value is None:
        return None
    try:
        return json.loads(value)
    except json.JSONDecodeError:
        return None


def set_cached(key: str, data: dict | list) -> None:
    try:
        client.setex(
            key,
            CACHE_TTL,
            json.dumps(data, ensure_ascii=False),
        )
    except RedisError:
        pass


def delete_cached(key: str) -> None:
    try:
        client.delete(key)
    except RedisError:
        pass


def student_cache_version() -> str:
    try:
        return client.get("students:version") or "0"
    except RedisError:
        return "0"


def invalidate_students() -> None:
    try:
        client.incr("students:version")
    except RedisError:
        pass
