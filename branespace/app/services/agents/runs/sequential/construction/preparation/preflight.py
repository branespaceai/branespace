"""Private content-free ADR-125 selection and operator-route preflight."""

from __future__ import annotations

import inspect
from dataclasses import dataclass, field
from pathlib import Path
from types import FunctionType

from branespace.app.runtime.plugins.artifacts import verify_plugin_runtime_artifact_stage
from branespace.app.runtime.plugins.sources import discover_source_plugins
from branespace.app.services.construction_flows.operator_bindings import (
    _bounded_wrapped_chain,
    _require_synchronous_handler,
)
from branespace.app.services.construction_flows.operator_evidence import (
    _require_contract_package_integrity,
)
from branespace.app.services.construction_flows.runtime_fence import (
    _bind_construction_runtime,
    _ConstructionRuntimeFence,
    _revoke_construction_scope,
)
from branespace.app.services.extensions.runtime import (
    ActivatedPluginManifestDigest,
    MountedPluginRuntime,
    PluginRuntimeLoadingResult,
    ProviderContractSidecarResult,
    ProviderHandlerReference,
)
from branespace.app.services.extensions.runtime.loading.queries import (
    _ExactProviderRuntimeRouteSeal,
    _require_exact_provider_runtime_route_identity,
    _require_exact_provider_runtime_route_values,
    _revalidate_exact_provider_runtime_route,
    _seal_exact_provider_runtime_route,
)
from branespace.kernel.domain.agents.construction import (
    sequential_response_construction as contract,
)
from branespace.kernel.domain.agents.construction.sequential_response_construction_host_roles import (
    AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_HOST_ROLE_REVISION,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_contract_primitives import (
    AGENT_RUN_SEQUENTIAL_RESPONSE_SCHEMA_ID,
)
from branespace.kernel.domain.capabilities.contract_declarations import (
    CapabilityContractReference,
)
from branespace.kernel.domain.capabilities.contract_primitives import (
    CAPABILITY_CONTRACT_SCHEMA_LANGUAGE,
    CapabilityContractReferenceDirection,
)
from branespace.kernel.domain.construction_flows.primitives import (
    ConstructionAdmissionReason,
)
from branespace.kernel.domain.extensions.plugins import (
    PluginManifest,
    ProvidedCapability,
)
from branespace.kernel.domain.governance.commands import (
    LOCAL_CLI_COMMAND_ORIGIN,
    LOCAL_HTTP_COMMAND_ORIGIN,
)
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.services.capabilities.registry import (
    ActiveCapabilityProviderDescriptor,
    ActiveCapabilityRegistry,
)
from branespace.kernel.services.extensions.plugins.activation import manifest_contract_digest
from branespace.kernel.services.extensions.plugins.capability_contract_catalog import (
    DeclaredCapabilityContractCatalog,
    DeclaredCapabilityContractPackage,
    DeclaredCapabilityContractReference,
)
from branespace.kernel.services.extensions.plugins.source_catalog import SourcePluginRecord

__all__: tuple[str, ...] = ()

_PREFLIGHT_UNAVAILABLE = "sequential_response_construction_preflight_unavailable"
_SEMANTIC_PROFILE_MEDIA_TYPE = "text/markdown;charset=utf-8"


class SequentialResponseConstructionPreflightUnavailable(RuntimeError):
    """Fixed content-free failure for the selected ADR-125 preflight."""

    def __init__(self) -> None:
        super().__init__(_PREFLIGHT_UNAVAILABLE)


class _OpaqueSequentialResponseConstructionEvidence:
    """Prevent accidental duplication or serialization of runtime custody."""

    __slots__ = ()

    def __copy__(self) -> None:
        raise SequentialResponseConstructionPreflightUnavailable

    def __deepcopy__(self, memo: object) -> None:
        del memo
        raise SequentialResponseConstructionPreflightUnavailable

    def __reduce__(self) -> None:
        raise SequentialResponseConstructionPreflightUnavailable

    def __reduce_ex__(self, protocol: object) -> None:
        del protocol
        raise SequentialResponseConstructionPreflightUnavailable

    def __getstate__(self) -> None:
        raise SequentialResponseConstructionPreflightUnavailable


@dataclass(frozen=True, slots=True, repr=False, eq=False)
class _SequentialResponseConstructionOperatorPreflightEvidence(
    _OpaqueSequentialResponseConstructionEvidence
):
    """One exact selected runtime route, with no candidate or configuration."""

    stage: contract.AgentRunSequentialResponseConstructionStageDisplay
    _source_records: tuple[SourcePluginRecord, ...] = field(repr=False, compare=False)
    _provider: ActiveCapabilityProviderDescriptor = field(repr=False, compare=False)
    _activation: ActivatedPluginManifestDigest = field(repr=False, compare=False)
    _sidecar: ProviderContractSidecarResult = field(repr=False, compare=False)
    _handler: ProviderHandlerReference = field(repr=False, compare=False)
    _handler_callable: object = field(repr=False, compare=False)
    _runtime_route: _ExactProviderRuntimeRouteSeal = field(repr=False, compare=False)

    def __post_init__(self) -> None:
        if (
            type(self.stage) is not contract.AgentRunSequentialResponseConstructionStageDisplay
            or type(self._source_records) is not tuple
            or not 1 <= len(self._source_records) <= 2
            or any(type(record) is not SourcePluginRecord for record in self._source_records)
            or type(self._provider) is not ActiveCapabilityProviderDescriptor
            or type(self._activation) is not ActivatedPluginManifestDigest
            or type(self._sidecar) is not ProviderContractSidecarResult
            or type(self._handler) is not ProviderHandlerReference
            or type(self._runtime_route) is not _ExactProviderRuntimeRouteSeal
            or object.__getattribute__(self._handler, "handler") is not self._handler_callable
        ):
            raise ValueError("response-construction operator evidence is invalid.")

    def __repr__(self) -> str:
        return "<sequential response-construction operator preflight evidence>"


@dataclass(frozen=True, slots=True, repr=False, eq=False)
class _SequentialResponseConstructionPreflightEvidence(
    _OpaqueSequentialResponseConstructionEvidence
):
    """Exact content-free preparation evidence for one selected v2 operation."""

    command_origin: str
    display: contract.AgentRunSequentialResponseConstructionDisplay
    display_digest: str
    operators: tuple[_SequentialResponseConstructionOperatorPreflightEvidence, ...]
    _steward_record: SourcePluginRecord = field(repr=False, compare=False)
    _package: DeclaredCapabilityContractPackage = field(repr=False, compare=False)
    _runtime_fence: _ConstructionRuntimeFence = field(repr=False, compare=False)

    def __post_init__(self) -> None:
        if (
            type(self.command_origin) is not str
            or type(self.display) is not contract.AgentRunSequentialResponseConstructionDisplay
            or self.display.payload["sink_adapter_id"]
            != _sink_adapter_for_origin(self.command_origin)
            or type(self.display_digest) is not str
            or self.display_digest
            != contract.agent_run_sequential_response_construction_display_digest(self.display)
            or type(self.operators) is not tuple
            or any(
                type(operator) is not _SequentialResponseConstructionOperatorPreflightEvidence
                for operator in self.operators
            )
            or tuple(operator.stage for operator in self.operators) != self.display.stages
            or type(self._steward_record) is not SourcePluginRecord
            or type(self._package) is not DeclaredCapabilityContractPackage
            or type(self._runtime_fence) is not _ConstructionRuntimeFence
            or not self._runtime_fence.static_current()
        ):
            raise ValueError("response-construction preflight evidence is invalid.")

    @property
    def operator_runtime_identities(
        self,
    ) -> tuple[contract.AgentRunSequentialResponseConstructionStageDisplay, ...]:
        """Return the exact display/runtime identity for every selected ordinal."""

        return tuple(operator.stage for operator in self.operators)

    def __repr__(self) -> str:
        return "<sequential response-construction preflight evidence>"


def _resolve_sequential_response_construction_preflight(
    *,
    selection: contract.AgentRunSequentialResponseConstructionSelection,
    command_origin: str,
    source_records: tuple[SourcePluginRecord, ...],
    mounted_runtime: MountedPluginRuntime,
    runtime_snapshot: PluginRuntimeLoadingResult,
    app_home: Path,
    source_roots: tuple[Path, ...],
) -> _SequentialResponseConstructionPreflightEvidence:
    """Resolve one caller-ordered selection without requesting or retaining X0."""

    evidence: _SequentialResponseConstructionPreflightEvidence | None = None
    failed = False
    try:
        exact_selection = _exact_selection(selection)
        exact_records = _exact_source_records(source_records)
        sink_adapter_id = _sink_adapter_for_origin(command_origin)
        _require_fixed_profile_and_configuration()
        runtime_fence = _bind_construction_runtime(
            mounted_runtime=mounted_runtime,
            runtime_snapshot=runtime_snapshot,
            app_home=app_home,
            source_roots=source_roots,
        )
        steward_record = _exact_source_record(
            exact_records,
            contract.AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_CONTRACT_STEWARD_PLUGIN_ID,
        )
        package = _require_exact_package((steward_record,))

        operators = tuple(
            _resolve_operator(
                ordinal=ordinal,
                provider_id=provider_id,
                source_records=exact_records,
                steward_record=steward_record,
                runtime_snapshot=runtime_snapshot,
            )
            for ordinal, provider_id in enumerate(
                exact_selection.operator_provider_ids,
                start=1,
            )
        )
        display = _construction_display(
            selection=exact_selection,
            stages=tuple(operator.stage for operator in operators),
            sink_adapter_id=sink_adapter_id,
        )
        evidence = _SequentialResponseConstructionPreflightEvidence(
            command_origin=command_origin,
            display=display,
            display_digest=(
                contract.agent_run_sequential_response_construction_display_digest(display)
            ),
            operators=operators,
            _steward_record=steward_record,
            _package=package,
            _runtime_fence=runtime_fence,
        )
    except BaseException:
        failed = True
    if failed or evidence is None:
        raise SequentialResponseConstructionPreflightUnavailable from None
    return evidence


def _revalidate_sequential_response_construction_preflight(
    evidence: _SequentialResponseConstructionPreflightEvidence,
) -> ConstructionAdmissionReason:
    if type(evidence) is not _SequentialResponseConstructionPreflightEvidence:
        return ConstructionAdmissionReason.IDENTITY_DRIFT
    fence = evidence._runtime_fence
    currentness = fence.static_currentness_reason()
    if currentness is not ConstructionAdmissionReason.CURRENT:
        return currentness
    try:
        scope = fence.open_scope()
    except BaseException:
        return ConstructionAdmissionReason.IDENTITY_DRIFT
    try:
        return fence.run_while_current(scope, lambda: _preflight_reason(evidence))
    except BaseException:
        return ConstructionAdmissionReason.IDENTITY_DRIFT
    finally:
        _revoke_construction_scope(scope)


def _preflight_reason(
    evidence: _SequentialResponseConstructionPreflightEvidence,
) -> ConstructionAdmissionReason:
    fence = evidence._runtime_fence
    currentness = fence.static_currentness_reason()
    if currentness is not ConstructionAdmissionReason.CURRENT:
        return currentness
    try:
        records = _fresh_selected_source_records(evidence)
        _require_exact_preflight_evidence(evidence, records=records)
    except SequentialResponseConstructionPreflightUnavailable:
        return ConstructionAdmissionReason.UNAVAILABLE
    except BaseException:
        return ConstructionAdmissionReason.IDENTITY_DRIFT
    return ConstructionAdmissionReason.CURRENT


def _selected_sequential_response_construction_activations(
    evidence: _SequentialResponseConstructionPreflightEvidence,
) -> tuple[ActivatedPluginManifestDigest, ...]:
    if (
        type(evidence) is not _SequentialResponseConstructionPreflightEvidence
        or type(evidence.operators) is not tuple
        or tuple(operator.stage for operator in evidence.operators) != evidence.display.stages
    ):
        raise SequentialResponseConstructionPreflightUnavailable from None
    activations = tuple(operator._activation for operator in evidence.operators)
    if any(type(value) is not ActivatedPluginManifestDigest for value in activations):
        raise SequentialResponseConstructionPreflightUnavailable from None
    return activations


def _fresh_selected_source_records(
    evidence: _SequentialResponseConstructionPreflightEvidence,
) -> dict[str, SourcePluginRecord]:
    retained = {evidence._steward_record.manifest.id: evidence._steward_record}
    for operator in evidence.operators:
        plugin_id = operator._provider.provider_plugin_id
        retained[plugin_id] = _exact_source_record(operator._source_records, plugin_id)
    try:
        discovery = discover_source_plugins(evidence._runtime_fence.source_roots)
    except BaseException:
        raise SequentialResponseConstructionPreflightUnavailable from None
    retained_paths = {record.manifest_path for record in retained.values()}
    if any(error.manifest_path in retained_paths for error in discovery.errors):
        raise SequentialResponseConstructionPreflightUnavailable
    if any(conflict.canonical_id in retained for conflict in discovery.conflicts):
        raise ValueError
    fresh = {
        plugin_id: _exact_source_record(discovery.records, plugin_id) for plugin_id in retained
    }
    if any(fresh[plugin_id] != expected for plugin_id, expected in retained.items()):
        raise ValueError
    return fresh


def _require_exact_preflight_evidence(
    evidence: _SequentialResponseConstructionPreflightEvidence,
    *,
    records: dict[str, SourcePluginRecord],
) -> None:
    display = contract.AgentRunSequentialResponseConstructionDisplay(evidence.display.payload)
    steward = records[contract.AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_CONTRACT_STEWARD_PLUGIN_ID]
    if (
        display.payload != evidence.display.payload
        or display.stages != tuple(operator.stage for operator in evidence.operators)
        or evidence.display_digest
        != contract.agent_run_sequential_response_construction_display_digest(display)
        or display.payload["sink_adapter_id"] != _sink_adapter_for_origin(evidence.command_origin)
        or _require_exact_package((steward,)) != evidence._package
        or contract.agent_run_sequential_response_construction_host_role_revision()
        != AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_HOST_ROLE_REVISION
    ):
        raise ValueError
    _require_fixed_profile_and_configuration()
    for ordinal, operator in enumerate(evidence.operators, start=1):
        _require_exact_operator_evidence(
            operator,
            ordinal=ordinal,
            steward=steward,
            provider_record=records[operator._provider.provider_plugin_id],
            runtime=evidence._runtime_fence.runtime_snapshot,
            app_home=evidence._runtime_fence.app_home,
        )


def _require_exact_operator_evidence(
    operator: _SequentialResponseConstructionOperatorPreflightEvidence,
    *,
    ordinal: int,
    steward: SourcePluginRecord,
    provider_record: SourcePluginRecord,
    runtime: PluginRuntimeLoadingResult,
    app_home: Path,
) -> None:
    stage = operator.stage.payload
    provider = _exact_selected_provider(runtime, provider_id=stage["provider_id"])
    records = _ordered_distinct_records(steward, provider_record)
    activation = operator._activation
    _require_exact_package(records)
    _require_exact_reference(records, provider_plugin_id=provider.provider_plugin_id)
    if (
        stage["ordinal"] != ordinal
        or provider is not operator._provider
        or provider.provider_plugin_id != stage["provider_plugin_id"]
        or provider.capability_name != stage["capability_name"]
        or provider.risk_class.value != stage["risk_class"]
        or records != operator._source_records
        or not provider_record.manifest.runtime_artifacts
        or manifest_contract_digest(provider_record.manifest) != activation.manifest_digest
        or activation.plugin_id != provider.provider_plugin_id
        or activation.manifest_digest != stage["activated_manifest_digest"]
        or activation.runtime_artifact_revision != stage["runtime_artifact_revision"]
        or object.__getattribute__(operator._handler, "handler") is not operator._handler_callable
    ):
        raise ValueError
    _require_provider_source_declaration(provider_record, provider=provider)
    _require_exact_handler_shape(operator._handler_callable)
    _require_exact_provider_runtime_route_identity(
        seal=operator._runtime_route,
        provider_id=provider.provider_id,
        provider_plugin_id=provider.provider_plugin_id,
        capability_name=provider.capability_name,
        risk_class=provider.risk_class,
        contract_steward_plugin_id=stage["steward_plugin_id"],
        contract_id=stage["contract_id"],
        contract_digest=stage["contract_digest"],
        require_context=False,
    )
    _require_exact_provider_runtime_route_values(
        seal=operator._runtime_route,
        provider=provider,
        activation=activation,
        sidecar=operator._sidecar,
    )
    _revalidate_exact_provider_runtime_route(runtime_snapshot=runtime, seal=operator._runtime_route)
    artifacts = verify_plugin_runtime_artifact_stage(
        app_home=app_home,
        plugin_id=activation.plugin_id,
        runtime_artifact_revision=stage["runtime_artifact_revision"],
    )
    if (
        tuple(value.path for value in artifacts.artifacts)
        != provider_record.manifest.runtime_artifacts
    ):
        raise ValueError


def _resolve_operator(
    *,
    ordinal: int,
    provider_id: str,
    source_records: tuple[SourcePluginRecord, ...],
    steward_record: SourcePluginRecord,
    runtime_snapshot: PluginRuntimeLoadingResult,
) -> _SequentialResponseConstructionOperatorPreflightEvidence:
    provider = _exact_selected_provider(runtime_snapshot, provider_id=provider_id)
    provider_record = _exact_source_record(source_records, provider.provider_plugin_id)
    selected_records = _ordered_distinct_records(steward_record, provider_record)
    _require_provider_source_declaration(provider_record, provider=provider)
    _require_exact_package(selected_records)
    _require_exact_reference(
        selected_records,
        provider_plugin_id=provider.provider_plugin_id,
    )

    route = _seal_exact_provider_runtime_route(
        runtime_snapshot=runtime_snapshot,
        provider_id=provider.provider_id,
        provider_plugin_id=provider.provider_plugin_id,
        capability_name=contract.AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_CAPABILITY_NAME,
        risk_class=provider.risk_class,
        contract_steward_plugin_id=(
            contract.AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_CONTRACT_STEWARD_PLUGIN_ID
        ),
        contract_id=contract.AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_CONTRACT_ID,
        contract_digest=contract.AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_CONTRACT_DIGEST,
        require_context=False,
    )
    activation = object.__getattribute__(route, "_activation")
    sidecar = object.__getattribute__(route, "_sidecar")
    handler = object.__getattribute__(route, "_handler")
    handler_callable = object.__getattribute__(route, "_handler_callable")
    if (
        type(activation) is not ActivatedPluginManifestDigest
        or type(sidecar) is not ProviderContractSidecarResult
        or type(handler) is not ProviderHandlerReference
        or handler.accepts_context is not False
        or object.__getattribute__(handler, "handler") is not handler_callable
        or not provider_record.manifest.runtime_artifacts
        or manifest_contract_digest(provider_record.manifest) != activation.manifest_digest
    ):
        raise ValueError
    _require_exact_handler_shape(handler_callable)

    stage = contract.AgentRunSequentialResponseConstructionStageDisplay(
        {
            "ordinal": ordinal,
            "provider_id": provider.provider_id,
            "provider_plugin_id": provider.provider_plugin_id,
            "capability_name": contract.AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_CAPABILITY_NAME,
            "risk_class": provider.risk_class.value,
            "activated_manifest_digest": activation.manifest_digest,
            "runtime_artifact_revision": activation.runtime_artifact_revision,
            "steward_plugin_id": (
                contract.AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_CONTRACT_STEWARD_PLUGIN_ID
            ),
            "contract_id": contract.AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_CONTRACT_ID,
            "contract_digest": contract.AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_CONTRACT_DIGEST,
            "handler_shape": contract.AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_HANDLER_SHAPE,
            "configuration_digest": (
                contract.AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_CONFIGURATION_DIGEST
            ),
        }
    )
    return _SequentialResponseConstructionOperatorPreflightEvidence(
        stage=stage,
        _source_records=selected_records,
        _provider=provider,
        _activation=activation,
        _sidecar=sidecar,
        _handler=handler,
        _handler_callable=handler_callable,
        _runtime_route=route,
    )


def _exact_selection(
    selection: contract.AgentRunSequentialResponseConstructionSelection,
) -> contract.AgentRunSequentialResponseConstructionSelection:
    if type(selection) is not contract.AgentRunSequentialResponseConstructionSelection:
        raise ValueError
    return contract.AgentRunSequentialResponseConstructionSelection(selection.payload)


def _exact_source_records(
    source_records: tuple[SourcePluginRecord, ...],
) -> tuple[SourcePluginRecord, ...]:
    if type(source_records) is not tuple or any(
        type(record) is not SourcePluginRecord for record in source_records
    ):
        raise ValueError
    return source_records


def _exact_source_record(
    records: tuple[SourcePluginRecord, ...],
    plugin_id: str,
) -> SourcePluginRecord:
    matches = tuple(
        record
        for record in records
        if type(record.manifest) is PluginManifest and record.manifest.id == plugin_id
    )
    if len(matches) != 1:
        raise ValueError
    return matches[0]


def _ordered_distinct_records(
    first: SourcePluginRecord,
    second: SourcePluginRecord,
) -> tuple[SourcePluginRecord, ...]:
    by_id = {first.manifest.id: first, second.manifest.id: second}
    return tuple(by_id[plugin_id] for plugin_id in sorted(by_id))


def _exact_selected_provider(
    runtime: PluginRuntimeLoadingResult,
    *,
    provider_id: str,
) -> ActiveCapabilityProviderDescriptor:
    registry = object.__getattribute__(runtime, "active_capabilities")
    if type(registry) is not ActiveCapabilityRegistry or not registry.sealed:
        raise ValueError
    matches = tuple(
        provider
        for provider in registry.descriptors_for(
            contract.AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_CAPABILITY_NAME
        )
        if type(provider) is ActiveCapabilityProviderDescriptor
        and provider.provider_id == provider_id
    )
    if len(matches) != 1:
        raise ValueError
    provider = matches[0]
    if (
        provider.capability_name != contract.AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_CAPABILITY_NAME
        or type(provider.risk_class) is not RiskClass
    ):
        raise ValueError
    return provider


def _require_provider_source_declaration(
    record: SourcePluginRecord,
    *,
    provider: ActiveCapabilityProviderDescriptor,
) -> None:
    matches = tuple(
        provided
        for provided in record.manifest.capabilities.provides
        if type(provided) is ProvidedCapability
        and provided.name == contract.AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_CAPABILITY_NAME
    )
    if len(matches) != 1 or matches[0].risk_class is not provider.risk_class:
        raise ValueError
    expected_reference = (
        contract.AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_CONTRACT_STEWARD_PLUGIN_ID,
        contract.AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_CONTRACT_ID,
        contract.AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_CONTRACT_DIGEST,
    )
    references = tuple(
        reference
        for reference in matches[0].contract_references
        if type(reference) is CapabilityContractReference
        and (
            reference.steward_plugin_id,
            reference.contract_id,
            reference.contract_digest,
        )
        == expected_reference
    )
    if len(references) != 1:
        raise ValueError


def _require_exact_package(
    records: tuple[SourcePluginRecord, ...],
) -> DeclaredCapabilityContractPackage:
    catalog = DeclaredCapabilityContractCatalog.from_source_records(records)
    matches = tuple(
        package
        for package in catalog.packages()
        if (
            package.declared_steward_plugin_id,
            package.contract_id,
        )
        == (
            contract.AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_CONTRACT_STEWARD_PLUGIN_ID,
            contract.AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_CONTRACT_ID,
        )
    )
    if len(matches) != 1 or type(matches[0]) is not DeclaredCapabilityContractPackage:
        raise ValueError
    package = matches[0]
    _require_contract_package_integrity(package)
    if (
        package.capability_name != contract.AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_CAPABILITY_NAME
        or package.contract_digest
        != contract.AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_CONTRACT_DIGEST
        or package.profile_id
        != contract.AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_SEMANTIC_PROFILE_ID
        or package.media_type != _SEMANTIC_PROFILE_MEDIA_TYPE
        or package.semantic_profile_digest
        != contract.AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_SEMANTIC_PROFILE_DIGEST
        or package.request_schema_id
        != contract.AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_REQUEST_SCHEMA_ID
        or package.request_schema_language != CAPABILITY_CONTRACT_SCHEMA_LANGUAGE
        or package.request_schema_digest
        != contract.AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_REQUEST_SCHEMA_DIGEST
        or package.response_schema_id
        != contract.AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_RESPONSE_SCHEMA_ID
        or package.response_schema_language != CAPABILITY_CONTRACT_SCHEMA_LANGUAGE
        or package.response_schema_digest
        != contract.AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_RESPONSE_SCHEMA_DIGEST
    ):
        raise ValueError
    return package


def _require_exact_reference(
    records: tuple[SourcePluginRecord, ...],
    *,
    provider_plugin_id: str,
) -> DeclaredCapabilityContractReference:
    catalog = DeclaredCapabilityContractCatalog.from_source_records(records)
    matches = tuple(
        reference
        for reference in catalog.references()
        if (
            reference.declaring_plugin_id,
            reference.direction,
            reference.capability_name,
            reference.declared_steward_plugin_id,
            reference.contract_id,
            reference.declared_contract_digest,
        )
        == (
            provider_plugin_id,
            CapabilityContractReferenceDirection.PROVIDES,
            contract.AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_CAPABILITY_NAME,
            contract.AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_CONTRACT_STEWARD_PLUGIN_ID,
            contract.AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_CONTRACT_ID,
            contract.AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_CONTRACT_DIGEST,
        )
    )
    if len(matches) != 1 or type(matches[0]) is not DeclaredCapabilityContractReference:
        raise ValueError
    reference = matches[0]
    if (
        not reference.reference_resolved
        or reference.failure_codes != ()
        or reference.available_contract_digest
        != contract.AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_CONTRACT_DIGEST
    ):
        raise ValueError
    return reference


def _require_exact_handler_shape(handler: object) -> None:
    _require_synchronous_handler(handler)
    chain = _bounded_wrapped_chain(handler)
    if any(type(candidate) is not FunctionType for candidate in chain):
        raise ValueError
    # Runtime loading installs one trusted ``functools.wraps`` host boundary,
    # whose raw shape is ``*args, **kwargs``.  The published signature follows
    # that bounded all-function chain to the exact provider function.
    signature = inspect.signature(handler)
    parameters = tuple(signature.parameters.values())
    if (
        len(parameters) != 1
        or parameters[0].kind
        not in {
            inspect.Parameter.POSITIONAL_ONLY,
            inspect.Parameter.POSITIONAL_OR_KEYWORD,
        }
        or parameters[0].default is not inspect.Parameter.empty
    ):
        raise ValueError


def _require_fixed_profile_and_configuration() -> None:
    if (
        contract.agent_run_sequential_response_construction_profile_revision()
        != contract.AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_PROFILE_REVISION
        or contract.agent_run_sequential_response_transform_configuration_digest()
        != contract.AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_CONFIGURATION_DIGEST
        or dict(contract.AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_CONFIGURATION) != {}
    ):
        raise ValueError


def _sink_adapter_for_origin(command_origin: str) -> str:
    if type(command_origin) is not str:
        raise ValueError
    if command_origin == LOCAL_CLI_COMMAND_ORIGIN:
        return contract.AGENT_RUN_SEQUENTIAL_PUBLIC_RESPONSE_LOCAL_CLI_SINK_ADAPTER_ID
    if command_origin == LOCAL_HTTP_COMMAND_ORIGIN:
        return contract.AGENT_RUN_SEQUENTIAL_PUBLIC_RESPONSE_LOCAL_HTTP_SINK_ADAPTER_ID
    raise ValueError


def _construction_display(
    *,
    selection: contract.AgentRunSequentialResponseConstructionSelection,
    stages: tuple[contract.AgentRunSequentialResponseConstructionStageDisplay, ...],
    sink_adapter_id: str,
) -> contract.AgentRunSequentialResponseConstructionDisplay:
    return contract.AgentRunSequentialResponseConstructionDisplay(
        {
            "schema_id": contract.AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_DISPLAY_SCHEMA_ID,
            "schema_version": 1,
            "profile_id": (contract.AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_EXPLICIT_PROFILE_ID),
            "profile_revision": (
                contract.AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_PROFILE_REVISION
            ),
            "selection": selection.payload,
            "selection_digest": (
                contract.agent_run_sequential_response_construction_selection_digest(selection)
            ),
            "source_adapter_id": contract.AGENT_RUN_SEQUENTIAL_RESPONSE_SOURCE_ADAPTER_ID,
            "source_response_schema_id": AGENT_RUN_SEQUENTIAL_RESPONSE_SCHEMA_ID,
            "construction_port_id": (contract.AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_PORT_ID),
            "subject_id": contract.AGENT_RUN_SEQUENTIAL_PUBLIC_TEXT_SUBJECT_SCHEMA_ID,
            "operator_capability_name": (
                contract.AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_CAPABILITY_NAME
            ),
            "operator_contract_id": (contract.AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_CONTRACT_ID),
            "operator_contract_digest": (
                contract.AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_CONTRACT_DIGEST
            ),
            "operator_request_schema_id": (
                contract.AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_REQUEST_SCHEMA_ID
            ),
            "operator_response_schema_id": (
                contract.AGENT_RUN_SEQUENTIAL_RESPONSE_TRANSFORM_RESPONSE_SCHEMA_ID
            ),
            "stages": [stage.payload for stage in stages],
            "execution_location": "local_same_process",
            "mediated_nested_effects": "none",
            "containment": "none",
            "purpose": contract.AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_PURPOSE,
            "gate_id": contract.AGENT_RUN_SEQUENTIAL_PUBLIC_RESPONSE_GATE_ID,
            "sink_contract_id": (
                contract.AGENT_RUN_SEQUENTIAL_PUBLIC_RESPONSE_DISCLOSURE_SCHEMA_ID
            ),
            "sink_adapter_id": sink_adapter_id,
            "command_result_schema_id": (
                contract.AGENT_RUN_SEQUENTIAL_CONSTRUCTED_COMMAND_RESULT_SCHEMA_ID
            ),
            "failure_policy": "withhold",
            "fallback_policy": "none",
            "retry_policy": "none",
        }
    )
