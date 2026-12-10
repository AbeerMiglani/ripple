"""
Regression tests: deleting a network must delete its scenarios.

`python -m app.services.ingestion --force` deletes the existing demo network
and re-creates it. Network.scenarios had no delete cascade, so the ORM tried
to NULL scenarios.network_id (declared NOT NULL) and the whole re-seed failed
with a NotNullViolation once the network had one saved scenario.

The first test checks the mapper configuration and runs everywhere. The
second one runs the real failing statement sequence against PostgreSQL. It
runs only when RIPPLE_TEST_DATABASE_URL names a disposable database that has
the current migrations applied (the CI integration job sets it). It creates
its own uniquely named network and removes everything it created.
"""

from __future__ import annotations

import os
import uuid

import pytest

sqlalchemy = pytest.importorskip("sqlalchemy")

from app.models.network import Network  # noqa: E402

REAL_SQLALCHEMY = hasattr(sqlalchemy, "inspect") and hasattr(Network, "__mapper__")


@pytest.mark.skipif(not REAL_SQLALCHEMY, reason="SQLAlchemy is mocked in this environment")
@pytest.mark.parametrize("relationship_name", ["nodes", "edges", "scenarios"])
def test_network_children_are_deleted_by_the_database(relationship_name):
    prop = sqlalchemy.inspect(Network).relationships[relationship_name]
    assert prop.cascade.delete, f"Network.{relationship_name} must cascade deletes"
    assert prop.cascade.delete_orphan, f"Network.{relationship_name} must delete orphans"
    # The foreign keys declare ON DELETE CASCADE; the ORM must not try to
    # load or NULL the child rows itself.
    assert prop.passive_deletes is True


TEST_DATABASE_URL = os.environ.get("RIPPLE_TEST_DATABASE_URL")


@pytest.mark.skipif(not REAL_SQLALCHEMY, reason="SQLAlchemy is mocked in this environment")
@pytest.mark.skipif(not TEST_DATABASE_URL, reason="RIPPLE_TEST_DATABASE_URL is not set")
def test_deleting_network_with_scenario_and_results_succeeds_on_postgres():
    from sqlalchemy import create_engine, func, select
    from sqlalchemy.orm import Session

    from app.models.network import Edge, Node, Scenario, SimulationResult
    from app.services.geo import to_ewkt_point

    engine = create_engine(TEST_DATABASE_URL)
    name = f"pytest-delete-cascade-{uuid.uuid4()}"
    try:
        with Session(engine) as db:
            network = Network(name=name, description="temporary test network")
            db.add(network)
            db.flush()
            a = Node(
                network_id=network.id, name="A", node_type="power_substation",
                lat=13.35, lng=74.79, geom=to_ewkt_point(13.35, 74.79),
                capacity=10.0, current_load=1.0, failure_threshold=1.0, population_served=0,
            )
            b = Node(
                network_id=network.id, name="B", node_type="hospital",
                lat=13.36, lng=74.78, geom=to_ewkt_point(13.36, 74.78),
                capacity=10.0, current_load=1.0, failure_threshold=1.0, population_served=10,
            )
            db.add_all([a, b])
            db.flush()
            db.add(Edge(network_id=network.id, source_id=a.id, target_id=b.id, edge_type="power_supply", weight=1.0))
            scenario = Scenario(network_id=network.id, name="s", modifications=[], initial_failures=[str(a.id)])
            db.add(scenario)
            db.flush()
            run = SimulationResult(
                network_id=network.id, scenario_id=scenario.id, status="completed",
                initial_failures=[str(a.id)], waves=[],
            )
            db.add(run)
            db.flush()
            scenario.cached_result_id = run.id
            db.commit()
            network_id = network.id

        # The exact sequence ingest_seed_data(force=True) runs.
        with Session(engine) as db:
            existing = db.get(Network, network_id)
            db.delete(existing)
            db.flush()
            db.commit()

        with Session(engine) as db:
            for model in (Node, Edge, Scenario, SimulationResult):
                count = db.scalar(select(func.count()).select_from(model).where(model.network_id == network_id))
                assert count == 0, f"{model.__tablename__} rows survived the network delete"
    finally:
        with Session(engine) as db:
            leftover = db.scalar(select(Network).where(Network.name == name))
            if leftover is not None:
                db.delete(leftover)
                db.commit()
        engine.dispose()
