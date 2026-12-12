"""Tests for the simulation WebSocket's completion-event race fix.

Redis pub/sub does not replay missed messages. A simulation that settles
between the "does this id exist" check and the pub/sub subscribe actually
taking effect -- entirely possible for a fast cascade, or just a client slow
to connect -- used to leave the connection subscribed to a channel that would
never publish again, with no idle timeout to ever notice. The fix: check the
durable row immediately after accepting, and fall back to it on every idle
poll tick inside the wait loop too, so a missed publish is caught within
about a second either way.
"""

from __future__ import annotations

import json
import sys
import uuid
from pathlib import Path
from unittest.mock import MagicMock

import pytest

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

# Lean-environment shims are installed once for the whole suite by
# tests/conftest.py, before this file is collected.
from app.api.ws import _current_status, simulation_websocket


class _FakeWebSocket:
    def __init__(self, extensions=None):
        self.headers: dict = {}
        self.query_params: dict = {}
        # Without the denial-response extension, refusals fall back to close codes.
        self.scope: dict = {"type": "websocket", "subprotocols": [], "extensions": extensions or {}}
        self.sent: list[str] = []
        self.closed: tuple | None = None
        self.denied = None
        self.accepted = False
        self.accepted_subprotocol = None

    async def close(self, code=None, reason=None):
        self.closed = (code, reason)

    async def send_denial_response(self, response):
        self.denied = response

    async def accept(self, subprotocol=None):
        self.accepted = True
        self.accepted_subprotocol = subprotocol

    async def send_text(self, text):
        self.sent.append(text)


class _FakePubSub:
    def __init__(self, messages=None):
        self._messages = list(messages or [])

    async def subscribe(self, _channel):
        pass

    async def get_message(self, ignore_subscribe_messages=True, timeout=1.0):
        return self._messages.pop(0) if self._messages else None

    async def unsubscribe(self, _channel):
        pass

    # Only aclose(): redis-py deprecated the async PubSub.close() in 5.0.1,
    # so a return to close() fails these tests.
    async def aclose(self):
        pass


class _FakeAsyncRedis:
    def __init__(self, pubsub: _FakePubSub):
        self._pubsub = pubsub

    def pubsub(self):
        return self._pubsub


def _db_returning(row):
    """A db whose query().filter().first() answers with a fixed row."""
    db = MagicMock()
    db.query.return_value.filter.return_value.first.return_value = row
    return db


def _session_factory(db):
    cm = MagicMock()
    cm.__enter__ = MagicMock(return_value=db)
    cm.__exit__ = MagicMock(return_value=False)
    return lambda: cm


# ---------------------------------------------------------------------------
# _current_status
# ---------------------------------------------------------------------------


def test_current_status_reads_the_status_column(monkeypatch):
    monkeypatch.setattr("app.api.ws.SessionLocal", _session_factory(_db_returning(("completed",))))
    assert _current_status(uuid.uuid4()) == "completed"


def test_current_status_none_when_simulation_missing(monkeypatch):
    monkeypatch.setattr("app.api.ws.SessionLocal", _session_factory(_db_returning(None)))
    assert _current_status(uuid.uuid4()) is None


async def test_status_lookups_run_off_the_event_loop(monkeypatch):
    """The lookup is a blocking DB round trip; on the loop thread it would
    stall every other request and socket this process is serving."""
    import threading

    loop_thread = threading.get_ident()
    seen: list[int] = []

    def lookup(_sid):
        seen.append(threading.get_ident())
        return "completed"

    monkeypatch.setattr("app.api.ws.websocket_principal", MagicMock())
    monkeypatch.setattr("app.api.ws._current_status", lookup)

    await simulation_websocket(_FakeWebSocket(), str(uuid.uuid4()))

    assert seen and all(tid != loop_thread for tid in seen)


# ---------------------------------------------------------------------------
# simulation_websocket
# ---------------------------------------------------------------------------


async def test_unknown_simulation_closes_without_accepting(monkeypatch):
    monkeypatch.setattr("app.api.ws.websocket_principal", MagicMock())
    monkeypatch.setattr("app.api.ws.SessionLocal", _session_factory(_db_returning(None)))

    ws = _FakeWebSocket()
    await simulation_websocket(ws, str(uuid.uuid4()))

    assert ws.accepted is False
    assert ws.closed == (1008, "Simulation not found")


async def test_already_settled_status_sends_immediately_with_no_pubsub_subscribe(monkeypatch):
    """The core race: a simulation that finished before this connection was
    ever subscribed must still get a terminal message, not silence."""
    monkeypatch.setattr("app.api.ws.websocket_principal", MagicMock())
    monkeypatch.setattr("app.api.ws.SessionLocal", _session_factory(_db_returning(("completed",))))
    # No redis client patched at all -- reaching for it would be an error,
    # since the already-settled path must return before ever needing it.
    monkeypatch.setattr("app.api.ws.get_async_redis_client", MagicMock(side_effect=AssertionError("should not be called")))

    ws = _FakeWebSocket()
    await simulation_websocket(ws, str(uuid.uuid4()))

    assert ws.accepted is True
    assert json.loads(ws.sent[0]) == {"status": "completed"}


