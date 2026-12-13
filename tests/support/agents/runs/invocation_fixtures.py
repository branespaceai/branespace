"""Fresh invocation homes with distinct direct and composed plugin setup."""

from __future__ import annotations

import tempfile
from contextlib import contextmanager
from pathlib import Path

from tests.support.plugins.lifecycle import (
    AGENT_PLUGIN_ID,
    MODEL_PLUGIN_ID,
    activate_fixture_plugins,
    grant_fixture_authority,
    initialized_home,
    install_enable_activate_plugin,
    write_fixture_plugins,
)


@contextmanager
def invocation_home(behavior: str = "success"):
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary)
        source_root = root / "plugins"
        write_fixture_plugins(source_root, behavior=behavior)
        yield initialized_home(root), source_root


@contextmanager
def direct_plugins():
    with invocation_home() as (home, source_root):
        for plugin_id in (MODEL_PLUGIN_ID, AGENT_PLUGIN_ID):
            install_enable_activate_plugin(home, plugin_id, source_root)
        yield home, source_root


@contextmanager
def authorized_caller(behavior: str = "success"):
    with invocation_home(behavior) as (home, source_root):
        activate_fixture_plugins(home, source_root)
        grant_fixture_authority(home, source_root)
        yield home, source_root
