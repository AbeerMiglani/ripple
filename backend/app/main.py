"""
Ripple — FastAPI Application.

Entry point: uvicorn app.main:app --reload
"""

import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from starlette.datastructures import MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app import models as _models  # noqa: F401  # Registers ORM mappers before any relationship is resolved
from app.api.internal import router as internal_router
from app.api.networks import router as networks_router
from app.api.scenarios import router as scenarios_router
from app.api.simulations import router as simulations_router
from app.api.ws import router as ws_router
from app.config import settings
from app.db.neo4j import close_neo4j_driver, verify_neo4j_connection
from app.db.postgres import verify_postgres_connection
from app.db.redis import verify_redis_connection
from app.logging_config import REQUEST_ID_HEADER, add_correlation_id, configure_logging

# Before anything else logs a line, including the lifespan startup checks
# below -- every app.* logger propagates to the root logger this configures.
configure_logging()

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Schema creation is performed by the explicit Alembic migration job. Do
    # not start an API process that can return misleading partial availability.
    #
    # Postgres and Redis are hard dependencies -- nothing in the API can serve
    # a meaningful response without them. Neo4j is soft: it is read by exactly
    # one feature, criticality centrality, and calculate_centrality (see
    # app.services.analytics) already falls back to an in-process NetworkX
    # computation when Neo4j is unreachable. Refusing to start the whole
    # process over that one degradable feature meant a Neo4j hiccup took down
    # simulations, scenarios and everything else that never touches it.
    required_health = {
        "postgres": verify_postgres_connection(),
        "redis": verify_redis_connection(),
    }
    unavailable = [name for name, healthy in required_health.items() if not healthy]
    if unavailable:
        logger.error("startup dependency check failed: %s", ", ".join(unavailable))
        raise RuntimeError(f"required services unavailable: {', '.join(unavailable)}")
    if not settings.neo4j_enabled:
        logger.info("neo4j disabled; centrality is computed with NetworkX")
    elif not verify_neo4j_connection():
        logger.warning(
            "neo4j unreachable at startup; centrality will fall back to NetworkX "
            "until it recovers -- see GET /health for live status"
        )
    yield
    # Shutdown
    close_neo4j_driver()


app = FastAPI(
    title="Ripple API",
    description="Cascading Failure Simulation Platform",
    version="0.1.0",
    lifespan=lifespan,
    docs_url=None if settings.environment == "production" else "/docs",
    redoc_url=None if settings.environment == "production" else "/redoc",
)

# CORS config
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=False,
    allow_methods=["GET", "POST"],
    allow_headers=["Authorization", "Content-Type", "X-API-Key"],
    # Browsers hide non-"simple" response headers from JS on a cross-origin
    # request unless the server explicitly exposes them. The bundled frontend
    # never needs this (Vite proxies /api same-origin, in dev and in the
    # containerized demo alike), but a direct cross-origin API consumer
    # otherwise cannot read the pagination headers networks.py sets.
    expose_headers=["X-Total-Count", "X-Has-More", REQUEST_ID_HEADER],
)
app.middleware("http")(add_correlation_id)

#: Defence-in-depth headers for every HTTP response, API and bundled UI
#: alike. vercel.json sets the same ones at Vercel's edge; a container or
#: Docker deployment had none. ``frame-ancestors`` is the only CSP directive
#: set here, because it cannot break any script, style or tile the UI loads.
SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "strict-origin-when-cross-origin",
    "Content-Security-Policy": "frame-ancestors 'none'",
}


class SecurityHeadersMiddleware:
    """Adds SECURITY_HEADERS to every HTTP response it does not already set.

    Plain ASGI rather than ``@app.middleware("http")``: that decorator wraps
    each response in BaseHTTPMiddleware, which copies the whole body through
    an extra stream -- the 2 MB frontend bundle and every topology payload
    included -- just to add four headers.
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        async def send_with_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                for name, value in SECURITY_HEADERS.items():
                    if name not in headers:
                        headers.append(name, value)
            await send(message)

        await self.app(scope, receive, send_with_headers)


app.add_middleware(SecurityHeadersMiddleware)

app.include_router(networks_router, prefix="/api")
app.include_router(simulations_router, prefix="/api")
app.include_router(scenarios_router, prefix="/api")
app.include_router(ws_router, prefix="/api")
app.include_router(internal_router, prefix="/api")


@app.get("/health/live")
def liveness_check():
    """
    Liveness probe: the process is up and serving requests.

    Does not touch Postgres/Neo4j/Redis — unlike /health, this never fails
    because a downstream datastore is briefly unreachable, which is the
    behavior an orchestrator's liveness check (should this process be
    restarted?) wants, as distinct from readiness (should it receive
    traffic?).
    """
    return {"status": "ok"}


@app.get("/health")
def health_check():
    """
    Readiness check.

    Returns connectivity status for each backing service.
    """
    postgres_ok = verify_postgres_connection()
    redis_ok = verify_redis_connection()
    # A deployment that runs without Neo4j is not degraded by its absence.
    neo4j_ok = verify_neo4j_connection() if settings.neo4j_enabled else None
    healthy = postgres_ok and redis_ok and neo4j_ok is not False

    payload = {
        "status": "ok" if healthy else "degraded",
        "services": {
            "postgres": "ok" if postgres_ok else "unreachable",
            "neo4j": "disabled" if neo4j_ok is None else "ok" if neo4j_ok else "unreachable",
            "redis": "ok" if redis_ok else "unreachable",
        },
    }
    if not healthy:
        raise HTTPException(status_code=503, detail=payload)
    return payload


#: The built frontend, when there is one: backend/scripts/vercel_build.sh
#: writes it here for the Vercel deployment. Served as low-priority routes, so
#: every API route above still matches first. On Vercel, the files are also
#: promoted to the CDN at build time ([tool.vercel.fastapi.static] in
#: pyproject.toml). Not "public/": Vercel kept a directory of that name out of
#: the function and did not serve the one this build creates either. The
#: Docker stack and local development serve the frontend from Vite instead and
#: have no build.
FRONTEND_DIR = Path(__file__).resolve().parent.parent / "dist"


def serve_frontend(target: FastAPI, directory: Path) -> bool:
    """Serve the frontend build in ``directory`` at "/", if there is one."""
    if not (directory / "index.html").is_file():
        return False
    # No fallback: the app is the one page at "/", and an unknown path (an
    # unknown /api route above all) should stay a 404, not turn into the page.
    target.frontend("/", directory=directory, fallback=None)
    return True


serve_frontend(app, FRONTEND_DIR)
