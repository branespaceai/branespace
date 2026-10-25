"""Create or reconcile the exact managed onboarding profiles and provider settings."""

from __future__ import annotations

from pathlib import Path

from branespace.app.services.agents.composition_presets import (
    create_agent_run_composition_preset,
    list_agent_run_composition_presets,
    set_default_agent_run_composition_preset,
)
from branespace.app.services.agents.runs.sequential.inspection.option_values import (
    SequentialRunCompositionOptionsState,
    SequentialRunMemoryScopeCandidate,
)
from branespace.app.services.agents.runs.sequential.inspection.options import (
    query_sequential_run_composition_options,
)
from branespace.app.services.agents.sequential_presets import (
    SequentialAgentRunCompositionPresetQueryNotFound,
    create_sequential_agent_run_composition_preset_v5,
    get_sequential_agent_run_composition_preset,
    list_sequential_agent_run_composition_presets,
    replace_sequential_agent_run_composition_preset_family_v5,
    replace_sequential_agent_run_composition_preset_v5,
    set_default_sequential_agent_run_composition_preset,
)
from branespace.app.services.agents.sequential_presets.storage import (
    SEQUENTIAL_PRESET_STORAGE_ERRORS,
)
from branespace.app.services.extensions.management.settings import (
    PluginSettingsNotFoundError,
    get_plugin_settings,
    replace_plugin_settings,
)
from branespace.app.services.extensions.runtime.mounted.mount import (
    MountedPluginRuntime,
)
from branespace.app.services.models.embedding_presets import (
    create_model_embedding_target_preset,
    list_model_embedding_target_presets,
    set_default_model_embedding_target_preset,
)
from branespace.app.services.onboarding.command_errors import (
    OnboardingCommandError,
)
from branespace.kernel.domain.agents.presets.sequential_composition_presets import (
    SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_FAMILY_V4,
    SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_FAMILY_V5,
    SequentialAgentRunFunctionToolPresetDocument,
)
from branespace.kernel.domain.computer.resources.resource_selections import (
    ComputerSelectionId,
)

from .agent_tool_selection import (
    StandardAgentToolSelectionAmbiguous,
    resolve_standard_agent_tool_selections,
)
from .dtos import (
    OnboardingEmbeddingPresetPlanResult,
    OnboardingInferencePresetPlanResult,
    OnboardingPlanResult,
)
from .provider_catalog import (
    AGENT_PLUGIN_ID,
    COMPACTION_PLUGIN_ID,
    COMPACTION_PROVIDER_ID,
    DEFAULT_MEMORY_SCOPE_ID,
    LOCAL_MEMORY_OBSERVE_PROVIDER_ID,
    LOCAL_MEMORY_PLUGIN_ID,
    LOCAL_MEMORY_RECALL_PROVIDER_ID,
    LOCAL_RELEVANCE_PLUGIN_ID,
    SEQUENTIAL_AGENT_PROVIDER_ID,
)
from .standard_memory_settings import (
    build_standard_memory_settings,
    inspect_standard_memory_settings_currentness,
)
from .standard_sequential_preset_identity import standard_sequential_preset_id


def _ensure_inference_preset(
    *,
    home: Path | None,
    plan: OnboardingInferencePresetPlanResult,
    command_origin: str | None,
    actor_id: str | None,
    storage_provider=None,
) -> str:
    listing = list_agent_run_composition_presets(
        home=home, storage_provider=storage_provider, limit=100
    )
    exact = next(
        (
            preset
            for preset in listing.presets
            if preset.status == "active"
            and preset.agent_provider_id == plan.agent_provider_id
            and preset.agent_provider_plugin_id == plan.agent_provider_plugin_id
            and preset.model_provider_id == plan.model_provider_id
            and preset.model_provider_plugin_id == plan.model_provider_plugin_id
            and preset.model_id == plan.model_id
            and preset.compaction_provider_id == COMPACTION_PROVIDER_ID
            and preset.compaction_provider_plugin_id == COMPACTION_PLUGIN_ID
        ),
        None,
    )
    preset = exact
    if preset is None:
        preset = create_agent_run_composition_preset(
            home=home,
            storage_provider=storage_provider,
            display_name=plan.display_name,
            agent_provider_id=plan.agent_provider_id,
            agent_provider_plugin_id=plan.agent_provider_plugin_id,
            model_provider_id=plan.model_provider_id,
            model_provider_plugin_id=plan.model_provider_plugin_id,
            model_id=plan.model_id,
            compaction_provider_id=COMPACTION_PROVIDER_ID,
            compaction_provider_plugin_id=COMPACTION_PLUGIN_ID,
            command_origin=command_origin,
            actor_id=actor_id,
        ).preset
    if (
        listing.default is None
        or listing.default.preset_id != preset.preset_id
        or listing.default.preset_revision != preset.revision
    ):
        set_default_agent_run_composition_preset(
            home=home,
            storage_provider=storage_provider,
            preset_id=preset.preset_id,
            expected_revision=preset.revision,
            command_origin=command_origin,
            actor_id=actor_id,
        )
    return preset.preset_id


