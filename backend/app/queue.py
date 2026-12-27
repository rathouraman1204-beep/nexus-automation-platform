import json
from typing import Any

from app.config import get_settings

QUEUE_KEY = "nexus:jobs"


def _client():
    import redis

    return redis.Redis.from_url(get_settings().redis_url, decode_responses=True, socket_connect_timeout=0.5)


def enqueue(job: dict[str, Any]) -> bool:
    try:
        _client().rpush(QUEUE_KEY, json.dumps(job))
        return True
    except Exception:
        return False


def dequeue(timeout: int = 2) -> dict[str, Any] | None:
    try:
        item = _client().blpop(QUEUE_KEY, timeout=timeout)
    except Exception:
        return None
    if not item:
        return None
    return json.loads(item[1])


def redis_ok() -> bool:
    try:
        return bool(_client().ping())
    except Exception:
        return False
