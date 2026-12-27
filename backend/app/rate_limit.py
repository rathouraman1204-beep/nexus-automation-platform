import time
from collections import defaultdict, deque

from fastapi import HTTPException, Request

from app.config import get_settings

_memory: dict[str, deque[float]] = defaultdict(deque)


def _redis():
    try:
        import redis

        client = redis.Redis.from_url(get_settings().redis_url, socket_connect_timeout=0.3)
        client.ping()
        return client
    except Exception:
        return None


def enforce_rate_limit(request: Request, bucket: str, limit: int, window_seconds: int) -> None:
    if get_settings().nexus_env == "test":
        return
    ip = request.client.host if request.client else "unknown"
    key = f"rl:{bucket}:{ip}"
    client = _redis()
    now = time.time()
    if client is not None:
        pipe = client.pipeline()
        pipe.zremrangebyscore(key, 0, now - window_seconds)
        pipe.zadd(key, {str(now): now})
        pipe.zcard(key)
        pipe.expire(key, window_seconds)
        _, _, count, _ = pipe.execute()
        if int(count) > limit:
            raise HTTPException(status_code=429, detail="Rate limit exceeded")
        return
    stamps = _memory[key]
    while stamps and stamps[0] < now - window_seconds:
        stamps.popleft()
    stamps.append(now)
    if len(stamps) > limit:
        raise HTTPException(status_code=429, detail="Rate limit exceeded")
