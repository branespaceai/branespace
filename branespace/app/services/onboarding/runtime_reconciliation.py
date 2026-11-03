from __future__ import annotations

from collections.abc import Iterable
from contextlib import contextmanager
from pathlib import Path
from typing import Literal

from branespace.app.runtime.computer.platforms import (
    UnsupportedComputerHostPlatform,
    resolve_local_computer_platform,
)
from branespace.app.runtime.storage.selection import (
    close_selected_storage,
    report_storage_cleanup_failure,
)
from branespace.app.services.agents.composition_presets import (
    get_agent_run_composition_preset,
    list_agent_run_composition_presets,
)
from branespace.app.services.agents.routing.setup import initialize_router_classifiers
from branespace.app.services.agents.sequential_presets import (
    SequentialAgentRunCompositionPresetCommandError,
    SequentialAgentRunCompositionPresetQueryError,
    SequentialAgentRunCompositionPresetQueryNotFound,
    get_sequential_agent_run_composition_preset,
    list_sequential_agent_run_composition_presets,
    replace_sequential_agent_run_composition_preset_family_v5,
    replace_sequential_agent_run_composition_preset_v5,
)
from branespace.app.services.agents.sequential_presets.function_tools import (
    FunctionToolPresetNotFound,
    FunctionToolPresetService,
)
from branespace.app.services.agents.sequential_presets.legacy_computer_selection import (
    LegacyV4ComputerSelectionLineageUnavailable,
    resolve_legacy_v4_computer_selection_from_managed_lineage,
)
from branespace.app.services.agents.sequential_presets.storage import (
    SEQUENTIAL_PRESET_STORAGE_ERRORS,
    select_sequential_profile_storage,
)
from branespace.app.services.computer_executions.direct.queries import (
    ComputerExecutionQueryUnavailableError,
    durable_quarantined_computer_resource_lock_ids,
)
from branespace.app.services.extensions.management.settings import (
    PluginSettingsCommandError,
    PluginSettingsQueryError,
    replace_plugin_settings,
)
from branespace.app.services.extensions.management.settings.commands import (
    PluginSettingsContractResolutionError,
)
from branespace.app.services.extensions.runtime import MountedPluginRuntime
from branespace.app.services.extensions.runtime.computer.computer_mount_state import (
    MountedComputerResourcesUnavailable,
)
from branespace.app.services.extensions.runtime.mounted.scopes import (
    PluginRuntimeOperationScopeUnavailable,
)
from branespace.app.services.models.embedding_presets import (
    ModelEmbeddingTargetPresetQueryError,
    get_model_embedding_target_preset,
    list_model_embedding_target_presets,
)
from branespace.kernel.domain.agents.presets.sequential_composition_presets import (
    SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_FAMILY_V4,
    SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_FAMILY_V5,
)
from branespace.kernel.domain.computer.resources.computer_resources import (
    COMPUTER_EXECUTE_CAPABILITY_NAME,
)
from branespace.kernel.domain.computer.resources.resource_primitives import (
    ComputerResourceBindingValidationError,
)
from branespace.kernel.domain.computer.resources.resource_selections import (
    ComputerSelectionId,
    parse_computer_selection_id,
)
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.ports.substrate.secrets import SecretVault