def _ensure_embedding_preset(
    *,
    home: Path | None,
    plan: OnboardingEmbeddingPresetPlanResult,
    command_origin: str | None,
    actor_id: str | None,
    storage_provider=None,
) -> str:
    listing = list_model_embedding_target_presets(
        home=home, storage_provider=storage_provider, limit=100
    )
    exact = next(
        (
            preset
            for preset in listing.presets
            if preset.status == "active"
            and preset.embedding_provider_id == plan.embedding_provider_id
            and preset.embedding_provider_plugin_id == plan.embedding_provider_plugin_id
            and preset.embedding_model_id == plan.embedding_model_id
        ),
        None,
    )
    preset = exact
    if preset is None:
        preset = create_model_embedding_target_preset(
            home=home,
            storage_provider=storage_provider,
            display_name=plan.display_name,
            embedding_provider_id=plan.embedding_provider_id,
            embedding_provider_plugin_id=plan.embedding_provider_plugin_id,
            embedding_model_id=plan.embedding_model_id,
            command_origin=command_origin,
            actor_id=actor_id,
        ).preset
    if listing.default is None or listing.default.preset_id != preset.preset_id:
        set_default_model_embedding_target_preset(
            home=home,
            storage_provider=storage_provider,
            preset_id=preset.preset_id,
            expected_revision=preset.revision,
            command_origin=command_origin,
            actor_id=actor_id,
        )
    return preset.preset_id


def _ensure_relevance_settings(
    *, home, roots, plan, command_origin, actor_id, mounted_runtime, storage_context
) -> None:
    # First-run composition supplies the explicitly selected embedding target.
    # Later provider settings remain an independent user choice.
    try:
        get_plugin_settings(
            home=home,
            storage_provider=storage_context.provider,
            plugin_id=LOCAL_RELEVANCE_PLUGIN_ID,
        )
        return
    except PluginSettingsNotFoundError:
        pass
    replace_plugin_settings(
        home=home,
        storage_provider=storage_context.provider,
        plugin_source_roots=roots,
        plugin_id=LOCAL_RELEVANCE_PLUGIN_ID,
        settings={
            "embedding_target": {
                "provider_id": plan.embedding_preset.embedding_provider_id,
                "model_id": plan.embedding_preset.embedding_model_id,
            }
        },
        expected_revision=None,
        command_origin=command_origin,
        actor_id=actor_id,
        runtime_snapshot=mounted_runtime.loading_result,
    )


def _ensure_standard_memory_settings(
    *,
    home: Path | None,
    roots: tuple[Path, ...],
    plan: OnboardingPlanResult,
    command_origin: str | None,
    actor_id: str | None,
    mounted_runtime: MountedPluginRuntime,
    storage_context,
) -> str:
    desired = build_standard_memory_settings(
        inference_provider_id=plan.inference_preset.model_provider_id,
        inference_model_id=plan.inference_preset.model_id,
        embedding_provider_id=plan.embedding_preset.embedding_provider_id,
        embedding_model_id=plan.embedding_preset.embedding_model_id,
    )
    currentness = inspect_standard_memory_settings_currentness(
        home=home,
        storage_provider=storage_context.provider,
        plugin_source_roots=roots,
    )
    current = currentness.snapshot
    if currentness.state == "current" and current is not None and dict(current.settings) == desired:
        return current.revision
    return replace_plugin_settings(
        home=home,
        storage_provider=storage_context.provider,
        plugin_source_roots=roots,
        plugin_id=LOCAL_MEMORY_PLUGIN_ID,
        settings=desired,
        expected_revision=None if current is None else current.revision,
        command_origin=command_origin,
        actor_id=actor_id,
        runtime_snapshot=mounted_runtime.loading_result,
    ).revision


