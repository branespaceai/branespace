"""Exact package, runtime, and per-call authority evidence for ADR-141."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field

from branespace.app.runtime.plugins.artifacts import verify_plugin_runtime_artifact_stage
from branespace.app.runtime.plugins.sources import discover_source_plugins
from branespace.app.services.extensions.runtime import (
    ActivatedPluginManifestDigest,
    ProviderContractSidecarResult,
)
from branespace.kernel.domain.construction_flows.plans import (
    ConstructionOperatorRuntimeIdentity,
    SealedConstructionPlan,
    SealedConstructionStage,
)
from branespace.kernel.domain.construction_flows.primitives import (
    CONSTRUCTION_TRANSFORM_CAPABILITY_NAME,
    CONSTRUCTION_TRANSFORM_REQUIRED_RISK_CLASS,
    ConstructionAdmissionReason,
    ConstructionAuthorityBinding,
    ConstructionContractIdentity,
    ConstructionHandlerShape,
    ConstructionInitiatorKind,
    ConstructionOperationId,
    Sha256Digest,
)
from branespace.kernel.domain.extensions.plugins import PluginManifest, ProvidedCapability
from branespace.kernel.services.capabilities.registry import (
    ActiveCapabilityProviderDescriptor,
    ActiveCapabilityRegistry,
)
from branespace.kernel.services.construction_flows.planning import ConstructionPlanPolicy
from branespace.kernel.services.extensions.plugins.activation import manifest_contract_digest
from branespace.kernel.services.extensions.plugins.capability_contract_catalog import (
    DeclaredCapabilityContractCatalog,
    DeclaredCapabilityContractPackage,
)
from branespace.kernel.services.extensions.plugins.source_catalog import SourcePluginRecord

from .contracts import (
    _ConstructionAuthorityPhase,
    _ConstructionHostAuthorityCheck,
)
from .exact_subject_codec import ExactConstructionSubjectCodec
from .exact_subjects import (
    ExactConstructionSubjectCandidate,
    ExactConstructionSubjectRequest,
)
from .operator_bindings import (
    _AdmittedMountedConstructionRouteSeal,
    _revalidate_admitted_mounted_construction_route,
    _seal_admitted_mounted_construction_route,
)
from .operator_evidence import (
    _exact_activation,
    _exact_provider,
    _exact_sidecar,
)
from .runtime_fence import _ConstructionRuntimeFence

_COMMAND_ID = "kernel.construction_flows.construct_exact_subject"
_PROFILE_ID = "construction.exact_subject.explicit.v1"
_SOURCE_ADAPTER_ID = "construction.exact_subject.canonical_envelope_source.v1"
_PORT_ID = "construction.exact_subject.before_local_disclosure.v1"
_AUTHORITY_ID = "construction.exact_subject.host_authority.v1"
_GATE_ID = "construction.exact_subject.local_disclosure_gate.v1"
_SINK_CONTRACT_ID = "construction.exact_subject.local_disclosure.v1"
_SINK_ADAPTER_ID = "construction.exact_subject.local_return_sink.v1"


@dataclass(frozen=True, slots=True, repr=False, eq=False)
class _ExactConstructionOperatorEvidence:
    operator: ConstructionOperatorRuntimeIdentity
    source_records: tuple[SourcePluginRecord, ...] = field(repr=False)
    provider: ActiveCapabilityProviderDescriptor = field(repr=False)
    activation: ActivatedPluginManifestDigest = field(repr=False)
    sidecar: ProviderContractSidecarResult = field(repr=False)
    mounted_route: _AdmittedMountedConstructionRouteSeal = field(
        repr=False,
        compare=False,
    )

    def __repr__(self) -> str:
        return f"<exact construction operator provider_id={self.operator.provider_id!r}>"


class _ExactConstructionOperationCurrentness:
    __slots__ = (
        "_authority",
        "_codec",
        "_command_origin",
        "_destination_scope",
        "_distinct_evidence",
        "_evidence",
        "_package",
        "_package_request_schema",
        "_package_response_schema",
        "_package_scalars",
        "_plan",
        "_plan_references",
        "_request",
        "_request_operator_provider_ids",
        "_request_subject",
        "_request_subject_payload",
        "_runtime_fence",
        "_initiator_id",
    )

    def __init__(
        self,
        *,
        request: ExactConstructionSubjectRequest,
        package: DeclaredCapabilityContractPackage,
        evidence: tuple[_ExactConstructionOperatorEvidence, ...],
        runtime_fence: _ConstructionRuntimeFence,
        codec: ExactConstructionSubjectCodec,
        authority: ConstructionAuthorityBinding,
        destination_scope: Sha256Digest,
        command_origin: str,
        initiator_id: str,
    ) -> None:
        self._request = request
        self._request_subject = request.subject
        self._request_subject_payload = request.subject.payload
        self._request_operator_provider_ids = request.operator_provider_ids
        self._package = package
        self._package_scalars = _package_scalar_identity(package)
        self._package_request_schema = package.request_schema
        self._package_response_schema = package.response_schema
        self._evidence = evidence
        self._distinct_evidence = _distinct_operator_evidence(evidence)
        self._runtime_fence = runtime_fence
        self._codec = codec
        self._authority = authority
        self._destination_scope = destination_scope
        self._command_origin = command_origin
        self._initiator_id = initiator_id
        self._plan: SealedConstructionPlan | None = None
        self._plan_references: tuple[object, ...] | None = None

    def bind_plan(self, plan: SealedConstructionPlan) -> None:
        if type(plan) is not SealedConstructionPlan or self._plan is not None:
            raise ValueError
        self._plan = plan
        if self.current(plan) is not ConstructionAdmissionReason.CURRENT:
            self._plan = None
            raise ValueError
        self._plan_references = _plan_reference_identity(plan)

    def current(self, plan: SealedConstructionPlan) -> ConstructionAdmissionReason:
        return self._current(plan, retained_evidence=self._distinct_evidence)

    def _current(
        self,
        plan: SealedConstructionPlan,
        *,
        retained_evidence: tuple[_ExactConstructionOperatorEvidence, ...],
    ) -> ConstructionAdmissionReason:
        if type(plan) is not SealedConstructionPlan or plan is not self._plan:
            return ConstructionAdmissionReason.IDENTITY_DRIFT
        admission = self._plan_references is None
        if not admission and not _same_reference_identity(
            _plan_reference_identity(plan),
            self._plan_references,
        ):
            return ConstructionAdmissionReason.IDENTITY_DRIFT
        runtime_reason = self._runtime_fence.static_currentness_reason()
        if runtime_reason is not ConstructionAdmissionReason.CURRENT:
            return runtime_reason
        try:
            if admission:
                ConstructionPlanPolicy.require_ready(plan)
            if (
                plan.initiator.kind is not ConstructionInitiatorKind.HOST
                or plan.initiator.initiator_id != self._initiator_id
                or plan.initiator.initiator_revision
                != _initiator_revision(
                    command_origin=self._command_origin,
                    initiator_id=self._initiator_id,
                )
                or plan.initiator.authority != self._authority
                or plan.source.authority != self._authority
                or plan.gate.authority != self._authority
                or plan.sink.authority != self._authority
                or plan.sink.destination_scope_commitment != self._destination_scope
                or plan.subject_contract != self._codec.subject_contract
                or plan.subject_contract != self._request.subject.subject_contract
                or self._request.subject.contract_schema_id != self._codec.request_schema_id
                or self._request.subject is not self._request_subject
                or self._request.subject.payload is not self._request_subject_payload
                or self._request.operator_provider_ids is not self._request_operator_provider_ids
            ):
                raise ValueError
            if admission and tuple(stage.selection.reveal_authority for stage in plan.stages) != (
                self._authority,
            ) * len(plan.stages):
                raise ValueError
            if (
                self._codec.package is not self._package
                or self._package.request_schema is not self._package_request_schema
                or self._package.response_schema is not self._package_response_schema
                or _package_scalar_identity(self._package) != self._package_scalars
            ):
                raise ValueError
            for retained in retained_evidence:
                reason = _operator_evidence_current(
                    retained,
                    runtime_fence=self._runtime_fence,
                )
                if reason is not ConstructionAdmissionReason.CURRENT:
                    return reason
            if admission:
                if self._destination_scope != _destination_scope_commitment(
                    operation_id=plan.operation_id,
                    request=self._request,
                    command_origin=self._command_origin,
                    initiator_id=self._initiator_id,
                ):
                    raise ValueError
                expected_scope = _authority_scope_commitment(
                    operation_id=plan.operation_id,
                    request=self._request,
                    evidence=self._evidence,
                    destination_scope=self._destination_scope,
                    command_origin=self._command_origin,
                    initiator_id=self._initiator_id,
                )
                if expected_scope != self._authority.scope_commitment:
                    raise ValueError
        except ValueError:
            return ConstructionAdmissionReason.IDENTITY_DRIFT
        except BaseException:
            return ConstructionAdmissionReason.UNAVAILABLE
        return ConstructionAdmissionReason.CURRENT

    def revalidate(
        self,
        check: _ConstructionHostAuthorityCheck,
    ) -> ConstructionAdmissionReason:
        try:
            if (
                type(check) is not _ConstructionHostAuthorityCheck
                or type(check.phase) is not _ConstructionAuthorityPhase
                or check.plan is not self._plan
                or not _exact_stage_in_plan(check.plan, check.stage)
            ):
                return ConstructionAdmissionReason.IDENTITY_DRIFT
            retained = self._evidence[check.stage.selection.ordinal - 1]
        except BaseException:
            return ConstructionAdmissionReason.UNAVAILABLE
        # ADR-124 reveal authority is ordinal-local: rejoin only the exact
        # provider about to receive content. Whole-history currentness remains
        # mandatory before X0 and at the gate/sink release boundaries.
        return self._current(check.plan, retained_evidence=(retained,))


def _operation_evidence(
    *,
    request: ExactConstructionSubjectRequest,
    source_records: tuple[SourcePluginRecord, ...],
    runtime_fence: _ConstructionRuntimeFence,
    provider_ids: tuple[str, ...] | None = None,
) -> tuple[DeclaredCapabilityContractPackage, tuple[_ExactConstructionOperatorEvidence, ...]]:
    retained_records = _exact_source_records(source_records)
    discovery = discover_source_plugins(runtime_fence.source_roots)
    package, evidence = _resolved_operation_evidence(
        request=request,
        source_records=discovery.records,
        runtime_fence=runtime_fence,
        provider_ids=provider_ids,
    )
    distinct_evidence = _distinct_operator_evidence(evidence)
    selected_ids = {
        request.subject.subject_contract.steward_id,
        *(item.operator.provider_plugin_id for item in distinct_evidence),
    }
    retained = {
        plugin_id: _exact_source_record(retained_records, plugin_id) for plugin_id in selected_ids
    }
    retained_paths = {record.manifest_path for record in retained.values()}
    if any(error.manifest_path in retained_paths for error in discovery.errors) or any(
        conflict.canonical_id in selected_ids for conflict in discovery.conflicts
    ):
        raise ValueError
    for plugin_id in selected_ids:
        fresh = _exact_source_record(discovery.records, plugin_id)
        expected = retained[plugin_id]
        if (
            fresh.source_root != expected.source_root
            or fresh.manifest_path != expected.manifest_path
            or fresh.manifest != expected.manifest
        ):
            raise ValueError
    return package, evidence


def _resolved_operation_evidence(
    *,
    request: ExactConstructionSubjectRequest,
    source_records: tuple[SourcePluginRecord, ...],
    runtime_fence: _ConstructionRuntimeFence,
    provider_ids: tuple[str, ...] | None,
) -> tuple[DeclaredCapabilityContractPackage, tuple[_ExactConstructionOperatorEvidence, ...]]:
    package = _exact_package(request.subject, source_records)
    codec = ExactConstructionSubjectCodec.from_package(package)
    if (
        codec.subject_contract != request.subject.subject_contract
        or codec.request_schema_id != request.subject.contract_schema_id
    ):
        raise ValueError
    steward_record = _exact_source_record(
        source_records,
        request.subject.subject_contract.steward_id,
    )
    selected_provider_ids = (
        request.operator_provider_ids if provider_ids is None else _exact_provider_ids(provider_ids)
    )
    if provider_ids is not None and any(
        provider_id not in request.operator_provider_ids for provider_id in selected_provider_ids
    ):
        raise ValueError
    resolved = {
        provider_id: _resolve_operator(
            provider_id=provider_id,
            package=package,
            steward_record=steward_record,
            source_records=source_records,
            runtime_fence=runtime_fence,
        )
        for provider_id in dict.fromkeys(selected_provider_ids)
    }
    evidence = tuple(resolved[provider_id] for provider_id in selected_provider_ids)
    return package, evidence


def _resolve_operator(
    *,
    provider_id: str,
    package: DeclaredCapabilityContractPackage,
    steward_record: SourcePluginRecord,
    source_records: tuple[SourcePluginRecord, ...],
    runtime_fence: _ConstructionRuntimeFence,
) -> _ExactConstructionOperatorEvidence:
    runtime = runtime_fence.runtime_snapshot
    registry = object.__getattribute__(runtime, "active_capabilities")
    if type(registry) is not ActiveCapabilityRegistry or not registry.sealed:
        raise ValueError
    matches = tuple(
        provider
        for provider in registry.descriptors_for(CONSTRUCTION_TRANSFORM_CAPABILITY_NAME)
        if type(provider) is ActiveCapabilityProviderDescriptor
        and provider.provider_id == provider_id
    )
    if len(matches) != 1:
        raise ValueError
    provider = matches[0]
    if (
        provider.capability_name != CONSTRUCTION_TRANSFORM_CAPABILITY_NAME
        or provider.risk_class is not CONSTRUCTION_TRANSFORM_REQUIRED_RISK_CLASS
    ):
        raise ValueError
    provider_record = _exact_source_record(source_records, provider.provider_plugin_id)
    _require_provider_declaration(provider_record, package=package)
    selected_records = _ordered_distinct_records(steward_record, provider_record)

    activations = tuple(
        activation
        for activation in runtime.activated_manifest_digests
        if type(activation) is ActivatedPluginManifestDigest
        and activation.plugin_id == provider.provider_plugin_id
    )
    if len(activations) != 1 or type(activations[0].runtime_artifact_revision) is not str:
        raise ValueError
    activation = activations[0]
    if manifest_contract_digest(provider_record.manifest) != activation.manifest_digest:
        raise ValueError
    artifacts = verify_plugin_runtime_artifact_stage(
        app_home=runtime_fence.app_home,
        plugin_id=provider.provider_plugin_id,
        runtime_artifact_revision=activation.runtime_artifact_revision,
    )
    if (
        not provider_record.manifest.runtime_artifacts
        or tuple(artifact.path for artifact in artifacts.artifacts)
        != provider_record.manifest.runtime_artifacts
    ):
        raise ValueError

    subject_contract = ConstructionContractIdentity(
        steward_id=package.declared_steward_plugin_id,
        contract_id=package.contract_id,
        contract_digest=Sha256Digest(package.contract_digest),
    )
    operator = ConstructionOperatorRuntimeIdentity(
        provider_id=provider.provider_id,
        provider_plugin_id=provider.provider_plugin_id,
        capability_name=CONSTRUCTION_TRANSFORM_CAPABILITY_NAME,
        risk_class=CONSTRUCTION_TRANSFORM_REQUIRED_RISK_CLASS,
        activated_manifest_digest=Sha256Digest(activation.manifest_digest),
        runtime_artifact_revision=Sha256Digest(activation.runtime_artifact_revision),
        operator_contract=subject_contract,
        transform_protocol=subject_contract,
        input_subject_contract=subject_contract,
        output_subject_contract=subject_contract,
        handler_shape=ConstructionHandlerShape.FROZEN_MAPPING_TRANSFORM_V1,
    )
    exact_provider = _exact_provider(runtime, operator=operator)
    exact_activation = _exact_activation(runtime, operator=operator)
    exact_sidecar = _exact_sidecar(runtime, operator=operator)
    if exact_provider is not provider or exact_activation is not activation:
        raise ValueError
    same_provider_sidecars = tuple(
        sidecar
        for sidecar in runtime.provider_contract_sidecars
        if type(sidecar) is ProviderContractSidecarResult
        and (
            sidecar.provider_id,
            sidecar.provider_plugin_id,
            sidecar.capability_name,
        )
        == (
            provider.provider_id,
            provider.provider_plugin_id,
            CONSTRUCTION_TRANSFORM_CAPABILITY_NAME,
        )
    )
    if len(same_provider_sidecars) != 1 or same_provider_sidecars[0] is not exact_sidecar:
        raise ValueError
    mounted_route = _seal_admitted_mounted_construction_route(
        runtime_snapshot=runtime,
        operator=operator,
        verified_artifacts=artifacts.artifacts,
        expected_artifact_paths=provider_record.manifest.runtime_artifacts,
    )
    return _ExactConstructionOperatorEvidence(
        operator=operator,
        source_records=selected_records,
        provider=provider,
        activation=activation,
        sidecar=exact_sidecar,
        mounted_route=mounted_route,
    )


def _exact_package(
    candidate: ExactConstructionSubjectCandidate,
    source_records: tuple[SourcePluginRecord, ...],
) -> DeclaredCapabilityContractPackage:
    steward_record = _exact_source_record(
        source_records,
        candidate.subject_contract.steward_id,
    )
    catalog = DeclaredCapabilityContractCatalog.from_source_records((steward_record,))
    if not catalog.structurally_valid():
        raise ValueError
    matches = tuple(
        package
        for package in catalog.packages()
        if (
            package.declared_steward_plugin_id,
            package.contract_id,
            package.contract_digest,
            package.capability_name,
            package.request_schema_id,
        )
        == (
            candidate.subject_contract.steward_id,
            candidate.subject_contract.contract_id,
            candidate.subject_contract.contract_digest.value,
            CONSTRUCTION_TRANSFORM_CAPABILITY_NAME,
            candidate.contract_schema_id,
        )
    )
    if len(matches) != 1 or type(matches[0]) is not DeclaredCapabilityContractPackage:
        raise ValueError
    ExactConstructionSubjectCodec.from_package(matches[0])
    return matches[0]


def _require_provider_declaration(
    record: SourcePluginRecord,
    *,
    package: DeclaredCapabilityContractPackage,
) -> None:
    matches = tuple(
        provided
        for provided in record.manifest.capabilities.provides
        if type(provided) is ProvidedCapability
        and provided.name == CONSTRUCTION_TRANSFORM_CAPABILITY_NAME
    )
    if len(matches) != 1 or matches[0].risk_class is not CONSTRUCTION_TRANSFORM_REQUIRED_RISK_CLASS:
        raise ValueError
    references = tuple(
        reference
        for reference in matches[0].contract_references
        if (
            reference.steward_plugin_id,
            reference.contract_id,
            reference.contract_digest,
        )
        == (
            package.declared_steward_plugin_id,
            package.contract_id,
            package.contract_digest,
        )
    )
    if len(references) != 1:
        raise ValueError


def _exact_source_records(
    records: tuple[SourcePluginRecord, ...],
) -> tuple[SourcePluginRecord, ...]:
    if (
        type(records) is not tuple
        or any(type(record) is not SourcePluginRecord for record in records)
        or len({record.manifest.id for record in records}) != len(records)
    ):
        raise ValueError
    return records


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


def _same_operator_evidence(
    current: _ExactConstructionOperatorEvidence,
    retained: _ExactConstructionOperatorEvidence,
) -> bool:
    return (
        current.operator == retained.operator
        and current.source_records == retained.source_records
        and current.provider is retained.provider
        and current.activation is retained.activation
        and current.sidecar is retained.sidecar
        and current.mounted_route is retained.mounted_route
    )


def _operator_evidence_current(
    retained: _ExactConstructionOperatorEvidence,
    *,
    runtime_fence: _ConstructionRuntimeFence,
) -> ConstructionAdmissionReason:
    if type(retained) is not _ExactConstructionOperatorEvidence:
        return ConstructionAdmissionReason.IDENTITY_DRIFT
    return _revalidate_admitted_mounted_construction_route(
        runtime_snapshot=runtime_fence.runtime_snapshot,
        operator=retained.operator,
        seal=retained.mounted_route,
    )


def _package_scalar_identity(
    package: DeclaredCapabilityContractPackage,
) -> tuple[str, ...]:
    if type(package) is not DeclaredCapabilityContractPackage:
        raise ValueError
    return (
        package.source_root,
        package.manifest_path,
        package.declared_steward_plugin_id,
        package.contract_id,
        package.capability_name,
        package.contract_digest,
        package.profile_id,
        package.media_type,
        package.semantic_profile_document,
        package.semantic_profile_digest,
        package.request_schema_id,
        package.request_schema_language,
        package.request_schema_digest,
        package.response_schema_id,
        package.response_schema_language,
        package.response_schema_digest,
    )


def _plan_reference_identity(plan: SealedConstructionPlan) -> tuple[object, ...]:
    if type(plan) is not SealedConstructionPlan:
        raise ValueError
    return (
        plan.operation_id,
        plan.initiator,
        plan.initiator_binding_commitment,
        plan.profile,
        plan.source,
        plan.source_binding_commitment,
        plan.port,
        plan.subject_contract,
        plan.stages,
        plan.gate,
        plan.gate_binding_commitment,
        plan.sink,
        plan.sink_binding_commitment,
        plan.failure_policy,
        plan.plan_commitment,
    )


def _same_reference_identity(
    current: tuple[object, ...],
    retained: tuple[object, ...],
) -> bool:
    return len(current) == len(retained) and all(
        left is right for left, right in zip(current, retained, strict=True)
    )


def _distinct_operator_evidence(
    evidence: tuple[_ExactConstructionOperatorEvidence, ...],
) -> tuple[_ExactConstructionOperatorEvidence, ...]:
    if type(evidence) is not tuple or any(
        type(item) is not _ExactConstructionOperatorEvidence for item in evidence
    ):
        raise ValueError
    distinct: dict[str, _ExactConstructionOperatorEvidence] = {}
    for item in evidence:
        provider_id = item.operator.provider_id
        retained = distinct.get(provider_id)
        if retained is None:
            distinct[provider_id] = item
        elif not _same_operator_evidence(item, retained):
            raise ValueError
    return tuple(distinct.values())


def _exact_provider_ids(provider_ids: tuple[str, ...]) -> tuple[str, ...]:
    if type(provider_ids) is not tuple or any(
        type(provider_id) is not str for provider_id in provider_ids
    ):
        raise ValueError
    return provider_ids


def _exact_stage_in_plan(plan: SealedConstructionPlan, stage: SealedConstructionStage) -> bool:
    if type(plan) is not SealedConstructionPlan or type(stage) is not SealedConstructionStage:
        return False
    ordinal = stage.selection.ordinal
    return (
        type(ordinal) is int
        and 1 <= ordinal <= len(plan.stages)
        and plan.stages[ordinal - 1] is stage
    )


def _empty_configuration_commitment() -> Sha256Digest:
    return _commit_fields("construction.exact_subject.empty_configuration", ())


def _destination_scope_commitment(
    *,
    operation_id: ConstructionOperationId,
    request: ExactConstructionSubjectRequest,
    command_origin: str,
    initiator_id: str,
) -> Sha256Digest:
    return _commit_fields(
        "construction.exact_subject.local_destination",
        (
            operation_id.value,
            _COMMAND_ID,
            command_origin,
            initiator_id,
            _SINK_CONTRACT_ID,
            _SINK_ADAPTER_ID,
            request.subject.subject_contract.steward_id,
            request.subject.subject_contract.contract_id,
            request.subject.subject_contract.contract_digest.value,
        ),
    )


def _authority_scope_commitment(
    *,
    operation_id: ConstructionOperationId,
    request: ExactConstructionSubjectRequest,
    evidence: tuple[_ExactConstructionOperatorEvidence, ...],
    destination_scope: Sha256Digest,
    command_origin: str,
    initiator_id: str,
) -> Sha256Digest:
    fields: list[str] = [
        operation_id.value,
        _COMMAND_ID,
        command_origin,
        initiator_id,
        _PROFILE_ID,
        _PORT_ID,
        _GATE_ID,
        _SINK_CONTRACT_ID,
        _SINK_ADAPTER_ID,
        destination_scope.value,
        request.subject.subject_contract.steward_id,
        request.subject.subject_contract.contract_id,
        request.subject.subject_contract.contract_digest.value,
        request.subject.contract_schema_id,
    ]
    for ordinal, item in enumerate(evidence, start=1):
        operator = item.operator
        fields.extend(
            (
                str(ordinal),
                operator.provider_id,
                operator.provider_plugin_id,
                operator.capability_name,
                operator.risk_class.value,
                operator.activated_manifest_digest.value,
                operator.runtime_artifact_revision.value,
                item.sidecar.steward_plugin_id,
                item.sidecar.contract_id,
                item.sidecar.contract_digest,
            )
        )
    return _commit_fields("construction.exact_subject.host_authority", tuple(fields))


def _initiator_revision(*, command_origin: str, initiator_id: str) -> Sha256Digest:
    return _commit_fields(
        "construction.exact_subject.command_initiator",
        (_COMMAND_ID, command_origin, initiator_id),
    )


def _commit_fields(domain: str, fields: tuple[str, ...]) -> Sha256Digest:
    digest = hashlib.sha256()
    for value in (domain, *fields):
        encoded = value.encode("utf-8", errors="strict")
        digest.update(len(encoded).to_bytes(8, "big"))
        digest.update(encoded)
    return Sha256Digest("sha256:" + digest.hexdigest())


__all__ = ()
