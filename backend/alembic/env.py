from logging.config import fileConfig

from sqlalchemy import engine_from_config, pool

import app.models  # noqa: F401 - register ORM metadata for Alembic
from alembic import context
from app.config import settings
from app.db.postgres import Base

config = context.config
# ConfigParser treats "%" as interpolation, and URL-encoded credentials
# (a password with "%40" in it) contain one, so it is escaped here.
config.set_main_option("sqlalchemy.url", settings.database_url.replace("%", "%%"))

if config.config_file_name is not None:
    fileConfig(config.config_file_name)

target_metadata = Base.metadata

#: Tables that PostGIS (and its optional tiger/topology extensions) create and
#: own. They are not part of the application schema, so autogenerate must not
#: compare them: without this filter `alembic check` always reported drift and
#: `alembic revision --autogenerate` emitted a drop_table for spatial_ref_sys.
#: The static lists cover offline mode; online, the database itself says which
#: tables an extension owns (extension_owned_tables).
POSTGIS_SCHEMAS = frozenset({"tiger", "tiger_data", "topology"})
POSTGIS_TABLES = frozenset(
    {
        "spatial_ref_sys",
        "geometry_columns",
        "geography_columns",
        "raster_columns",
        "raster_overviews",
        "topology",
        "layer",
    }
)

#: Tables that belong to an installed extension and resolve through the
#: search_path. postgis_tiger_geocoder and postgis_topology add their schemas
#: to the database's search_path (the postgis/postgis image installs both), so
#: autogenerate reflects their ~35 tables as if they were in the default
#: schema, with no schema name to filter on.
EXTENSION_OWNED_TABLES_SQL = """
SELECT c.relname
FROM pg_catalog.pg_class AS c
JOIN pg_catalog.pg_depend AS d
  ON d.classid = 'pg_catalog.pg_class'::regclass
 AND d.objid = c.oid
 AND d.deptype = 'e'
WHERE pg_catalog.pg_table_is_visible(c.oid)
"""


def extension_owned_tables(connectable) -> frozenset[str]:
    """Names of the visible tables that an extension owns.

    Runs on a connection of its own: a query on the migration connection
    would begin a transaction there, and Alembic would then treat it as an
    outer transaction and never commit the migration.
    """
    with connectable.connect() as connection:
        return frozenset(connection.exec_driver_sql(EXTENSION_OWNED_TABLES_SQL).scalars())


def make_include_object(extension_tables: frozenset[str] = frozenset()):
    """Build the autogenerate filter: skip what PostGIS and its extensions own."""
    skipped_tables = POSTGIS_TABLES | extension_tables

    def include_object(obj, name, type_, reflected, compare_to):
        if type_ == "table":
            if getattr(obj, "schema", None) in POSTGIS_SCHEMAS:
                return False
            if reflected and compare_to is None and name in skipped_tables:
                return False
        return True

    return include_object


def run_migrations_offline() -> None:
    context.configure(
        url=settings.database_url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        compare_type=True,
        include_object=make_include_object(),
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    connectable = engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )
    include_object = make_include_object(extension_owned_tables(connectable))
    with connectable.connect() as connection:
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            compare_type=True,
            include_object=include_object,
        )
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
