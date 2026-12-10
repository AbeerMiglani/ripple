"""Small, explicit authentication and abuse-control boundary for the API."""

import base64
import binascii
import logging
import secrets
from dataclasses import dataclass

from fastapi import HTTPException, Request, WebSocket, status
from starlette.requests import HTTPConnection

from app.config import settings
from app.db.redis import get_redis_client

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class Principal:
    key_fingerprint: str
    role: str


def _presented_api_key(value: str | None) -> str | None:
    if not value:
        return None
    if value.lower().startswith("bearer "):
        return value[7:].strip()
    return value.strip()


def _authenticate(value: str | None) -> Principal:
    if not settings.api_key_auth_enabled:
        return Principal(key_fingerprint="development", role="admin")

    key = _presented_api_key(value)
    if not key:
        # A public deployment serves keyless visitors at a fixed, bounded role.
        # A key that is presented must still be valid: a wrong key is an error,
        # not a silent downgrade to anonymous.
        if settings.public_access_role != "none":
            return Principal(key_fingerprint="anonymous", role=settings.public_access_role)
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="API key required")

    for configured_key, role in settings.api_keys.items():
        if secrets.compare_digest(key, configured_key):
            fingerprint = f"{configured_key[:4]}***{configured_key[-4:]}" if len(configured_key) >= 8 else "***"
            return Principal(key_fingerprint=fingerprint, role=role)
    raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid API key")


async def require_principal(request: Request) -> Principal:
    return _authenticate(request.headers.get("authorization") or request.headers.get("x-api-key"))


async def require_viewer(request: Request) -> Principal:
    return await require_principal(request)


async def require_operator(request: Request) -> Principal:
    principal = await require_principal(request)
    if principal.role not in {"operator", "admin"}:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Operator role required")
    return principal


async def require_admin(request: Request) -> Principal:
    principal = await require_principal(request)
    if principal.role != "admin":
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Administrator role required")
    return principal


def client_address(request: HTTPConnection) -> str:
    """The address rate limits are counted against.

    Behind a reverse proxy every request arrives from the proxy, so the
    configured header carries the visitor's address instead. Its last
    comma-separated entry is used: a proxy that appends to a list adds the
    address it saw at the end, while anything earlier came from the client.
    """
    if settings.client_ip_header:
        forwarded = request.headers.get(settings.client_ip_header)
        if forwarded:
            address = forwarded.split(",")[-1].strip()
            if address:
                return address
    return request.client.host if request.client else "unknown"


def enforce_rate_limit(request: HTTPConnection) -> None:
    """Bound API abuse with a fixed-window Redis counter.

    Takes an HTTPConnection so the same limiter also guards the WebSocket
    handshake (a WebSocket is an HTTPConnection, not a Request).

    Authentication is the primary boundary. This intentionally fails closed in
    production when the limiter cannot reach Redis.
    """
    client_host = client_address(request)
    route = request.scope.get("route")
    route_path = getattr(route, "path", request.url.path)
    bucket = f"rate:{client_host}:{route_path}"
    try:
        pipe = get_redis_client().pipeline()
        # The first request opens the window; INCR keeps its expiry. SET NX EX
        # rather than EXPIRE NX, which needs Redis 7 and which not every
        # hosted Redis accepts -- and a limiter error fails production closed.
        pipe.set(bucket, 0, ex=60, nx=True)
        pipe.incr(bucket)
        _, count = pipe.execute()
    except Exception as exc:
        logger.warning("rate limiter unavailable", exc_info=exc)
        if settings.environment == "production":
            raise HTTPException(status_code=503, detail="Request limiter unavailable") from exc
        return

    if count > settings.rate_limit_per_minute:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Rate limit exceeded",
            headers={"Retry-After": "60"},
        )


#: The WebSocket subprotocol the server selects. A browser offers it together
#: with the key protocol below; the server answers with this one, so the key
#: is never echoed back in a response header.
WS_SUBPROTOCOL = "ripple"
#: Prefix of the subprotocol that carries the API key, base64url-encoded
#: without padding (subprotocol names allow only HTTP token characters).
WS_KEY_PROTOCOL_PREFIX = "ripple.api-key."


class InvalidSubprotocolKey(ValueError):
    """The key subprotocol is present but does not decode to a key."""


def _subprotocol_api_key(offered: list[str]) -> str | None:
    for protocol in offered:
        if protocol.startswith(WS_KEY_PROTOCOL_PREFIX):
            encoded = protocol[len(WS_KEY_PROTOCOL_PREFIX) :]
            try:
                return base64.urlsafe_b64decode(encoded + "=" * (-len(encoded) % 4)).decode("utf-8")
            except (binascii.Error, UnicodeDecodeError) as exc:
                raise InvalidSubprotocolKey from exc
    return None


def websocket_subprotocol(websocket: WebSocket) -> str | None:
    """The subprotocol to accept with: ``ripple`` when the client offered it."""
    return WS_SUBPROTOCOL if WS_SUBPROTOCOL in websocket.scope.get("subprotocols", []) else None


def websocket_principal(websocket: WebSocket) -> Principal:
    """Authenticate a WebSocket before accepting it.

    Browsers cannot set Authorization or X-API-Key on a WebSocket handshake.
    They can offer subprotocols, so the key may come as
    ``ripple.api-key.<base64url key>`` beside ``ripple``. The ``?api_key=``
    query parameter still works for existing clients, but proxies log URLs,
    so it is the last resort (the server's own logs redact it).
    """
    value = websocket.headers.get("authorization") or websocket.headers.get("x-api-key")
    if not value:
        try:
            value = _subprotocol_api_key(list(websocket.scope.get("subprotocols", [])))
        except InvalidSubprotocolKey:
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid API key") from None
    value = value or websocket.query_params.get("api_key")
    return _authenticate(value)
