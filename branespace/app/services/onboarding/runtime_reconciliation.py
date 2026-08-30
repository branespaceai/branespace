from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path
from typing import Literal

from branespace.app.services.agent_run_composition_presets import (
    get_agent_run_composition_preset,
    list_agent_run_composition_presets,
)
from branespace.app.services.computer_executions.queries import (
    list_mounted_computer_resources,
)
from branespace.app.services.model_embedding_target_presets import (
    ModelEmbeddingTargetPresetQueryError,
    get_model_embedding_target_preset,
    list_model_embedding_target_presets,
)
from branespace.app.services.plugin_management.settings import (
    PluginSettingsCommandError,
    PluginSettingsQueryError,
    replace_plugin_settings,
)
from branespace.app.services.plugin_management.settings.commands import (
    PluginSettingsContractResolutionError,
)
from branespace.app.services.plugin_runtime import MountedPluginRuntime
from branespace.app.services.sequential_agent_run_composition_presets import (
    get_sequential_agent_run_composition_preset,
    list_sequential_agent_run_composition_presets,
    replace_sequential_agent_run_composition_preset_family_v4,
    replace_sequential_agent_run_composition_preset_v4,
    set_default_sequential_agent_run_composition_preset,
)
from branespace.app.services.sequential_agent_run_composition_presets.commands import (
    replace_sequential_agent_run_composition_preset_family_v3,
)
from branespace.kernel.domain.agents.sequential_composition_presets import (
    SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_FAMILY_V2,
    SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_FAMILY_V3,
    SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_FAMILY_V4,
)
from branespace.kernel.domain.computer.resources.computer_resources import (
    COMPUTER_EXECUTE_CAPABILITY_NAME,
)
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.ports.secrets import SecretVault

from .agent_tool_selection import (
    StandardAgentToolSelectionAmbiguous,
    resolve_standard_agent_tool_selections,
)
from .provider_catalog import (
    AGENT_PLUGIN_ID,
    DEFAULT_MEMORY_SCOPE_ID,
    LOCAL_COMPUTER_PLUGIN_ID,
    LOCAL_COMPUTER_PROVIDER_ID,
    LOCAL_MEMORY_OBSERVE_PROVIDER_ID,
    LOCAL_MEMORY_PLUGIN_ID,
    LOCAL_MEMORY_RECALL_PROVIDER_ID,
    SEQUENTIAL_AGENT_PROVIDER_ID,
)
from .standard_memory_settings import (
    build_standard_memory_settings,
    inspect_standard_memory_settings_currentness,
)
from .standard_sequential_preset_identity import standard_sequential_preset_id

StandardSequentialPresetReconciliationState = Literal[
    "changed",
    "current",
    "not_managed",
    "blocked",
]


def reconcile_standard_sequential_preset_resource(
    *,
    home: Path | None,
    mounted_runtime: MountedPluginRuntime,
    plugin_source_roots: Iterable[Path] = (),
    vault: SecretVault | None = None,
    command_origin: str = LOCAL_CLI_COMMAND_ORIGIN,
) -> bool:
    """Reconcile only the host-owned standard default with ready providers."""

    return (
        reconcile_standard_sequential_preset_resource_state(
            home=home,
            mounted_runtime=mounted_runtime,
            plugin_source_roots=plugin_source_roots,
            vault=vault,
            command_origin=command_origin,
        )
        == "changed"
    )


