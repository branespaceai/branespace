"""Exact ADR-117/118 operator bindings for private construction custody."""

from __future__ import annotations

import inspect
from dataclasses import dataclass, field
from types import FunctionType

from branespace.app.services.plugin_runtime import (
    ActivatedPluginManifestDigest,
    PluginRuntimeLoadingResult,
    ProviderContractSidecarResult,
    ProviderHandlerReference,
)
from branespace.app.services.plugin_runtime.queries import (
    _ExactProviderRuntimeRouteSeal,
    _require_exact_provider_runtime_route_identity,
    _require_exact_provider_runtime_route_values,
    _revalidate_exact_provider_runtime_route,
    _seal_exact_provider_runtime_route,
)
from branespace.kernel.domain.capabilities.contract_declarations import (
    CapabilityContractInstanceValidationBudget,
)
from branespace.kernel.domain.construction_flows.plans import (
    ConstructionOperatorRuntimeIdentity,
    SealedConstructionPlan,
    SealedConstructionStage,
    stage_binding_commitment,
)
from branespace.kernel.domain.construction_flows.primitives import (
    ConstructionAdmissionReason,
    ConstructionHandlerShape,
    ConstructionInitiatorKind,
)
from branespace.kernel.services.capabilities.registry import (
    ActiveCapabilityProviderDescriptor,
)
from branespace.kernel.services.plugins.activation import manifest_contract_digest
from branespace.kernel.services.plugins.capability_contract_catalog import (
    DeclaredCapabilityContractPackage,
)
from branespace.kernel.services.plugins.source_catalog import SourcePluginRecord

from .contracts import (
    _ConstructionAuthorityPhase,
    _ConstructionHostAuthority,
    _ConstructionHostAuthorityCheck,
    _ConstructionOperatorConfiguration,
    _ConstructionSubjectCodec,
    _require_construction_json_budget,
)
from .operator_evidence import (
    _exact_activation,
    _exact_handler,
    _exact_provider,
    _exact_sidecar,
    _provider_record,
    _selected_contract_evidence,
    _selected_source_records,
)
from .runtime_fence import (
    _ConstructionRuntimeFence,
    _ConstructionRuntimeScope,
)

_BINDING_UNAVAILABLE = "construction_operator_binding_unavailable"


class ConstructionOperatorBindingUnavailable(RuntimeError):
    """Fixed content-free failure for one exact construction operator binding."""

    def __init__(self) -> None:
        super().__init__(_BINDING_UNAVAILABLE)


@dataclass(frozen=True, slots=True, repr=False, eq=False)
class _BoundConstructionOperator:
    plan: SealedConstructionPlan = field(repr=False)
    stage: SealedConstructionStage = field(repr=False)
    package: DeclaredCapabilityContractPackage = field(repr=False)
    provider: ActiveCapabilityProviderDescriptor = field(repr=False)
    activation: ActivatedPluginManifestDigest = field(repr=False)
    sidecar: ProviderContractSidecarResult = field(repr=False)
    handler: ProviderHandlerReference = field(repr=False, compare=False)
    configuration: _ConstructionOperatorConfiguration = field(repr=False, compare=False)
    codec: _ConstructionSubjectCodec = field(repr=False, compare=False)
    authority: _ConstructionHostAuthority = field(repr=False, compare=False)
    validation_budget: CapabilityContractInstanceValidationBudget = field(repr=False)
    _source_records: tuple[SourcePluginRecord, ...] = field(repr=False)
    _runtime_snapshot: PluginRuntimeLoadingResult = field(repr=False, compare=False)
    _runtime_fence: _ConstructionRuntimeFence = field(repr=False, compare=False)
    _handler_callable: object = field(repr=False, compare=False)
    _route_seal: _ExactProviderRuntimeRouteSeal = field(repr=False, compare=False)

    def __repr__(self) -> str:
        return (
            "<bound construction operator "
            f"ordinal={self.stage.selection.ordinal} "
            f"stage_id={self.stage.selection.stage_id!r}>"
        )


