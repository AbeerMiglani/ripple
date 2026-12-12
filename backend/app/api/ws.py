import json
import uuid

from fastapi import APIRouter, HTTPException, WebSocket, WebSocketDisconnect
from starlette.concurrency import run_in_threadpool
from starlette.responses import JSONResponse

from app.db.postgres import SessionLocal
from app.db.redis import get_async_redis_client
from app.models.network import SimulationResult
from app.security import enforce_rate_limit, websocket_principal, websocket_subprotocol

router = APIRouter(tags=["WebSockets"])

#: Bounds how long a connection waits for a simulation to settle. Matches the
#: Celery task's own hard cap (task_time_limit, celery_app.py) plus margin
#: for queueing/network latency -- the same bound the frontend's REST polling
#: fallback (pollSimulationUntilSettled) uses, so neither channel gives up
#: before a run that is still legitimately in progress could complete.
_MAX_WAIT_SECONDS = 150
_POLL_TIMEOUT_SECONDS = 1.0


def _current_status(simulation_uuid: uuid.UUID) -> str | None:
    """The run's durable status, or None when it does not exist.

    A blocking SQLAlchemy round trip: callers in this async module must go
    through ``_status`` so the query runs on a worker thread. Called inline it
    stalled the event loop -- and with it every other request and socket this
    process serves -- once per second for every open connection.
    """
    with SessionLocal() as db:
        row = db.query(SimulationResult.status).filter(SimulationResult.id == simulation_uuid).first()
    return row[0] if row else None


async def _status(simulation_uuid: uuid.UUID) -> str | None:
    return await run_in_threadpool(_current_status, simulation_uuid)


async def _send_final(websocket: WebSocket, payload: str) -> None:
    """Send the terminal status, then close the socket normally (1000).

    Returning without a close frame left the shutdown to the ASGI server and
    gave clients no clean end-of-stream signal.
    """
    await websocket.send_text(payload)
    await websocket.close(code=1000)


#: ASGI extension that lets a server answer a WebSocket handshake with a
#: plain HTTP response (uvicorn has it).
_DENIAL_EXTENSION = "websocket.http.response"


async def _refuse(
    websocket: WebSocket,
    status_code: int,
    close_code: int,
    reason: str,
    headers: dict[str, str] | None = None,
) -> None:
    """Refuse the handshake with a real HTTP status where the server can.

    A close before accept reaches the client as a generic HTTP 403, so a
    rate-limited or unauthenticated client could not tell why it failed. With
    the denial-response extension the client gets 401, 404, 429 (with
    Retry-After) or 503 and a JSON ``detail``. Without it, the close code
    stays the signal: 1008 policy violation, 1013 try again later.
    """
    if _DENIAL_EXTENSION in websocket.scope.get("extensions", {}):
        await websocket.send_denial_response(JSONResponse({"detail": reason}, status_code=status_code, headers=headers))
    else:
        await websocket.close(code=close_code, reason=reason)


@router.websocket("/ws/simulations/{sim_id}")
async def simulation_websocket(websocket: WebSocket, sim_id: str):
    # The HTTP routes are rate limited per client; the WebSocket handshake was
    # not, and every open socket polls the database once a second. The limiter
    # is a blocking Redis round trip, so it runs off the event loop.
    try:
        await run_in_threadpool(enforce_rate_limit, websocket)
    except HTTPException as exc:
        # Over the limit (429) or limiter down (503); close code 1013 "Try Again Later".
        if exc.status_code == 429:
            await _refuse(websocket, 429, 1013, "Rate limit exceeded", headers={"Retry-After": "60"})
        else:
            await _refuse(websocket, 503, 1013, "Service unavailable")
        return

    try:
        websocket_principal(websocket)
        simulation_uuid = uuid.UUID(sim_id)
    except (ValueError, TypeError):
        await _refuse(websocket, 400, 1008, "Invalid simulation identifier")
        return
    except Exception:
        # Authentication failures intentionally do not disclose key details.
        await _refuse(websocket, 401, 1008, "Unauthorized")
        return

    status = await _status(simulation_uuid)
    if status is None:
        await _refuse(websocket, 404, 1008, "Simulation not found")
        return

    # Select "ripple" when offered: a browser that sent its key as a
    # subprotocol drops the connection unless the server picks one it offered.
    await websocket.accept(subprotocol=websocket_subprotocol(websocket))

    # Already settled by the time the client subscribed. Redis pub/sub does
    # not replay missed messages, so a fast simulation -- or just a client
    # slow to connect -- previously left this connection subscribed to a
    # channel that would never publish again, with nothing to ever receive.
    if status in {"completed", "failed"}:
        try:
            await _send_final(websocket, json.dumps({"status": status}))
        except WebSocketDisconnect:
            pass
        return

    pubsub = get_async_redis_client().pubsub()
    channel = f"sim_{sim_id}"
    await pubsub.subscribe(channel)

    try:
        elapsed = 0.0
        while elapsed < _MAX_WAIT_SECONDS:
            message = await pubsub.get_message(ignore_subscribe_messages=True, timeout=_POLL_TIMEOUT_SECONDS)
            if message:
                data = message["data"]
                parsed = json.loads(data)
                if parsed.get("status") in {"completed", "failed"}:
                    await _send_final(websocket, data)
                    return
                await websocket.send_text(data)
                continue

            # No pub/sub message this tick -- fall back to the durable row
            # directly, so a publish this connection raced past (subscribed
            # a moment after the task published) or Redis simply dropped is
            # still caught within about a second, rather than left hanging
            # for the rest of the wait budget.
            elapsed += _POLL_TIMEOUT_SECONDS
            current = await _status(simulation_uuid)
            if current in {"completed", "failed"}:
                await _send_final(websocket, json.dumps({"status": current}))
                return

        await websocket.close(code=1000, reason="Timed out waiting for the simulation to settle")
    except WebSocketDisconnect:
        pass
    finally:
        await pubsub.unsubscribe(channel)
        await pubsub.aclose()
