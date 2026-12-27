"""Fresh invocation homes with distinct direct and composed plugin setup."""

from __future__ import annotations

import tempfile
from contextlib import contextmanager
from pathlib import Path

from tests.support.capabilities.admission import activate_capability_fixtures
from tests.support.plugins.lifecycle import (
    AGENT_PLUGIN_ID,
    CALLER_PLUGIN_ID,
    MODEL_PLUGIN_ID,
    grant_fixture_authority,
    initialized_home,
    invoke_fixture,
    write_fixture_plugins,
)


def _plugin_home(root: Path, behavior: str) -> tuple[Path, Path]:
    source_root = root / "plugins"
    write_fixture_plugins(source_root, behavior=behavior)
    return initialized_home(root), source_root


@contextmanager
def invocation_home(behavior: str = "success"):
    with tempfile.TemporaryDirectory() as temporary:
        yield _plugin_home(Path(temporary), behavior)


@contextmanager
def direct_plugins(*, behavior: str = "success"):
    with invocation_home(behavior) as (home, source_root):
        activate_capability_fixtures(home, source_root, (MODEL_PLUGIN_ID, AGENT_PLUGIN_ID))
        yield home, source_root


def activate_fixture_plugins(app_home: Path, source_root: Path) -> None:
    activate_capability_fixtures(
        app_home, source_root, (MODEL_PLUGIN_ID, AGENT_PLUGIN_ID, CALLER_PLUGIN_ID)
    )


def prepare_authorized_caller(root: Path, *, behavior: str) -> tuple[Path, Path]:
    home, source_root = _plugin_home(root, behavior)
    activate_fixture_plugins(home, source_root)
    grant_fixture_authority(home, source_root)
    return home, source_root


@contextmanager
def authorized_caller(behavior: str = "success"):
    with tempfile.TemporaryDirectory() as temporary:
        yield prepare_authorized_caller(Path(temporary), behavior=behavior)


@contextmanager
def invoked_caller(*, behavior: str = "success"):
    with authorized_caller(behavior) as (home, source_root):
        result = invoke_fixture(home, source_root)
        if result.job_id is None or result.run_id is None or result.move_id is None:
            raise AssertionError(f"fixture did not create a lifecycle: {result}")
        yield home, result