async def test_pubsub_message_delivers_normally_when_not_racing(monkeypatch):
    monkeypatch.setattr("app.api.ws.websocket_principal", MagicMock())
    monkeypatch.setattr("app.api.ws.SessionLocal", _session_factory(_db_returning(("running",))))
    fake_pubsub = _FakePubSub(messages=[{"data": json.dumps({"status": "completed"})}])
    monkeypatch.setattr("app.api.ws.get_async_redis_client", lambda: _FakeAsyncRedis(fake_pubsub))

    ws = _FakeWebSocket()
    await simulation_websocket(ws, str(uuid.uuid4()))

    assert json.loads(ws.sent[0]) == {"status": "completed"}


async def test_idle_poll_falls_back_to_the_row_when_pubsub_stays_silent(monkeypatch):
    """Simulates the message being missed entirely (e.g. published in the gap
    before subscribe took effect): pub/sub never delivers anything, but the
    row itself settles a couple of ticks in, and the fallback must catch it
    without waiting for the full wait budget."""
    monkeypatch.setattr("app.api.ws.websocket_principal", MagicMock())
    statuses = iter(["running", "running", "completed"])
    monkeypatch.setattr("app.api.ws._current_status", lambda _sid: next(statuses))
    fake_pubsub = _FakePubSub(messages=[])  # never publishes
    monkeypatch.setattr("app.api.ws.get_async_redis_client", lambda: _FakeAsyncRedis(fake_pubsub))

    ws = _FakeWebSocket()
    await simulation_websocket(ws, str(uuid.uuid4()))

    assert json.loads(ws.sent[-1]) == {"status": "completed"}


# ---------------------------------------------------------------------------
# Handshake rate limiting and clean close (regressions)
# ---------------------------------------------------------------------------


async def test_rate_limited_handshake_closes_1013_before_any_lookup(monkeypatch):
    """The WebSocket handshake used to bypass the per-client rate limit that
    guards every HTTP route, although each open socket polls the database."""
    from fastapi import HTTPException

    monkeypatch.setattr(
        "app.api.ws.enforce_rate_limit",
        MagicMock(side_effect=HTTPException(status_code=429, detail="Rate limit exceeded")),
    )
    principal = MagicMock()
    monkeypatch.setattr("app.api.ws.websocket_principal", principal)
    monkeypatch.setattr("app.api.ws._current_status", MagicMock(side_effect=AssertionError("no DB lookup")))

    ws = _FakeWebSocket()
    await simulation_websocket(ws, str(uuid.uuid4()))

    assert ws.accepted is False
    assert ws.closed == (1013, "Rate limit exceeded")
    principal.assert_not_called()


async def test_unavailable_limiter_closes_1013_service_unavailable(monkeypatch):
    from fastapi import HTTPException

    monkeypatch.setattr(
        "app.api.ws.enforce_rate_limit",
        MagicMock(side_effect=HTTPException(status_code=503, detail="Request limiter unavailable")),
    )
    ws = _FakeWebSocket()
    await simulation_websocket(ws, str(uuid.uuid4()))

    assert ws.accepted is False
    assert ws.closed == (1013, "Service unavailable")


async def test_rate_limiter_receives_the_websocket(monkeypatch):
    limiter = MagicMock()
    monkeypatch.setattr("app.api.ws.enforce_rate_limit", limiter)
    monkeypatch.setattr("app.api.ws.websocket_principal", MagicMock())
    monkeypatch.setattr("app.api.ws._current_status", lambda _sid: "completed")

    ws = _FakeWebSocket()
    await simulation_websocket(ws, str(uuid.uuid4()))

    limiter.assert_called_once_with(ws)


async def test_settled_status_is_followed_by_a_normal_close(monkeypatch):
    monkeypatch.setattr("app.api.ws.enforce_rate_limit", MagicMock())
    monkeypatch.setattr("app.api.ws.websocket_principal", MagicMock())
    monkeypatch.setattr("app.api.ws._current_status", lambda _sid: "failed")

    ws = _FakeWebSocket()
    await simulation_websocket(ws, str(uuid.uuid4()))

    assert json.loads(ws.sent[-1]) == {"status": "failed"}
    assert ws.closed == (1000, None)


async def test_terminal_pubsub_message_is_followed_by_a_normal_close(monkeypatch):
    monkeypatch.setattr("app.api.ws.enforce_rate_limit", MagicMock())
    monkeypatch.setattr("app.api.ws.websocket_principal", MagicMock())
    monkeypatch.setattr("app.api.ws._current_status", lambda _sid: "running")
    fake_pubsub = _FakePubSub(
        messages=[
            {"data": json.dumps({"status": "running", "wave": 1})},
            {"data": json.dumps({"status": "completed"})},
        ]
    )
    monkeypatch.setattr("app.api.ws.get_async_redis_client", lambda: _FakeAsyncRedis(fake_pubsub))

    ws = _FakeWebSocket()
    await simulation_websocket(ws, str(uuid.uuid4()))

    assert [json.loads(m)["status"] for m in ws.sent] == ["running", "completed"]
    assert ws.closed == (1000, None)


