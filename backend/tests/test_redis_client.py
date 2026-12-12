"""The real redis-py client, as app.db.redis configures it (regression).

redis-py 8 changed client defaults: RESP3 on the wire, a 5 s socket timeout, and
a cap of 100 connections per pool. app.db.redis sets what the app needs (RESP2,
no socket timeout for the WebSocket pub/sub listener, a pool large enough for
every open WebSocket). These tests check those settings on the real library.

conftest.py replaces `redis` and `app.db.redis` with stubs for every test, so
each check runs in a fresh interpreter. The first test needs no server. The
second needs a disposable Redis: set RIPPLE_TEST_REDIS_URL, e.g.
redis://localhost:6379/15. Every key it makes has a unique "ripple-test:<ns>"
name in it, and it deletes them all at the end.
"""

from __future__ import annotations

import importlib.metadata
import json
import os
import socket
import subprocess
import sys
from pathlib import Path

import pytest

BACKEND = Path(__file__).resolve().parents[1]
TEST_REDIS_URL = os.environ.get("RIPPLE_TEST_REDIS_URL")


def _require_real_packages(*dists: str) -> None:
    for dist in dists:
        try:
            importlib.metadata.version(dist)
        except importlib.metadata.PackageNotFoundError:
            pytest.skip(f"{dist} is not installed")


