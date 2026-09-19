from __future__ import annotations

import asyncio
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from branespace.app.services.agents.composition_presets import (
    AgentRunCompositionPresetCommandError,
    AgentRunCompositionPresetCommandOutcomeUnknown,
    AgentRunCompositionPresetQueryError,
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
    SequentialAgentRunCompositionPresetCommandError,
    SequentialAgentRunCompositionPresetCommandOutcomeUnknown,
    SequentialAgentRunCompositionPresetQueryError,
    SequentialAgentRunCompositionPresetQueryNotFound,
    create_sequential_agent_run_composition_preset_v5,
    get_sequential_agent_run_composition_preset,
    list_sequential_agent_run_composition_presets,
    replace_sequential_agent_run_composition_preset_family_v5,
    replace_sequential_agent_run_composition_preset_v5,
    set_default_sequential_agent_run_composition_preset,
)
from branespace.app.services.extensions.management.lifecycle import (
    PluginActivationCommandError,
    PluginInstallError,
    PluginLifecycleChangeError,
    PluginLifecycleExpectedIdentity,
    activate_plugin,
    disable_plugin,
    enable_plugin,
    install_plugin,
    list_plugins,
)
from branespace.app.services.extensions.management.settings import (
    PluginSettingsCommandError,
    PluginSettingsNotFoundError,
    PluginSettingsQueryError,
    get_plugin_settings,
    replace_plugin_settings,
)
from branespace.app.services.extensions.management.settings.commands import (
    PluginSettingsContractResolutionError,
)
from branespace.app.services.extensions.runtime.mounted.mount import (
    MountedPluginRuntime,
    mount_plugin_runtime,
)
from branespace.app.services.extensions.runtime.mounted.onboarding_expansion import (
    ONBOARDING_RUNTIME_PLUGIN_IDS,
    OnboardingRuntimeExpansionError,
    expand_mounted_onboarding_runtime,
    load_ephemeral_onboarding_runtime,
)
from branespace.app.services.governance.connections import (
    ConnectionCommandError,
    ConnectionQueryError,
    onboard_connection,
    resolve_global_default_connection,
)
from branespace.app.services.governance.connections.lifecycle.contract_resolution import (
    ConnectionContractResolutionError,
    validate_connection_settings_non_secret_metadata,
)
from branespace.app.services.governance.secrets import SecretCommandError
from branespace.app.services.models.embedding_presets import (
    ModelEmbeddingTargetPresetCommandError,
    ModelEmbeddingTargetPresetCommandOutcomeUnknown,
    ModelEmbeddingTargetPresetQueryError,
    create_model_embedding_target_preset,
    list_model_embedding_target_presets,
    set_default_model_embedding_target_preset,
)
from branespace.kernel.domain.agents.presets.composition_presets import (
    AgentRunCompositionPresetDocument,
    AgentRunCompositionPresetValidationError,
)
from branespace.kernel.domain.agents.presets.sequential_composition_presets import (
    SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_FAMILY_V4,
    SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_FAMILY_V5,
)
from branespace.kernel.domain.computer.resources.resource_selections import (
    ComputerSelectionId,
)
from branespace.kernel.domain.governance.commands import (
    LOCAL_CLI_COMMAND_ORIGIN,
    LOCAL_HTTP_COMMAND_ORIGIN,
    CommandDescriptor,
    CommandRequest,
    CommandValidationError,
)
from branespace.kernel.domain.models.embedding_presets import (
    ModelEmbeddingTargetPresetDocument,
    ModelEmbeddingTargetPresetValidationError,
)
from branespace.kernel.services.commands import CommandPolicy, CommandPolicyDenied

from .agent_tool_selection import (
    StandardAgentToolSelectionAmbiguous,
    resolve_standard_agent_tool_selections,
)
from .dtos import (
    OnboardingApplyResult,
    OnboardingConnectionPlanResult,
    OnboardingEmbeddingPresetPlanResult,
    OnboardingInferencePresetPlanResult,
    OnboardingPlanResult,
    OnboardingProviderPreparationResult,
)
from .provider_catalog import (
    AGENT_PLUGIN_ID,
    AGENT_PROVIDER_ID,
    DEFAULT_MEMORY_SCOPE_ID,
    LOCAL_MEMORY_OBSERVE_PROVIDER_ID,
    LOCAL_MEMORY_PLUGIN_ID,
    LOCAL_MEMORY_RECALL_PROVIDER_ID,
    LOCAL_RELEVANCE_PLUGIN_ID,
    ONBOARDING_ACTIVATION_ONLY_PLUGIN_IDS,
    ONBOARDING_FOUNDATIONS,
    ONBOARDING_SOURCE_ONLY_PLUGIN_IDS,
    SEQUENTIAL_AGENT_PROVIDER_ID,
    OnboardingProviderDefinition,
    onboarding_provider_definition,
)
from .standard_memory_settings import (
    build_standard_memory_settings,
    inspect_standard_memory_settings_currentness,
)
from .standard_sequential_preset_identity import standard_sequential_preset_id