from .agent_tool_selection import (
    StandardAgentToolSelectionAmbiguous,
    resolve_standard_agent_tool_selections,
)
from .provider_catalog import (
    AGENT_PLUGIN_ID,
    DEFAULT_MEMORY_SCOPE_ID,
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


@contextmanager
def _reconciliation_storage(home, storage_context):
    owned = storage_context is None
    storage = select_sequential_profile_storage(home) if owned else storage_context
    acknowledged = False

    def acknowledge():
        nonlocal acknowledged
        acknowledged = True

    try:
        yield storage, acknowledge
    except BaseException as error:
        if owned:
            close_selected_storage(storage, error=error)
        raise
    else:
        if owned:
            try:
                storage.close()
            except BaseException:
                if not acknowledged:
                    raise
                report_storage_cleanup_failure()


def reconcile_sequential_preset_computer_selections(
    *,
    home: Path | None,
    mounted_runtime: MountedPluginRuntime,
    command_origin: str = LOCAL_CLI_COMMAND_ORIGIN,
    storage_context=None,
) -> bool:
    try:
        with _reconciliation_storage(home, storage_context) as (storage, acknowledge):
            return _reconcile_sequential_preset_computer_selections(
                home=home,
                mounted_runtime=mounted_runtime,
                command_origin=command_origin,
                storage_context=storage,
                acknowledge=acknowledge,
            )
    except (
        ComputerExecutionQueryUnavailableError,
        OSError,
        ValueError,
        *SEQUENTIAL_PRESET_STORAGE_ERRORS,
    ):
        return False


def reconcile_standard_sequential_preset_resource_state(
    *,
    home: Path | None,
    mounted_runtime: MountedPluginRuntime,
    plugin_source_roots: Iterable[Path] = (),
    vault: SecretVault | None = None,
    command_origin: str = LOCAL_CLI_COMMAND_ORIGIN,
    storage_context=None,
) -> StandardSequentialPresetReconciliationState:
    with _reconciliation_storage(home, storage_context) as (storage, acknowledge):
        return _reconcile_standard_sequential_preset_resource_state(
            home=home,
            mounted_runtime=mounted_runtime,
            plugin_source_roots=plugin_source_roots,
            vault=vault,
            command_origin=command_origin,
            storage_context=storage,
            acknowledge=acknowledge,
        )


def _reconcile_sequential_preset_computer_selections(
    *,
    home: Path | None,
    mounted_runtime: MountedPluginRuntime,
    command_origin: str = LOCAL_CLI_COMMAND_ORIGIN,
    storage_context,
    acknowledge,
) -> bool:
    """Migrate each independently provable unfenced v4 profile to durable v5 intent."""

    try:
        storage = storage_context
        quarantine_ids = durable_quarantined_computer_resource_lock_ids(
            home=home, storage_provider=storage.provider
        )
    except (
        ComputerExecutionQueryUnavailableError,
        OSError,
        ValueError,
        *SEQUENTIAL_PRESET_STORAGE_ERRORS,
    ):
        return False

    changed = False
    after_preset_id: str | None = None
    while True:
        try:
            listing = list_sequential_agent_run_composition_presets(
                home=home,
                storage_provider=storage.provider,
                limit=100,
                after_preset_id=after_preset_id,
            )
        except SequentialAgentRunCompositionPresetQueryError:
            return changed
        for preset in listing.presets:
            if (
                preset.status != "active"
                or preset.family != SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_FAMILY_V4
            ):
                continue
            try:
                if _revision_in_use(
                    storage.provider,
                    preset_id=preset.preset_id,
                    preset_revision=preset.revision,
                ):
                    continue
            except (ValueError, *SEQUENTIAL_PRESET_STORAGE_ERRORS):
                continue
            selection_id = _resolve_legacy_v4_computer_selection(
                storage_provider=storage.provider,
                mounted_runtime=mounted_runtime,
                preset=preset,
                quarantine_ids=quarantine_ids,
                allow_legacy=storage._legacy_local_reads_allowed,
            )
            if selection_id is None:
                continue
            try:
                result = replace_sequential_agent_run_composition_preset_family_v5(
                    home=home,
                    storage_provider=storage.provider,
                    preset_id=preset.preset_id,
                    expected_revision=preset.revision,
                    display_name=preset.display_name,
                    agent_provider_id=preset.agent_provider_id,
                    agent_provider_plugin_id=preset.agent_provider_plugin_id,
                    model_provider_id=preset.model_provider_id,
                    model_provider_plugin_id=preset.model_provider_plugin_id,
                    model_id=preset.model_id,
                    compaction_provider_id=preset.compaction_provider_id,
                    compaction_provider_plugin_id=preset.compaction_provider_plugin_id,
                    memory_mode=preset.memory_mode,
                    memory_plugin_id=preset.memory_plugin_id,
                    memory_recall_provider_id=preset.memory_recall_provider_id,
                    memory_observe_provider_id=preset.memory_observe_provider_id,
                    memory_scope_id=preset.memory_scope_id,
                    computer_selection_id=selection_id,
                    image_generation_provider_id=preset.image_generation_provider_id,
                    image_generation_provider_plugin_id=(
                        preset.image_generation_provider_plugin_id
                    ),
                    image_generation_model_id=preset.image_generation_model_id,
                    web_search_provider_id=preset.web_search_provider_id,
                    web_search_provider_plugin_id=preset.web_search_provider_plugin_id,
                    web_search_model_id=preset.web_search_model_id,
                    command_origin=command_origin,
                )
            except SequentialAgentRunCompositionPresetCommandError:
                continue
            acknowledge()
            changed = result.changed or changed
        next_after_preset_id = listing.next_after_preset_id
        if next_after_preset_id is None:
            return changed
        after_preset_id = next_after_preset_id


def _resolve_legacy_v4_computer_selection(
    *,
    storage_provider,
    mounted_runtime: MountedPluginRuntime,
    preset: object,
    quarantine_ids: tuple[str, ...],
    allow_legacy: bool,
) -> ComputerSelectionId | None:
    resource_reference = getattr(preset, "computer_resource_reference", None)
    if type(resource_reference) is not str:
        return None
    try:
        return (
            mounted_runtime.computer_resources.resolve_current_selection_id_for_resource_reference(
                resource_reference=resource_reference,
                durable_quarantined_physical_resource_lock_ids=quarantine_ids,
            )
        )
    except (
        ComputerResourceBindingValidationError,
        MountedComputerResourcesUnavailable,
        PluginRuntimeOperationScopeUnavailable,
    ):
        pass
    if not allow_legacy:
        return None
    try:
        selection_id = resolve_legacy_v4_computer_selection_from_managed_lineage(
            storage_provider=storage_provider,
            preset_id=preset.preset_id,
            preset_revision=preset.revision,
            computer_resource_reference=resource_reference,
        )
    except LegacyV4ComputerSelectionLineageUnavailable:
        return None
    try:
        mounted_runtime.computer_resources.resolve_current_resource_reference_for_selection(
            selection_id=selection_id,
            durable_quarantined_physical_resource_lock_ids=quarantine_ids,
        )
    except (
        ComputerResourceBindingValidationError,
        MountedComputerResourcesUnavailable,
        PluginRuntimeOperationScopeUnavailable,
    ):
        return None
    return selection_id


def reconcile_standard_sequential_preset_resource(
    *,
    home: Path | None,
    mounted_runtime: MountedPluginRuntime,
    plugin_source_roots: Iterable[Path] = (),
    vault: SecretVault | None = None,
    command_origin: str = LOCAL_CLI_COMMAND_ORIGIN,
    storage_context=None,
) -> bool:
    """Reconcile only the host-owned standard default with ready providers."""

    return (
        reconcile_standard_sequential_preset_resource_state(
            home=home,
            mounted_runtime=mounted_runtime,
            plugin_source_roots=plugin_source_roots,
            vault=vault,
            command_origin=command_origin,
            storage_context=storage_context,
        )
        == "changed"
    )


def _reconcile_standard_sequential_preset_resource_state(
    *,
    home: Path | None,
    mounted_runtime: MountedPluginRuntime,
    plugin_source_roots: Iterable[Path] = (),
    vault: SecretVault | None = None,
    command_origin: str = LOCAL_CLI_COMMAND_ORIGIN,
    storage_context,
    acknowledge,
) -> StandardSequentialPresetReconciliationState:
    """Return a sanitized host outcome for managed-standard reconciliation."""

    storage = storage_context
    if not storage._legacy_local_reads_allowed:
        return "blocked"
    inference_listing = list_agent_run_composition_presets(
        home=home, storage_provider=storage.provider, limit=1
    )
    sequential_listing = list_sequential_agent_run_composition_presets(
        home=home,
        storage_provider=storage.provider,
        limit=1,
    )
    if inference_listing.default is None or sequential_listing.default is None:
        return "not_managed"
    inference = get_agent_run_composition_preset(
        home=home,
        storage_provider=storage.provider,
        preset_id=inference_listing.default.preset_id,
    )
    managed_preset_id = standard_sequential_preset_id(inference.preset_id)
    if sequential_listing.default.preset_id != managed_preset_id:
        return "not_managed"
    if inference_listing.default.preset_revision != inference.revision:
        return "blocked"
    try:
        sequential = get_sequential_agent_run_composition_preset(
            home=home,
            storage_provider=storage.provider,
            preset_id=managed_preset_id,
        )
    except SequentialAgentRunCompositionPresetQueryNotFound:
        # Adding tools is an explicit customization, including for an onboarding-created ID.
        try:
            FunctionToolPresetService(home=home, storage_provider=storage.provider).get(
                managed_preset_id
            )
        except FunctionToolPresetNotFound:
            return "blocked"
        return "not_managed"
    if sequential_listing.default.preset_revision != sequential.revision:
        return "blocked"
    if sequential.family != SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_FAMILY_V5:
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

    try:
        computer_platform = resolve_local_computer_platform()
    except UnsupportedComputerHostPlatform:
        return "blocked"
    providers = mounted_runtime.loading_result.active_capabilities.descriptors_for(
        COMPUTER_EXECUTE_CAPABILITY_NAME
    )
    if (
        len(providers) != 1
        or providers[0].provider_id != computer_platform.provider_id
        or providers[0].provider_plugin_id != computer_platform.plugin_id
    ):
        return "blocked"
    try:
        computer_selection_id = parse_computer_selection_id(sequential.computer_selection_id)
        quarantine_ids = durable_quarantined_computer_resource_lock_ids(
            home=home, storage_provider=storage.provider
        )
        mounted_runtime.computer_resources.resolve_current_resource_reference_for_selection(
            selection_id=computer_selection_id,
            durable_quarantined_physical_resource_lock_ids=quarantine_ids,
        )
    except (
        ComputerExecutionQueryUnavailableError,
        ComputerResourceBindingValidationError,
        MountedComputerResourcesUnavailable,
        PluginRuntimeOperationScopeUnavailable,
    ):
        return "blocked"

    desired_display_name = _managed_display_name(sequential, inference=inference)
    needs_preset_replace = not _matches_v5_standard(
        preset=sequential,
        inference=inference,
        display_name=desired_display_name,
        computer_selection_id=computer_selection_id,
        tool_selections=tool_selections,
    )
    if needs_preset_replace:
        try:
            revision_in_use = _revision_in_use(
                storage.provider,
                preset_id=sequential.preset_id,
                preset_revision=sequential.revision,
            )
        except (OSError, ValueError, *SEQUENTIAL_PRESET_STORAGE_ERRORS):
            return "blocked"
        if revision_in_use:
            return "blocked"

    memory_state = _reconcile_standard_memory_settings(
        home=home,
        storage_provider=storage.provider,
        roots=roots,
        inference=inference,
        mounted_runtime=mounted_runtime,
        command_origin=command_origin,
    )
    if memory_state == "blocked":
        return "blocked"

    current = sequential
    changed = memory_state == "changed"
    if changed:
        acknowledge()
    if needs_preset_replace:
        try:
            replace_sequential_agent_run_composition_preset_v5(
                home=home,
                storage_provider=storage.provider,
                preset_id=current.preset_id,
                expected_revision=current.revision,
                display_name=desired_display_name,
                agent_provider_id=current.agent_provider_id,
                agent_provider_plugin_id=current.agent_provider_plugin_id,
                model_provider_id=current.model_provider_id,
                model_provider_plugin_id=current.model_provider_plugin_id,
                model_id=current.model_id,
                compaction_provider_id=current.compaction_provider_id,
                compaction_provider_plugin_id=current.compaction_provider_plugin_id,
                memory_mode=current.memory_mode,
                memory_plugin_id=current.memory_plugin_id,
                memory_recall_provider_id=current.memory_recall_provider_id,
                memory_observe_provider_id=current.memory_observe_provider_id,
                memory_scope_id=current.memory_scope_id,
                computer_selection_id=computer_selection_id,
                **tool_selections,
                command_origin=command_origin,
            )
        except SequentialAgentRunCompositionPresetCommandError:
            return "blocked"
        acknowledge()
        changed = True
    return "changed" if changed else "current"


def _reconcile_standard_memory_settings(
    *,
    home: Path | None,
    roots: tuple[Path, ...],
    inference: object,
    mounted_runtime: MountedPluginRuntime,
    command_origin: str,
    storage_provider,
) -> Literal["changed", "current", "blocked"]:
    """Rebind only unchanged host-managed Memory settings to the active release."""

    try:
        embedding_listing = list_model_embedding_target_presets(
            home=home, limit=1, storage_provider=storage_provider
        )
        if embedding_listing.default is None:
            return "blocked"
        embedding = get_model_embedding_target_preset(
            home=home,
            storage_provider=storage_provider,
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
            storage_provider=storage_provider,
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
            storage_provider=storage_provider,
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
    if getattr(sequential, "family", None) != SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_FAMILY_V5:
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


def _matches_v5_standard(
    *,
    preset: object,
    inference: object,
    display_name: str,
    computer_selection_id: ComputerSelectionId,
    tool_selections: dict[str, str | None],
) -> bool:
    return (
        getattr(preset, "family", None) == SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_FAMILY_V5
        and _is_standard_default(
            sequential=preset,
            inference=inference,
            tool_selections=tool_selections,
        )
        and preset.display_name == display_name
        and preset.computer_selection_id == computer_selection_id.value
        and all(
            getattr(preset, field_name, None) == value
            for field_name, value in tool_selections.items()
        )
    )


def _managed_display_name(preset: object, *, inference: object) -> str:
    legacy_name = f"Standard agent — {inference.model_id}"
    if preset.display_name == legacy_name:
        return f"Agent — {inference.model_id}"
    return preset.display_name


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


def reconcile_ready_profiles(
    *, home, mounted_runtime, plugin_source_roots, reconcile_standard, storage_context
):
    """Reconcile startup-owned profiles against the now-ready runtime."""
    initialize_router_classifiers(
        home=home,
        mounted_runtime=mounted_runtime,
        plugin_source_roots=plugin_source_roots,
        storage_provider=storage_context.provider,
    )
    reconcile_sequential_preset_computer_selections(
        home=home, mounted_runtime=mounted_runtime, storage_context=storage_context
    )
    if reconcile_standard:
        reconcile_standard_sequential_preset_resource(
            home=home,
            mounted_runtime=mounted_runtime,
            plugin_source_roots=plugin_source_roots,
            storage_context=storage_context,
        )


def _revision_in_use(provider, *, preset_id, preset_revision):
    with provider.session(readonly=True) as session, session.read_snapshot():
        return session.sequential_revision_use.has_nonterminal_for_preset_revision(
            preset_id=preset_id, preset_revision=preset_revision
        )
