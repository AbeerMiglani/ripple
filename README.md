# Ripple

Ripple is a cascading failure simulator for city infrastructure.

You select one or more assets to fail, for example a power substation. Ripple then
shows how that failure spreads through the power, water, road and telecom network,
wave by wave. It shows which assets do the most damage when they fail. It also
recommends repairs, and it checks each repair by running the simulation again.

**Live demo:** [ripple.abeermiglani.com](https://ripple.abeermiglani.com/).
You do not need to sign in. Requests are rate limited per visitor. Runs and
scenarios are deleted after 7 days.

---

## About this project

- **Event:** Manipal Hackathon 2026 (September 2026).
- **Team:** SatishSystemsInc. One person built Ripple.
- **AI-assisted:** Ripple is an AI-assisted project. The author designed the
  architecture: the system parts, the data model and the simulation approach.
  AI coding tools wrote the code to that design.

---

## Contents

- [Features](#features)
- [How Ripple works](#how-ripple-works)
- [Architecture](#architecture)
- [Tech stack](#tech-stack)
- [Run Ripple on your computer](#run-ripple-on-your-computer)
- [Deploy to Vercel](#deploy-to-vercel)
- [Project structure](#project-structure)
- [Development and testing](#development-and-testing)
- [Security notes](#security-notes)
- [Limits of the model](#limits-of-the-model)
- [Credits and license](#credits-and-license)

---

## Features

- **Cascade simulation.** Fail one or more assets and see the failure spread in
  waves on a map and on a graph view.
- **Two failure causes.** An asset fails when it gets too much load, or when it
  loses all suppliers of a service that it needs (for example, a hospital with
  no water supply).
- **Criticality ranking.** Ripple ranks assets by betweenness centrality or
  PageRank, so you can see the bottlenecks before you run a cascade.
- **Impact numbers.** Each run gives the failed asset count, the change in
  network efficiency, and an estimate of the population affected.
- **Verified recommendations.** Ripple suggests two types of repair: a capacity
  upgrade or a new backup link. It tests each one with a new simulation and
  ranks them by the measured result.
- **Scenario compare.** Apply a recommendation with one click and compare it
  with the baseline run side by side.
- **Data labels.** Every asset shows where its data came from (`observed`,
  `estimated`, `derived` or `simulated`).
- **One-command demo.** `./demo up` starts the full stack with Docker.

---

## How Ripple works

### 1. The network is a directed graph

Each asset is a **node**. Each node has a type, a location, a `capacity`, a
`current_load`, a `failure_threshold` and a `population_served` value.

Each dependency is a **directed edge**. Edge types are `power_supply`,
`water_supply`, `road_link`, `depends_on` and the explicit forms
`requires_power`, `requires_water` and `requires_transit`.

The network is stored in PostgreSQL with PostGIS. For a run, Ripple builds an
in-memory NetworkX graph from it. A run never changes the stored network.

### 2. Load moves when an asset fails (Motter-Lai model)

The cascade engine is in `backend/app/simulation/cascade.py`. It uses a load
redistribution model of the Motter-Lai type:

1. The assets that you select fail in wave 0.
2. Each failed asset passes its load to its downstream neighbours that still
   work.
   - If the links have a `capacity`, the load is split in proportion to link
     capacity. A link cannot carry more than its capacity.
   - If the links have no capacity, the load is split equally.
3. An asset fails in the next wave if its load is more than
   `capacity × failure_threshold`.
4. The engine repeats steps 2 and 3 until no new asset fails.

### 3. Some assets need a service to work

With `ENFORCE_EDGE_SEMANTICS=true` (the default), an asset also fails when it
loses **every** supplier of a service that it needs. The rules are in
`backend/app/simulation/semantics.py`:

| Asset type | Needs |
|------------|-------|
| `hospital` | power and water |
| `power_substation` | power |
| `water_station` | power |
| `telecom_tower` | power |
| `road_junction` | transit (roads) |

So a blocked road does not stop a substation. A hospital that keeps power but
loses water does fail. If the data has no supplier of a service for an asset,
Ripple does not treat that service as lost.

### 4. Each wave is applied in one step

Each wave has two phases:

1. Ripple reads the state at the end of the last wave and finds every asset
   that fails now.
2. Ripple applies all of these failures and load changes together.

Because of this, the result does not change with the order in which Ripple
visits the nodes. The same input always gives the same result.

A failed asset stays failed. It is never checked again. This stops a loop of
dependencies (power feeds water, water feeds power) from going on for ever.

### 5. A limit on the number of waves

`MAX_CASCADE_WAVES` (default 50) is the maximum number of waves. If the cascade
still spreads at this limit, Ripple stops it and returns the result with
`cascade_stabilized = false`. The UI marks that run as truncated.

### 6. What a run measures

- **Failed assets per wave.** Each wave records the new failures and the total
  failures so far.
- **Global efficiency.** Ripple measures the efficiency of the network before
  and after the cascade:
  `E = 1 / (N × (N − 1)) × Σ 1 / d(i, j)`, where `d(i, j)` is the shortest
  path length. After the cascade, Ripple uses only the assets that still work,
  but it divides by the original node count `N`.
- **Population affected.** Ripple puts a service area around each failed asset
  and joins the areas, so it counts each person one time. If an asset has no
  `service_radius_m`, Ripple uses a default radius for its type. The headline
  figure is capped at the study area population (65,000 for Manipal). Ripple
  also keeps the uncapped figure, and it flags a capped or overlapping
  estimate in the UI. Code: `backend/app/simulation/population.py`.

### 7. Criticality ranking

`GET /api/networks/{id}/centrality` ranks assets by betweenness centrality or
PageRank. With Neo4j on, Ripple uses Neo4j Graph Data Science. With Neo4j off,
Ripple uses NetworkX, which gives the same ranking.

### 8. Recommendations

`GET /api/simulations/{id}/recommendations` returns repair options. The code is
in `backend/app/services/recommendations.py`.

Ripple makes two types of candidate:

- **`upgrade_node`:** Make one asset twice as strong (double its capacity).
  The failure threshold does not change.
- **`add_edge`:** Add a backup link from an asset that still works to an asset
  that lost its supply in wave 1.

For each candidate, Ripple copies the network, applies the change, and runs the
same cascade again. It then compares the result with the baseline. So each
result is measured, not estimated (`verified: true`).

Ripple sorts the candidates in this order:

1. Most failures prevented.
2. A hospital stays online.
3. Most people kept in service (uncapped figure).
4. Largest gain in network efficiency.
5. Asset ID, so the order is always the same.

Each candidate has a ready `scenario_payload`. You can apply it with one click
and compare it with the baseline in the Scenario Compare view.

---

## Architecture

```text
┌─────────────────────────────────────────────────────────┐
│                     React Frontend                       │
│  MapLibre GL + deck.gl  │  Cytoscape.js  │  Controls    │
└────────────┬────────────────────────────────────────────┘
             │ REST (the frontend polls a run until it ends)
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

- **Simulations never change Neo4j.** The worker loads the graph into memory,
  runs the cascade, and writes the results to PostgreSQL only.
- **The frontend polls** `GET /api/simulations/{id}` until a run ends.
- **The WebSocket** `/api/ws/simulations/{id}` sends each wave and the final
  status to other clients. It closes with code 1000 after the final status.

Ripple has two execution modes:

| Mode | Where | How a run executes |
|------|-------|--------------------|
| `celery` (default) | Docker Compose | The API puts the run on a Celery queue. A worker runs it. |
| `inline` | Vercel | The API runs the cascade in the request. There is no worker and no Neo4j. |

---

## Tech stack

| Part | Technologies |
|------|--------------|
| Frontend | React 18, TypeScript, Vite, MapLibre GL, deck.gl, PMTiles, Cytoscape.js, Zustand, TanStack Query, Vitest |
| Backend | Python 3.12, FastAPI, Uvicorn, Pydantic Settings, SQLAlchemy 2, GeoAlchemy2, Alembic, Celery |
| Graph and maths | NetworkX, NumPy, SciPy, Shapely |
| Data stores | PostgreSQL 16 + PostGIS 3.4, Neo4j 5.21 + Graph Data Science, Redis 7.4 |
| Optional speed-up | Rust + PyO3 extension `ripple_graph_rs` for global efficiency |
| Run and deploy | Docker Compose, Vercel (Neon Postgres, Upstash Redis), GitHub Actions CI |

### Seed data

The repository includes a demo network at real Manipal, India coordinates
(`data/seed/`). It has 120 nodes (100 road junctions, 8 power substations,
6 water stations, 4 hospitals and 2 telecom towers) and 217 edges.

The assets, capacities, loads and population values are **synthetic**. All
nodes are labelled `estimated`. Read `data/seed/README.md` for details.

---

## Run Ripple on your computer

### Option A: One-command demo

You need Git and [Docker Desktop](https://www.docker.com/products/docker-desktop/)
with Docker Compose v2. You do not need Node, Python or `curl`.

```bash
git clone https://github.com/AbeerMiglani/ripple.git
cd ripple
./demo up
```

Then open [http://localhost:5173](http://localhost:5173).

`./demo up` builds the images and starts Postgres, Neo4j, Redis, the API and the
Celery worker. It applies the database migrations, loads the seed network, and
waits until each part is ready. You can run it again safely. The first start of
Neo4j is slow, so wait about one minute.

| Command | What it does |
|---------|--------------|
| `./demo up` | Start everything and check that it is ready. |
| `./demo status` | Check readiness again and show the URLs. Changes nothing. |
| `./demo logs [service...]` | Follow the logs, for example `./demo logs backend`. |
| `./demo test` | Run the cascade and repair walkthrough (`data/scripts/demo_scenario.py`) in the backend container. |
| `./demo down` | Stop the containers. The data stays. |
| `./demo reset [-y]` | **Deletes data.** Remove the Postgres, Neo4j and Redis volumes, then start clean. |

Run `./demo help` for all options. On Windows, run `./demo` from Git Bash or WSL.

**Credentials.** The first run copies `.env.example` to `.env`. These values are
for a local computer only. Do not use them in a deployment.

**Note:** Tests cover the `./demo` script, but a full live run of `./demo up`
was not checked in the environment where it was built, because that
environment could not download Docker images.

### Option B: Manual start

You need Docker Desktop (with Compose v2) and Node.js 20 or later.

1. Clone and configure:

   ```bash
   git clone https://github.com/AbeerMiglani/ripple.git
   cd ripple
   cp .env.example .env
   ```

2. Start the backend services:

   ```bash
   docker compose up --build
   ```

   This starts PostgreSQL + PostGIS (port 5432), Neo4j + GDS (ports 7474 and
   7687), Redis (port 6379), the FastAPI backend (port 8000) and the Celery
   worker. The `migrator` and `seeder` services set up the database.

3. Check the backend:

   ```bash
   curl http://localhost:8000/health
   # → {"status":"ok","services":{"postgres":"ok","neo4j":"ok","redis":"ok"}}
   ```

4. Start the frontend:

   ```bash
   cd frontend
   npm install
   npm run dev
   ```

5. Open these pages:

   | Service | URL |
   |---------|-----|
   | Frontend | [localhost:5173](http://localhost:5173) |
   | API docs | [localhost:8000/docs](http://localhost:8000/docs) |
   | Neo4j Browser | [localhost:7474](http://localhost:7474) |

> **Old database?** Migration revision `c4f2a7d9e1b1` was removed. A new
> database needs no action. If your database is stamped at that revision, run
> this one time:
>
> ```sql
> ALTER TABLE nodes DROP COLUMN IF EXISTS name_source;
> ALTER TABLE nodes DROP COLUMN IF EXISTS data_quality;
> ```
> ```bash
> alembic stamp bbb3dbb1490c && alembic upgrade head
> ```

---

## Deploy to Vercel

The live demo runs on Vercel as one project. The FastAPI app is a Vercel
Function. The built frontend is on the Vercel CDN, and it calls `/api` on the
same origin. There is no Celery worker and no Neo4j. Three settings change the
backend for this:

| Setting | Value on Vercel | Effect |
| --- | --- | --- |
| `SIMULATION_EXECUTION` | `inline` | The request that starts a run also completes it. |
| `NEO4J_ENABLED` | `false` | NetworkX calculates centrality. `/health` shows Neo4j as `disabled`. |
| `PUBLIC_ACCESS_ROLE` | `operator` | Visitors without an API key can view and run simulations. Admin always needs a key. |

Set up the project one time:

1. Create a Vercel project from this repository. Set **Root Directory** to
   `backend`. Keep "Include files outside the root directory in the Build
   Step" on, because the build reads `frontend/` and `data/seed/`.
2. From the Vercel Marketplace, connect **Neon** (Postgres) and **Upstash**
   (Redis). Use the Singapore region for both, to match `backend/vercel.json`.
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

Each deployment runs `backend/scripts/vercel_build.sh`. This script migrates
the database, loads the demo network if it is not there, and builds the
frontend into `backend/dist/`.

A daily Vercel Cron calls `GET /api/internal/cleanup`. It deletes runs and
scenarios older than `RETENTION_DAYS` (default 7). It accepts only the
`Authorization: Bearer $CRON_SECRET` header.

**Caution:** Preview deployments use the same build. Unless you turn on Neon
database branches for previews, a preview migrates the production database.

To test a deployment end to end:

```bash
RIPPLE_BASE_URL=https://ripple.abeermiglani.com/api python e2e_test.py
```

---

## Project structure

```text
ripple/
├── demo                        # One-command demo runner
├── docker-compose.yml          # All backend services
├── .env.example                # Environment template
├── e2e_test.py                 # End-to-end test against a running API
├── backend/
│   ├── app/
│   │   ├── main.py             # FastAPI app
│   │   ├── config.py           # Settings
│   │   ├── celery_app.py       # Celery instance
│   │   ├── api/                # REST and WebSocket routes
│   │   ├── db/                 # Postgres, Neo4j and Redis connectors
│   │   ├── models/             # SQLAlchemy models
│   │   ├── schemas/            # Pydantic schemas
│   │   ├── services/           # Ingestion, centrality, recommendations, retention
│   │   └── simulation/         # Cascade engine, edge rules, population impact
│   ├── alembic/                # Database migrations
│   ├── native/ripple_graph_rs/ # Optional Rust speed-up (see its README)
│   ├── scripts/vercel_build.sh # Vercel build step
│   └── tests/                  # Backend tests
├── frontend/
│   ├── public/                 # Basemap fonts, sprites and Manipal map tiles
│   └── src/
│       ├── components/         # Map, graph, panels and timeline
│       ├── demo/               # Guided demo presets
│       ├── map/                # Basemap style
│       ├── stores/             # Zustand state
│       ├── api/                # API client and TanStack Query hooks
│       └── types/              # Shared TypeScript types
└── data/
    ├── seed/                   # Seed network (GeoJSON nodes, JSON edges)
    └── scripts/                # Data generation and demo scenario
```

---

## Development and testing

Run these commands from the repository root unless the table says otherwise.

| Area | Command | Needs |
|------|---------|-------|
| Backend unit tests | `cd backend && pip install -e ".[dev]" && pytest` | Python 3.12. All data stores are mocked. |
| Backend lint and types | `cd backend && flake8 app tests && ruff check . && mypy app` | `pip install flake8` |
| Rust extension | `cd backend/native/ripple_graph_rs && cargo test --release` | Rust toolchain |
| Rust and Python match | Build with `maturin build --release`, install the wheel, then `pytest tests/test_global_efficiency_parity.py` | maturin |
| Frontend | `cd frontend && npm ci && npm test && npm run build` | Node 20 |
| Schema drift | `cd backend && alembic upgrade head && alembic check` | A migrated PostGIS database |
| Database tests | `cd backend && RIPPLE_TEST_DATABASE_URL=postgresql+psycopg2://… pytest tests/test_network_delete_cascade.py tests/test_migrations.py` | A **disposable** migrated database |
| Redis tests | `cd backend && RIPPLE_TEST_REDIS_URL=redis://localhost:6379/15 pytest tests/test_redis_client.py` | A Redis database that the app does not use |
| End to end | `RIPPLE_BASE_URL=http://localhost:8000/api python e2e_test.py` | A running stack with seed data |

The unit tests ignore your shell settings and `.env`, so they give the same
result on any machine.

The CI workflow (`.github/workflows/ci.yml`) runs all of these checks. Its
`integration` job starts PostGIS and Redis, migrates the database, checks for
schema drift, loads the seed data, and runs the end-to-end test in inline mode.

---

## Security notes

- **Roles.** API keys map to `viewer`, `operator` and `admin` roles. In
  production, the app does not start without key authentication, explicit CORS
  origins and non-default credentials (`backend/app/config.py`).
- **Rate limits.** Every `/api` route and the WebSocket handshake have a rate
  limit per client and per route (`RATE_LIMIT_PER_MINUTE`, default 60), stored
  in Redis. In production, requests are refused if Redis is not available.
- **WebSocket keys.** The WebSocket reads the key from the `Authorization` or
  `X-API-Key` header, then from a subprotocol, then from `?api_key=`. A browser
  cannot set handshake headers, so it sends the key as a subprotocol:

  ```js
  const encoded = btoa(apiKey).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
  new WebSocket(url, ["ripple", `ripple.api-key.${encoded}`]);
  ```

  Do not use `?api_key=` in new code, because proxies can log URLs.
- **Headers.** Every response has `X-Content-Type-Options`, `Referrer-Policy`
  and a `Content-Security-Policy`. The CSP is in `backend/app/main.py` and in
  `backend/vercel.json`, and a test keeps them the same. If you add a new
  script, font, tile or API host, add it to both files.
- **Frames.** Only this site and `abeermiglani.com` (with its subdomains) can
  show Ripple in an iframe (`FRAME_ANCESTORS` in `main.py` and `vercel.json`).

---

## Limits of the model

- The seed network is synthetic. Do not use the results for real planning.
- Population figures are estimates from service areas. They are not census
  counts.
- The cascade is a simplified load model. It does not model physical power
  flow, water pressure or traffic.
- A run that reaches `MAX_CASCADE_WAVES` is a partial result. The UI marks it.

---

## Credits and license

- Built for **Manipal Hackathon 2026** by team **SatishSystemsInc**.
- **AI-assisted:** the author designed the architecture, and AI coding tools
  wrote the code.
- Map data © [OpenStreetMap](https://www.openstreetmap.org/copyright)
  contributors. The basemap is a self-hosted [Protomaps](https://protomaps.com/)
  extract. See `data/tiles/README.md` for details.
- License: to be decided.