APPLY_ONBOARDING_COMMAND = "kernel.onboarding.apply"
PREPARE_ONBOARDING_PROVIDER_COMMAND = "kernel.onboarding.provider.prepare"
ONBOARDING_COMMAND_POLICY = CommandPolicy(
    descriptors=(
        CommandDescriptor(
            name=APPLY_ONBOARDING_COMMAND,
            allowed_origins=(LOCAL_CLI_COMMAND_ORIGIN, LOCAL_HTTP_COMMAND_ORIGIN),
        ),
        CommandDescriptor(
            name=PREPARE_ONBOARDING_PROVIDER_COMMAND,
            allowed_origins=(LOCAL_CLI_COMMAND_ORIGIN, LOCAL_HTTP_COMMAND_ORIGIN),
        ),
    )
)
ONBOARDING_ACTOR_ID = "local.node.operator"


class OnboardingCommandError(RuntimeError):
    def __init__(
        self,
        message: str,
        *,
        completed_steps: Iterable[str] = (),
        failure_code: str = "onboarding_rejected",
    ) -> None:
        super().__init__(message)
        self.completed_steps = tuple(completed_steps)
        self.failure_code = failure_code


class OnboardingCommandOutcomeUnknown(OnboardingCommandError):
    pass


@dataclass(frozen=True, slots=True)
class _PreparedConnection:
    plan: OnboardingConnectionPlanResult
    secret_values: dict[str, str]


@dataclass(frozen=True, slots=True)
class _PreparedOnboarding:
    plan: OnboardingPlanResult
    connections: tuple[_PreparedConnection, ...]


def compile_onboarding_plan(
    *,
    inference_provider_key: str,
    inference_model_id: str,
    inference_settings: Mapping[str, Any],
    inference_secret_values: Mapping[str, str],
    embedding_provider_key: str,
    embedding_model_id: str,
    embedding_settings: Mapping[str, Any],
    embedding_secret_values: Mapping[str, str],
) -> OnboardingPlanResult:
    return _prepare_onboarding(
        inference_provider_key=inference_provider_key,
        inference_model_id=inference_model_id,
        inference_settings=inference_settings,
        inference_secret_values=inference_secret_values,
        embedding_provider_key=embedding_provider_key,
        embedding_model_id=embedding_model_id,
        embedding_settings=embedding_settings,
        embedding_secret_values=embedding_secret_values,
    ).plan