# ---------------------------------------------------------------------------
# Refusals as real HTTP responses, and the subprotocol
# ---------------------------------------------------------------------------

_DENIAL = {"websocket.http.response": {}}


async def test_rate_limited_handshake_gets_a_real_429_where_the_server_can(monkeypatch):
    """A close before accept reaches the client as a generic 403; with the
    denial-response extension it gets 429 and Retry-After instead."""
    from fastapi import HTTPException

    monkeypatch.setattr(
        "app.api.ws.enforce_rate_limit",
        MagicMock(side_effect=HTTPException(status_code=429, detail="Rate limit exceeded")),
    )
    ws = _FakeWebSocket(extensions=_DENIAL)
    await simulation_websocket(ws, str(uuid.uuid4()))

    assert ws.accepted is False and ws.closed is None
    assert ws.denied.status_code == 429
    assert ws.denied.headers["retry-after"] == "60"
    assert json.loads(ws.denied.body) == {"detail": "Rate limit exceeded"}


@pytest.mark.parametrize(
    "setup, status, detail",
    [
        ("unknown", 404, "Simulation not found"),
        ("bad_id", 400, "Invalid simulation identifier"),
        ("bad_key", 401, "Unauthorized"),
        ("limiter_down", 503, "Service unavailable"),
    ],
)
async def test_each_refusal_has_its_own_status(monkeypatch, setup, status, detail):
    from fastapi import HTTPException

    monkeypatch.setattr("app.api.ws.enforce_rate_limit", MagicMock())
    monkeypatch.setattr("app.api.ws.websocket_principal", MagicMock())
    monkeypatch.setattr("app.api.ws._current_status", lambda _sid: None)
    sim_id = str(uuid.uuid4())
    if setup == "bad_id":
        sim_id = "not-a-uuid"
    elif setup == "bad_key":
        monkeypatch.setattr(
            "app.api.ws.websocket_principal", MagicMock(side_effect=HTTPException(status_code=401))
        )
    elif setup == "limiter_down":
        monkeypatch.setattr(
            "app.api.ws.enforce_rate_limit", MagicMock(side_effect=HTTPException(status_code=503))
        )

    ws = _FakeWebSocket(extensions=_DENIAL)
    await simulation_websocket(ws, sim_id)

    assert ws.accepted is False
    assert (ws.denied.status_code, json.loads(ws.denied.body)) == (status, {"detail": detail})


async def test_accepts_with_the_subprotocol_security_selects(monkeypatch):
    monkeypatch.setattr("app.api.ws.enforce_rate_limit", MagicMock())
    monkeypatch.setattr("app.api.ws.websocket_principal", MagicMock())
    monkeypatch.setattr("app.api.ws.websocket_subprotocol", lambda _ws: "ripple")
    monkeypatch.setattr("app.api.ws._current_status", lambda _sid: "completed")

    ws = _FakeWebSocket()
    await simulation_websocket(ws, str(uuid.uuid4()))

    assert ws.accepted_subprotocol == "ripple"


def test_full_handshake_with_a_subprotocol_key(monkeypatch):
    """Through Starlette's real WebSocket and test client, with the real
    security module: the key travels as a subprotocol, the server selects
    "ripple", and a wrong key gets an HTTP 401 rather than a bare 403."""
    import base64
    import importlib.util
    from types import SimpleNamespace

    pytest.importorskip("starlette.testclient")
    from fastapi import FastAPI
    from starlette.testclient import TestClient, WebSocketDenialResponse

    from app.api import ws as ws_module

    spec = importlib.util.spec_from_file_location("_real_security_ws", BACKEND_DIR / "app" / "security.py")
    real_security = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(real_security)
    monkeypatch.setattr(
        real_security,
        "settings",
        SimpleNamespace(api_key_auth_enabled=True, api_keys={"viewer-key-0123": "viewer"}, public_access_role="none"),
    )
    monkeypatch.setattr(ws_module, "websocket_principal", real_security.websocket_principal)
    monkeypatch.setattr(ws_module, "websocket_subprotocol", real_security.websocket_subprotocol)
    monkeypatch.setattr(ws_module, "enforce_rate_limit", MagicMock())
    monkeypatch.setattr(ws_module, "_current_status", lambda _sid: "completed")

    app = FastAPI()
    app.include_router(ws_module.router)
    client = TestClient(app)
    url = f"/ws/simulations/{uuid.uuid4()}"

    def key_protocol(key):
        return "ripple.api-key." + base64.urlsafe_b64encode(key.encode()).decode().rstrip("=")

    with client.websocket_connect(url, subprotocols=["ripple", key_protocol("viewer-key-0123")]) as ws:
        assert ws.accepted_subprotocol == "ripple"
        assert json.loads(ws.receive_text()) == {"status": "completed"}

    with pytest.raises(WebSocketDenialResponse) as denied:
        with client.websocket_connect(url, subprotocols=["ripple", key_protocol("wrong-key-0000")]):
            pass
    assert denied.value.status_code == 401
    assert denied.value.json() == {"detail": "Unauthorized"}
