"""Non-authorizing ADR-123 composition-option projection.

The projection is deliberately narrower than preparation.  It reads one
already-mounted generation, validates one explicit sequential agent provider,
and returns only inert safe choices.  It never retains a runtime scope, binding,
Memory pin, provider callback, resource preparation, authority, or secret.

Memory scopes have no enumeration contract.  Callers may therefore supply a
bounded tuple of exact Recall/Observe/scope candidates.  This service validates
the candidates' current mounted provider routes and correlation, but does not
invoke the operation-preflight active-generation resolver.  Challenge
preparation independently performs that one-read preflight and all authority
checks again.  A bound-Memory option is emitted only when it is compatible with
every emitted model option, because the closed safe schema exposes no
per-combination compatibility metadata.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from branespace.app.services.agents.runs.memory_aware.outer_evidence import (
    _exact_provider,
    _prepared_outer_source,
    _require_exact_model_contract_package,
    _resolve_model_role,
)
from branespace.app.services.agents.runs.sequential.execution.host.custody import (
    _sequential_exact_host_loading_result,
)
from branespace.app.services.agents.runs.sequential.memory.preparation.outer_prebinding import (
    _resolve_sequential_agent_role,
)
from branespace.app.services.agents.runs.sequential.preparation.initial.preparation import (
    _exact_worker_facet,
)
from branespace.app.services.computer_executions.direct.queries import (
    durable_quarantined_computer_resource_lock_ids,
    list_mounted_computer_resources,
)
from branespace.app.services.extensions.runtime import (
    ActivatedPluginManifestDigest,
    MountedPluginRuntime,
    PluginRuntimeLoadingResult,
    runtime_admission_unavailable_reason,
)
from branespace.app.services.extensions.runtime.facets.requirement_normalization import (
    AgentRunSequentialWorkerRuntimeFacet,
)
from branespace.app.services.extensions.runtime.mounted.mounted_currentness import (
    _capture_published_runtime_participant,
)
from branespace.app.services.memory.operation_coordination.active_generation.binding_resolution import (
    _exact_memory_profile_pin_resolver_or_none,
)
from branespace.app.services.memory.operation_coordination.plans.models import (
    _observe_contract_identity,
    _recall_contract_identity,
)
from branespace.app.services.memory.operation_coordination.plans.runtime_evidence import (
    _compose_memory_runtime_evidence,
    _MemoryProviderRuntimeEvidence,
    _resolve_memory_provider_prebinding_runtime_evidence,
)
from branespace.app.services.memory.operation_coordination.plans.runtime_evidence import (
    _source_evidence as _memory_source_evidence,
)
from branespace.app.services.models.provider_options import (
    MODEL_PROVIDER_OPTION_AVAILABLE,
    MODEL_PROVIDER_OPTION_UNAVAILABLE,
    MODEL_PROVIDER_OPTIONS_MAX_OPTIONS,
    MODEL_PROVIDER_OPTIONS_READY,
    MODEL_PROVIDER_OPTIONS_SCHEMA_ID,
    MODEL_PROVIDER_OPTIONS_UNAVAILABLE,
    MODEL_PROVIDER_OPTIONS_UNAVAILABLE_REASON,
    ModelProviderOption,
    ModelProviderOptionsResult,
    list_model_provider_options_from_mounted_runtime,
    resolve_model_provider_option,
)
from branespace.app.services.models.provider_options.storage import (
    model_options_storage,
    published_model_currentness,
)
from branespace.bootstrap.home.paths import resolve_home
from branespace.kernel.domain.agents.sequential.computer.sequential_computer_executions import (
    sequential_run_computer_limits_from_direct,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_requirements import (
    AGENT_RUN_SEQUENTIAL_CONTRACT_STEWARD_PLUGIN_ID,
    AGENT_RUN_SEQUENTIAL_TRUSTED_HOST_EXECUTION_PROFILE,
)
from branespace.kernel.domain.computer.resources.resource_descriptors import (
    ComputerResourceInspectionRecord,
    revalidate_computer_resource_descriptor,
)
from branespace.kernel.domain.computer.resources.resource_primitives import (
    COMPUTER_RESOURCE_MAX_MOUNTED_DESCRIPTORS,
)
from branespace.kernel.domain.memory.memory_operations import (
    MEMORY_OBSERVE_CAPABILITY_NAME,
    MEMORY_RECALL_CAPABILITY_NAME,
)
from branespace.kernel.domain.models.model_inference import (
    MODEL_INFER_CAPABILITY_NAME,
    MODEL_INFER_CONTRACT_STEWARD_PLUGIN_ID,
)
from branespace.kernel.services.capabilities.registry import (
    ActiveCapabilityProviderDescriptor,
    ActiveCapabilityRegistry,
)

from .option_values import (
    SEQUENTIAL_RUN_COMPOSITION_OPTIONS_MAX_MEMORY_CANDIDATES,
    SEQUENTIAL_RUN_COMPOSITION_OPTIONS_MAX_MODEL_OPTIONS,
    SEQUENTIAL_RUN_COMPOSITION_OPTIONS_SCHEMA_ID,
    SEQUENTIAL_RUN_COMPOSITION_OPTIONS_SCHEMA_VERSION,
    SEQUENTIAL_RUN_COMPOSITION_OPTIONS_UNAVAILABLE_REASON,
    SequentialRunCompositionOptions,
    SequentialRunCompositionOptionsResult,
    SequentialRunCompositionOptionsState,
    SequentialRunComputerCompositionOption,
    SequentialRunMemoryBoundCompositionOption,
    SequentialRunMemoryScopeCandidate,
    SequentialRunModelCompositionOption,
    _canonical_uuid,
    _identifier,
    _memory_candidate_snapshot,
    _unavailable_result,
)

SEQUENTIAL_RUN_COMPOSITION_OPTIONS_MAX_MODEL_PROVIDERS = 256
_SHA256_PATTERN = re.compile(r"^sha256:[0-9a-f]{64}$", re.ASCII)


@dataclass(frozen=True, slots=True, repr=False)
class _ModelWitness:
    option: SequentialRunModelCompositionOption
    provider_plugin_id: str


def query_sequential_run_composition_options(
    *,
    home: Path | None,
    plugin_source_roots: tuple[Path, ...],
    mounted_runtime: MountedPluginRuntime,
    agent_provider_id: str,
    memory_scope_candidates: tuple[SequentialRunMemoryScopeCandidate, ...] = (),
    exact_model_provider_id: str | None = None,
    exact_model_id: str | None = None,
    exact_model_only: bool = False,
    include_model_advice: bool = False,
    storage_context=None,
) -> SequentialRunCompositionOptionsResult:
    """Return one bounded, momentary safe projection for an explicit agent.

    ``exact_model_only`` keeps saved-profile availability checks scoped to their
    bound model instead of enumerating unrelated provider catalogs.
    """

    from branespace.app.services.agents.sequential_presets.storage import (
        SequentialProfileStorage,
    )

    try:
        if storage_context is not None and type(storage_context) is not SequentialProfileStorage:
            raise ValueError(SEQUENTIAL_RUN_COMPOSITION_OPTIONS_UNAVAILABLE_REASON)
        exact_agent_provider_id = _identifier(agent_provider_id)
        exact_model = _exact_model_candidate(
            provider_id=exact_model_provider_id,
            model_id=exact_model_id,
        )
        candidates = _memory_candidate_snapshot(memory_scope_candidates)
        app_home = resolve_home(home)
        source_roots = _source_root_snapshot(plugin_source_roots)
        runtime = _exact_mounted_runtime(
            app_home=app_home,
            source_roots=source_roots,
            mounted_runtime=mounted_runtime,
        )
        storage_provider = None if storage_context is None else storage_context.provider
        agent = _agent_witness(
            app_home=app_home,
            source_roots=source_roots,
            runtime=runtime,
            mounted_runtime=mounted_runtime,
            agent_provider_id=exact_agent_provider_id,
        )
        model_witnesses = _model_witnesses(
            app_home=app_home,
            storage_provider=storage_provider,
            source_roots=source_roots,
            mounted_runtime=mounted_runtime,
            runtime=runtime,
            agent_plugin_id=agent.provider_snapshot.provider_plugin_id,
            exact_model=exact_model,
            exact_model_only=exact_model_only,
            include_model_advice=include_model_advice,
        )
        memory_options = _memory_options(
            app_home=app_home,
            source_roots=source_roots,
            runtime=runtime,
            mounted_runtime=mounted_runtime,
            agent_plugin_id=agent.provider_snapshot.provider_plugin_id,
            agent_activation=agent.activation,
            model_witnesses=model_witnesses,
            candidates=candidates,
        )
        # Model and Memory readers check their own routes. Before computer discovery,
        # pin every option we will publish and every mounted computer resolver it may call.
        participant_plugin_ids = (
            agent.provider_snapshot.provider_plugin_id,
            *(witness.provider_plugin_id for witness in model_witnesses),
            *(option.memory_plugin_id for option in memory_options),
            *(facet.provider_plugin_id for facet in runtime.computer_provider_runtime_facets),
        )
        currentness = published_model_currentness(
            app_home, source_roots, runtime, participant_plugin_ids, mounted_runtime=mounted_runtime
        )
        storage_provider, require_current = model_options_storage(
            app_home, runtime, storage_provider, revalidate=currentness
        )
        require_current()
        host_generation_id, computer_options = _computer_options(
            app_home=app_home,
            storage_provider=storage_provider,
            mounted_runtime=mounted_runtime,
        )
        options = SequentialRunCompositionOptions(
            schema_id=SEQUENTIAL_RUN_COMPOSITION_OPTIONS_SCHEMA_ID,
            schema_version=SEQUENTIAL_RUN_COMPOSITION_OPTIONS_SCHEMA_VERSION,
            execution_profile=AGENT_RUN_SEQUENTIAL_TRUSTED_HOST_EXECUTION_PROFILE,
            host_generation_id=host_generation_id,
            agent_provider_id=exact_agent_provider_id,
            model_options=tuple(witness.option for witness in model_witnesses),
            memory_disabled_available=True,
            memory_bound_options=memory_options,
            computer_options=computer_options,
        )
        require_current()
        return SequentialRunCompositionOptionsResult(
            state=SequentialRunCompositionOptionsState.READY,
            reason=None,
            options=options,
        )
    except Exception:
        return _unavailable_result()


def _exact_mounted_runtime(
    *,
    app_home: Path,
    source_roots: tuple[Path, ...],
    mounted_runtime: MountedPluginRuntime,
) -> PluginRuntimeLoadingResult:
    if type(mounted_runtime) is not MountedPluginRuntime:
        raise ValueError(SEQUENTIAL_RUN_COMPOSITION_OPTIONS_UNAVAILABLE_REASON)
    runtime = _sequential_exact_host_loading_result(
        mounted_runtime=mounted_runtime,
        app_home=app_home,
        source_roots=source_roots,
    )
    if (
        type(runtime) is not PluginRuntimeLoadingResult
        or runtime is not mounted_runtime.loading_result
        or runtime._publication_metadata is None
        or runtime_admission_unavailable_reason(runtime, caller_plugin_id=None) is not None
        or type(runtime.active_capabilities) is not ActiveCapabilityRegistry
        or not runtime.active_capabilities.sealed
    ):
        raise ValueError(SEQUENTIAL_RUN_COMPOSITION_OPTIONS_UNAVAILABLE_REASON)
    return runtime


def _agent_witness(
    *,
    app_home: Path,
    source_roots: tuple[Path, ...],
    runtime: PluginRuntimeLoadingResult,
    mounted_runtime: MountedPluginRuntime | None = None,
    agent_provider_id: str,
    execution_profile: str = AGENT_RUN_SEQUENTIAL_TRUSTED_HOST_EXECUTION_PROFILE,
) -> Any:
    provider = _exact_provider(
        runtime=runtime,
        capability_name="agent.run",
        provider_id=agent_provider_id,
    )
    facet = _exact_worker_facet(
        runtime=runtime,
        agent_provider_id=agent_provider_id,
        execution_profile=execution_profile,
    )
    if type(facet) is not AgentRunSequentialWorkerRuntimeFacet:
        raise ValueError(SEQUENTIAL_RUN_COMPOSITION_OPTIONS_UNAVAILABLE_REASON)
    source, _ = _prepared_outer_source(
        app_home=app_home,
        source_roots=source_roots,
        runtime=runtime,
        mounted_runtime=mounted_runtime,
        selected_runtime_plugin_ids=(provider.provider_plugin_id,),
        source_plugin_ids=(
            AGENT_RUN_SEQUENTIAL_CONTRACT_STEWARD_PLUGIN_ID,
            provider.provider_plugin_id,
        ),
        prepared=None,
    )
    return _resolve_sequential_agent_role(
        runtime=runtime,
        source=source,
        provider=provider,
        worker_facet=facet,
    )


def _model_witnesses(
    *,
    app_home: Path,
    source_roots: tuple[Path, ...],
    mounted_runtime: MountedPluginRuntime,
    runtime: PluginRuntimeLoadingResult,
    agent_plugin_id: str,
    exact_model: tuple[str, str] | None,
    exact_model_only: bool,
    include_model_advice: bool,
    storage_provider=None,
) -> tuple[_ModelWitness, ...]:
    if type(exact_model_only) is not bool or (exact_model_only and exact_model is None):
        raise ValueError(SEQUENTIAL_RUN_COMPOSITION_OPTIONS_UNAVAILABLE_REASON)
    providers = runtime.active_capabilities.descriptors_for(MODEL_INFER_CAPABILITY_NAME)
    if (
        type(providers) is not tuple
        or len(providers) > SEQUENTIAL_RUN_COMPOSITION_OPTIONS_MAX_MODEL_PROVIDERS
        or any(type(provider) is not ActiveCapabilityProviderDescriptor for provider in providers)
    ):
        raise ValueError(SEQUENTIAL_RUN_COMPOSITION_OPTIONS_UNAVAILABLE_REASON)
    provider_ids: set[str] = set()
    witnesses: list[_ModelWitness] = []
    for provider in sorted(providers, key=lambda item: item.provider_id):
        provider_id = _identifier(provider.provider_id)
        provider_plugin_id = _identifier(provider.provider_plugin_id)
        if provider.capability_name != MODEL_INFER_CAPABILITY_NAME:
            raise ValueError(SEQUENTIAL_RUN_COMPOSITION_OPTIONS_UNAVAILABLE_REASON)
        if provider_id in provider_ids:
            raise ValueError(SEQUENTIAL_RUN_COMPOSITION_OPTIONS_UNAVAILABLE_REASON)
        provider_ids.add(provider_id)
        if provider_plugin_id == agent_plugin_id:
            continue
        if exact_model_only and provider_id != exact_model[0]:
            continue
        if exact_model_only:
            exact_option = resolve_model_provider_option(
                home=app_home,
                include_model_advice=include_model_advice,
                storage_provider=storage_provider,
                plugin_source_roots=source_roots,
                runtime_snapshot=runtime,
                provider_id=provider_id,
                model_id=exact_model[1],
                _mounted_runtime=mounted_runtime,
            )
            raw_options = (exact_option,)
        else:
            result = list_model_provider_options_from_mounted_runtime(
                home=app_home,
                include_model_advice=include_model_advice,
                storage_provider=storage_provider,
                plugin_source_roots=source_roots,
                mounted_runtime=mounted_runtime,
                provider_id=provider_id,
                max_options=(
                    MODEL_PROVIDER_OPTIONS_MAX_OPTIONS - 1
                    if exact_model is not None and provider_id == exact_model[0]
                    else MODEL_PROVIDER_OPTIONS_MAX_OPTIONS
                ),
            )
            raw_options = _validated_model_options_result(
                result,
                app_home=app_home,
                provider=provider,
            )
            if raw_options is None:
                raw_options = ()
            if exact_model is not None and provider_id == exact_model[0]:
                exact_option = resolve_model_provider_option(
                    home=app_home,
                    include_model_advice=include_model_advice,
                    storage_provider=storage_provider,
                    plugin_source_roots=source_roots,
                    runtime_snapshot=runtime,
                    provider_id=provider_id,
                    model_id=exact_model[1],
                    _mounted_runtime=mounted_runtime,
                )
                if all(option.model_id != exact_model[1] for option in raw_options):
                    raw_options = (*raw_options, exact_option)
        try:
            source, _ = _prepared_outer_source(
                app_home=app_home,
                source_roots=source_roots,
                runtime=runtime,
                mounted_runtime=mounted_runtime,
                selected_runtime_plugin_ids=(provider_plugin_id,),
                source_plugin_ids=(
                    MODEL_INFER_CONTRACT_STEWARD_PLUGIN_ID,
                    provider_plugin_id,
                ),
                prepared=None,
            )
            _require_exact_model_contract_package(source.catalog)
        except Exception:
            continue
        for raw_option in raw_options:
            if raw_option.availability == MODEL_PROVIDER_OPTION_UNAVAILABLE:
                continue
            try:
                model = _resolve_model_role(
                    runtime=runtime,
                    source=source,
                    provider_id=provider_id,
                    model_id=raw_option.model_id,
                )
            except Exception:
                continue
            if (
                model.provider_snapshot.provider_plugin_id != provider_plugin_id
                or model.authority_snapshot.provider_class != raw_option.provider_class
                or model.authority_snapshot.data_egress_class != raw_option.data_egress_class
            ):
                raise ValueError(SEQUENTIAL_RUN_COMPOSITION_OPTIONS_UNAVAILABLE_REASON)
            witnesses.append(
                _ModelWitness(
                    option=SequentialRunModelCompositionOption(
                        model_provider_id=provider_id,
                        model_id=raw_option.model_id,
                        model_provider_class=raw_option.provider_class,
                        model_data_egress_class=raw_option.data_egress_class,
                        supports_image_input=raw_option.supports_image_input,
                        model_advice=raw_option.model_advice,
                    ),
                    provider_plugin_id=provider_plugin_id,
                )
            )
            if len(witnesses) > SEQUENTIAL_RUN_COMPOSITION_OPTIONS_MAX_MODEL_OPTIONS:
                raise ValueError(SEQUENTIAL_RUN_COMPOSITION_OPTIONS_UNAVAILABLE_REASON)
    result = tuple(
        sorted(
            witnesses,
            key=lambda witness: (
                witness.option.model_provider_id,
                witness.option.model_id,
            ),
        )
    )
    if exact_model is not None and all(
        (witness.option.model_provider_id, witness.option.model_id) != exact_model
        for witness in result
    ):
        raise ValueError(SEQUENTIAL_RUN_COMPOSITION_OPTIONS_UNAVAILABLE_REASON)
    return result


def _exact_model_candidate(
    *,
    provider_id: str | None,
    model_id: str | None,
) -> tuple[str, str] | None:
    if provider_id is None and model_id is None:
        return None
    if provider_id is None or model_id is None:
        raise ValueError(SEQUENTIAL_RUN_COMPOSITION_OPTIONS_UNAVAILABLE_REASON)
    return _identifier(provider_id), _identifier(model_id)


def _validated_model_options_result(
    value: object,
    *,
    app_home: Path,
    provider: ActiveCapabilityProviderDescriptor,
) -> tuple[ModelProviderOption, ...] | None:
    if type(value) is not ModelProviderOptionsResult:
        raise ValueError(SEQUENTIAL_RUN_COMPOSITION_OPTIONS_UNAVAILABLE_REASON)
    if value.state == MODEL_PROVIDER_OPTIONS_UNAVAILABLE:
        if (
            value.reason != MODEL_PROVIDER_OPTIONS_UNAVAILABLE_REASON
            or value.app_home != app_home
            or value.requested_provider_id != provider.provider_id
            or value.provider_id not in {None, provider.provider_id}
            or value.provider_plugin_id not in {None, provider.provider_plugin_id}
            or value.capability_name not in {None, MODEL_INFER_CAPABILITY_NAME}
            or type(value.options) is not tuple
            or value.options
        ):
            raise ValueError(SEQUENTIAL_RUN_COMPOSITION_OPTIONS_UNAVAILABLE_REASON)
        return None
    if (
        value.state != MODEL_PROVIDER_OPTIONS_READY
        or value.reason is not None
        or value.app_home != app_home
        or value.requested_provider_id != provider.provider_id
        or value.provider_id != provider.provider_id
        or value.provider_plugin_id != provider.provider_plugin_id
        or value.capability_name != MODEL_INFER_CAPABILITY_NAME
        or type(value.options) is not tuple
        or len(value.options) > MODEL_PROVIDER_OPTIONS_MAX_OPTIONS
        or value.provider_class is None
        or value.data_egress_class is None
        or value.provider_artifact_digest is None
    ):
        raise ValueError(SEQUENTIAL_RUN_COMPOSITION_OPTIONS_UNAVAILABLE_REASON)
    provider_class = _identifier(value.provider_class)
    egress_class = _identifier(value.data_egress_class)
    artifact_digest = _sha256(value.provider_artifact_digest)
    connection_type_id = (
        None if value.connection_type_id is None else _identifier(value.connection_type_id)
    )
    seen: set[str] = set()
    for option in value.options:
        if (
            type(option) is not ModelProviderOption
            or option.schema_id != MODEL_PROVIDER_OPTIONS_SCHEMA_ID
            or option.provider_id != provider.provider_id
            or option.provider_plugin_id != provider.provider_plugin_id
            or option.capability_name != MODEL_INFER_CAPABILITY_NAME
            or option.provider_class != provider_class
            or option.data_egress_class != egress_class
            or option.connection_type_id != connection_type_id
            or option.provider_artifact_digest != artifact_digest
            or option.availability
            not in {MODEL_PROVIDER_OPTION_AVAILABLE, MODEL_PROVIDER_OPTION_UNAVAILABLE}
            or option.vector_space is not None
            or (
                option.model_advice is not None
                and (
                    option.availability != MODEL_PROVIDER_OPTION_AVAILABLE
                    or option.context_facts is None
                    or option.context_facts.model_revision is None
                )
            )
        ):
            raise ValueError(SEQUENTIAL_RUN_COMPOSITION_OPTIONS_UNAVAILABLE_REASON)
        model_id = _identifier(option.model_id)
        if model_id in seen:
            raise ValueError(SEQUENTIAL_RUN_COMPOSITION_OPTIONS_UNAVAILABLE_REASON)
        seen.add(model_id)
    return value.options


def _memory_options(
    *,
    app_home: Path,
    source_roots: tuple[Path, ...],
    runtime: PluginRuntimeLoadingResult,
    mounted_runtime: MountedPluginRuntime,
    agent_plugin_id: str,
    agent_activation: ActivatedPluginManifestDigest,
    model_witnesses: tuple[_ModelWitness, ...],
    candidates: tuple[SequentialRunMemoryScopeCandidate, ...],
) -> tuple[SequentialRunMemoryBoundCompositionOption, ...]:
    if not candidates or not model_witnesses:
        return ()
    options: list[SequentialRunMemoryBoundCompositionOption] = []
    for candidate in candidates:
        try:
            selected_plugins = tuple(
                dict.fromkeys(
                    _exact_provider(
                        runtime=runtime, capability_name=capability, provider_id=provider_id
                    ).provider_plugin_id
                    for capability, provider_id in (
                        (MEMORY_RECALL_CAPABILITY_NAME, candidate.memory_recall_provider_id),
                        (MEMORY_OBSERVE_CAPABILITY_NAME, candidate.memory_observe_provider_id),
                    )
                )
            )
            publication = _capture_published_runtime_participant(
                home=app_home,
                plugin_source_roots=source_roots,
                runtime_snapshot=runtime,
                mounted_runtime=mounted_runtime,
                selected_plugin_ids=selected_plugins,
            )
            source = _memory_source_evidence(
                home=app_home,
                source_roots=source_roots,
                _source_discovery=None if publication is None else publication._source_discovery(),
            )
            recall = _resolve_memory_provider_prebinding_runtime_evidence(
                runtime_snapshot=runtime,
                capability_name=MEMORY_RECALL_CAPABILITY_NAME,
                contract_identity=_recall_contract_identity(),
                provider_id=candidate.memory_recall_provider_id,
                source=source,
            )
            observe = _resolve_memory_provider_prebinding_runtime_evidence(
                runtime_snapshot=runtime,
                capability_name=MEMORY_OBSERVE_CAPABILITY_NAME,
                contract_identity=_observe_contract_identity(),
                provider_id=candidate.memory_observe_provider_id,
                source=source,
            )
            _validate_memory_pair(
                runtime=runtime,
                recall=recall,
                observe=observe,
                agent_plugin_id=agent_plugin_id,
                agent_activation=agent_activation,
                model_witnesses=model_witnesses,
            )
            if publication is not None:
                publication._require_current(
                    runtime_snapshot=runtime, home=app_home, plugin_source_roots=source_roots
                )
        except Exception:
            continue
        options.append(
            SequentialRunMemoryBoundCompositionOption(
                memory_recall_provider_id=candidate.memory_recall_provider_id,
                memory_observe_provider_id=candidate.memory_observe_provider_id,
                memory_plugin_id=recall.provider.provider_plugin_id,
                memory_scope_id=candidate.memory_scope_id,
            )
        )
    return tuple(
        sorted(
            options,
            key=lambda option: (
                option.memory_recall_provider_id,
                option.memory_observe_provider_id,
                option.memory_scope_id,
            ),
        )
    )


def _validate_memory_pair(
    *,
    runtime: PluginRuntimeLoadingResult,
    recall: _MemoryProviderRuntimeEvidence,
    observe: _MemoryProviderRuntimeEvidence,
    agent_plugin_id: str,
    agent_activation: ActivatedPluginManifestDigest,
    model_witnesses: tuple[_ModelWitness, ...],
) -> None:
    if (
        type(recall) is not _MemoryProviderRuntimeEvidence
        or type(observe) is not _MemoryProviderRuntimeEvidence
        or recall.provider.provider_plugin_id != observe.provider.provider_plugin_id
        or recall.provider_activation != observe.provider_activation
        or recall.provider.provider_plugin_id == agent_plugin_id
        or any(
            witness.provider_plugin_id == recall.provider.provider_plugin_id
            for witness in model_witnesses
        )
    ):
        raise ValueError(SEQUENTIAL_RUN_COMPOSITION_OPTIONS_UNAVAILABLE_REASON)
    recall_route = _compose_memory_runtime_evidence(
        caller_activation=agent_activation,
        provider_evidence=recall,
    )
    observe_route = _compose_memory_runtime_evidence(
        caller_activation=agent_activation,
        provider_evidence=observe,
    )
    _exact_memory_profile_pin_resolver_or_none(runtime, recall_route)
    _exact_memory_profile_pin_resolver_or_none(runtime, observe_route)


def _computer_options(
    *,
    app_home: Path,
    mounted_runtime: MountedPluginRuntime,
    storage_provider=None,
) -> tuple[str, tuple[SequentialRunComputerCompositionOption, ...]]:
    catalog = mounted_runtime.computer_resources
    records = list_mounted_computer_resources(
        home=app_home, catalog=catalog, storage_provider=storage_provider
    )
    durable_quarantine_ids = durable_quarantined_computer_resource_lock_ids(
        home=app_home, storage_provider=storage_provider
    )
    host_generation_id = _canonical_uuid(catalog.host_generation_id)
    if type(records) is not tuple or len(records) > COMPUTER_RESOURCE_MAX_MOUNTED_DESCRIPTORS:
        raise ValueError(SEQUENTIAL_RUN_COMPOSITION_OPTIONS_UNAVAILABLE_REASON)
    options: list[SequentialRunComputerCompositionOption] = []
    seen: set[str] = set()
    for record in records:
        if type(record) is not ComputerResourceInspectionRecord:
            raise ValueError(SEQUENTIAL_RUN_COMPOSITION_OPTIONS_UNAVAILABLE_REASON)
        if not record.execution_ready:
            continue
        descriptor = revalidate_computer_resource_descriptor(record.descriptor)
        sequential_run_computer_limits_from_direct(
            descriptor.limits,
            platform_family=descriptor.platform_family,
        )
        if descriptor.resource_reference in seen:
            raise ValueError(SEQUENTIAL_RUN_COMPOSITION_OPTIONS_UNAVAILABLE_REASON)
        seen.add(descriptor.resource_reference)
        selection_id = catalog.resolve_current_selection_id_for_resource_reference(
            resource_reference=descriptor.resource_reference,
            durable_quarantined_physical_resource_lock_ids=durable_quarantine_ids,
        )
        options.append(
            SequentialRunComputerCompositionOption(
                computer_selection_id=selection_id,
                resource_reference=descriptor.resource_reference,
                descriptor=descriptor,
            )
        )
    return host_generation_id, tuple(
        sorted(options, key=lambda option: option.computer_selection_id.value)
    )


def _source_root_snapshot(value: object) -> tuple[Path, ...]:
    if type(value) is not tuple or not value:
        raise ValueError(SEQUENTIAL_RUN_COMPOSITION_OPTIONS_UNAVAILABLE_REASON)
    roots: list[Path] = []
    for root in value:
        if not isinstance(root, Path):
            raise ValueError(SEQUENTIAL_RUN_COMPOSITION_OPTIONS_UNAVAILABLE_REASON)
        exact = root.expanduser().resolve()
        if not exact.is_dir():
            raise ValueError(SEQUENTIAL_RUN_COMPOSITION_OPTIONS_UNAVAILABLE_REASON)
        roots.append(exact)
    if len(roots) != len(set(roots)):
        raise ValueError(SEQUENTIAL_RUN_COMPOSITION_OPTIONS_UNAVAILABLE_REASON)
    return tuple(roots)


def _sha256(value: object) -> str:
    if type(value) is not str or _SHA256_PATTERN.fullmatch(value) is None:
        raise ValueError(SEQUENTIAL_RUN_COMPOSITION_OPTIONS_UNAVAILABLE_REASON)
    return value


__all__ = (
    "SEQUENTIAL_RUN_COMPOSITION_OPTIONS_MAX_MEMORY_CANDIDATES",
    "SEQUENTIAL_RUN_COMPOSITION_OPTIONS_MAX_MODEL_OPTIONS",
    "SEQUENTIAL_RUN_COMPOSITION_OPTIONS_SCHEMA_ID",
    "SEQUENTIAL_RUN_COMPOSITION_OPTIONS_SCHEMA_VERSION",
    "SEQUENTIAL_RUN_COMPOSITION_OPTIONS_UNAVAILABLE_REASON",
    "SequentialRunCompositionOptions",
    "SequentialRunCompositionOptionsResult",
    "SequentialRunCompositionOptionsState",
    "SequentialRunComputerCompositionOption",
    "SequentialRunMemoryBoundCompositionOption",
    "SequentialRunMemoryScopeCandidate",
    "SequentialRunModelCompositionOption",
    "query_sequential_run_composition_options",
)
