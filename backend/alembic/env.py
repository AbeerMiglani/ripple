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


def include_object(obj, name, type_, reflected, compare_to):
    """Skip database objects that PostGIS manages, keep everything else."""
    if type_ == "table":
        if getattr(obj, "schema", None) in POSTGIS_SCHEMAS:
            return False
        if reflected and compare_to is None and name in POSTGIS_TABLES:
            return False
    return True


def run_migrations_offline() -> None:
    context.configure(
        url=settings.database_url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        compare_type=True,
        include_object=include_object,
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    connectable = engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )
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