def apply_onboarding(
    *,
    home: Path | None,
    plugin_source_roots: Iterable[Path],
    inference_provider_key: str,
    inference_model_id: str,
    inference_settings: Mapping[str, Any],
    inference_secret_values: Mapping[str, str],
    embedding_provider_key: str,
    embedding_model_id: str,
    embedding_settings: Mapping[str, Any],
    embedding_secret_values: Mapping[str, str],
    command_origin: str | None,
    actor_id: str | None = ONBOARDING_ACTOR_ID,
    mounted_runtime: MountedPluginRuntime | None = None,
    expand_runtime_generation: bool = False,
) -> OnboardingApplyResult:
    _require_onboarding_command(
        command_name=APPLY_ONBOARDING_COMMAND,
        command_origin=command_origin,
        actor_id=actor_id,
    )
    roots = tuple(Path(root) for root in plugin_source_roots)
    prepared = _prepare_onboarding(
        inference_provider_key=inference_provider_key,
        inference_model_id=inference_model_id,
        inference_settings=inference_settings,
        inference_secret_values=inference_secret_values,
        embedding_provider_key=embedding_provider_key,
        embedding_model_id=embedding_model_id,
        embedding_settings=embedding_settings,
        embedding_secret_values=embedding_secret_values,
    )
    _preflight_apply(home=home, roots=roots, prepared=prepared)
    completed: list[str] = []
    restart_required = False
    try:
        for plugin_id in prepared.plan.required_plugin_ids:
            if plugin_id not in ONBOARDING_SOURCE_ONLY_PLUGIN_IDS:
                continue
            lifecycle_disabled = _reconcile_source_only_plugin(
                home=home,
                roots=roots,
                plugin_id=plugin_id,
                command_origin=command_origin,
                actor_id=actor_id,
            )
            if lifecycle_disabled:
                completed.append(f"plugin:{plugin_id}:disabled")
            completed.append(f"source:{plugin_id}")

        runtime_plugin_ids = tuple(
            plugin_id
            for plugin_id in prepared.plan.required_plugin_ids
            if plugin_id not in ONBOARDING_SOURCE_ONLY_PLUGIN_IDS
        )
        expandable_plugin_ids = tuple(
            plugin_id
            for plugin_id in runtime_plugin_ids
            if plugin_id in ONBOARDING_RUNTIME_PLUGIN_IDS
        )
        for plugin_id in runtime_plugin_ids:
            changed = _ensure_plugin_enabled(
                home=home,
                roots=roots,
                plugin_id=plugin_id,
                command_origin=command_origin,
                actor_id=actor_id,
            )
            completed.append(f"plugin:{plugin_id}:enabled")
            restart_required = restart_required or changed

        for plugin_id in runtime_plugin_ids:
            changed = _ensure_plugin_activated(
                home=home,
                roots=roots,
                plugin_id=plugin_id,
                command_origin=command_origin,
                actor_id=actor_id,
            )
            completed.append(f"plugin:{plugin_id}:activated")
            restart_required = restart_required or changed

        runtime_loaded_plugin_ids = _mounted_runtime_loaded_plugin_ids(mounted_runtime)
        ephemeral_runtime: MountedPluginRuntime | None = None
        ephemeral_runtime_loading_result = None
        if (mounted_runtime is not None or expand_runtime_generation) and expandable_plugin_ids:
            expansion = (
                expand_mounted_onboarding_runtime(
                    home=home,
                    plugin_source_roots=roots,
                    mounted_runtime=mounted_runtime,
                    required_plugin_ids=expandable_plugin_ids,
                )
                if mounted_runtime is not None
                else load_ephemeral_onboarding_runtime(
                    home=home,
                    plugin_source_roots=roots,
                    required_plugin_ids=expandable_plugin_ids,
                )
            )
            completed.extend(
                f"runtime:{plugin_id}:loaded" for plugin_id in expansion.expanded_plugin_ids
            )
            if mounted_runtime is not None:
                runtime_loaded_plugin_ids = _mounted_runtime_loaded_plugin_ids(mounted_runtime)
            else:
                runtime_loaded_plugin_ids = expansion.loaded_plugin_ids
                ephemeral_runtime_loading_result = expansion.loading_result
        runtime_missing = any(
            plugin_id not in runtime_loaded_plugin_ids
            for plugin_id in runtime_plugin_ids
            if plugin_id not in ONBOARDING_ACTIVATION_ONLY_PLUGIN_IDS
        )
        restart_required = (
            runtime_missing if mounted_runtime is not None else restart_required or runtime_missing
        )

        for connection in prepared.connections:
            if _should_reuse_default(home=home, roots=roots, connection=connection):
                completed.append(f"connection:{connection.plan.connection_type_id}:reused")
                continue
            result = onboard_connection(
                home=home,
                plugin_source_roots=roots,
                connection_type_id=connection.plan.connection_type_id,
                display_name=connection.plan.display_name,
                settings=connection.plan.settings,
                secret_values=connection.secret_values,
                explicit_secret_refs={},
                set_default=True,
                command_origin=command_origin,
                actor_id=actor_id,
            )
            completed.append(f"connection:{result.connection_id}")

        inference_preset_id = _ensure_inference_preset(
            home=home,
            plan=prepared.plan.inference_preset,
            command_origin=command_origin,
            actor_id=actor_id,
        )
        completed.append(f"inference_preset:{inference_preset_id}")
        embedding_preset_id = _ensure_embedding_preset(
            home=home,
            plan=prepared.plan.embedding_preset,
            command_origin=command_origin,
            actor_id=actor_id,
        )
        completed.append(f"embedding_preset:{embedding_preset_id}")
        if mounted_runtime is None and ephemeral_runtime_loading_result is not None:
            ephemeral_runtime = mount_plugin_runtime(
                home=home,
                loading_result=ephemeral_runtime_loading_result,
                source_roots=roots,
            )
        composition_runtime = mounted_runtime or ephemeral_runtime
        try:
            if composition_runtime is not None and all(
                plugin_id in runtime_loaded_plugin_ids
                for plugin_id in runtime_plugin_ids
                if plugin_id not in ONBOARDING_ACTIVATION_ONLY_PLUGIN_IDS
            ):
                memory_settings_revision = _ensure_standard_memory_settings(
                    home=home,
                    roots=roots,
                    plan=prepared.plan,
                    command_origin=command_origin,
                    actor_id=actor_id,
                    mounted_runtime=composition_runtime,
                )
                completed.append(f"memory_settings:{memory_settings_revision}")
                _ensure_relevance_settings(
                    home=home,
                    roots=roots,
                    plan=prepared.plan,
                    command_origin=command_origin,
                    actor_id=actor_id,
                    mounted_runtime=composition_runtime,
                )
                sequential_preset_id = _ensure_standard_sequential_preset(
                    home=home,
                    roots=roots,
                    plan=prepared.plan,
                    inference_preset_id=inference_preset_id,
                    command_origin=command_origin,
                    actor_id=actor_id,
                    mounted_runtime=composition_runtime,
                )
                completed.append(f"sequential_preset:{sequential_preset_id}")
        finally:
            if ephemeral_runtime is not None:
                asyncio.run(ephemeral_runtime.stop())
    except (
        AgentRunCompositionPresetCommandOutcomeUnknown,
        ModelEmbeddingTargetPresetCommandOutcomeUnknown,
        SequentialAgentRunCompositionPresetCommandOutcomeUnknown,
    ) as exc:
        raise OnboardingCommandOutcomeUnknown(
            "onboarding outcome is unknown; refetch authoritative state before another command.",
            completed_steps=completed,
            failure_code="outcome_unknown",
        ) from exc
    except OnboardingCommandError as exc:
        raise OnboardingCommandError(
            str(exc),
            completed_steps=(*completed, *exc.completed_steps),
            failure_code=exc.failure_code,
        ) from exc
    except (
        AgentRunCompositionPresetCommandError,
        AgentRunCompositionPresetQueryError,
        ConnectionCommandError,
        ConnectionContractResolutionError,
        ConnectionQueryError,
        ModelEmbeddingTargetPresetCommandError,
        ModelEmbeddingTargetPresetQueryError,
        PluginActivationCommandError,
        PluginInstallError,
        PluginLifecycleChangeError,
        PluginSettingsCommandError,
        PluginSettingsContractResolutionError,
        PluginSettingsQueryError,
        SecretCommandError,
        OnboardingRuntimeExpansionError,
        SequentialAgentRunCompositionPresetCommandError,
        SequentialAgentRunCompositionPresetQueryError,
    ) as exc:
        raise OnboardingCommandError(
            str(exc),
            completed_steps=completed,
            failure_code=(
                "runtime_expansion_unavailable"
                if isinstance(exc, OnboardingRuntimeExpansionError)
                else "onboarding_rejected"
            ),
        ) from exc
    return OnboardingApplyResult(
        schema_version=1,
        state="configured",
        completed_steps=tuple(completed),
        inference_preset_id=inference_preset_id,
        embedding_preset_id=embedding_preset_id,
        restart_required=restart_required,
    )


