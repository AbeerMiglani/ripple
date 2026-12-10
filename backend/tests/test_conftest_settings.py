"""Guards on the settings object the suite runs against.

conftest.py installs real ``app.config`` settings when pydantic_settings is
importable and a plain namespace of defaults when it is not. Production code
reads ``settings.x`` directly, so both must hold real values of the right type,
and the lean-environment copy of the defaults must not drift from the class.
"""

from __future__ import annotations

import pytest

from app.config import settings
from tests.conftest import LEAN_SETTINGS, LEAN_SETTINGS_DEFAULTS


def test_settings_are_real_values_not_mocks():
    assert isinstance(settings.max_cascade_waves, int)
    assert isinstance(settings.enforce_edge_semantics, bool)
    assert isinstance(settings.max_initial_failures, int)
    assert settings.topology_source in {"synthetic", "osm"}
    assert settings.environment == "test"


@pytest.mark.skipif(LEAN_SETTINGS, reason="pydantic_settings is not installed")
def test_lean_defaults_match_the_settings_class():
    from app.config import Settings

    real = Settings(_env_file=None, environment="test").model_dump()
    assert set(LEAN_SETTINGS_DEFAULTS) == set(real)
    mismatched = {
        name: (value, real[name])
        for name, value in LEAN_SETTINGS_DEFAULTS.items()
        if real[name] != value
    }
    assert not mismatched, f"lean defaults drifted from app.config.Settings: {mismatched}"


# ---------------------------------------------------------------------------
# Exported configuration does not reach the suite (regression)
# ---------------------------------------------------------------------------


def test_settings_variables_are_dropped_whatever_their_case():
    from tests.conftest import _drop_settings_environment

    environ = {
        "DATABASE_URL": "postgresql://elsewhere/db",
        "simulation_execution": "inline",
        "Neo4j_Enabled": "false",
        "KV_URL": "redis://elsewhere",
        "RIPPLE_TEST_DATABASE_URL": "postgresql://test/db",
        "PATH": "/usr/bin",
    }
    dropped = _drop_settings_environment(environ)
    assert sorted(dropped) == ["DATABASE_URL", "KV_URL", "Neo4j_Enabled", "simulation_execution"]
    assert environ == {"RIPPLE_TEST_DATABASE_URL": "postgresql://test/db", "PATH": "/usr/bin"}


@pytest.mark.skipif(LEAN_SETTINGS, reason="pydantic_settings is not installed")
def test_every_settings_alias_is_dropped():
    from pydantic import AliasChoices

    from app.config import Settings
    from tests.conftest import SETTINGS_ENV_ALIASES

    aliases: set[str] = set()
    for name, field in Settings.model_fields.items():
        alias = field.validation_alias
        choices = alias.choices if isinstance(alias, AliasChoices) else [alias] if alias else []
        aliases |= {c.lower() for c in choices if isinstance(c, str) and c.lower() != name}
    assert aliases <= set(SETTINGS_ENV_ALIASES), f"add {aliases - set(SETTINGS_ENV_ALIASES)} to SETTINGS_ENV_ALIASES"


def test_suite_ignores_the_configuration_of_a_running_stack():
    """The CI integration job exports these; the default-value tests must still pass."""
    import os
    import subprocess
    import sys
    from pathlib import Path

    backend = Path(__file__).resolve().parents[1]
    env = {
        **os.environ,
        "DATABASE_URL": "postgresql+psycopg2://ripple:other@db.invalid:5432/ripple",
        "REDIS_URL": "redis://cache.invalid:6379/0",
        "CELERY_BROKER_URL": "redis://cache.invalid:6379/0",
        "CELERY_RESULT_BACKEND": "redis://cache.invalid:6379/1",
        "SIMULATION_EXECUTION": "inline",
        "NEO4J_ENABLED": "false",
        "kv_url": "redis://cache.invalid:6379/2",
    }
    result = subprocess.run(
        [
            sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider",
            "tests/test_api_simulations_create.py",
            "tests/test_hosting.py::test_defaults_keep_the_docker_stack_behaviour",
            "tests/test_hosting.py::test_create_simulation_queues_by_default",
            "tests/test_conftest_settings.py::test_lean_defaults_match_the_settings_class",
            "tests/test_conftest_settings.py::test_settings_are_real_values_not_mocks",
        ],
        cwd=backend, env=env, capture_output=True, text=True, timeout=300,
    )
    assert result.returncode == 0, result.stdout[-3000:] + result.stderr[-2000:]
