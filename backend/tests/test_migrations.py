"""Guards on the Alembic migration graph.

A divergent branch previously left two heads in the history, which made
``alembic upgrade head`` fail outright. Because docker-compose's ``migrator``
service runs exactly that command and the ``seeder`` gates on it, the whole
cold-start path was broken. These tests fail fast if a second head is ever
reintroduced.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy.dialects import postgresql

BACKEND_DIR = Path(__file__).resolve().parent.parent


def _script_directory() -> ScriptDirectory:
    config = Config(str(BACKEND_DIR / "alembic.ini"))
    config.set_main_option("script_location", str(BACKEND_DIR / "alembic"))
    return ScriptDirectory.from_config(config)


def test_migration_graph_has_exactly_one_head():
    """``alembic upgrade head`` is only unambiguous with a single head."""
    heads = _script_directory().get_heads()
    assert len(heads) == 1, (
        f"Expected exactly 1 Alembic head, found {len(heads)}: {sorted(heads)}. "
        "Multiple heads make 'alembic upgrade head' fail and break the "
        "docker-compose migrator/seeder cold start. Resolve the branch with a "
        "merge revision or by re-parenting the divergent migration."
    )


def test_migration_chain_is_linear_and_reachable():
    """Every revision must be walkable from base to the single head."""
    script = _script_directory()
    head = script.get_heads()[0]

    walked = [rev.revision for rev in script.walk_revisions("base", head)]
    on_disk = [rev.revision for rev in script.walk_revisions()]

    assert sorted(walked) == sorted(on_disk), (
        "Some migration files are not reachable from base -> head: "
        f"{sorted(set(on_disk) - set(walked))}"
    )

    # A linear chain means each revision has at most one parent.
    for rev in script.walk_revisions("base", head):
        assert len(rev.down_revision or ()) <= 1 or isinstance(rev.down_revision, str), (
            f"Revision {rev.revision} has multiple parents: {rev.down_revision}"
        )


def test_shared_enum_types_disable_automatic_create_and_are_pg_native():
    """The 0001 migration explicitly creates/drops its Postgres enum types.

    ``node_type`` and ``node_status`` are both used on the "nodes" table, so
    creating that table also fires SQLAlchemy's automatic enum-creation DDL
    event for each of them, in addition to the explicit ``.create(bind,
    checkfirst=True)`` loop already in ``upgrade()``. Without
    ``create_type=False`` that is a second ``CREATE TYPE`` for a type the
    explicit loop already created, which Postgres rejects with
    ``DuplicateObject`` on every fresh database — this is not a flake, it
    reproduces every time (confirmed against a real Postgres+PostGIS 16).

    ``create_type`` is a constructor parameter of ``postgresql.ENUM`` only.
    Passing it to the cross-dialect ``sqlalchemy.Enum`` is *silently
    ignored* — no attribute is even set, so nothing errors and nothing
    works — which is how this shipped unnoticed: it fails only against a
    real Postgres, and the tests here run without one.
    """
    module_path = BACKEND_DIR / "alembic" / "versions" / "0001_initial_schema.py"
    spec = importlib.util.spec_from_file_location("initial_schema_migration", module_path)
    assert spec and spec.loader
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)

    for attr in ("node_type", "node_status", "edge_type", "simulation_status"):
        enum_type = getattr(migration, attr)
        assert isinstance(enum_type, postgresql.ENUM), (
            f"{attr} must be sqlalchemy.dialects.postgresql.ENUM, not the "
            "cross-dialect sqlalchemy.Enum — create_type has no effect on "
            "the latter and the duplicate-CREATE-TYPE bug comes back."
        )
        assert enum_type.create_type is False, (
            f"{attr}.create_type must be False: upgrade()/downgrade() manage "
            "this type's CREATE/DROP explicitly, and leaving the default "
            "True makes op.create_table() attempt a second CREATE TYPE for "
            "any table that uses it."
        )


def _alembic_env_namespace() -> tuple[str, dict]:
    """The PostGIS filter from alembic/env.py, without running migrations.

    env.py runs migrations at import time, so the filter is extracted from its
    source and executed on its own."""
    import ast

    source = (BACKEND_DIR / "alembic" / "env.py").read_text()
    tree = ast.parse(source)
    wanted = {
        "POSTGIS_SCHEMAS",
        "POSTGIS_TABLES",
        "EXTENSION_OWNED_TABLES_SQL",
        "extension_owned_tables",
        "make_include_object",
    }
    nodes = [
        node
        for node in tree.body
        if (isinstance(node, ast.FunctionDef) and node.name in wanted)
        or (isinstance(node, ast.Assign) and any(getattr(t, "id", None) in wanted for t in node.targets))
    ]
    namespace: dict = {}
    exec(compile(ast.Module(body=nodes, type_ignores=[]), "env.py", "exec"), namespace)
    assert wanted <= namespace.keys()
    return source, namespace


class _Table:
    def __init__(self, schema=None):
        self.schema = schema


def test_alembic_env_ignores_postgis_owned_tables():
    """Autogenerate compared PostGIS's spatial_ref_sys with the models, so
    `alembic check` always failed and every autogenerated revision carried a
    drop_table for it."""
    source, namespace = _alembic_env_namespace()
    include_object = namespace["make_include_object"]()

    # Reflected-only PostGIS tables are skipped.
    assert include_object(_Table(), "spatial_ref_sys", "table", True, None) is False
    assert include_object(_Table("tiger"), "addr", "table", True, None) is False
    assert include_object(_Table("topology"), "topology", "table", True, None) is False
    # Application tables, reflected or not, are still compared.
    assert include_object(_Table(), "networks", "table", True, _Table()) is True
    assert include_object(_Table(), "scenarios", "table", False, None) is True
    # A model that is missing from the database is still detected.
    assert include_object(_Table(), "brand_new_table", "table", False, None) is True
    # Both configure() calls pass a filter; online, the database names the
    # extension tables.
    assert source.count("include_object=make_include_object()") == 1
    assert "make_include_object(extension_owned_tables(connectable))" in source
    assert source.count("include_object=include_object") == 1


def test_alembic_env_ignores_extension_tables_reflected_without_a_schema():
    """postgis_tiger_geocoder adds `tiger` to the database's search_path, so
    autogenerate reflected its tables with schema=None and the schema check
    let them through: `alembic check` failed on the postgis/postgis image,
    which installs that extension. Seen in the CI integration job."""
    _, namespace = _alembic_env_namespace()
    tiger_tables = frozenset({"zip_lookup_base", "loader_platform", "addr"})
    include_object = namespace["make_include_object"](tiger_tables)

    for name in tiger_tables:
        assert include_object(_Table(), name, "table", True, None) is False
    # Without the database's answer the same tables would be compared.
    without_db = namespace["make_include_object"]()
    assert without_db(_Table(), "zip_lookup_base", "table", True, None) is True
    # A model whose name an extension also uses is still compared.
    assert include_object(_Table(), "addr", "table", True, _Table()) is True
    assert include_object(_Table(), "networks", "table", True, None) is True


def test_extension_owned_tables_against_a_real_database():
    """The pg_depend query names PostGIS's tables and none of Ripple's.
    Skipped without RIPPLE_TEST_DATABASE_URL."""
    import os

    import pytest
    from sqlalchemy import create_engine, text
    from sqlalchemy.pool import NullPool

    url = os.environ.get("RIPPLE_TEST_DATABASE_URL")
    if not url:
        pytest.skip("RIPPLE_TEST_DATABASE_URL is not set")
    _, namespace = _alembic_env_namespace()
    engine = create_engine(url, poolclass=NullPool)
    try:
        owned = namespace["extension_owned_tables"](engine)
        with engine.connect() as connection:
            tiger_on_path = connection.execute(
                text("SELECT to_regclass('zip_lookup_base') IS NOT NULL")
            ).scalar_one()
    finally:
        engine.dispose()

    assert "spatial_ref_sys" in owned
    assert owned.isdisjoint({"networks", "nodes", "infra_edges", "scenarios", "simulation_results"})
    if tiger_on_path:
        assert "zip_lookup_base" in owned


def test_alembic_check_reports_no_drift_against_a_real_database():
    """Runs `alembic check` against a migrated, disposable database (the CI
    integration job sets RIPPLE_TEST_DATABASE_URL). Skipped otherwise."""
    import os
    import subprocess
    import sys

    import pytest

    url = os.environ.get("RIPPLE_TEST_DATABASE_URL")
    if not url:
        pytest.skip("RIPPLE_TEST_DATABASE_URL is not set")
    env = {**os.environ, "DATABASE_URL": url}
    result = subprocess.run(
        [sys.executable, "-m", "alembic", "check"],
        cwd=BACKEND_DIR,
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "No new upgrade operations detected" in result.stdout + result.stderr
