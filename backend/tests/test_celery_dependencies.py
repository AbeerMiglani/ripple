"""The installed Celery stack must be able to start a worker (regression).

pyproject.toml once pinned redis-py below 6, and pip then installed kombu 5.7,
which refuses redis-py below 6.1 at the moment a worker connects to Redis:

    Unrecoverable error: VersionMismatch('Redis transport requires redis-py
    versions 6.1.0 or later. You have 5.3.1')

CI and Vercel run simulations inline, so only the Docker stack's worker found
it. kombu and redis-py now move together (celery[redis]>=5.7, redis>=8.2), and
this test runs kombu's own check against the installed redis-py, with no Redis
server, so a future pin that splits them fails here.
"""

from __future__ import annotations

import importlib.metadata
import subprocess
import sys

import pytest

# conftest.py replaces the `redis` module with a stub for every test, so the
# check runs in a fresh interpreter that sees the real installed packages.
CHECK = """
import types
import kombu.transport.redis as kombu_redis

# _get_client is where kombu raises VersionMismatch when a worker connects.
kombu_redis.Channel._get_client(types.SimpleNamespace(global_keyprefix=None))
print("ok", kombu_redis.redis.__version__)
"""


def test_installed_kombu_accepts_the_installed_redis_py():
    for dist in ("kombu", "redis"):
        try:
            importlib.metadata.version(dist)
        except importlib.metadata.PackageNotFoundError:
            pytest.skip(f"{dist} is not installed")
    result = subprocess.run([sys.executable, "-c", CHECK], capture_output=True, text=True, timeout=60)
    assert result.returncode == 0, result.stderr[-2000:]
    assert result.stdout.startswith("ok ")