def prepare_onboarding_provider(
    *,
    home: Path | None,
    plugin_source_roots: Iterable[Path],
    provider_key: str,
    settings: Mapping[str, Any],
    secret_values: Mapping[str, str],
    runtime_loaded_plugin_ids: Iterable[str] = (),
    command_origin: str | None,
    actor_id: str | None = ONBOARDING_ACTOR_ID,
    mounted_runtime: MountedPluginRuntime | None = None,
    expand_runtime_generation: bool = False,
) -> OnboardingProviderPreparationResult:
    """Prepare one provider and expand the admitted host runtime when supplied."""

    _require_onboarding_command(
        command_name=PREPARE_ONBOARDING_PROVIDER_COMMAND,
        command_origin=command_origin,
        actor_id=actor_id,
    )
    roots = tuple(Path(root) for root in plugin_source_roots)
    try:
        provider = onboarding_provider_definition(provider_key)
        if provider.support_state != "supported":
            raise ValueError(f"{provider.label} has no shipped provider runtime.")
        validated_settings = dict(validate_connection_settings_non_secret_metadata(settings))
        validated_secrets = _secret_values(secret_values)
        connection = _connection_plans(((provider, validated_settings, validated_secrets),))[0]
        _preflight_provider_preparation(
            home=home,
            roots=roots,
            provider=provider,
            connection=connection,
        )
    except (
        ConnectionContractResolutionError,
        ConnectionQueryError,
        ValueError,
    ) as exc:
        raise OnboardingCommandError(str(exc)) from None

    completed: list[str] = []
    restart_required = provider.plugin_id not in frozenset(runtime_loaded_plugin_ids)
    try:
        changed = _ensure_plugin_enabled(
            home=home,
            roots=roots,
            plugin_id=provider.plugin_id,
            command_origin=command_origin,
            actor_id=actor_id,
        )
        completed.append(f"plugin:{provider.plugin_id}:enabled")
        restart_required = restart_required or changed

        changed = _ensure_plugin_activated(
            home=home,
            roots=roots,
            plugin_id=provider.plugin_id,
            command_origin=command_origin,
            actor_id=actor_id,
        )
        completed.append(f"plugin:{provider.plugin_id}:activated")
        restart_required = restart_required or changed

        if mounted_runtime is not None or expand_runtime_generation:
            expansion = (
                expand_mounted_onboarding_runtime(
                    home=home,
                    plugin_source_roots=roots,
                    mounted_runtime=mounted_runtime,
                    required_plugin_ids=(provider.plugin_id,),
                )
                if mounted_runtime is not None
                else load_ephemeral_onboarding_runtime(
                    home=home,
                    plugin_source_roots=roots,
                    required_plugin_ids=(provider.plugin_id,),
                )
            )
            completed.extend(
                f"runtime:{plugin_id}:loaded" for plugin_id in expansion.expanded_plugin_ids
            )
            restart_required = False

        if _should_reuse_default(home=home, roots=roots, connection=connection):
            completed.append(f"connection:{connection.plan.connection_type_id}:reused")
        else:
            result = onboard_connection(
                home=home,
                plugin_source_roots=roots,
                connection_type_id=connection.plan.connection_type_id,
                display_name=connection.plan.display_name,
                settings=connection.plan.settings,
                secret_values=connection.secret_values,
                explicit_secret_refs={},
                set_default=True,
                command_origin=command_origin,
                actor_id=actor_id,
            )
            completed.append(f"connection:{result.connection_id}")
    except OnboardingCommandError as exc:
        raise OnboardingCommandError(
            str(exc),
            completed_steps=(*completed, *exc.completed_steps),
            failure_code=exc.failure_code,
        ) from exc
    except (
        ConnectionCommandError,
        ConnectionContractResolutionError,
        ConnectionQueryError,
        PluginActivationCommandError,
        PluginInstallError,
        PluginLifecycleChangeError,
        SecretCommandError,
        OnboardingRuntimeExpansionError,
    ) as exc:
        raise OnboardingCommandError(
            str(exc),
            completed_steps=completed,
            failure_code=(
                "runtime_expansion_unavailable"
                if isinstance(exc, OnboardingRuntimeExpansionError)
                else "onboarding_rejected"
            ),
        ) from exc

    return OnboardingProviderPreparationResult(
        schema_version=1,
        state="prepared",
        provider_key=provider.provider_key,
        completed_steps=tuple(completed),
        restart_required=restart_required,
    )