def _run(code: str, **env: str) -> dict:
    result = subprocess.run(
        [sys.executable, "-c", code],
        cwd=BACKEND,
        env={**os.environ, "ENVIRONMENT": "test", **env},
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert result.returncode == 0, result.stderr[-3000:]
    return json.loads(result.stdout.strip().splitlines()[-1])


def _closed_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


CONFIG_CHECK = """
import json, time
import redis
from app.db import redis as app_redis

sync_kwargs = app_redis.get_redis_pool().connection_kwargs
async_pool = app_redis.get_async_redis_client().connection_pool

start = time.monotonic()
reachable = app_redis.verify_redis_connection()
verify_seconds = time.monotonic() - start
try:
    app_redis.get_redis_client().ping()
    ping_error = None
except redis.exceptions.ConnectionError as exc:
    ping_error = type(exc).__name__

print(json.dumps({
    "sync": {k: sync_kwargs.get(k) for k in ("protocol", "socket_timeout", "socket_connect_timeout", "decode_responses")},
    "async": {k: async_pool.connection_kwargs.get(k) for k in ("protocol", "socket_timeout", "socket_connect_timeout", "decode_responses")},
    "async_max_connections": async_pool.max_connections,
    "reachable": reachable,
    "verify_seconds": verify_seconds,
    "ping_error": ping_error,
}))
"""


def test_client_settings_survive_the_redis_py_8_defaults():
    _require_real_packages("redis", "pydantic-settings")
    out = _run(CONFIG_CHECK, REDIS_URL=f"redis://127.0.0.1:{_closed_port()}/0")

    assert out["sync"] == {"protocol": 2, "socket_timeout": 5, "socket_connect_timeout": 5, "decode_responses": True}
    # No socket timeout on the listener's pool (redis-py 8's default is 5 s).
    assert out["async"] == {"protocol": 2, "socket_timeout": None, "socket_connect_timeout": 5, "decode_responses": True}
    # Not redis-py 8's default of 100: each open WebSocket holds a connection.
    assert out["async_max_connections"] >= 1_000

    # An unreachable Redis still fails a call at once, not after retries with
    # backoff: the rate limiter fails production closed on this error.
    assert out["reachable"] is False
    assert out["ping_error"] == "ConnectionError"
    assert out["verify_seconds"] < 2.0


LIVE_CHECK = """
import asyncio, json, time
from app.db import redis as app_redis
from app.celery_app import celery_app

QUIET_SECONDS = 6.5  # longer than redis-py 8's default 5 s socket timeout
VIEWERS = 120
client = app_redis.get_redis_client()
key = "ripple-test:" + str(time.time_ns())

# The rate limiter's pipeline (app.security.enforce_rate_limit), twice.
counts = []
for _ in range(2):
    pipe = client.pipeline()
    pipe.set(key, 0, ex=60, nx=True)
    pipe.incr(key)
    counts.append(pipe.execute())
ttl = client.ttl(key)

# The cache calls (analytics, recommendation_cache, ingestion).
client.setex(key + ":cache", 60, json.dumps({"score": 0.5, "name": "Ward é"}))
cached = json.loads(client.get(key + ":cache"))
deleted = client.delete(key, key + ":cache")
sync_resp = client.client_info()["resp"]


async def listen():
    async_client = app_redis.get_async_redis_client()
    async_resp = (await async_client.client_info())["resp"]
    pubsub = async_client.pubsub()
    channel = key + ":channel"
    await pubsub.subscribe(channel)
    # Poll a quiet channel the way app.api.ws does, for longer than 5 s.
    start = time.monotonic()
    while time.monotonic() - start < QUIET_SECONDS:
        assert await pubsub.get_message(ignore_subscribe_messages=True, timeout=1.0) is None
    client.publish(channel, json.dumps({"status": "completed"}))
    message = None
    for _ in range(5):
        message = await pubsub.get_message(ignore_subscribe_messages=True, timeout=1.0)
        if message:
            break
    await pubsub.unsubscribe(channel)
    await pubsub.aclose()

    # One pub/sub connection per open WebSocket: more than redis-py 8's
    # default pool cap of 100, where the 101st fails "Too many connections".
    viewers = []
    try:
        for i in range(VIEWERS):
            viewer = async_client.pubsub()
            await viewer.subscribe(f"{channel}:{i}")
            viewers.append(viewer)
    finally:
        for viewer in viewers:
            await viewer.aclose()
    await async_client.aclose()
    return async_resp, message, len(viewers)


async_resp, message, viewers = asyncio.run(listen())

# A Celery broker round trip through kombu's Redis transport: the path that
# stopped the worker when kombu and redis-py disagreed on versions.
with celery_app.connection_for_write() as conn:
    conn.ensure_connection(max_retries=1)
    queue = conn.SimpleQueue(key + ":queue")
    queue.put({"probe": 1})
    received = queue.get(timeout=5)
    payload = received.payload
    received.ack()
    queue.clear()
    queue.close()

# Every key this run made has `key` in its name, kombu's binding keys
# ("_kombu.binding.<queue>") included.
for leftover in list(client.scan_iter(match=f"*{key}*")):
    client.delete(leftover)
left_behind = list(client.scan_iter(match=f"*{key}*"))

print(json.dumps({
    "counts": counts, "ttl": ttl, "cached": cached, "deleted": deleted,
    "resp": [sync_resp, async_resp], "message": message and json.loads(message["data"]),
    "broker_payload": payload, "viewers": viewers, "left_behind": left_behind,
}))
"""


@pytest.mark.skipif(not TEST_REDIS_URL, reason="RIPPLE_TEST_REDIS_URL is not set")
def test_real_redis_round_trips_with_the_app_settings():
    _require_real_packages("redis", "pydantic-settings", "celery", "kombu")
    out = _run(LIVE_CHECK, REDIS_URL=TEST_REDIS_URL, CELERY_BROKER_URL=TEST_REDIS_URL)

    assert out["resp"] == ["2", "2"], "the app's connections should speak RESP2"
    assert out["counts"] == [[True, 1], [None, 2]]
    assert 0 < out["ttl"] <= 60
    assert out["cached"] == {"score": 0.5, "name": "Ward é"}
    assert out["deleted"] == 2
    assert out["message"] == {"status": "completed"}, "the listener lost its subscription on a quiet channel"
    assert out["broker_payload"] == {"probe": 1}
    assert out["viewers"] == 120
    assert out["left_behind"] == []
