from __future__ import annotations

from pathlib import Path

from tools.repository.repository_paths import REPOSITORY_ROOT as PROJECT_ROOT

CORE_PLUGIN_SOURCE_ROOT = PROJECT_ROOT / "plugins"
CONFORMANCE_PLUGIN_SOURCE_ROOT = PROJECT_ROOT / "tests" / "fixtures" / "plugin_catalog"

# Product discovery and isolated test discovery are intentionally distinct.  Test
# suites that exercise concrete providers use the checked-in conformance catalog;
# a clean Core checkout never depends on sibling plugin repositories.
PLUGIN_SOURCE_ROOTS = (
    CORE_PLUGIN_SOURCE_ROOT,
    CONFORMANCE_PLUGIN_SOURCE_ROOT,
)


def conformance_plugin_directory(directory_name: str) -> Path:
    if directory_name in {"core.connections", "integration.mcp", "provider.mcp"}:
        return CONFORMANCE_PLUGIN_SOURCE_ROOT / "connections" / directory_name
    return CONFORMANCE_PLUGIN_SOURCE_ROOT / directory_name
