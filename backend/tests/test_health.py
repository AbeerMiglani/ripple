"""Tests for the /health/live liveness endpoint.

Runs in a fresh subprocess rather than importing app.main in-process: other
test modules in this suite install lightweight fake modules into
sys.modules (e.g. a stand-in app.db.redis) so they can run without the full
driver set installed, and those shims leak across the whole pytest session
once any test file has imported them. Importing the real app.main in the
same process risks picking up a stale shim instead of the real dependency
depending on test collection order. A subprocess sidesteps that entirely.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

BACKEND_DIR = Path(__file__).resolve().parent.parent


def test_liveness_check_returns_ok_without_touching_datastores():
    """
    /health/live must report ok purely from the process being up. Unlike
    /health it must never call the Postgres/Neo4j/Redis connectivity
    checks, since a liveness probe should not fail (and trigger a restart)
    just because a downstream datastore is briefly unreachable — that is
    what /health (readiness) is for.
    """
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            "import json; from app.main import liveness_check; "
            "print(json.dumps(liveness_check()))",
        ],
        cwd=BACKEND_DIR,
        capture_output=True,
        text=True,
        timeout=30,
    )
    if result.returncode != 0:
        if "ModuleNotFoundError" in result.stderr or "ImportError" in result.stderr:
            pytest.skip(
                "full backend dependencies not importable in this environment:\n"
                f"{result.stderr}"
            )
        raise AssertionError(f"liveness_check() subprocess failed:\n{result.stderr}")

    assert result.stdout.strip() == '{"status": "ok"}'


_HEALTH_SCRIPT = """
import json
from app import main
main.verify_postgres_connection = lambda: True
main.verify_redis_connection = lambda: True
def neo4j_unreachable():
    raise SystemExit("verify_neo4j_connection must not be called")
main.verify_neo4j_connection = neo4j_unreachable
print(json.dumps(main.health_check()))
"""


def test_health_reports_a_disabled_neo4j_without_degrading():
    """With NEO4J_ENABLED=false (the Vercel deployment) Neo4j is never
    contacted, and its absence does not turn readiness into a 503."""
    import os

    result = subprocess.run(
        [sys.executable, "-c", _HEALTH_SCRIPT],
        cwd=BACKEND_DIR,
        capture_output=True,
        text=True,
        timeout=30,
        env={**os.environ, "NEO4J_ENABLED": "false", "ENVIRONMENT": "development"},
    )
    if result.returncode != 0:
        if "ModuleNotFoundError" in result.stderr or "ImportError" in result.stderr:
            pytest.skip(f"full backend dependencies not importable:\n{result.stderr}")
        raise AssertionError(f"health_check() subprocess failed:\n{result.stderr}{result.stdout}")

    payload = json.loads(result.stdout.strip().splitlines()[-1])
    assert payload == {
        "status": "ok",
        "services": {"postgres": "ok", "neo4j": "disabled", "redis": "ok"},
    }


_FRONTEND_SCRIPT = """
import json, pathlib, sys, tempfile
from fastapi import FastAPI
from fastapi.testclient import TestClient
from app.main import serve_frontend

app = FastAPI()
@app.get("/api/thing")
def thing():
    return {"api": True}

with tempfile.TemporaryDirectory() as tmp:
    root = pathlib.Path(tmp)
    assert serve_frontend(app, root) is False  # no build: nothing registered
    (root / "assets").mkdir()
    (root / "index.html").write_text("<html>ripple</html>")
    (root / "assets" / "app.js").write_text("console.log(1)")
    (root / "tiles.bin").write_bytes(bytes(range(256)))
    assert serve_frontend(app, root) is True
    client = TestClient(app)
    out = {
        "index": [client.get("/").status_code, client.get("/").text],
        "asset": client.get("/assets/app.js").status_code,
        "range": [client.get("/tiles.bin", headers={"Range": "bytes=0-9"}).status_code,
                  len(client.get("/tiles.bin", headers={"Range": "bytes=0-9"}).content)],
        "api": client.get("/api/thing").json(),
        "unknown_api": [client.get("/api/missing").status_code,
                        client.get("/api/missing").headers["content-type"]],
    }