def _prepare_onboarding(
    *,
    inference_provider_key: str,
    inference_model_id: str,
    inference_settings: Mapping[str, Any],
    inference_secret_values: Mapping[str, str],
    embedding_provider_key: str,
    embedding_model_id: str,
    embedding_settings: Mapping[str, Any],
    embedding_secret_values: Mapping[str, str],
) -> _PreparedOnboarding:
    try:
        inference = onboarding_provider_definition(inference_provider_key)
        embedding = onboarding_provider_definition(embedding_provider_key)
        _require_role_support(inference, role="inference")
        _require_role_support(embedding, role="embedding")
        inference_settings = dict(
            validate_connection_settings_non_secret_metadata(inference_settings)
        )
        embedding_settings = dict(
            validate_connection_settings_non_secret_metadata(embedding_settings)
        )
        inference_secrets = _secret_values(inference_secret_values)
        embedding_secrets = _secret_values(embedding_secret_values)
        inference_document = AgentRunCompositionPresetDocument(
            display_name=f"{inference.label} inference — {inference_model_id}",
            agent_provider_id=AGENT_PROVIDER_ID,
            agent_provider_plugin_id=AGENT_PLUGIN_ID,
            model_provider_id=_required_provider_id(
                inference.model_provider_id,
                role="inference",
            ),
            model_provider_plugin_id=inference.plugin_id,
            model_id=inference_model_id,
        )
        embedding_document = ModelEmbeddingTargetPresetDocument(
            display_name=f"{embedding.label} embeddings — {embedding_model_id}",
            embedding_provider_id=_required_provider_id(
                embedding.embedding_provider_id,
                role="embedding",
            ),
            embedding_provider_plugin_id=embedding.plugin_id,
            embedding_model_id=embedding_model_id,
        )
        connections = _connection_plans(
            (
                (inference, inference_settings, inference_secrets),
                (embedding, embedding_settings, embedding_secrets),
            )
        )
    except (
        AgentRunCompositionPresetValidationError,
        ConnectionContractResolutionError,
        ModelEmbeddingTargetPresetValidationError,
        ValueError,
    ) as exc:
        raise OnboardingCommandError(str(exc)) from None

    required_plugin_ids = tuple(
        dict.fromkeys(
            (
                *(foundation.plugin_id for foundation in ONBOARDING_FOUNDATIONS),
                inference.plugin_id,
                embedding.plugin_id,
            )
        )
    )
    plan = OnboardingPlanResult(
        schema_version=1,
        required_plugin_ids=required_plugin_ids,
        connections=tuple(connection.plan for connection in connections),
        inference_preset=OnboardingInferencePresetPlanResult(
            display_name=inference_document.display_name,
            agent_provider_id=inference_document.agent_provider_id,
            agent_provider_plugin_id=inference_document.agent_provider_plugin_id,
            model_provider_id=inference_document.model_provider_id,
            model_provider_plugin_id=inference_document.model_provider_plugin_id,
            model_id=inference_document.model_id,
        ),
        embedding_preset=OnboardingEmbeddingPresetPlanResult(
            display_name=embedding_document.display_name,
            embedding_provider_id=embedding_document.embedding_provider_id,
            embedding_provider_plugin_id=(embedding_document.embedding_provider_plugin_id),
            embedding_model_id=embedding_document.embedding_model_id,
        ),
    )
    return _PreparedOnboarding(plan=plan, connections=connections)


