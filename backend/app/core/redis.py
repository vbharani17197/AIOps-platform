"""Shared Redis client (demo-environment state store and lightweight queue)."""
from functools import lru_cache

import redis as redis_lib

from app.core.config import get_settings


@lru_cache
def get_redis() -> redis_lib.Redis:
    return redis_lib.Redis.from_url(get_settings().REDIS_URL, decode_responses=True)
