# Ripple

> Simulates how a single infrastructure failure cascades through a city's
> power, water, transit and communications network, identifies the assets
> whose loss does the most damage, and recommends interventions verified by
> resimulation rather than heuristic estimates.

**Live demo:** [ripple.abeermiglani.com](https://ripple.abeermiglani.com/). It is
public: no sign-in is needed, requests are rate limited per visitor, and runs
and scenarios are deleted after 7 days.

---

## Quick Start

### Prerequisites

- [Docker Desktop](https://www.docker.com/products/docker-desktop/) (with Docker Compose v2)
- [Node.js 20+](https://nodejs.org/) (for the frontend dev server)

### 1. Clone and configure

```bash
git clone https://github.com/AbeerMiglani/ripple.git
cd ripple
cp .env.example .env
```

### 2. Start the backend services

```bash
docker compose up --build
```

This starts:
- **PostgreSQL 16 + PostGIS 3.4** on port 5432
- **Neo4j 5.21.0 + GDS** on ports 7474 (browser) / 7687 (bolt)
- **Redis 7.4** on port 6379
- **FastAPI backend** on port 8000
- **Celery worker** for async simulation jobs

Wait for all health checks to pass (~30s for Neo4j's first startup).

> **Upgrading an existing database?** Revision `c4f2a7d9e1b1` was an abandoned
> migration branch and has been removed — it left the history with two heads,
> which made `alembic upgrade head` fail and blocked the `migrator` and `seeder`
> services. A fresh database needs no action. A database that was stamped at that
> revision directly must be repaired once, because the surviving branch re-adds
> two of its columns:
>
> ```sql
> ALTER TABLE nodes DROP COLUMN IF EXISTS name_source;
> ALTER TABLE nodes DROP COLUMN IF EXISTS data_quality;
> ```
> ```bash
> alembic stamp bbb3dbb1490c && alembic upgrade head
> ```
>
> Its remaining columns are nullable or carry server defaults, so leaving them in
> place is harmless. Check with `alembic current` if you are unsure.

### 3. Verify the backend

```bash
curl http://localhost:8000/health
# → {"status":"ok","services":{"postgres":"ok","neo4j":"ok","redis":"ok"}}
```

### 4. Start the frontend

```bash
cd frontend
npm install
npm run dev
```

Open [http://localhost:5173](http://localhost:5173) in your browser.

### 5. Access service UIs

| Service | URL |
|---------|-----|
| Frontend | [localhost:5173](http://localhost:5173) |
| Backend API docs | [localhost:8000/docs](http://localhost:8000/docs) |
| Neo4j Browser | [localhost:7474](http://localhost:7474) |

---

## Quick Demo (one command)

**Prerequisites:** Git and [Docker Desktop](https://www.docker.com/products/docker-desktop/)
with Docker Compose v2. Nothing else — no Node, Python, or `curl` needed on this path.

```bash
./demo up
```

Then open **[http://localhost:5173](http://localhost:5173)**.

`./demo up` builds the images, starts Postgres, Neo4j, Redis, the API and the
Celery worker, applies the Alembic migrations, ingests the checked-in seed
network, and waits for each of those to actually report ready before printing
the URL. It waits on real health signals rather than fixed delays, and it is
safe to re-run — seed ingestion is idempotent and never rewrites `data/seed`.
Neo4j's first start is the slow part (heap allocation plus the
graph-data-science plugin), so allow a minute on a cold run.

| Command | What it does |
|---------|--------------|
| `./demo up` | Start everything and verify it is ready. |
| `./demo status` | Re-check readiness and print the URLs. Exits non-zero if the demo is not usable. Changes nothing. |
| `./demo logs [service...]` | Follow logs, e.g. `./demo logs backend`. |
| `./demo test` | Run the deterministic cascade + intervention walkthrough (`data/scripts/demo_scenario.py`) inside the backend container. |
| `./demo down` | Stop the containers. **Data is preserved** — the next `./demo up` is fast. |
| `./demo reset [-y]` | **Destructive.** Delete the local Postgres, Neo4j and Redis Docker volumes, then bring everything back up clean. Prompts for confirmation; `-y` for non-interactive use. |

Run `./demo help` for the full usage text and the `DEMO_*_TIMEOUT` environment
variables that adjust the readiness budgets on a slow machine.

**Credentials.** The first run copies `.env.example` to `.env` if you do not
already have one; an existing `.env` is never modified. Those values —
`ripple` / `ripple_dev` for Postgres and `neo4j` / `ripple_dev_neo4j` for the
[Neo4j Browser](http://localhost:7474) — are **development and demo credentials
only, intended for a local machine and never for a deployment**. `.env` is
git-ignored and stays on your machine.

**Windows.** Run `./demo` from Git Bash or WSL.

The manual workflow in [Quick Start](#quick-start) above still works exactly as
documented: the containerised frontend sits behind the Compose `demo` profile,
so a plain `docker compose up --build` starts the same six services as before
and leaves port 5173 free for `npm run dev`. For broader host-side integration
assertions, `python e2e_test.py` remains available to anyone with Python
installed.

> **Note on verification:** the `./demo` runner's own logic is covered by
> offline tests (`backend/tests/test_demo_runner.py`) and its Compose wiring is
> validated with `docker compose config`, but a full live-stack run of
> `./demo up` has **not** been verified in the restricted environment this was
> developed in, where Docker image-layer downloads are blocked. Please report
> anything that behaves differently on a machine with normal registry access.

---

## Deploying to Vercel

The live demo runs on Vercel as one project: the FastAPI app is a Vercel
Function, and the built frontend is served from the CDN beside it, so the
browser calls `/api` on the same origin. The Docker stack's Celery worker and
Neo4j are left out; three settings switch the backend to match, and all of them
default to the Docker behaviour:

| Setting | Value on Vercel | Effect |
| --- | --- | --- |
| `SIMULATION_EXECUTION` | `inline` | A run executes inside the request that starts it, so the POST answers with the finished result. A run on the demo network takes milliseconds. |
| `NEO4J_ENABLED` | `false` | Centrality is computed with NetworkX, which ranks the same as GDS. `/health` reports Neo4j as `disabled`. |
| `PUBLIC_ACCESS_ROLE` | `operator` | Visitors without an API key can view and run simulations. Admin is never granted without a key. |

Project setup (once):

1. Create a Vercel project from this repository with **Root Directory** set
   to `backend`. Vercel detects FastAPI from `[tool.vercel]` in
   `backend/pyproject.toml`. Keep "Include files outside the root directory in
   the Build Step" on, because the build reads `frontend/` and `data/seed/`.
2. From the Vercel Marketplace, connect **Neon** (Postgres) and **Upstash**
   (Redis) to the project. They set `DATABASE_URL`, `DATABASE_URL_UNPOOLED`
   and `REDIS_URL`/`KV_URL`. Pick the Singapore region for both, to match the
   function region in `backend/vercel.json`.
3. Set these environment variables for Production and Preview:

   ```text
   ENVIRONMENT=production
   SIMULATION_EXECUTION=inline
   NEO4J_ENABLED=false
   API_KEY_AUTH_ENABLED=true
   PUBLIC_ACCESS_ROLE=operator
   CLIENT_IP_HEADER=x-real-ip
   CORS_ORIGINS=["https://ripple.abeermiglani.com"]
   DB_POOL_SIZE=2
   DB_MAX_OVERFLOW=3
   CRON_SECRET=<a random string of 16+ characters, marked Sensitive>
   ```

Each deployment runs `backend/scripts/vercel_build.sh`. It migrates the
database, seeds the demo network if it is missing (an existing network is
kept, so saved runs stay valid), and builds the frontend into
`backend/dist/`, which the app serves at `/` and Vercel publishes on its CDN. A daily Vercel Cron calls `GET /api/internal/cleanup`, which
deletes runs and scenarios older than `RETENTION_DAYS` (default 7). It only
accepts the `Authorization: Bearer $CRON_SECRET` header that Vercel sends.

Preview deployments run the same build. Unless Neon's per-preview database
branches are enabled, they migrate the same database as production, so a pull
request that adds a migration applies it before it is merged.

To check a deployment end to end:

```bash
RIPPLE_BASE_URL=https://ripple.abeermiglani.com/api python e2e_test.py
```

---

## Architecture

```text
┌─────────────────────────────────────────────────────────┐
│                     React Frontend                       │
│  MapLibre GL + deck.gl  │  Cytoscape.js  │  Controls    │
└────────────┬────────────────────────────────────────────┘
             │ REST (runs are polled until they settle)
             ▼
┌─────────────────────────────────────────────────────────┐
│                  FastAPI Backend                         │
│  CRUD API  │  Simulation Trigger  │  WS Wave Stream     │
└──────┬─────┴──────────┬───────────┴──────────┬──────────┘
       │                │                      │
       ▼                ▼                      ▼
┌──────────┐   ┌────────────────┐      ┌────────────┐
│ Postgres │   │  Celery Worker │      │   Redis    │
│ + PostGIS│   │  (in-memory    │      │  (broker + │
│          │   │   NetworkX     │      │   pubsub)  │
└──────────┘   │   cascade)     │      └────────────┘
               └───────┬────────┘
                       │ read-only
                       ▼
               ┌────────────────┐
               │     Neo4j      │
               │  + GDS (graph  │
               │   centrality)  │
               └────────────────┘
```

> **Important:** Simulations never mutate Neo4j. The worker reads the graph into an in-memory NetworkX model, runs the cascade, and writes results to PostgreSQL only.

The bundled frontend polls `GET /api/simulations/{id}` until a run settles. The
WebSocket stream (`/api/ws/simulations/{id}`) publishes each wave and the final
status for other clients; it is rate limited like the `/api` routes and closes
normally (code 1000) after the final status. With `SIMULATION_EXECUTION=inline`
(the Vercel deployment) there is no Celery worker: the API process runs the
cascade itself.

---

## Project Structure

```
ripple/
├── docker-compose.yml          # All backend services
├── .env.example                # Environment template
├── backend/
│   ├── app/
│   │   ├── main.py             # FastAPI app
│   │   ├── config.py           # Settings
│   │   ├── celery_app.py       # Celery instance
│   │   ├── db/                 # Database connectors
│   │   ├── models/             # SQLAlchemy ORM
│   │   ├── schemas/            # Pydantic schemas
│   │   ├── api/                # REST + WebSocket routes
│   │   ├── services/           # Business logic
│   │   └── simulation/         # Cascade engine
│   ├── native/
│   │   └── ripple_graph_rs/    # Optional Rust acceleration (see its README)
│   └── tests/
├── frontend/
│   └── src/
│       ├── components/         # React components (incl. deck.gl layer defs)
│       ├── stores/             # Zustand state
│       ├── api/                # TanStack Query hooks
│       └── types/              # Shared TypeScript types
└── data/
    ├── seed/                   # GeoJSON seed dataset
    └── scripts/                # Data generation
```

---

## Recommendation Engine

Ripple features an automated, deterministic resilience recommendation engine (`backend/app/services/recommendations.py`) designed to help operators prevent or arrest cascading infrastructure collapses.

### In-Memory Motter-Lai Resimulation
Rather than relying on heuristic estimates or unverified approximations, every recommendation candidate is evaluated through an **in-memory Motter-Lai cascade resimulation**:
1. The baseline network topology graph is cloned in memory.
2. The prospective intervention (node capacity hardening or redundancy connection) is applied to the cloned graph.
3. The exact baseline initial failure condition is replayed through the Motter-Lai overload engine.
4. The resulting cascade waves, failed node count, population affected, and global topological efficiency are measured against baseline outcomes to compute genuine, verified deltas (`verified: True`).

### Candidate Intervention Types
The engine generates two distinct intervention types based on topological vulnerability:
- **`upgrade_node` (Hardening):** Raises the operational capacity of critical downstream transit bottlenecks (such as wave-1 casualties absorbing initial failure shock). Candidates are evaluated at double their baseline capacity; the failure threshold is left unchanged.
- **`add_edge` (Redundancy):** Generates structural bypass connections linking surviving operational assets to disconnected downstream service areas that lost upstream connectivity due to wave-1 casualties.

### Deterministic Multi-Factor Ranking
Candidates are ranked by the sort key in `get_recommendations`, applied in this order:
1. **`failures_prevented`:** Net reduction in total failed nodes compared to the baseline cascade outcome.
2. **`protects_critical_services` (Hospital Preservation):** Among candidates preventing an equal number of failures, those that keep a hospital online rank higher.
3. **`raw_population_saved`:** Number of citizens spared from power, water, or telecommunications outages.
4. **`efficiency_gain`:** Post-cascade global network transmission efficiency delta ($\Delta E$).
5. **Canonical ID tie-breaking:** Deterministic alphabetical tie-breaking on UUID ensures 100% reproducible ordering.

Critical-service protection is therefore a tie-breaker *within* an impact tier, not
an override of it: an intervention that prevents more failures outranks one that
prevents fewer but happens to protect a hospital.

### 1-Click Execution & Seamless Comparison
Every candidate returned by `GET /api/simulations/{id}/recommendations` carries a pre-synthesized `scenario_payload`. When an operator applies a recommendation in the UI or via API:
- The scenario is created with one click without manual UUID copy-pasting.
- The mitigation scenario is rerun and registered directly in state.
- The `ScenarioCompare` dashboard allows side-by-side verification confirming strictly-better cascade outcomes.

---

## Key Metrics & Disclaimers

- **Betweenness Centrality by Default:** Structural bottleneck criticality is calculated using Betweenness Centrality over the directed dependency topology, identifying nodes that lie on the greatest fraction of shortest paths across municipal infrastructure sectors.
- **Population Impact & Municipal Cap:** Raw population impact sums the `population_served` across all affected assets. To prevent unrealistic double-counting across overlapping municipal service zones, the headline estimate is capped at the total study-area municipal population (**65,000** citizens for the Manipal study area).
- **Capped vs. Uncapped Figures:** Simulations record both the capped `population_affected_estimate` and the uncapped `raw_population_affected`. Because a baseline and an intervention can *both* exceed the cap — reporting an identical headline figure and hiding a real improvement — before/after comparisons in the UI, the demo script and the E2E test are computed on the uncapped total while the cap remains disclosed. `raw_population_affected` is null for simulations recorded before that field existed.
- **Unresolved Overlap Flag:** The system computes `is_population_capped` and `has_unresolved_overlap`. Both are returned by `GET /api/simulations/{id}` and rendered in the UI, so a capped or overlap-affected estimate is always flagged rather than presented as a precise count.
- **Cascade Stability:** `cascade_stabilized` is false when a cascade was still spreading at the configured wave guardrail (`MAX_CASCADE_WAVES`, default 50). Such a run returns a valid bounded result and is labelled as truncated in the UI rather than being discarded.
- **Data Provenance:** Every node carries a `data_quality` label (`observed` / `estimated` / `derived` / `simulated`). The shipped seed dataset is entirely synthetic and is labelled `estimated` throughout — see `data/seed/README.md` for the vocabulary.

---

## Development and testing

All commands run from the repository root unless stated.

| Area | Command | Needs |
|------|---------|-------|
| Backend unit tests | `cd backend && pip install -e ".[dev]" && pytest` | Python 3.12. Every datastore is mocked. |
| Backend lint and types | `cd backend && flake8 app tests && ruff check . && mypy app` | `pip install flake8` |
| Rust extension | `cd backend/native/ripple_graph_rs && cargo test --release` | Rust toolchain |
| Rust/Python parity | build with `maturin build --release`, `pip install` the wheel, then `pytest tests/test_global_efficiency_parity.py` | maturin (skipped without the wheel) |
| Frontend | `cd frontend && npm ci && npm test && npm run build` | Node 20 |
| Schema drift | `cd backend && alembic upgrade head && alembic check` | a migrated PostGIS database |
| Database-backed tests | `cd backend && RIPPLE_TEST_DATABASE_URL=postgresql+psycopg2://… pytest tests/test_network_delete_cascade.py tests/test_migrations.py` | a **disposable** migrated database |
| Redis-backed tests | `cd backend && RIPPLE_TEST_REDIS_URL=redis://localhost:6379/15 pytest tests/test_redis_client.py` | a Redis database the app does not use (the test deletes only the keys it makes) |
| End-to-end | `RIPPLE_BASE_URL=http://localhost:8000/api python e2e_test.py` | a running, seeded stack |

The unit suite ignores the app's own configuration in the shell: before the
settings are built, `tests/conftest.py` removes every variable that
`Settings` reads (`DATABASE_URL`, `SIMULATION_EXECUTION`, `NEO4J_ENABLED`, and
so on), and it never reads `.env`. So the suite gives the same result in a
shell that runs the local stack. The database-backed tests read
`RIPPLE_TEST_DATABASE_URL`, which is not a setting, so they are not affected.
`tests/test_demo_runner.py` also runs `shellcheck` on `./demo` when
`shellcheck` is installed.

The CI workflow (`.github/workflows/ci.yml`) runs all of these. Its
`integration` job starts PostGIS and Redis service containers, migrates,
checks for drift, seeds, forces a re-seed over a saved scenario, and runs the
end-to-end test against a live API in inline execution mode.

`alembic check` ignores tables that PostGIS owns (`spatial_ref_sys` and the
tiger/topology schemas); see `include_object` in `backend/alembic/env.py`.

### Security notes

- API keys map to `viewer`, `operator` and `admin` roles. In production,
  key authentication, explicit CORS origins and non-default credentials are
  enforced at startup (`backend/app/config.py`).
- Every `/api` route and the WebSocket handshake have a per-client, per-route
  fixed-window rate limit (`RATE_LIMIT_PER_MINUTE`, default 60), stored in
  Redis. `/health`, `/health/live` and the static frontend are not limited.
  In production the limiter fails closed when Redis is unreachable.
- The WebSocket takes its key, in this order, from the `Authorization` or
  `X-API-Key` header, from a subprotocol, or from `?api_key=`. Browsers cannot
  set handshake headers, so a browser offers the key as a subprotocol, beside
  `ripple` (the server selects `ripple`, so the key is not echoed back):

  ```js
  const encoded = btoa(apiKey).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
  new WebSocket(url, ["ripple", `ripple.api-key.${encoded}`]);
  ```

  `?api_key=` still works for existing clients. The server redacts it from
  its own logs, but proxies in front of the API may log URLs, so do not use
  it in new code.
- A refused WebSocket handshake gets a real HTTP status with a JSON `detail`:
  400 bad simulation id, 401 bad or missing key, 404 unknown simulation, 429
  over the rate limit (with `Retry-After`), 503 limiter unavailable. On an
  ASGI server without the WebSocket denial-response extension, the socket
  closes with code 1008 or 1013 instead.
- Every response carries `X-Content-Type-Options: nosniff`,
  `Referrer-Policy: strict-origin-when-cross-origin` and a
  `Content-Security-Policy` (`CONTENT_SECURITY_POLICY` in
  `backend/app/main.py`; `backend/vercel.json` sends the same one, and a test
  keeps them equal). Scripts and workers load only from the site itself; the
  one outside source is Google Fonts. If you add a script, font, tile or API
  host, add it to both places.
- Only this site, `abeermiglani.com` and its subdomains may show Ripple in an
  iframe (CSP `frame-ancestors`; change `FRAME_ANCESTORS` in `main.py` and
  `vercel.json`). `X-Frame-Options` is not sent: it cannot list sites.
  `/docs` and `/redoc` (off in production) get only the iframe rule, because
  Swagger UI loads its scripts from a CDN.

---

## License (TBD)