def _mounted_runtime_loaded_plugin_ids(
    mounted_runtime: MountedPluginRuntime | None,
) -> frozenset[str]:
    if mounted_runtime is None:
        return frozenset()
    loading_result = getattr(mounted_runtime, "loading_result", None)
    plugin_results = getattr(loading_result, "plugin_results", ())
    return frozenset(
        result.plugin_id
        for result in plugin_results
        if getattr(getattr(result, "state", None), "value", None) == "loaded"
    )


def _connection_plans(
    selections: tuple[
        tuple[OnboardingProviderDefinition, dict[str, Any], dict[str, str]],
        ...,
    ],
) -> tuple[_PreparedConnection, ...]:
    merged: dict[
        str, tuple[list[OnboardingProviderDefinition], dict[str, Any], dict[str, str]]
    ] = {}
    for provider, settings, secrets in selections:
        existing = merged.get(provider.connection_type_id)
        if existing is None:
            merged[provider.connection_type_id] = ([provider], settings.copy(), secrets.copy())
            continue
        providers, merged_settings, merged_secrets = existing
        _merge_without_conflict(merged_settings, settings, field_name="connection setting")
        _merge_without_conflict(merged_secrets, secrets, field_name="connection secret")
        if all(existing.provider_key != provider.provider_key for existing in providers):
            providers.append(provider)

    prepared: list[_PreparedConnection] = []
    for connection_type_id, (providers, settings, secrets) in merged.items():
        required_secret_names = tuple(
            dict.fromkeys(name for provider in providers for name in provider.required_secret_names)
        )
        prepared.append(
            _PreparedConnection(
                plan=OnboardingConnectionPlanResult(
                    connection_type_id=connection_type_id,
                    provider_keys=tuple(provider.provider_key for provider in providers),
                    display_name=" + ".join(provider.label for provider in providers)
                    + " (onboarding)",
                    settings=settings,
                    required_secret_names=required_secret_names,
                    provided_secret_names=tuple(sorted(secrets)),
                    existing_default_may_be_reused=not settings and not secrets,
                ),
                secret_values=secrets,
            )
        )
    return tuple(prepared)


def _preflight_apply(
    *,
    home: Path | None,
    roots: tuple[Path, ...],
    prepared: _PreparedOnboarding,
) -> None:
    _require_plugin_sources(
        home=home,
        roots=roots,
        plugin_ids=prepared.plan.required_plugin_ids,
    )
    for connection in prepared.connections:
        _preflight_connection(home=home, roots=roots, connection=connection)


def _preflight_provider_preparation(
    *,
    home: Path | None,
    roots: tuple[Path, ...],
    provider: OnboardingProviderDefinition,
    connection: _PreparedConnection,
) -> None:
    _require_plugin_sources(
        home=home,
        roots=roots,
        plugin_ids=(
            *(
                foundation.plugin_id
                for foundation in ONBOARDING_FOUNDATIONS
                if foundation.plugin_id in ONBOARDING_SOURCE_ONLY_PLUGIN_IDS
            ),
            provider.plugin_id,
        ),
    )
    _preflight_connection(home=home, roots=roots, connection=connection)


def _require_plugin_sources(
    *,
    home: Path | None,
    roots: tuple[Path, ...],
    plugin_ids: Iterable[str],
) -> None:
    inventory = list_plugins(home=home, plugin_source_roots=roots)
    entries = {entry.plugin_id: entry for entry in inventory.entries}
    missing = tuple(
        plugin_id
        for plugin_id in plugin_ids
        if not (entries.get(plugin_id) and entries[plugin_id].source_discovered)
    )
    if missing:
        raise OnboardingCommandError(
            "required plugin source is unavailable: " + ", ".join(missing) + "."
        )


