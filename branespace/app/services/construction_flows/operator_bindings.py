"""Exact ADR-117/118 operator bindings for private construction custody."""

from __future__ import annotations

import hashlib
import inspect
from dataclasses import dataclass, field
from types import FunctionType

from branespace.app.runtime.plugins.artifacts import PluginRuntimeArtifactSnapshot
from branespace.app.services.extensions.runtime import (
    ActivatedPluginManifestDigest,
    PluginRuntimeLoadingResult,
    ProviderContractSidecarResult,
    ProviderHandlerReference,
)
from branespace.app.services.extensions.runtime.loading.queries import (
    _ExactProviderRuntimeRouteSeal,
    _ExactProviderRuntimeRouteUnavailable,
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
from branespace.kernel.domain.extensions.runtime_artifacts import RuntimeArtifactFile
from branespace.kernel.services.capabilities.registry import (
    ActiveCapabilityProviderDescriptor,
)
from branespace.kernel.services.extensions.plugins.activation import manifest_contract_digest
from branespace.kernel.services.extensions.plugins.capability_contract_catalog import (
    DeclaredCapabilityContractPackage,
)
from branespace.kernel.services.extensions.plugins.source_catalog import SourcePluginRecord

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
_EMPTY_CLOSURE_CELL = object()


class ConstructionOperatorBindingUnavailable(RuntimeError):
    """Fixed content-free failure for one exact construction operator binding."""

    def __init__(self) -> None:
        super().__init__(_BINDING_UNAVAILABLE)


@dataclass(frozen=True, slots=True, repr=False, eq=False)
class _AdmittedMountedConstructionRouteSeal:
    """Opaque custody of one exact mounted construction execution route."""

    _operator: ConstructionOperatorRuntimeIdentity = field(repr=False)
    _runtime_snapshot: PluginRuntimeLoadingResult = field(repr=False, compare=False)
    _handler: ProviderHandlerReference = field(repr=False, compare=False)
    _handler_callable: FunctionType = field(repr=False, compare=False)
    _handler_code: object = field(repr=False, compare=False)
    _handler_defaults: tuple[object, ...] | None = field(repr=False, compare=False)
    _handler_kwdefaults: dict[str, object] | None = field(repr=False, compare=False)
    _handler_chain: tuple[object, ...] = field(repr=False, compare=False)
    _handler_chain_witness: tuple[tuple[object, ...], ...] = field(
        repr=False,
        compare=False,
    )
    _artifact_snapshot: PluginRuntimeArtifactSnapshot = field(repr=False, compare=False)
    _artifact_files: tuple[RuntimeArtifactFile, ...] = field(repr=False, compare=False)
    _artifact_contents: tuple[tuple[str, bytes], ...] = field(repr=False, compare=False)
    _artifact_root_path: object = field(repr=False, compare=False)
    _route_seal: _ExactProviderRuntimeRouteSeal = field(repr=False, compare=False)

    def __repr__(self) -> str:
        return "<admitted mounted construction route seal>"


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
    _mounted_generation_witness: _AdmittedMountedConstructionRouteSeal | None = field(
        repr=False,
        compare=False,
    )

    def __repr__(self) -> str:
        return (
            "<bound construction operator "
            f"ordinal={self.stage.selection.ordinal} "
            f"stage_id={self.stage.selection.stage_id!r}>"
        )


def _seal_admitted_mounted_construction_route(
    *,
    runtime_snapshot: PluginRuntimeLoadingResult,
    operator: ConstructionOperatorRuntimeIdentity,
    verified_artifacts: tuple[RuntimeArtifactFile, ...],
    expected_artifact_paths: tuple[str, ...],
) -> _AdmittedMountedConstructionRouteSeal:
    """Join one freshly verified artifact stage to its exact mounted callable."""

    if (
        type(runtime_snapshot) is not PluginRuntimeLoadingResult
        or type(operator) is not ConstructionOperatorRuntimeIdentity
        or type(verified_artifacts) is not tuple
        or any(type(artifact) is not RuntimeArtifactFile for artifact in verified_artifacts)
        or type(expected_artifact_paths) is not tuple
        or any(type(path) is not str for path in expected_artifact_paths)
    ):
        raise ValueError
    handler = _exact_handler(runtime_snapshot, operator=operator)
    handler_callable = object.__getattribute__(handler, "handler")
    _require_one_argument_handler(handler_callable)
    artifact_snapshot = object.__getattribute__(
        handler,
        "_runtime_artifact_snapshot",
    )
    if (
        type(artifact_snapshot) is not PluginRuntimeArtifactSnapshot
        or artifact_snapshot.plugin_id != operator.provider_plugin_id
        or artifact_snapshot.runtime_artifact_revision != operator.runtime_artifact_revision.value
        or artifact_snapshot.artifacts != verified_artifacts
        or tuple(path for path, _content in artifact_snapshot.contents) != expected_artifact_paths
    ):
        raise ValueError
    _require_artifact_snapshot_contents(
        artifact_snapshot,
        verified_artifacts=verified_artifacts,
    )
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
    handler_chain = _bounded_wrapped_chain(handler_callable)
    return _AdmittedMountedConstructionRouteSeal(
        _operator=operator,
        _runtime_snapshot=runtime_snapshot,
        _handler=handler,
        _handler_callable=handler_callable,
        _handler_code=handler_callable.__code__,
        _handler_defaults=handler_callable.__defaults__,
        _handler_kwdefaults=handler_callable.__kwdefaults__,
        _handler_chain=handler_chain,
        _handler_chain_witness=_handler_chain_witness(handler_chain),
        _artifact_snapshot=artifact_snapshot,
        _artifact_files=artifact_snapshot.artifacts,
        _artifact_contents=artifact_snapshot.contents,
        _artifact_root_path=artifact_snapshot.root_path,
        _route_seal=route_seal,
    )


def _revalidate_admitted_mounted_construction_route(
    *,
    runtime_snapshot: PluginRuntimeLoadingResult,
    operator: ConstructionOperatorRuntimeIdentity,
    seal: _AdmittedMountedConstructionRouteSeal,
) -> ConstructionAdmissionReason:
    """Rejoin one opaque seal without exposing its executable references."""

    try:
        if (
            type(runtime_snapshot) is not PluginRuntimeLoadingResult
            or type(operator) is not ConstructionOperatorRuntimeIdentity
            or type(seal) is not _AdmittedMountedConstructionRouteSeal
            or runtime_snapshot is not seal._runtime_snapshot
            or operator is not seal._operator
        ):
            return ConstructionAdmissionReason.IDENTITY_DRIFT
        _require_exact_provider_runtime_route_identity(
            seal=seal._route_seal,
            provider_id=operator.provider_id,
            provider_plugin_id=operator.provider_plugin_id,
            capability_name=operator.capability_name,
            risk_class=operator.risk_class,
            contract_steward_plugin_id=operator.operator_contract.steward_id,
            contract_id=operator.operator_contract.contract_id,
            contract_digest=operator.operator_contract.contract_digest.value,
            require_context=False,
        )
        _revalidate_exact_provider_runtime_route(
            runtime_snapshot=runtime_snapshot,
            seal=seal._route_seal,
        )
        handler = seal._handler
        handler_callable = seal._handler_callable
        artifact_snapshot = seal._artifact_snapshot
        current = (
            object.__getattribute__(handler, "handler") is handler_callable
            and object.__getattribute__(handler, "_runtime_artifact_snapshot") is artifact_snapshot
            and handler.provider_id == operator.provider_id
            and handler.provider_plugin_id == operator.provider_plugin_id
            and handler.capability_name == operator.capability_name
            and handler.accepts_context is False
            and type(handler_callable) is FunctionType
            and handler_callable.__code__ is seal._handler_code
            and handler_callable.__defaults__ is seal._handler_defaults
            and handler_callable.__kwdefaults__ is seal._handler_kwdefaults
            and _same_reference_identity(
                _bounded_wrapped_chain(handler_callable),
                seal._handler_chain,
            )
            and _same_handler_chain_witness(
                _handler_chain_witness(seal._handler_chain),
                seal._handler_chain_witness,
            )
            and type(artifact_snapshot) is PluginRuntimeArtifactSnapshot
            and artifact_snapshot.plugin_id == operator.provider_plugin_id
            and artifact_snapshot.runtime_artifact_revision
            == operator.runtime_artifact_revision.value
            and artifact_snapshot.artifacts is seal._artifact_files
            and artifact_snapshot.contents is seal._artifact_contents
            and artifact_snapshot.root_path is seal._artifact_root_path
        )
    except _ExactProviderRuntimeRouteUnavailable, AttributeError, TypeError, ValueError:
        return ConstructionAdmissionReason.IDENTITY_DRIFT
    except BaseException:
        return ConstructionAdmissionReason.UNAVAILABLE
    return (
        ConstructionAdmissionReason.CURRENT
        if current
        else ConstructionAdmissionReason.IDENTITY_DRIFT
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
            _mounted_generation_witness=None,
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


def _seal_admitted_mounted_construction_operator_binding(
    *,
    plan: SealedConstructionPlan,
    stage: SealedConstructionStage,
    package: DeclaredCapabilityContractPackage,
    provider: ActiveCapabilityProviderDescriptor,
    activation: ActivatedPluginManifestDigest,
    sidecar: ProviderContractSidecarResult,
    mounted_route: _AdmittedMountedConstructionRouteSeal,
    source_records: tuple[SourcePluginRecord, ...],
    runtime_fence: _ConstructionRuntimeFence,
    configuration: _ConstructionOperatorConfiguration,
    codec: _ConstructionSubjectCodec,
    authority: _ConstructionHostAuthority,
    validation_budget: CapabilityContractInstanceValidationBudget,
) -> _BoundConstructionOperator:
    """Bind one host-admitted immutable mounted-generation route to an ordinal."""

    binding: _BoundConstructionOperator | None = None
    try:
        if (
            type(plan) is not SealedConstructionPlan
            or type(stage) is not SealedConstructionStage
            or type(package) is not DeclaredCapabilityContractPackage
            or type(provider) is not ActiveCapabilityProviderDescriptor
            or type(activation) is not ActivatedPluginManifestDigest
            or type(sidecar) is not ProviderContractSidecarResult
            or type(mounted_route) is not _AdmittedMountedConstructionRouteSeal
            or type(runtime_fence) is not _ConstructionRuntimeFence
            or type(configuration) is not _ConstructionOperatorConfiguration
            or type(authority) is not _ConstructionHostAuthority
            or type(validation_budget) is not CapabilityContractInstanceValidationBudget
        ):
            raise ValueError
        _require_construction_json_budget(validation_budget)
        _require_stage_in_plan(plan=plan, stage=stage)
        operator = stage.selection.operator
        _require_operator_shape(operator)
        _require_codec(codec, plan=plan)
        route_reason = _revalidate_admitted_mounted_construction_route(
            runtime_snapshot=runtime_fence.runtime_snapshot,
            operator=operator,
            seal=mounted_route,
        )
        if (
            not runtime_fence.static_current()
            or route_reason is not ConstructionAdmissionReason.CURRENT
            or configuration.commitment != stage.selection.configuration_commitment
            or authority.binding != stage.selection.reveal_authority
            or authority.initiator is not plan.initiator
        ):
            raise ValueError
        handler = mounted_route._handler
        handler_callable = mounted_route._handler_callable
        route_seal = mounted_route._route_seal
        _require_synchronous_handler(handler_callable)
        _require_exact_provider_runtime_route_identity(
            seal=route_seal,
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
            seal=route_seal,
            provider=provider,
            activation=activation,
            sidecar=sidecar,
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
            _source_records=source_records,
            _runtime_snapshot=runtime_fence.runtime_snapshot,
            _runtime_fence=runtime_fence,
            _handler_callable=handler_callable,
            _route_seal=route_seal,
            _mounted_generation_witness=mounted_route,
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
        binding = None
    if binding is None:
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
        if binding._mounted_generation_witness is not None:
            mounted_reason = _revalidate_admitted_mounted_construction_route(
                runtime_snapshot=binding._runtime_snapshot,
                operator=operator,
                seal=binding._mounted_generation_witness,
            )
            if mounted_reason is not ConstructionAdmissionReason.CURRENT:
                return mounted_reason
        else:
            package, _reference = _selected_contract_evidence(
                binding._source_records,
                operator=operator,
            )
            if package != binding.package:
                return ConstructionAdmissionReason.IDENTITY_DRIFT
            if (
                _exact_provider(binding._runtime_snapshot, operator=operator)
                is not binding.provider
                or _exact_activation(binding._runtime_snapshot, operator=operator)
                is not binding.activation
                or _exact_sidecar(binding._runtime_snapshot, operator=operator)
                is not binding.sidecar
                or _exact_handler(binding._runtime_snapshot, operator=operator)
                is not binding.handler
                or object.__getattribute__(binding.handler, "handler")
                is not binding._handler_callable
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
        if binding._mounted_generation_witness is None:
            _revalidate_exact_provider_runtime_route(
                runtime_snapshot=binding._runtime_snapshot,
                seal=binding._route_seal,
            )
    except _ExactProviderRuntimeRouteUnavailable, AttributeError, TypeError, ValueError:
        return ConstructionAdmissionReason.IDENTITY_DRIFT
    except BaseException:
        return ConstructionAdmissionReason.UNAVAILABLE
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
        or operator.handler_shape
        not in {
            ConstructionHandlerShape.IMMUTABLE_SUBJECT_TRANSFORM_V1,
            ConstructionHandlerShape.FROZEN_MAPPING_TRANSFORM_V1,
        }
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


def _require_one_argument_handler(handler: object) -> None:
    _require_synchronous_handler(handler)
    if type(handler) is not FunctionType:
        raise ValueError
    parameters = tuple(inspect.signature(handler).parameters.values())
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


def _require_artifact_snapshot_contents(
    snapshot: PluginRuntimeArtifactSnapshot,
    *,
    verified_artifacts: tuple[RuntimeArtifactFile, ...],
) -> None:
    """Join mounted execution bytes to the freshly verified stage once."""

    artifacts = object.__getattribute__(snapshot, "artifacts")
    contents = object.__getattribute__(snapshot, "contents")
    if (
        type(artifacts) is not tuple
        or type(contents) is not tuple
        or type(verified_artifacts) is not tuple
        or len(artifacts) != len(contents)
        or len(artifacts) != len(verified_artifacts)
    ):
        raise ValueError
    for artifact, verified, content_entry in zip(
        artifacts,
        verified_artifacts,
        contents,
        strict=True,
    ):
        if (
            type(artifact) is not RuntimeArtifactFile
            or type(verified) is not RuntimeArtifactFile
            or type(content_entry) is not tuple
            or len(content_entry) != 2
        ):
            raise ValueError
        path, content = content_entry
        if (
            artifact != verified
            or type(path) is not str
            or path != artifact.path
            or type(content) is not bytes
            or len(content) != artifact.size_bytes
            or "sha256:" + hashlib.sha256(content).hexdigest() != artifact.content_digest
        ):
            raise ValueError


def _handler_chain_witness(
    chain: tuple[object, ...],
) -> tuple[tuple[object, ...], ...]:
    witnessed: list[tuple[object, ...]] = []
    for function in chain:
        if type(function) is not FunctionType:
            raise ValueError
        closure = function.__closure__
        cells: list[object] = []
        for cell in closure or ():
            try:
                content = cell.cell_contents
            except ValueError:
                content = _EMPTY_CLOSURE_CELL
            cells.extend((cell, content))
        witnessed.append(
            (
                function.__code__,
                function.__defaults__,
                function.__kwdefaults__,
                closure,
                *cells,
            )
        )
    return tuple(witnessed)


def _same_handler_chain_witness(
    current: tuple[tuple[object, ...], ...],
    retained: tuple[tuple[object, ...], ...],
) -> bool:
    return len(current) == len(retained) and all(
        _same_reference_identity(left, right) for left, right in zip(current, retained, strict=True)
    )


def _same_reference_identity(
    current: tuple[object, ...],
    retained: tuple[object, ...],
) -> bool:
    return len(current) == len(retained) and all(
        left is right for left, right in zip(current, retained, strict=True)
    )