def _seal_construction_operator_binding(
    *,
    plan: SealedConstructionPlan,
    stage: SealedConstructionStage,
    source_records: tuple[SourcePluginRecord, ...],
    runtime_fence: _ConstructionRuntimeFence,
    configuration: _ConstructionOperatorConfiguration,
    codec: _ConstructionSubjectCodec,
    authority: _ConstructionHostAuthority,
    validation_budget: CapabilityContractInstanceValidationBudget,
) -> _BoundConstructionOperator:
    """Seal one exact contextless provider before the source may yield X0."""

    binding: _BoundConstructionOperator | None = None
    failed = False
    try:
        if (
            type(plan) is not SealedConstructionPlan
            or type(stage) is not SealedConstructionStage
            or type(runtime_fence) is not _ConstructionRuntimeFence
            or type(configuration) is not _ConstructionOperatorConfiguration
            or type(authority) is not _ConstructionHostAuthority
            or type(validation_budget) is not CapabilityContractInstanceValidationBudget
        ):
            raise ValueError
        _require_construction_json_budget(validation_budget)
        runtime_snapshot = runtime_fence.runtime_snapshot
        _require_stage_in_plan(plan=plan, stage=stage)
        operator = stage.selection.operator
        _require_operator_shape(operator)
        if configuration.commitment != stage.selection.configuration_commitment:
            raise ValueError
        if authority.binding != stage.selection.reveal_authority:
            raise ValueError
        if authority.initiator is not plan.initiator:
            raise ValueError
        _require_codec(codec, plan=plan)
        records = _selected_source_records(source_records, operator=operator)
        package, _reference = _selected_contract_evidence(records, operator=operator)
        provider = _exact_provider(runtime_snapshot, operator=operator)
        activation = _exact_activation(runtime_snapshot, operator=operator)
        sidecar = _exact_sidecar(runtime_snapshot, operator=operator)
        handler = _exact_handler(runtime_snapshot, operator=operator)
        _require_synchronous_handler(object.__getattribute__(handler, "handler"))
        if manifest_contract_digest(_provider_record(records, operator).manifest) != (
            operator.activated_manifest_digest.value
        ):
            raise ValueError
        route_seal = _seal_exact_provider_runtime_route(
            runtime_snapshot=runtime_snapshot,
            provider_id=operator.provider_id,
            provider_plugin_id=operator.provider_plugin_id,
            capability_name=operator.capability_name,
            risk_class=operator.risk_class,
            contract_steward_plugin_id=operator.operator_contract.steward_id,
            contract_id=operator.operator_contract.contract_id,
            contract_digest=operator.operator_contract.contract_digest.value,
            require_context=False,
        )
        binding = _BoundConstructionOperator(
            plan=plan,
            stage=stage,
            package=package,
            provider=provider,
            activation=activation,
            sidecar=sidecar,
            handler=handler,
            configuration=configuration,
            codec=codec,
            authority=authority,
            validation_budget=validation_budget,
            _source_records=records,
            _runtime_snapshot=runtime_snapshot,
            _runtime_fence=runtime_fence,
            _handler_callable=object.__getattribute__(handler, "handler"),
            _route_seal=route_seal,
        )
        if (
            _revalidate_construction_operator_binding(
                binding,
                phase=_ConstructionAuthorityPhase.PREPARATION,
            )
            is not ConstructionAdmissionReason.CURRENT
        ):
            raise ValueError
    except BaseException:
        failed = True
    if failed or binding is None:
        raise ConstructionOperatorBindingUnavailable
    return binding


