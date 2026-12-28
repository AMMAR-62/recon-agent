import json
from typing import Any

import redis.asyncio as aioredis

from app.core.config import get_settings
from app.core.logging import get_logger

logger = get_logger(__name__)

_redis_client: aioredis.Redis | None = None


def get_redis() -> aioredis.Redis:
    """Return a singleton async Redis client."""
    global _redis_client
    if _redis_client is None:
        settings = get_settings()
        _redis_client = aioredis.from_url(
            settings.REDIS_URL,
            encoding="utf-8",
            decode_responses=True,
        )
    return _redis_client


def set_redis_client(client: aioredis.Redis) -> None:
    """Override Redis client (used by tests with fakeredis)."""
    global _redis_client
    _redis_client = client


async def check_redis_health() -> bool:
    """Verify Redis connectivity via PING."""
    try:
        client = get_redis()
        return bool(await client.ping())
    except Exception as exc:
        logger.warning("redis_healthcheck_failed", error=str(exc))
        return False


async def cache_run_checkpoint(run_id: str, state: dict[str, Any]) -> None:
    """Persist a JSON checkpoint of the LangGraph state in Redis with 24h TTL."""
    try:
        client = get_redis()
        await client.set(f"recon:checkpoint:{run_id}", json.dumps(state, default=str), ex=86400)
    except Exception as exc:
        logger.warning("redis_checkpoint_write_failed", run_id=run_id, error=str(exc))


async def get_run_checkpoint(run_id: str) -> dict[str, Any] | None:
    """Fetch a cached LangGraph checkpoint from Redis."""
    try:
        client = get_redis()
        raw = await client.get(f"recon:checkpoint:{run_id}")
        return json.loads(raw) if raw else None
    except Exception as exc:
        logger.warning("redis_checkpoint_read_failed", run_id=run_id, error=str(exc))
        return None