def _ensure_standard_sequential_preset(
    *,
    home: Path | None,
    roots: tuple[Path, ...],
    plan: OnboardingPlanResult,
    inference_preset_id: str,
    command_origin: str | None,
    actor_id: str | None,
    mounted_runtime: MountedPluginRuntime,
    storage_provider,
) -> str:
    result = query_sequential_run_composition_options(
        home=home,
        plugin_source_roots=roots,
        mounted_runtime=mounted_runtime,
        agent_provider_id=SEQUENTIAL_AGENT_PROVIDER_ID,
        memory_scope_candidates=(
            SequentialRunMemoryScopeCandidate(
                memory_recall_provider_id=LOCAL_MEMORY_RECALL_PROVIDER_ID,
                memory_observe_provider_id=LOCAL_MEMORY_OBSERVE_PROVIDER_ID,
                memory_scope_id=DEFAULT_MEMORY_SCOPE_ID,
            ),
        ),
        exact_model_provider_id=plan.inference_preset.model_provider_id,
        exact_model_id=plan.inference_preset.model_id,
    )
    options = result.options
    if result.state is not SequentialRunCompositionOptionsState.READY or options is None:
        raise OnboardingCommandError(
            "standard agent runtime composition is not available.",
            failure_code="runtime_composition_unavailable",
        )
    model = next(
        (
            option
            for option in options.model_options
            if option.model_provider_id == plan.inference_preset.model_provider_id
            and option.model_id == plan.inference_preset.model_id
        ),
        None,
    )
    memory = next(
        (
            option
            for option in options.memory_bound_options
            if option.memory_plugin_id == LOCAL_MEMORY_PLUGIN_ID
            and option.memory_recall_provider_id == LOCAL_MEMORY_RECALL_PROVIDER_ID
            and option.memory_observe_provider_id == LOCAL_MEMORY_OBSERVE_PROVIDER_ID
            and option.memory_scope_id == DEFAULT_MEMORY_SCOPE_ID
        ),
        None,
    )
    computer = options.computer_options[0] if len(options.computer_options) == 1 else None
    if model is None or memory is None or computer is None:
        raise OnboardingCommandError(
            "standard agent runtime composition is not available.",
            failure_code="runtime_composition_unavailable",
        )

    tool_selections = _standard_agent_tool_selections(
        home=home,
        roots=roots,
        plan=plan,
        model_id=model.model_id,
        mounted_runtime=mounted_runtime,
    )

    managed_preset_id = standard_sequential_preset_id(inference_preset_id)
    desired = {
        "display_name": f"Agent — {model.model_id}",
        "compaction_provider_id": COMPACTION_PROVIDER_ID,
        "compaction_provider_plugin_id": COMPACTION_PLUGIN_ID,
        "agent_provider_id": SEQUENTIAL_AGENT_PROVIDER_ID,
        "agent_provider_plugin_id": AGENT_PLUGIN_ID,
        "model_provider_id": model.model_provider_id,
        "model_provider_plugin_id": plan.inference_preset.model_provider_plugin_id,
        "model_id": model.model_id,
        "memory_mode": "bound",
        "memory_plugin_id": memory.memory_plugin_id,
        "memory_recall_provider_id": memory.memory_recall_provider_id,
        "memory_observe_provider_id": memory.memory_observe_provider_id,
        "memory_scope_id": memory.memory_scope_id,
        "computer_selection_id": computer.computer_selection_id,
        **tool_selections,
    }
    listing = list_sequential_agent_run_composition_presets(
        home=home, storage_provider=storage_provider, limit=1
    )
    created = False
    try:
        preset = get_sequential_agent_run_composition_preset(
            home=home,
            storage_provider=storage_provider,
            preset_id=managed_preset_id,
        )
    except SequentialAgentRunCompositionPresetQueryNotFound:
        try:
            with storage_provider.session(readonly=True) as session, session.read_snapshot():
                existing = session.agent_profile_presets.get(managed_preset_id)
        except SEQUENTIAL_PRESET_STORAGE_ERRORS:
            raise OnboardingCommandError(
                "The managed Agent profile could not be inspected.",
                failure_code="managed_sequential_preset_unavailable",
            ) from None
        if (
            existing is not None
            and type(existing.document) is SequentialAgentRunFunctionToolPresetDocument
        ):
            raise OnboardingCommandError(
                "This Agent profile has been customized with tools. Update it in Settings → Profiles.",
                failure_code="managed_sequential_preset_unavailable",
            ) from None
        preset = create_sequential_agent_run_composition_preset_v5(
            home=home,
            storage_provider=storage_provider,
            **desired,
            command_origin=command_origin,
            actor_id=actor_id,
            preset_id_factory=lambda: managed_preset_id,
        ).preset
        created = True
    else:
        if preset.status != "active" or preset.family not in {
            SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_FAMILY_V4,
            SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_FAMILY_V5,
        }:
            raise OnboardingCommandError(
                "the managed standard sequential preset identity is unavailable.",
                failure_code="managed_sequential_preset_unavailable",
            )
        desired["display_name"] = preset.display_name
        if (
            listing.default is None
            or listing.default.preset_id != preset.preset_id
            or listing.default.preset_revision != preset.revision
        ):
            raise OnboardingCommandError(
                "the managed sequential preset is not the current default.",
                failure_code="managed_sequential_preset_unavailable",
            )
        if preset.family == SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_FAMILY_V4:
            legacy_resource_reference = preset.computer_resource_reference
            if legacy_resource_reference == computer.resource_reference:
                legacy_selection_id = computer.computer_selection_id
            else:
                legacy_selection_id = _resolve_managed_v4_computer_selection_from_lineage(
                    storage_provider=storage_provider,
                    preset_id=preset.preset_id,
                    preset_revision=preset.revision,
                    computer_resource_reference=legacy_resource_reference,
                )
            if legacy_selection_id != computer.computer_selection_id:
                raise OnboardingCommandError(
                    "the managed sequential preset computer selection is unavailable.",
                    failure_code="managed_sequential_preset_unavailable",
                )
            preset = replace_sequential_agent_run_composition_preset_family_v5(
                home=home,
                storage_provider=storage_provider,
                preset_id=managed_preset_id,
                expected_revision=preset.revision,
                display_name=preset.display_name,
                agent_provider_id=preset.agent_provider_id,
                agent_provider_plugin_id=preset.agent_provider_plugin_id,
                model_provider_id=preset.model_provider_id,
                model_provider_plugin_id=preset.model_provider_plugin_id,
                model_id=preset.model_id,
                memory_mode=preset.memory_mode,
                memory_plugin_id=preset.memory_plugin_id,
                memory_recall_provider_id=preset.memory_recall_provider_id,
                memory_observe_provider_id=preset.memory_observe_provider_id,
                memory_scope_id=preset.memory_scope_id,
                computer_selection_id=computer.computer_selection_id,
                image_generation_provider_id=preset.image_generation_provider_id,
                image_generation_provider_plugin_id=(preset.image_generation_provider_plugin_id),
                image_generation_model_id=preset.image_generation_model_id,
                web_search_provider_id=preset.web_search_provider_id,
                web_search_provider_plugin_id=preset.web_search_provider_plugin_id,
                web_search_model_id=preset.web_search_model_id,
                command_origin=command_origin,
                actor_id=actor_id,
            ).preset
        elif preset.computer_selection_id != computer.computer_selection_id.value:
            raise OnboardingCommandError(
                "the managed sequential preset computer selection is unavailable.",
                failure_code="managed_sequential_preset_unavailable",
            )
        elif any(
            getattr(preset, field_name)
            != (value.value if field_name == "computer_selection_id" else value)
            for field_name, value in desired.items()
        ):
            preset = replace_sequential_agent_run_composition_preset_v5(
                home=home,
                storage_provider=storage_provider,
                preset_id=managed_preset_id,
                expected_revision=preset.revision,
                **desired,
                command_origin=command_origin,
                actor_id=actor_id,
            ).preset
    if created:
        set_default_sequential_agent_run_composition_preset(
            home=home,
            storage_provider=storage_provider,
            preset_id=preset.preset_id,
            expected_revision=preset.revision,
            command_origin=command_origin,
            actor_id=actor_id,
        )
    return preset.preset_id


