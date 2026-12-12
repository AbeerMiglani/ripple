"""
Redis connection.

Used as:
- Celery broker (task queue)
- Celery result backend
- Pub/Sub channel for streaming simulation wave progress to WebSocket clients
"""

import redis
import redis.asyncio as async_redis

from app.config import settings

_pool = None
_async_pool = None

#: RESP2, the protocol redis-py used before 8.0 made RESP3 its default. The
#: app uses nothing RESP3 adds, and RESP2 works the same with every hosted
#: Redis, so the wire protocol did not change with the upgrade.
_PROTOCOL = 2

#: Each open WebSocket holds one pub/sub connection from the async pool for up
#: to app.api.ws._MAX_WAIT_SECONDS, and nothing else limits how many sockets a
#: process serves. redis-py 8 caps a pool at 100 connections by default, which
#: would refuse the 101st viewer with "Too many connections". Redis's own
#: default limit (maxclients) is 10000, so the pool is not the tighter limit.
_ASYNC_MAX_CONNECTIONS = 10_000

#: Bounds every Redis call, so an unreachable server fails a request in
#: seconds instead of holding it until the host's own timeout. The health
#: check re-validates a connection idle for longer than this many seconds,
#: since hosted Redis closes idle connections server-side.
_CONNECTION_OPTIONS = {
    "decode_responses": True,
    "protocol": _PROTOCOL,
    "socket_connect_timeout": 5,
    "socket_timeout": 5,
    "health_check_interval": 30,
}


def get_redis_pool():
    """Lazy-initialize and return a Redis connection pool."""
    global _pool
    if _pool is None:
        _pool = redis.ConnectionPool.from_url(settings.redis_url, **_CONNECTION_OPTIONS)
    return _pool


def get_redis_client() -> redis.Redis:
    """Return a Redis client from the shared pool."""
    return redis.Redis(connection_pool=get_redis_pool())


def get_async_redis_client() -> async_redis.Redis:
    """Return a non-blocking Redis client for ASGI/WebSocket paths."""
    global _async_pool
    if _async_pool is None:
        # socket_timeout=None: a WebSocket's pub/sub listener legitimately
        # waits on a quiet channel for longer than any fixed bound. It must be
        # explicit, because redis-py 8 sets a 5 s socket timeout by default.
        _async_pool = async_redis.ConnectionPool.from_url(
            settings.redis_url,
            decode_responses=True,
            protocol=_PROTOCOL,
            socket_connect_timeout=5,
            socket_timeout=None,
            max_connections=_ASYNC_MAX_CONNECTIONS,
        )
    return async_redis.Redis(connection_pool=_async_pool)


def verify_redis_connection() -> bool:
    """Ping Redis to verify connectivity."""
    try:
        client = get_redis_client()
        return bool(client.ping())
    except Exception:
        return False
