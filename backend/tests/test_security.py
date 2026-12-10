"""The API's authentication, role and rate-limit boundary.

tests/conftest.py replaces ``app.security`` in sys.modules with a MagicMock so
the router modules import in any environment, which left this module, the
one thing between the network and the API, with no coverage at all. The
real file is loaded here under a private name, with its settings and Redis
client swapped for local stand-ins.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path
from types import SimpleNamespace

import pytest

pytest.importorskip("starlette", reason="the real FastAPI stack is not installed")

from fastapi import HTTPException  # noqa: E402

_SECURITY_PATH = Path(__file__).resolve().parent.parent / "app" / "security.py"

OPERATOR_KEY = "op-key-0123456789"
VIEWER_KEY = "viewer-key-abcdef"
ADMIN_KEY = "admin-key-zyxwvu"


def _load_security():
    spec = importlib.util.spec_from_file_location("_real_app_security", _SECURITY_PATH)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _settings(**overrides):
    values = {
        "api_key_auth_enabled": True,
        "api_keys": {OPERATOR_KEY: "operator", VIEWER_KEY: "viewer", ADMIN_KEY: "admin"},
        "environment": "development",
        "rate_limit_per_minute": 3,
        "public_access_role": "none",
        "client_ip_header": None,
    }
    values.update(overrides)
    return SimpleNamespace(**values)


@pytest.fixture
def security(monkeypatch):
    module = _load_security()
    monkeypatch.setattr(module, "settings", _settings())
    return module


def _request(headers=None, host="10.0.0.5", route_path="/api/simulations/{sim_id}"):
    return SimpleNamespace(
        headers={k.lower(): v for k, v in (headers or {}).items()},
        client=SimpleNamespace(host=host),
        scope={"route": SimpleNamespace(path=route_path)},
        url=SimpleNamespace(path="/api/simulations/123"),
    )


class _FakePipeline:
    def __init__(self, store, windows, fail):
        self.store, self.windows, self.fail, self.ops = store, windows, fail, []

    def incr(self, key):
        self.ops.append(("incr", key))

    def set(self, key, value, ex=None, nx=False):
        self.ops.append(("set", key, value, ex, nx))

    def execute(self):
        if self.fail:
            raise ConnectionError("redis down")
        results = []
        for op in self.ops:
            if op[0] == "incr":
                self.store[op[1]] = self.store.get(op[1], 0) + 1
                results.append(self.store[op[1]])
            else:
                _, key, value, ex, nx = op
                if nx and key in self.store:
                    results.append(None)
                    continue
                self.store[key] = value
                self.windows.append((key, ex))
                results.append(True)
        return results


class _FakeRedis:
    def __init__(self, fail=False):
        self.store: dict[str, int] = {}
        self.windows: list[tuple[str, int]] = []
        self.fail = fail

    def pipeline(self):
        return _FakePipeline(self.store, self.windows, self.fail)


# ---------------------------------------------------------------------------
# Authentication
# ---------------------------------------------------------------------------


async def test_auth_disabled_grants_the_development_principal(security, monkeypatch):
    monkeypatch.setattr(security, "settings", _settings(api_key_auth_enabled=False))
    principal = await security.require_principal(_request())
    assert principal.role == "admin"


async def test_missing_key_is_rejected(security):
    with pytest.raises(HTTPException) as exc:
        await security.require_principal(_request())
    assert exc.value.status_code == 401


async def test_unknown_key_is_rejected(security):
    with pytest.raises(HTTPException) as exc:
        await security.require_principal(_request({"X-API-Key": "not-a-real-key"}))
    assert exc.value.status_code == 401


@pytest.mark.parametrize(
    "headers",
    [
        {"X-API-Key": OPERATOR_KEY},
        {"Authorization": f"Bearer {OPERATOR_KEY}"},
        {"Authorization": f"bearer   {OPERATOR_KEY}  "},
        {"Authorization": OPERATOR_KEY},
    ],
)
async def test_key_is_accepted_from_either_header(security, headers):
    principal = await security.require_principal(_request(headers))
    assert principal.role == "operator"


async def test_fingerprint_never_contains_the_whole_key(security):
    principal = await security.require_principal(_request({"X-API-Key": OPERATOR_KEY}))
    assert OPERATOR_KEY not in principal.key_fingerprint
    assert principal.key_fingerprint.startswith(OPERATOR_KEY[:4])


# ---------------------------------------------------------------------------
# Roles
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("key", "gate", "allowed"),
    [
        (VIEWER_KEY, "require_viewer", True),
        (VIEWER_KEY, "require_operator", False),
        (VIEWER_KEY, "require_admin", False),
        (OPERATOR_KEY, "require_operator", True),
        (OPERATOR_KEY, "require_admin", False),
        (ADMIN_KEY, "require_operator", True),
        (ADMIN_KEY, "require_admin", True),
    ],
)
async def test_role_gates(security, key, gate, allowed):
    check = getattr(security, gate)(_request({"X-API-Key": key}))
    if allowed:
        await check
    else:
        with pytest.raises(HTTPException) as exc:
            await check
        assert exc.value.status_code == 403


@pytest.mark.parametrize("role", ["viewer", "operator"])
async def test_public_deployment_grants_its_role_without_a_key(security, monkeypatch, role):
    monkeypatch.setattr(security, "settings", _settings(public_access_role=role, api_keys={}))
    principal = await security.require_principal(_request())
    assert (principal.role, principal.key_fingerprint) == (role, "anonymous")


async def test_public_deployment_never_grants_admin_anonymously(security, monkeypatch):
    monkeypatch.setattr(security, "settings", _settings(public_access_role="operator"))
    await security.require_operator(_request())
    with pytest.raises(HTTPException) as exc:
        await security.require_admin(_request())
    assert exc.value.status_code == 403


async def test_public_deployment_still_rejects_a_wrong_key(security, monkeypatch):
    monkeypatch.setattr(security, "settings", _settings(public_access_role="operator"))
    with pytest.raises(HTTPException) as exc:
        await security.require_principal(_request({"X-API-Key": "not-a-real-key"}))
    assert exc.value.status_code == 401


async def test_public_deployment_still_honours_real_keys(security, monkeypatch):
    monkeypatch.setattr(security, "settings", _settings(public_access_role="viewer"))
    principal = await security.require_principal(_request({"X-API-Key": ADMIN_KEY}))
    assert principal.role == "admin"


def test_websocket_accepts_the_key_as_a_query_parameter(security):
    ws = SimpleNamespace(headers={}, query_params={"api_key": VIEWER_KEY}, scope={"subprotocols": []})
    assert security.websocket_principal(ws).role == "viewer"


def test_websocket_without_a_key_is_rejected(security):
    ws = SimpleNamespace(headers={}, query_params={}, scope={"subprotocols": []})
    with pytest.raises(HTTPException):
        security.websocket_principal(ws)


def _key_protocol(key: str) -> str:
    import base64

    return "ripple.api-key." + base64.urlsafe_b64encode(key.encode()).decode().rstrip("=")


def _ws(headers=None, query=None, subprotocols=None):
    return SimpleNamespace(
        headers={k.lower(): v for k, v in (headers or {}).items()},
        query_params=query or {},
        scope={"subprotocols": list(subprotocols or [])},
    )


def test_websocket_accepts_the_key_as_a_subprotocol(security):
    """Browsers cannot set handshake headers but can offer subprotocols, so a
    key there keeps it out of URLs that proxies log."""
    ws = _ws(subprotocols=["ripple", _key_protocol(VIEWER_KEY)])
    assert security.websocket_principal(ws).role == "viewer"


def test_subprotocol_key_may_hold_characters_a_token_cannot(security, monkeypatch):
    odd_key = "k/ey+with=signs~0123"
    monkeypatch.setattr(security, "settings", _settings(api_keys={odd_key: "operator"}))
    ws = _ws(subprotocols=["ripple", _key_protocol(odd_key)])
    assert security.websocket_principal(ws).role == "operator"


@pytest.mark.parametrize("protocol", ["ripple.api-key.%%%", "ripple.api-key.A", "ripple.api-key.__8"])
def test_undecodable_subprotocol_key_is_rejected(security, protocol):
    with pytest.raises(HTTPException) as exc:
        security.websocket_principal(_ws(subprotocols=["ripple", protocol]))
    assert exc.value.status_code == 401


def test_wrong_subprotocol_key_is_rejected_even_on_a_public_deployment(security, monkeypatch):
    monkeypatch.setattr(security, "settings", _settings(public_access_role="viewer"))
    with pytest.raises(HTTPException):
        security.websocket_principal(_ws(subprotocols=["ripple", _key_protocol("not-a-key-123")]))


def test_websocket_key_sources_in_order(security):
    """A header wins over the subprotocol, and the subprotocol over the URL."""
    both = _ws(headers={"X-API-Key": VIEWER_KEY}, subprotocols=["ripple", _key_protocol(ADMIN_KEY)])
    assert security.websocket_principal(both).role == "viewer"
    proto_and_query = _ws(query={"api_key": VIEWER_KEY}, subprotocols=["ripple", _key_protocol(OPERATOR_KEY)])
    assert security.websocket_principal(proto_and_query).role == "operator"


@pytest.mark.parametrize(
    "offered, selected",
    [(["ripple", "ripple.api-key.eA"], "ripple"), (["ripple"], "ripple"), ([], None), (["other"], None)],
)
def test_websocket_selects_the_ripple_subprotocol_only(security, offered, selected):
    """Never the key protocol: the selected one is echoed in the response."""
    assert security.websocket_subprotocol(_ws(subprotocols=offered)) == selected


# ---------------------------------------------------------------------------
# Rate limiting
# ---------------------------------------------------------------------------


def test_requests_over_the_limit_get_429(security, monkeypatch):
    redis = _FakeRedis()
    monkeypatch.setattr(security, "get_redis_client", lambda: redis)
    request = _request()

    for _ in range(3):
        security.enforce_rate_limit(request)
    with pytest.raises(HTTPException) as exc:
        security.enforce_rate_limit(request)

    assert exc.value.status_code == 429
    assert exc.value.headers == {"Retry-After": "60"}


def test_buckets_are_per_client_and_per_route_template(security, monkeypatch):
    redis = _FakeRedis()
    monkeypatch.setattr(security, "get_redis_client", lambda: redis)

    for _ in range(3):
        security.enforce_rate_limit(_request(host="10.0.0.5"))
    # A different client, and a different route, each have their own budget.
    security.enforce_rate_limit(_request(host="10.0.0.6"))
    security.enforce_rate_limit(_request(route_path="/api/networks"))

    assert redis.store == {
        "rate:10.0.0.5:/api/simulations/{sim_id}": 3,
        "rate:10.0.0.6:/api/simulations/{sim_id}": 1,
        "rate:10.0.0.5:/api/networks": 1,
    }


def test_the_window_opens_once_and_is_not_extended(security, monkeypatch):
    redis = _FakeRedis()
    monkeypatch.setattr(security, "get_redis_client", lambda: redis)
    for _ in range(3):
        security.enforce_rate_limit(_request())
    assert redis.windows == [("rate:10.0.0.5:/api/simulations/{sim_id}", 60)]


def test_behind_a_proxy_the_configured_header_is_the_client(security, monkeypatch):
    monkeypatch.setattr(security, "settings", _settings(client_ip_header="x-real-ip"))
    redis = _FakeRedis()
    monkeypatch.setattr(security, "get_redis_client", lambda: redis)

    # Every request comes from the proxy's address; the header tells them apart.
    for _ in range(3):
        security.enforce_rate_limit(_request({"X-Real-IP": "203.0.113.7"}, host="10.0.0.1"))
    security.enforce_rate_limit(_request({"X-Real-IP": "198.51.100.2"}, host="10.0.0.1"))
    with pytest.raises(HTTPException) as exc:
        security.enforce_rate_limit(_request({"X-Real-IP": "203.0.113.7"}, host="10.0.0.1"))
    assert exc.value.status_code == 429


@pytest.mark.parametrize(
    ("header", "expected"),
    [
        ("203.0.113.7", "203.0.113.7"),
        # A client can prepend anything; the proxy appends what it saw.
        ("1.1.1.1, 203.0.113.7", "203.0.113.7"),
        ("", "10.0.0.1"),
        (None, "10.0.0.1"),
    ],
)
def test_client_address(security, monkeypatch, header, expected):
    monkeypatch.setattr(security, "settings", _settings(client_ip_header="x-forwarded-for"))
    headers = {} if header is None else {"X-Forwarded-For": header}
    assert security.client_address(_request(headers, host="10.0.0.1")) == expected


def test_without_a_header_setting_forwarded_headers_are_ignored(security):
    request = _request({"X-Real-IP": "203.0.113.7"}, host="10.0.0.1")
    assert security.client_address(request) == "10.0.0.1"


def test_limiter_outage_fails_open_outside_production(security, monkeypatch):
    monkeypatch.setattr(security, "get_redis_client", lambda: _FakeRedis(fail=True))
    security.enforce_rate_limit(_request())  # does not raise


def test_limiter_outage_fails_closed_in_production(security, monkeypatch):
    monkeypatch.setattr(security, "settings", _settings(environment="production"))
    monkeypatch.setattr(security, "get_redis_client", lambda: _FakeRedis(fail=True))
    with pytest.raises(HTTPException) as exc:
        security.enforce_rate_limit(_request())
    assert exc.value.status_code == 503