def _resolve_managed_v4_computer_selection_from_lineage(
    *,
    storage_provider,
    preset_id: str,
    preset_revision: str,
    computer_resource_reference: str,
) -> ComputerSelectionId | None:
    # Keep this import lazy: the lineage reader uses onboarding's provider
    # catalog, while onboarding's public package imports this command module.
    from branespace.app.services.agents.sequential_presets.legacy_computer_selection import (
        LegacyV4ComputerSelectionLineageUnavailable,
        resolve_legacy_v4_computer_selection_from_managed_lineage,
    )

    try:
        return resolve_legacy_v4_computer_selection_from_managed_lineage(
            storage_provider=storage_provider,
            preset_id=preset_id,
            preset_revision=preset_revision,
            computer_resource_reference=computer_resource_reference,
        )
    except LegacyV4ComputerSelectionLineageUnavailable:
        return None


def _standard_agent_tool_selections(
    *,
    home: Path | None,
    roots: tuple[Path, ...],
    plan: OnboardingPlanResult,
    model_id: str,
    mounted_runtime: MountedPluginRuntime,
) -> dict[str, str | None]:
    try:
        return resolve_standard_agent_tool_selections(
            home=home,
            plugin_source_roots=roots,
            mounted_runtime=mounted_runtime,
            model_provider_plugin_id=plan.inference_preset.model_provider_plugin_id,
            model_id=model_id,
        )
    except StandardAgentToolSelectionAmbiguous as exc:
        raise OnboardingCommandError(
            "standard agent tool composition is ambiguous.",
            failure_code="runtime_composition_unavailable",
        ) from exc