print(json.dumps(out))
"""


def test_the_frontend_build_is_served_below_the_api():
    """The Vercel deployment serves the built frontend from the app itself
    (Vercel promotes it to its CDN). API routes win, a missing path is still a
    JSON 404 rather than the page, and the map tiles honour Range requests."""
    result = subprocess.run(
        [sys.executable, "-c", _FRONTEND_SCRIPT],
        cwd=BACKEND_DIR,
        capture_output=True,
        text=True,
        timeout=30,
    )
    if result.returncode != 0:
        if "ModuleNotFoundError" in result.stderr or "ImportError" in result.stderr:
            pytest.skip(f"full backend dependencies not importable:\n{result.stderr}")
        raise AssertionError(f"frontend subprocess failed:\n{result.stderr}{result.stdout}")

    out = json.loads(result.stdout.strip().splitlines()[-1])
    assert out["index"] == [200, "<html>ripple</html>"]
    assert out["asset"] == 200
    assert out["range"] == [206, 10]
    assert out["api"] == {"api": True}
    assert out["unknown_api"] == [404, "application/json"]


def _security_header_snapshot() -> dict:
    """Headers the real app sends, and its policy constants, from a subprocess
    (app.main is imported fresh, outside this suite's mocks)."""
    script = (
        "import json\n"
        "from fastapi.testclient import TestClient\n"
        "from app import main\n"
        "client = TestClient(main.app)\n"
        "out = {'paths': {}}\n"
        "for path in ('/health/live', '/api/does-not-exist', '/docs'):\n"
        "    r = client.get(path)\n"
        "    out['paths'][path] = {k: r.headers.get(k) for k in (\n"
        "        'x-content-type-options', 'x-frame-options', 'referrer-policy', 'content-security-policy')}\n"
        "out['csp'] = main.CONTENT_SECURITY_POLICY\n"
        "out['docs_csp'] = main.API_DOCS_CSP\n"
        "print(json.dumps(out))\n"
    )
    result = subprocess.run(
        [sys.executable, "-c", script], cwd=BACKEND_DIR, capture_output=True, text=True, timeout=60
    )
    if result.returncode != 0:
        if "ModuleNotFoundError" in result.stderr or "ImportError" in result.stderr:
            pytest.skip(f"full backend dependencies not importable in this environment:\n{result.stderr}")
        raise AssertionError(f"security header subprocess failed:\n{result.stderr}")
    return json.loads(result.stdout.strip().splitlines()[-1])


#: The sites the owner allows to embed Ripple (browsers read this list only
#: from CSP frame-ancestors, so no X-Frame-Options header is sent).
EXPECTED_FRAME_ANCESTORS = "frame-ancestors 'self' https://abeermiglani.com https://*.abeermiglani.com"


def test_every_response_carries_the_security_headers():
    """A container deployment served the API and the bundled UI with none of
    the hardening headers Vercel adds at its edge (vercel.json)."""
    snapshot = _security_header_snapshot()
    csp = snapshot["csp"]

    for path in ("/health/live", "/api/does-not-exist"):
        assert snapshot["paths"][path] == {
            "x-content-type-options": "nosniff",
            "x-frame-options": None,
            "referrer-policy": "strict-origin-when-cross-origin",
            "content-security-policy": csp,
        }, path
    # The API docs pages (non-production only) load Swagger UI from a CDN,
    # so they get the iframe rule and not the full policy.
    assert snapshot["paths"]["/docs"]["content-security-policy"] == EXPECTED_FRAME_ANCESTORS

    directives = dict(d.split(" ", 1) for d in csp.split("; "))
    assert directives["script-src"] == "'self'"
    assert directives["object-src"] == "'none'"
    assert "frame-ancestors " + directives["frame-ancestors"] == EXPECTED_FRAME_ANCESTORS
    assert "'unsafe-eval'" not in csp


def test_vercel_sends_the_same_security_headers_as_the_app():
    """On Vercel the UI is served from the CDN without passing through the
    app, so vercel.json must send the very policy the app sends."""
    import re

    snapshot = _security_header_snapshot()
    config = json.loads((BACKEND_DIR / "vercel.json").read_text())

    def headers_for(path: str) -> dict[str, str]:
        found: dict[str, str] = {}
        for rule in config["headers"]:
            # Vercel's sources are path-to-regexp patterns; these ones are plain regexes.
            if re.fullmatch(rule["source"], path):
                for header in rule["headers"]:
                    assert header["key"] not in found, f"{header['key']} set twice for {path}"
                    found[header["key"]] = header["value"]
        return found

    for path in ("/", "/index.html", "/assets/index-abc.js", "/api/networks", "/tiles/x.pmtiles"):
        headers = headers_for(path)
        assert headers["Content-Security-Policy"] == snapshot["csp"], path
        assert headers["X-Content-Type-Options"] == "nosniff", path
        assert headers["Referrer-Policy"] == "strict-origin-when-cross-origin", path
        assert "X-Frame-Options" not in headers, path
    for path in ("/docs", "/redoc", "/docs/oauth2-redirect"):
        assert headers_for(path)["Content-Security-Policy"] == snapshot["docs_csp"], path
