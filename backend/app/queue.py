import json
import logging
from functools import lru_cache
from typing import Any

from app.config import get_settings

QUEUE_KEY = "nexus:jobs"
WORKER_LOCK_KEY = "nexus:worker:lock"
WORKER_HEARTBEAT_KEY = "nexus:worker:heartbeat"

logger = logging.getLogger("nexus.queue")


@lru_cache(maxsize=4)
def _pooled_client(url: str):
    import redis

    return redis.Redis.from_url(url, decode_responses=True, socket_connect_timeout=2, health_check_interval=30)


def _client():
    return _pooled_client(get_settings().redis_url)


def enqueue(job: dict[str, Any]) -> bool:
    try:
        _client().rpush(QUEUE_KEY, json.dumps(job))
        return True
    except Exception as exc:
        logger.warning("Could not enqueue job: %s", type(exc).__name__)
        return False


def run_inline(queued: bool) -> bool:
    """Decide whether the caller executes a job itself instead of the worker."""
    settings = get_settings()
    if settings.nexus_inline_worker:
        return True
    if queued:
        return False
    # Production leaves the execution queued for worker recovery.
    return not settings.is_production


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


def acquire_worker_lock(owner: str, ttl: int = 60) -> bool:
    return bool(_client().set(WORKER_LOCK_KEY, owner, nx=True, ex=ttl))


def refresh_worker_lock(owner: str, ttl: int = 60) -> bool:
    script = "if redis.call('get', KEYS[1]) == ARGV[1] then return redis.call('expire', KEYS[1], ARGV[2]) end return 0"
    return bool(_client().eval(script, 1, WORKER_LOCK_KEY, owner, ttl))


def release_worker_lock(owner: str) -> None:
    script = "if redis.call('get', KEYS[1]) == ARGV[1] then return redis.call('del', KEYS[1]) end return 0"
    try:
        _client().eval(script, 1, WORKER_LOCK_KEY, owner)
    except Exception:
        pass


def record_worker_heartbeat(state: str = "polling", ttl: int = 60) -> None:
    try:
        _client().set(WORKER_HEARTBEAT_KEY, state, ex=ttl)
    except Exception:
        pass


def clear_worker_heartbeat(owner: str) -> None:
    script = "if redis.call('get', KEYS[1]) == ARGV[1] then return redis.call('del', KEYS[2]) end return 0"
    try:
        _client().eval(script, 2, WORKER_LOCK_KEY, WORKER_HEARTBEAT_KEY, owner)
    except Exception:
        pass


def worker_status() -> dict[str, Any]:
    try:
        client = _client()
        state = client.get(WORKER_HEARTBEAT_KEY)
        return {"state": state or "offline", "queuedJobs": int(client.llen(QUEUE_KEY))}
    except Exception:
        return {"state": "unknown", "queuedJobs": None}


def queue_depth() -> int:
    return int(_client().llen(QUEUE_KEY))
