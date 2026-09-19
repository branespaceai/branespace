from __future__ import annotations

import inspect
from dataclasses import dataclass
from pathlib import Path
from types import FunctionType

from branespace.app.runtime.plugins.sources import discover_source_plugins
from branespace.app.services.extensions.runtime import (
    MountedPluginRuntime,
    PluginRuntimeLoadingResult,
    PluginRuntimeLoadState,
    load_plugin_runtime_providers,
    mount_plugin_runtime,
)
from branespace.kernel.services.extensions.plugins.source_catalog import SourcePluginRecord
from tests.support.plugins.lifecycle import install_enable_activate_plugin
from tests.support.substrate.home import initialized_home
from tools.repository.repository_paths import REPOSITORY_ROOT

FIXTURE_SOURCE_ROOT = REPOSITORY_ROOT / "tests" / "fixtures" / "construction_operator_catalog"

METADATA_PLUGIN_ID = "com.example.metadata"
METADATA_PROVIDER_ID = "com.example.metadata.shared_projection"
METADATA_CONTRACT_ID = "construction.transform.asset_metadata.v1"
METADATA_CONTRACT_DIGEST = "sha256:3da6210604d28750e4cf2445412c21ffe6d136853ed5e3c135a27edb1972edec"
METADATA_REQUEST_SCHEMA_ID = "construction.transform.request.asset_metadata.v1"
METADATA_RESPONSE_SCHEMA_ID = "construction.transform.response.asset_metadata.v1"

EXTERNAL_METADATA_PLUGIN_ID = "org.example.metadata_stamp"
EXTERNAL_METADATA_PROVIDER_ID = "org.example.metadata_stamp.classification_prefix"

GEOMETRY_PLUGIN_ID = "org.example.geometry"
GEOMETRY_PROVIDER_ID = "org.example.geometry.micrometer_normalizer"
GEOMETRY_CONTRACT_ID = "construction.transform.mesh_vertices.v1"
GEOMETRY_CONTRACT_DIGEST = "sha256:efbfed2052bae400805a27693b97ed2ab9ace2e8ef499c9cdb7d04caa72038e3"
GEOMETRY_REQUEST_SCHEMA_ID = "construction.transform.request.mesh_vertices.v1"
GEOMETRY_RESPONSE_SCHEMA_ID = "construction.transform.response.mesh_vertices.v1"

FRONTEND_PLUGIN_ID = "com.example.frontend_only"
FIXTURE_PLUGIN_IDS = (
    FRONTEND_PLUGIN_ID,
    METADATA_PLUGIN_ID,
    EXTERNAL_METADATA_PLUGIN_ID,
    GEOMETRY_PLUGIN_ID,
)


@dataclass(frozen=True, slots=True)
class PluginAuthoredConstructionRuntimeFixture:
    app_home: Path
    source_root: Path
    source_records: tuple[SourcePluginRecord, ...]
    runtime_snapshot: PluginRuntimeLoadingResult
    mounted_runtime: MountedPluginRuntime


def build_plugin_authored_construction_runtime(
    root: Path,
) -> PluginAuthoredConstructionRuntimeFixture:
    app_home = initialized_home(root)
    source_root = FIXTURE_SOURCE_ROOT.resolve(strict=True)
    discovery = discover_source_plugins((source_root,))
    if discovery.errors or discovery.conflicts:
        raise AssertionError("construction operator fixture catalog must remain isolated and valid")

    for plugin_id in FIXTURE_PLUGIN_IDS:
        install_enable_activate_plugin(app_home, plugin_id, source_root)

    runtime_snapshot = load_plugin_runtime_providers(
        home=app_home,
        plugin_source_roots=(source_root,),
    )
    states = {result.plugin_id: result.state for result in runtime_snapshot.plugin_results}
    expected_states = {
        FRONTEND_PLUGIN_ID: PluginRuntimeLoadState.SKIPPED_NO_RUNTIME_ENTRYPOINT,
        METADATA_PLUGIN_ID: PluginRuntimeLoadState.LOADED,
        EXTERNAL_METADATA_PLUGIN_ID: PluginRuntimeLoadState.LOADED,
        GEOMETRY_PLUGIN_ID: PluginRuntimeLoadState.LOADED,
    }
    if states != expected_states:
        raise AssertionError(f"construction operator fixture runtime failed: {states!r}")

    mounted_runtime = mount_plugin_runtime(
        home=app_home,
        loading_result=runtime_snapshot,
        source_roots=(source_root,),
    )
    return PluginAuthoredConstructionRuntimeFixture(
        app_home=app_home,
        source_root=source_root,
        source_records=discovery.records,
        runtime_snapshot=runtime_snapshot,
        mounted_runtime=mounted_runtime,
    )


def construction_operator_call_count(
    fixture: PluginAuthoredConstructionRuntimeFixture,
    provider_id: str,
) -> int:
    matching = tuple(
        reference
        for reference in fixture.runtime_snapshot.provider_handlers
        if reference.provider_id == provider_id
    )
    if len(matching) != 1:
        raise AssertionError(f"expected one handler for {provider_id!r}")
    handler = inspect.unwrap(matching[0].handler)
    if type(handler) is not FunctionType:
        raise AssertionError("construction fixture handler must unwrap to an exact function")
    count = handler.__globals__.get("CALL_COUNT")
    if type(count) is not int:
        raise AssertionError("construction fixture handler call count is unavailable")
    return count


__all__ = (
    "EXTERNAL_METADATA_PLUGIN_ID",
    "EXTERNAL_METADATA_PROVIDER_ID",
    "FIXTURE_PLUGIN_IDS",
    "FIXTURE_SOURCE_ROOT",
    "FRONTEND_PLUGIN_ID",
    "GEOMETRY_CONTRACT_DIGEST",
    "GEOMETRY_CONTRACT_ID",
    "GEOMETRY_PLUGIN_ID",
    "GEOMETRY_PROVIDER_ID",
    "GEOMETRY_REQUEST_SCHEMA_ID",
    "GEOMETRY_RESPONSE_SCHEMA_ID",
    "METADATA_CONTRACT_DIGEST",
    "METADATA_CONTRACT_ID",
    "METADATA_PLUGIN_ID",
    "METADATA_PROVIDER_ID",
    "METADATA_REQUEST_SCHEMA_ID",
    "METADATA_RESPONSE_SCHEMA_ID",
    "PluginAuthoredConstructionRuntimeFixture",
    "build_plugin_authored_construction_runtime",
    "construction_operator_call_count",
)