def reconcile_standard_sequential_preset_resource_state(
    *,
    home: Path | None,
    mounted_runtime: MountedPluginRuntime,
    plugin_source_roots: Iterable[Path] = (),
    vault: SecretVault | None = None,
    command_origin: str = LOCAL_CLI_COMMAND_ORIGIN,
) -> StandardSequentialPresetReconciliationState:
    """Return a sanitized host outcome for managed-standard reconciliation."""

    inference_listing = list_agent_run_composition_presets(home=home, limit=1)
    sequential_listing = list_sequential_agent_run_composition_presets(
        home=home,
        limit=1,
    )
    if inference_listing.default is None or sequential_listing.default is None:
        return "not_managed"
    inference = get_agent_run_composition_preset(
        home=home,
        preset_id=inference_listing.default.preset_id,
    )
    managed_preset_id = standard_sequential_preset_id(inference.preset_id)
    if sequential_listing.default.preset_id != managed_preset_id:
        return "not_managed"
    if inference_listing.default.preset_revision != inference.revision:
        return "blocked"
    sequential = get_sequential_agent_run_composition_preset(
        home=home,
        preset_id=managed_preset_id,
    )
    if sequential_listing.default.preset_revision != sequential.revision:
        return "blocked"
    roots = tuple(Path(root) for root in plugin_source_roots)
    try:
        tool_selections = resolve_standard_agent_tool_selections(
            home=home,
            plugin_source_roots=roots,
            mounted_runtime=mounted_runtime,
            model_provider_plugin_id=inference.model_provider_plugin_id,
            model_id=inference.model_id,
            vault=vault,
        )
    except StandardAgentToolSelectionAmbiguous:
        return "blocked"
    if not _is_standard_default(
        sequential=sequential,
        inference=inference,
        tool_selections=tool_selections,
    ):
        return "blocked"

    providers = mounted_runtime.loading_result.active_capabilities.descriptors_for(
        COMPUTER_EXECUTE_CAPABILITY_NAME
    )
    if (
        len(providers) != 1
        or providers[0].provider_id != LOCAL_COMPUTER_PROVIDER_ID
        or providers[0].provider_plugin_id != LOCAL_COMPUTER_PLUGIN_ID
    ):
        return "blocked"
    resources = tuple(
        resource
        for resource in list_mounted_computer_resources(
            home=home,
            catalog=mounted_runtime.computer_resources,
        )
        if resource.execution_ready
    )
    if len(resources) != 1:
        return "blocked"
    resource_reference = resources[0].descriptor.resource_reference

    memory_state = _reconcile_standard_memory_settings(
        home=home,
        roots=roots,
        inference=inference,
        mounted_runtime=mounted_runtime,
        command_origin=command_origin,
    )
    if memory_state == "blocked":
        return "blocked"

    current = sequential
    changed = memory_state == "changed"
    while not _matches_v4_standard(
        preset=current,
        inference=inference,
        resource_reference=resource_reference,
        tool_selections=tool_selections,
    ):
        replace = {
            SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_FAMILY_V2: (
                replace_sequential_agent_run_composition_preset_family_v3
            ),
            SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_FAMILY_V3: (
                replace_sequential_agent_run_composition_preset_family_v4
            ),
            SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_FAMILY_V4: (
                replace_sequential_agent_run_composition_preset_v4
            ),
        }[current.family]
        current = replace(
            home=home,
            preset_id=current.preset_id,
            **(
                {"inference_preset_id": inference.preset_id}
                if replace
                in {
                    replace_sequential_agent_run_composition_preset_family_v3,
                    replace_sequential_agent_run_composition_preset_family_v4,
                }
                else {}
            ),
            expected_revision=current.revision,
            display_name=current.display_name,
            agent_provider_id=current.agent_provider_id,
            agent_provider_plugin_id=current.agent_provider_plugin_id,
            model_provider_id=current.model_provider_id,
            model_provider_plugin_id=current.model_provider_plugin_id,
            model_id=current.model_id,
            memory_mode=current.memory_mode,
            memory_plugin_id=current.memory_plugin_id,
            memory_recall_provider_id=current.memory_recall_provider_id,
            memory_observe_provider_id=current.memory_observe_provider_id,
            memory_scope_id=current.memory_scope_id,
            computer_resource_reference=resource_reference,
            **tool_selections,
            command_origin=command_origin,
        ).preset
        changed = True
    default = sequential_listing.default
    if default.preset_id != current.preset_id or default.preset_revision != current.revision:
        set_default_sequential_agent_run_composition_preset(
            home=home,
            preset_id=current.preset_id,
            expected_revision=current.revision,
            command_origin=command_origin,
        )
        changed = True
    return "changed" if changed else "current"


