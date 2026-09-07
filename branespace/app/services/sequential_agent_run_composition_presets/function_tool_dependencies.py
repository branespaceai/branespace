"""Read-only exact MCP leaf dependents in the saved function-tool inventory.

This is an informational projection, not scope preparation, readiness, or a
grant. Other direct callers and already-running work may depend on the same
exact key. Pages advance over inspected profiles, including non-matches.
"""

from __future__ import annotations

from contextlib import closing
from dataclasses import dataclass
from pathlib import Path

from branespace.app.services.connections.remote_catalog_bindings import remote_tool_invocation_scope
from branespace.data_layer.sqlite.database.manager import connect_readonly_database, database_path
from branespace.data_layer.sqlite.sequential_agent_run_composition_presets.store import (
    SQLiteSequentialAgentRunCompositionPresetStore,
)
from branespace.data_layer.sqlite.transactions.snapshots import sqlite_read_snapshot
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.domain.governance.scoped_permissions import ScopedPermissionGrant


@dataclass(frozen=True, slots=True)
class FunctionToolLeafDependentSelection:
    binding_id: str
    public_name: str


@dataclass(frozen=True, slots=True)
class FunctionToolLeafDependentProfile:
    preset_id: str
    preset_revision: str
    display_name: str
    selections: tuple[FunctionToolLeafDependentSelection, ...]


@dataclass(frozen=True, slots=True)
class FunctionToolLeafDependents:
    grant: ScopedPermissionGrant
    profiles: tuple[FunctionToolLeafDependentProfile, ...]
    limit: int
    examined_profile_count: int
    next_after_preset_id: str | None
    coverage: str = "active_saved_function_tool_profiles"
    other_paths_may_depend: bool = True


@dataclass(frozen=True, slots=True)
class FunctionToolSavedLeafDependents:
    preset_id: str
    preset_revision: str
    preset_status: str
    tool_binding_id: str
    page: FunctionToolLeafDependents


def query_function_tool_leaf_dependents(
    *,
    home: Path,
    grant: ScopedPermissionGrant,
    limit: int = 50,
    after_preset_id: str | None = None,
) -> FunctionToolLeafDependents:
    """Match the whole captured grant key, never a public name or provider alone."""
    with (
        closing(connect_readonly_database(database_path(home))) as database,
        sqlite_read_snapshot(database),
    ):
        return read_function_tool_leaf_dependents(
            store=SQLiteSequentialAgentRunCompositionPresetStore(database),
            grant=grant,
            limit=limit,
            after_preset_id=after_preset_id,
        )


def read_function_tool_leaf_dependents(
    *,
    store: SQLiteSequentialAgentRunCompositionPresetStore,
    grant: ScopedPermissionGrant,
    limit: int = 50,
    after_preset_id: str | None = None,
) -> FunctionToolLeafDependents:
    """The caller owns the read snapshot, including any source-revision fence."""
    if (
        type(grant) is not ScopedPermissionGrant
        or grant.capability_name != "mcp.tool.invoke"
        or grant.risk_class is not RiskClass.CRITICAL
        or grant.authority_scope_schema_id != "mcp.tool.invoke.authority_scope.v1"
        or type(limit) is not int
        or not 1 <= limit <= 100
    ):
        raise ValueError("remote_leaf_dependency_query_invalid")
    records = store.list_records(
        limit=limit + 1,
        after_preset_id=after_preset_id,
        include_deleted=False,
        function_tools_only=True,
    )
    page = records[:limit]
    profiles = []
    for record in page:
        document = record.document
        if document.agent_provider_plugin_id != grant.caller_plugin_id:
            continue
        selections = []
        for binding in document.function_tool_bindings.bindings:
            if binding.payload["source_class"] != "remote_mcp":
                continue
            authority = remote_tool_invocation_scope(binding)
            if (
                authority.schema_id == grant.authority_scope_schema_id
                and authority.digest == grant.authority_scope_digest
            ):
                selections.append(
                    FunctionToolLeafDependentSelection(
                        binding.payload["binding_id"],
                        binding.payload["public_name"],
                    )
                )
        if selections:
            profiles.append(
                FunctionToolLeafDependentProfile(
                    record.preset_id,
                    record.revision,
                    document.display_name,
                    tuple(selections),
                )
            )
    return FunctionToolLeafDependents(
        grant,
        tuple(profiles),
        limit,
        len(page),
        page[-1].preset_id if len(records) > limit else None,
    )
