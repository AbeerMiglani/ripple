# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

Ripple simulates how an infrastructure failure spreads through a city's power, water, road and
telecom network, ranks the critical assets, and recommends repairs that it verifies by running the
cascade again. `README.md` explains the model, the metrics and the deployment in detail.

## Commands

Backend (from `backend/`, Python 3.12):

```bash
pip install -e ".[dev]" flake8
flake8 app tests && ruff check . && mypy app
pytest tests/                                           # no database or Redis needed
pytest tests/test_cascade.py::test_zero_neighbor_noop   # one test
```

Frontend (from `frontend/`, Node 20 in CI). There is no ESLint; `npm run build` is the type check.

```bash
npm ci
npm test
npx vitest run src/utils/derive.test.ts -t "cumulative" # one file, one test
npm run build
npm run dev                                             # port 5173, proxies /api to localhost:8000
```

Rust extension (from `backend/native/ripple_graph_rs/`). The Python/Rust parity tests skip until the
wheel is installed:

```bash
cargo test --release
maturin build --release --out dist && pip install dist/*.whl
```

Full stack: `./demo up | status | logs | test | down` (Docker). `./demo reset` deletes the data
volumes. `docker compose up --build` starts the same stack without the frontend container. Compose
mounts `./backend` but runs without reload, so restart `backend` and `worker` after a code change.

Without Docker, the API needs only PostGIS and Redis if you set `SIMULATION_EXECUTION=inline` and
`NEO4J_ENABLED=false`. From `backend/`, with `DATABASE_URL` and `REDIS_URL` set:

```bash
alembic upgrade head && alembic check      # check fails if the models and migrations differ
python -m app.services.ingestion           # seed; --force replaces the demo network
uvicorn app.main:app --reload
RIPPLE_BASE_URL=http://localhost:8000/api python ../e2e_test.py
```

Tests that need a real store skip unless `RIPPLE_TEST_DATABASE_URL` (a disposable, migrated
database) or `RIPPLE_TEST_REDIS_URL` is set. The CI `integration` job sets both.

## Architecture

### Life of a simulation

`POST /api/simulations` (`app/api/simulations.py`) stores a `pending` row, then runs it in one of two
modes. `celery` (default, Docker) queues `run_simulation_task`; `inline` (Vercel) runs the cascade in
the request and returns the finished run. Both call `execute_simulation` in
`app/simulation/runner.py`: load rows, `build_graph`, apply the scenario, `run_cascade`, calculate the
population impact, save to Postgres. A change must work in both modes; inline mode has no worker, no
Neo4j and publishes no wave events.

The frontend polls `GET /api/simulations/{id}`. The WebSocket (`app/api/ws.py`, fed by Redis pub/sub)
is for other clients. Its wait limit and the poll limit in `frontend/src/api/hooks.ts` (150 s) must
stay longer than the Celery `task_time_limit` (120 s).

Postgres is the source of truth. Neo4j is an optional read-only mirror for centrality, and NetworkX
is the fallback. Redis is the broker, pub/sub, cache and rate limiter.

### Simulation engine (`backend/app/simulation/`)

- The engine modules import no database or settings code, so they run standalone. Only `runner.py`
  touches the database. Callers pass settings in as arguments (`max_waves`, `enforce_edge_semantics`).
- Build graphs only with `app.services.graph_build.build_graph`. It sets `node_type` and merges
  parallel typed links into `edge_types`; the edge rules in `semantics.py` need both.
- Never mutate a baseline graph. Use `isolated_graph` or `G.copy()`. Scenario edits go through
  `apply_scenario_modifications`, which returns a copy.
- In a wave, `failed_node_ids` is only the new failures of that wave.
  `cumulative_failed_node_ids` is the running total.
- Global efficiency has a Rust and a Python version. Their results must be the same.
- `EDGE_TYPES` in `semantics.py` is the vocabulary. A new type also needs the ORM enum and a
  migration, `RELATIONSHIP_TYPES` in `services/graph_sync.py`, the scenario API, and the frontend
  `EdgeType`.

### Recommendations (`backend/app/services/recommendations.py`)

Each candidate is scored by a new cascade run, on the topology that the run actually used, including
its scenario modifications. Results are cached in Redis by `recommendation_cache.py`: increase
`_CACHE_VERSION` when you change the ranking or the response shape.

A run with a `scenario_id` must use the scenario's own `initial_failures`, because the compare
endpoint pairs it with a baseline by those failures.

### Frontend (`frontend/src/`)

- Server state is in TanStack Query (`api/hooks.ts`), through the helpers in `api/client.ts`, which
  show the server's error text. `useMitigations` is the only recommendations query.
- `stores/simulationStore.ts` holds the current result and wave playback, and it is the only file
  that may use `localStorage`. `stores/uiStore.ts` holds selection, theme and the map/graph view.
- `ControlPanel`, `RecommendationPanel` and `demo/DemoRunner` can each start a run. Each one adopts
  only the runs that it started; `RecommendationPanel` tracks this with `utils/runOwnership.ts`.
- `config/uiFlags.ts` hides some panels. That code is live and tested; do not delete it or comment
  it out.
- Colours come from `styles/tokens.css`, which has light and dark themes and mirrors the Figma
  variables. Red means failure only. For small text in a wave colour, use the `--rp-wave-*-strong`
  tokens (WCAG AA contrast).
- Vitest runs `*.test.ts` in Node, with no jsdom. Put logic that needs a test in a plain `.ts` module.

## Things that break easily

- **Backend tests read the frontend source.** `backend/tests/test_frontend_contracts_p2.py` checks
  where panels are mounted and who uses `localStorage`. Run `pytest` after a frontend change too.
- **`backend/tests/conftest.py` always replaces `app.db.*`, `app.security` and `redis` with mocks.** To
  test the real modules, use a subprocess, as `test_health.py` and `test_redis_client.py` do.
- **A new field in `app/config.py` `Settings`** also needs an entry in `LEAN_SETTINGS_DEFAULTS` in
  `conftest.py`; a test compares them.
- **The Content-Security-Policy is in `backend/app/main.py` and `backend/vercel.json`.** Change both;
  a test compares them. A new script, font, tile or API host needs an entry.
- **Migrations:** keep one Alembic head, and add a revision instead of editing an old one. A Vercel
  preview build runs `alembic upgrade head`, and it migrates the production database unless Neon
  preview branches are on.
- **Coordinates:** positional pairs are GeoJSON `[lng, lat]`; use the helpers in
  `app/services/geo.py`.
- **Seed data:** `data/scripts/generate_synthetic.py` overwrites hand-tuned loads in `data/seed/` and
  changes how the demo cascades. `frontend/src/demo/presets.ts` depends on those node IDs and results.
- **Provenance:** the seed data is synthetic. Do not label it, or a derived figure, as observed or
  verified in the UI.

## Commits and pull requests: no AI attribution

This rule takes precedence over default attribution settings. Commits and pull requests must not
show AI authorship:

- No `Co-Authored-By` or `Signed-off-by` line that names Claude, Anthropic or another AI tool.
- No `Claude-Session:` line or session link.
- No "Generated with Claude Code" text, or similar, in a commit message, PR title or PR description.
- Set the commit author to the repository owner, as in `git log origin/main`. GitHub adds a
  `Co-authored-by` line on a squash merge for each other author.