def _revalidate_construction_operator_binding(
    binding: _BoundConstructionOperator,
    *,
    phase: _ConstructionAuthorityPhase = _ConstructionAuthorityPhase.REVEAL,
    runtime_scope: _ConstructionRuntimeScope | None = None,
) -> ConstructionAdmissionReason:
    """Rejoin exact source, route, configuration, and host reveal authority."""

    try:
        if (
            type(binding) is not _BoundConstructionOperator
            or type(phase) is not _ConstructionAuthorityPhase
        ):
            return ConstructionAdmissionReason.IDENTITY_DRIFT
        plan = binding.plan
        stage = binding.stage
        operator = stage.selection.operator
        if (
            not binding._runtime_fence.static_current()
            or binding._runtime_fence.runtime_snapshot is not binding._runtime_snapshot
            or (runtime_scope is not None and not binding._runtime_fence.current(runtime_scope))
        ):
            return ConstructionAdmissionReason.UNAVAILABLE
        _require_stage_in_plan(plan=plan, stage=stage)
        _require_operator_shape(operator)
        _require_codec(binding.codec, plan=plan)
        if binding.authority.initiator is not plan.initiator:
            return ConstructionAdmissionReason.IDENTITY_DRIFT
        if binding.authority.binding != stage.selection.reveal_authority:
            return ConstructionAdmissionReason.IDENTITY_DRIFT
        if binding.configuration.commitment != stage.selection.configuration_commitment:
            return ConstructionAdmissionReason.IDENTITY_DRIFT
        actual_configuration_commitment = binding.configuration.committer.commit(
            binding.configuration.payload
        )
        if (
            binding.configuration.validator.validate(binding.configuration.payload) is not True
            or type(actual_configuration_commitment)
            is not type(stage.selection.configuration_commitment)
            or actual_configuration_commitment != stage.selection.configuration_commitment
        ):
            return ConstructionAdmissionReason.IDENTITY_DRIFT
        package, _reference = _selected_contract_evidence(
            binding._source_records,
            operator=operator,
        )
        if package != binding.package:
            return ConstructionAdmissionReason.IDENTITY_DRIFT
        if (
            _exact_provider(binding._runtime_snapshot, operator=operator) is not binding.provider
            or _exact_activation(binding._runtime_snapshot, operator=operator)
            is not binding.activation
            or _exact_sidecar(binding._runtime_snapshot, operator=operator) is not binding.sidecar
            or _exact_handler(binding._runtime_snapshot, operator=operator) is not binding.handler
            or object.__getattribute__(binding.handler, "handler") is not binding._handler_callable
            or binding.handler.accepts_context is not False
        ):
            return ConstructionAdmissionReason.IDENTITY_DRIFT
        _require_synchronous_handler(binding._handler_callable)
        _require_exact_provider_runtime_route_identity(
            seal=binding._route_seal,
            provider_id=operator.provider_id,
            provider_plugin_id=operator.provider_plugin_id,
            capability_name=operator.capability_name,
            risk_class=operator.risk_class,
            contract_steward_plugin_id=operator.operator_contract.steward_id,
            contract_id=operator.operator_contract.contract_id,
            contract_digest=operator.operator_contract.contract_digest.value,
            require_context=False,
        )
        _require_exact_provider_runtime_route_values(
            seal=binding._route_seal,
            provider=binding.provider,
            activation=binding.activation,
            sidecar=binding.sidecar,
        )
        _revalidate_exact_provider_runtime_route(
            runtime_snapshot=binding._runtime_snapshot,
            seal=binding._route_seal,
        )
    except BaseException:
        return ConstructionAdmissionReason.IDENTITY_DRIFT
    try:
        reason = binding.authority.revalidator.revalidate(
            _ConstructionHostAuthorityCheck(phase=phase, plan=plan, stage=stage)
        )
    except BaseException:
        return ConstructionAdmissionReason.UNAVAILABLE
    if reason not in (
        ConstructionAdmissionReason.CURRENT,
        ConstructionAdmissionReason.AUTHORITY_DENIED,
        ConstructionAdmissionReason.UNAVAILABLE,
    ):
        return ConstructionAdmissionReason.UNAVAILABLE
    return reason


def _require_stage_in_plan(
    *,
    plan: SealedConstructionPlan,
    stage: SealedConstructionStage,
) -> None:
    ordinal = stage.selection.ordinal
    if (
        plan.initiator.kind is not ConstructionInitiatorKind.HOST
        or ordinal <= 0
        or ordinal > len(plan.stages)
        or plan.stages[ordinal - 1] is not stage
        or stage.binding_commitment != stage_binding_commitment(stage.selection)
    ):
        raise ValueError


def _require_operator_shape(operator: ConstructionOperatorRuntimeIdentity) -> None:
    if (
        type(operator) is not ConstructionOperatorRuntimeIdentity
        or operator.handler_shape is not ConstructionHandlerShape.IMMUTABLE_SUBJECT_TRANSFORM_V1
        or operator.input_subject_contract != operator.output_subject_contract
    ):
        raise ValueError


def _require_codec(
    codec: _ConstructionSubjectCodec,
    *,
    plan: SealedConstructionPlan,
) -> None:
    if getattr(codec, "subject_contract", None) != plan.subject_contract:
        raise ValueError
    for name in (
        "validate_snapshot",
        "encode_request",
        "decode_response",
    ):
        if not callable(getattr(codec, name, None)):
            raise ValueError


def _require_synchronous_handler(handler: object) -> None:
    if type(handler) is not FunctionType:
        raise ValueError
    for unwrapped in _bounded_wrapped_chain(handler):
        if type(unwrapped) is not FunctionType or (
            inspect.iscoroutinefunction(unwrapped)
            or inspect.isgeneratorfunction(unwrapped)
            or inspect.isasyncgenfunction(unwrapped)
        ):
            raise ValueError


def _bounded_wrapped_chain(value: object) -> tuple[object, ...]:
    chain: list[object] = []
    seen: set[int] = set()
    current = value
    while len(chain) < 32:
        if type(current) is not FunctionType:
            raise ValueError
        identity = id(current)
        if identity in seen:
            raise ValueError
        seen.add(identity)
        chain.append(current)
        wrapped = getattr(current, "__wrapped__", None)
        if wrapped is None:
            return tuple(chain)
        current = wrapped
    raise ValueError