def _preflight_connection(
    *,
    home: Path | None,
    roots: tuple[Path, ...],
    connection: _PreparedConnection,
) -> None:
    default = resolve_global_default_connection(
        home=home,
        plugin_source_roots=roots,
        connection_type_id=connection.plan.connection_type_id,
    )
    if default.available and connection.plan.existing_default_may_be_reused:
        return
    missing_secrets = tuple(
        name
        for name in connection.plan.required_secret_names
        if name not in connection.secret_values
    )
    if missing_secrets:
        raise OnboardingCommandError(
            f"{connection.plan.connection_type_id} requires secret input: "
            + ", ".join(missing_secrets)
            + "."
        )


def _reconcile_source_only_plugin(
    *,
    home: Path | None,
    roots: tuple[Path, ...],
    plugin_id: str,
    command_origin: str | None,
    actor_id: str | None,
) -> bool:
    entry = _current_plugin(home=home, roots=roots, plugin_id=plugin_id)
    if entry.enabled is not True:
        return False
    disable_plugin(
        home=home,
        plugin_id=plugin_id,
        plugin_source_roots=roots,
        command_origin=command_origin,
        actor_id=actor_id,
        expected_identity=_expected_identity(entry),
    )
    return True


def _ensure_plugin_enabled(
    *,
    home: Path | None,
    roots: tuple[Path, ...],
    plugin_id: str,
    command_origin: str | None,
    actor_id: str | None,
) -> bool:
    entry = _current_plugin(home=home, roots=roots, plugin_id=plugin_id)
    changed = False
    installed = install_plugin(
        home=home,
        plugin_id=plugin_id,
        plugin_source_roots=roots,
        command_origin=command_origin,
        actor_id=actor_id,
        expected_identity=_expected_identity(entry),
    )
    if installed.release_replaced or not installed.already_installed:
        changed = True
    entry = _current_plugin(home=home, roots=roots, plugin_id=plugin_id)
    if entry.enabled is not True:
        enable_plugin(
            home=home,
            plugin_id=plugin_id,
            plugin_source_roots=roots,
            command_origin=command_origin,
            actor_id=actor_id,
            expected_identity=_expected_identity(entry),
        )
        changed = True
    return changed


def _ensure_plugin_activated(
    *,
    home: Path | None,
    roots: tuple[Path, ...],
    plugin_id: str,
    command_origin: str | None,
    actor_id: str | None,
) -> bool:
    entry = _current_plugin(home=home, roots=roots, plugin_id=plugin_id)
    if not entry.activated:
        result = activate_plugin(
            home=home,
            plugin_id=plugin_id,
            plugin_source_roots=roots,
            command_origin=command_origin,
            actor_id=actor_id,
            expected_identity=_expected_identity(entry),
        )
        if not result.activated:
            raise OnboardingCommandError(
                result.failure_detail or f"plugin activation failed: {plugin_id}.",
                failure_code=result.failure_code or "plugin_activation_failed",
            )
        return True
    return False


def _current_plugin(*, home: Path | None, roots: tuple[Path, ...], plugin_id: str):
    matches = tuple(
        entry
        for entry in list_plugins(home=home, plugin_source_roots=roots).entries
        if entry.plugin_id == plugin_id
    )
    if len(matches) != 1 or not matches[0].source_discovered:
        raise OnboardingCommandError(f"plugin source is unavailable: {plugin_id}.")
    return matches[0]


def _expected_identity(entry) -> PluginLifecycleExpectedIdentity:
    return PluginLifecycleExpectedIdentity(
        source_version=entry.source_version,
        source_manifest_digest=entry.source_manifest_digest,
        lifecycle_version=entry.lifecycle_version,
        lifecycle_state=entry.lifecycle_state,
    )


def _should_reuse_default(
    *,
    home: Path | None,
    roots: tuple[Path, ...],
    connection: _PreparedConnection,
) -> bool:
    if not connection.plan.existing_default_may_be_reused:
        return False
    return resolve_global_default_connection(
        home=home,
        plugin_source_roots=roots,
        connection_type_id=connection.plan.connection_type_id,
    ).available


def _ensure_inference_preset(
    *,
    home: Path | None,
    plan: OnboardingInferencePresetPlanResult,
    command_origin: str | None,
    actor_id: str | None,
) -> str:
    listing = list_agent_run_composition_presets(home=home, limit=100)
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
        ),
        None,
    )
    preset = exact
    if preset is None:
        preset = create_agent_run_composition_preset(
            home=home,
            display_name=plan.display_name,
            agent_provider_id=plan.agent_provider_id,
            agent_provider_plugin_id=plan.agent_provider_plugin_id,
            model_provider_id=plan.model_provider_id,
            model_provider_plugin_id=plan.model_provider_plugin_id,
            model_id=plan.model_id,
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
) -> str:
    listing = list_model_embedding_target_presets(home=home, limit=100)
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
            preset_id=preset.preset_id,
            expected_revision=preset.revision,
            command_origin=command_origin,
            actor_id=actor_id,
        )
    return preset.preset_id