def _reconcile_standard_memory_settings(
    *,
    home: Path | None,
    roots: tuple[Path, ...],
    inference: object,
    mounted_runtime: MountedPluginRuntime,
    command_origin: str,
) -> Literal["changed", "current", "blocked"]:
    """Rebind only unchanged host-managed Memory settings to the active release."""

    try:
        embedding_listing = list_model_embedding_target_presets(home=home, limit=1)
        if embedding_listing.default is None:
            return "blocked"
        embedding = get_model_embedding_target_preset(
            home=home,
            preset_id=embedding_listing.default.preset_id,
        )
    except ModelEmbeddingTargetPresetQueryError:
        return "blocked"
    if (
        embedding_listing.default.preset_revision != embedding.revision
        or embedding.status != "active"
    ):
        return "blocked"

    desired = build_standard_memory_settings(
        inference_provider_id=inference.model_provider_id,
        inference_model_id=inference.model_id,
        embedding_provider_id=embedding.embedding_provider_id,
        embedding_model_id=embedding.embedding_model_id,
    )
    try:
        currentness = inspect_standard_memory_settings_currentness(
            home=home,
            plugin_source_roots=roots,
        )
    except PluginSettingsQueryError, PluginSettingsContractResolutionError:
        return "blocked"
    snapshot = currentness.snapshot
    if snapshot is None or dict(snapshot.settings) != desired:
        return "blocked"
    if currentness.state == "current":
        return "current"
    if currentness.state != "stale":
        return "blocked"
    try:
        replace_plugin_settings(
            home=home,
            plugin_source_roots=roots,
            plugin_id=LOCAL_MEMORY_PLUGIN_ID,
            settings=desired,
            expected_revision=snapshot.revision,
            command_origin=command_origin,
            runtime_snapshot=mounted_runtime.loading_result,
        )
    except PluginSettingsCommandError:
        return "blocked"
    return "changed"


def _is_standard_default(
    *,
    sequential: object,
    inference: object,
    tool_selections: dict[str, str | None],
) -> bool:
    common = (
        sequential.status == "active"
        and sequential.agent_provider_id == SEQUENTIAL_AGENT_PROVIDER_ID
        and sequential.agent_provider_plugin_id == AGENT_PLUGIN_ID
        and sequential.model_provider_id == inference.model_provider_id
        and sequential.model_provider_plugin_id == inference.model_provider_plugin_id
        and sequential.model_id == inference.model_id
        and sequential.memory_mode == "bound"
        and sequential.memory_plugin_id == LOCAL_MEMORY_PLUGIN_ID
        and sequential.memory_recall_provider_id == LOCAL_MEMORY_RECALL_PROVIDER_ID
        and sequential.memory_observe_provider_id == LOCAL_MEMORY_OBSERVE_PROVIDER_ID
        and sequential.memory_scope_id == DEFAULT_MEMORY_SCOPE_ID
    )
    if not common:
        return False
    if getattr(sequential, "family", None) not in {
        SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_FAMILY_V2,
        SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_FAMILY_V3,
        SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_FAMILY_V4,
    }:
        return False
    return _role_is_standard(
        preset=sequential,
        prefix="image_generation",
        tool_selections=tool_selections,
    ) and _role_is_standard(
        preset=sequential,
        prefix="web_search",
        tool_selections=tool_selections,
    )


def _matches_v4_standard(
    *,
    preset: object,
    inference: object,
    resource_reference: str,
    tool_selections: dict[str, str | None],
) -> bool:
    return (
        getattr(preset, "family", None) == SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_FAMILY_V4
        and _is_standard_default(
            sequential=preset,
            inference=inference,
            tool_selections=tool_selections,
        )
        and preset.computer_resource_reference == resource_reference
        and all(
            getattr(preset, field_name, None) == value
            for field_name, value in tool_selections.items()
        )
    )


def _role_is_standard(
    *,
    preset: object,
    prefix: str,
    tool_selections: dict[str, str | None],
) -> bool:
    values = (
        getattr(preset, f"{prefix}_provider_id", None),
        getattr(preset, f"{prefix}_provider_plugin_id", None),
        getattr(preset, f"{prefix}_model_id", None),
    )
    if values == (None, None, None):
        return True
    selected = (
        tool_selections[f"{prefix}_provider_id"],
        tool_selections[f"{prefix}_provider_plugin_id"],
        tool_selections[f"{prefix}_model_id"],
    )
    return values == selected