def _ensure_relevance_settings(
    *, home, roots, plan, command_origin, actor_id, mounted_runtime
) -> None:
    # First-run composition supplies the explicitly selected embedding target.
    # Later provider settings remain an independent user choice.
    try:
        get_plugin_settings(home=home, plugin_id=LOCAL_RELEVANCE_PLUGIN_ID)
        return
    except PluginSettingsNotFoundError:
        pass
    replace_plugin_settings(
        home=home,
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
) -> str:
    desired = build_standard_memory_settings(
        inference_provider_id=plan.inference_preset.model_provider_id,
        inference_model_id=plan.inference_preset.model_id,
        embedding_provider_id=plan.embedding_preset.embedding_provider_id,
        embedding_model_id=plan.embedding_preset.embedding_model_id,
    )
    currentness = inspect_standard_memory_settings_currentness(
        home=home,
        plugin_source_roots=roots,
    )
    current = currentness.snapshot
    if currentness.state == "current" and current is not None and dict(current.settings) == desired:
        return current.revision
    return replace_plugin_settings(
        home=home,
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
    listing = list_sequential_agent_run_composition_presets(home=home, limit=1)
    created = False
    try:
        preset = get_sequential_agent_run_composition_preset(
            home=home,
            preset_id=managed_preset_id,
        )
    except SequentialAgentRunCompositionPresetQueryNotFound:
        from branespace.app.services.agents.sequential_presets.function_tools import (
            FunctionToolPresetNotFound,
            FunctionToolPresetService,
        )

        try:
            FunctionToolPresetService(home=home).get(managed_preset_id)
        except FunctionToolPresetNotFound:
            pass
        else:
            raise OnboardingCommandError(
                "This Agent profile has been customized with tools. Update it in Settings → Profiles.",
                failure_code="managed_sequential_preset_unavailable",
            ) from None
        preset = create_sequential_agent_run_composition_preset_v5(
            home=home,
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
                    home=home,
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
                preset_id=managed_preset_id,
                expected_revision=preset.revision,
                **desired,
                command_origin=command_origin,
                actor_id=actor_id,
            ).preset
    if created:
        set_default_sequential_agent_run_composition_preset(
            home=home,
            preset_id=preset.preset_id,
            expected_revision=preset.revision,
            command_origin=command_origin,
            actor_id=actor_id,
        )
    return preset.preset_id


def _resolve_managed_v4_computer_selection_from_lineage(
    *,
    home: Path | None,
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
            home=home,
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


def _require_onboarding_command(
    *,
    command_name: str,
    command_origin: str | None,
    actor_id: str | None,
) -> None:
    try:
        ONBOARDING_COMMAND_POLICY.require_allowed(
            CommandRequest(
                command_name=command_name,
                origin=command_origin,
                actor_id=actor_id,
            )
        )
    except (CommandValidationError, CommandPolicyDenied) as exc:
        raise OnboardingCommandError("onboarding command is not allowed from this origin.") from exc


def _require_role_support(
    provider: OnboardingProviderDefinition,
    *,
    role: str,
) -> None:
    if provider.support_state != "supported":
        raise ValueError(f"{provider.label} has no shipped {role} runtime.")
    if role == "inference" and provider.model_provider_id is None:
        raise ValueError(f"{provider.label} has no shipped inference runtime.")
    if role == "embedding" and provider.embedding_provider_id is None:
        raise ValueError(f"{provider.label} has no shipped embedding runtime.")


def _required_provider_id(value: str | None, *, role: str) -> str:
    if value is None:
        raise ValueError(f"selected provider has no shipped {role} runtime.")
    return value


def _secret_values(values: Mapping[str, str]) -> dict[str, str]:
    if not isinstance(values, Mapping) or len(values) > 16:
        raise ValueError("onboarding secret values must be a bounded object.")
    normalized: dict[str, str] = {}
    for name, value in values.items():
        if (
            type(name) is not str
            or not name
            or name != name.strip()
            or len(name.encode("utf-8")) > 64
        ):
            raise ValueError("onboarding secret name is invalid.")
        if (
            type(value) is not str
            or not value
            or value != value.strip()
            or len(value.encode("utf-8")) > 16_384
        ):
            raise ValueError(f"onboarding secret value is invalid: {name}.")
        normalized[name] = value
    return normalized


def _merge_without_conflict(
    target: dict[str, Any],
    source: Mapping[str, Any],
    *,
    field_name: str,
) -> None:
    for name, value in source.items():
        if name in target and target[name] != value:
            raise ValueError(f"conflicting {field_name}: {name}.")
        target[name] = value
