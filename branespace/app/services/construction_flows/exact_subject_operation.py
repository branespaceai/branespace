"""Transport-neutral host operation for ADR-141 exact-subject construction."""

from __future__ import annotations

from collections.abc import Mapping
from pathlib import Path
from threading import Lock
from uuid import uuid4

from branespace.app.services.extensions.runtime import (
    MountedPluginRuntime,
    PluginRuntimeLoadingResult,
)
from branespace.kernel.domain.construction_flows.executions import (
    ConstructionFlowOutcome,
    InvokeSinkAction,
    approved_release_commitment,
)
from branespace.kernel.domain.construction_flows.plans import (
    ConstructionGateBinding,
    ConstructionInitiatorBinding,
    ConstructionPlanRequest,
    ConstructionPortBinding,
    ConstructionSinkBinding,
    ConstructionSourceBinding,
    ConstructionStageSelection,
    SealedConstructionPlan,
)
from branespace.kernel.domain.construction_flows.primitives import (
    ConstructionAdapterIdentity,
    ConstructionAdmissionReason,
    ConstructionAuthorityBinding,
    ConstructionContractIdentity,
    ConstructionDisposition,
    ConstructionExecutionId,
    ConstructionGateVerdict,
    ConstructionHandlerShape,
    ConstructionInitiatorKind,
    ConstructionOperationId,
    ConstructionProfileIdentity,
    ConstructionSinkState,
    ConstructionWithholdReason,
    Sha256Digest,
)
from branespace.kernel.domain.governance.commands import (
    LOCAL_CLI_COMMAND_ORIGIN,
    CommandDescriptor,
    CommandRequest,
    CommandValidationError,
)
from branespace.kernel.services.commands import CommandPolicy, CommandPolicyDenied
from branespace.kernel.services.construction_flows.planning import ConstructionPlanPolicy
from branespace.kernel.services.extensions.plugins.source_catalog import SourcePluginRecord

from .claims import _ConstructionFlowClaimRegistry
from .contracts import (
    _BoundConstructionGate,
    _BoundConstructionSink,
    _BoundConstructionSource,
    _CapturedConstructionCandidate,
    _ConstructionHostAuthority,
    _ConstructionOperatorConfiguration,
    _ConstructionSinkResult,
    _ConstructionSubjectSnapshot,
)
from .coordinator import _prepare_construction_flow
from .exact_subject_codec import (
    EXACT_CONSTRUCTION_SUBJECT_VALIDATION_BUDGET,
    ExactConstructionSubjectCanonicalizationError,
    ExactConstructionSubjectCodec,
    ExactConstructionSubjectInstanceValidationError,
    ExactConstructionSubjectSnapshotValidationError,
)
from .exact_subject_evidence import (
    _AUTHORITY_ID,
    _COMMAND_ID,
    _GATE_ID,
    _PORT_ID,
    _PROFILE_ID,
    _SINK_ADAPTER_ID,
    _SINK_CONTRACT_ID,
    _SOURCE_ADAPTER_ID,
    _authority_scope_commitment,
    _commit_fields,
    _destination_scope_commitment,
    _empty_configuration_commitment,
    _exact_source_records,
    _ExactConstructionOperationCurrentness,
    _ExactConstructionOperatorEvidence,
    _initiator_revision,
    _operation_evidence,
)
from .exact_subjects import (
    ExactConstructionSubjectDisposition,
    ExactConstructionSubjectRequest,
    ExactConstructionSubjectResult,
)
from .operator_bindings import (
    _BoundConstructionOperator,
    _seal_admitted_mounted_construction_operator_binding,
)
from .runtime_fence import _bind_construction_runtime, _ConstructionRuntimeFence

_HOST_STEWARD_ID = "kernel.construction_flows"
EXACT_CONSTRUCTION_SUBJECT_COMMAND = _COMMAND_ID
EXACT_CONSTRUCTION_SUBJECT_CLI_ACTOR_ID = "local.node.operator"

EXACT_CONSTRUCTION_SUBJECT_COMMAND_POLICY = CommandPolicy(
    descriptors=(
        CommandDescriptor(
            name=EXACT_CONSTRUCTION_SUBJECT_COMMAND,
            allowed_origins=(LOCAL_CLI_COMMAND_ORIGIN,),
        ),
    )
)

_VALIDATION_BUDGET = EXACT_CONSTRUCTION_SUBJECT_VALIDATION_BUDGET


class ExactConstructionSubjectCommandError(RuntimeError):
    """Raised when the dedicated exact-subject command is not admitted."""


def require_exact_construction_subject_command_allowed(
    command_origin: str | None,
) -> str:
    if type(command_origin) is not str or command_origin != LOCAL_CLI_COMMAND_ORIGIN:
        raise ExactConstructionSubjectCommandError("exact construction command is not allowed.")
    try:
        EXACT_CONSTRUCTION_SUBJECT_COMMAND_POLICY.require_allowed(
            CommandRequest(
                command_name=EXACT_CONSTRUCTION_SUBJECT_COMMAND,
                origin=LOCAL_CLI_COMMAND_ORIGIN,
                actor_id=EXACT_CONSTRUCTION_SUBJECT_CLI_ACTOR_ID,
            )
        )
    except CommandValidationError, CommandPolicyDenied:
        raise ExactConstructionSubjectCommandError(
            "exact construction command is not allowed."
        ) from None
    return LOCAL_CLI_COMMAND_ORIGIN


class _InvalidExactConstructionSource:
    """Content-free deterministic rejection consumed by the coordinator."""

    __slots__ = ()


_INVALID_EXACT_CONSTRUCTION_SOURCE = _InvalidExactConstructionSource()


class _ExactConstructionSourceAdapter:
    __slots__ = (
        "_codec",
        "_consumed",
        "_currentness",
        "_lock",
        "_plan",
        "_request",
        "binding",
    )

    def __init__(
        self,
        *,
        plan: SealedConstructionPlan,
        request: ExactConstructionSubjectRequest,
        codec: ExactConstructionSubjectCodec,
        currentness: _ExactConstructionOperationCurrentness,
    ) -> None:
        self.binding = plan.source
        self._plan = plan
        self._codec = codec
        self._currentness = currentness
        self._lock = Lock()
        self._consumed = False
        self._request: ExactConstructionSubjectRequest | None = request

    @property
    def consumed(self) -> bool:
        with self._lock:
            return self._consumed

    def revalidate(self, plan: SealedConstructionPlan) -> ConstructionAdmissionReason:
        if plan is not self._plan or plan.source is not self.binding:
            return ConstructionAdmissionReason.IDENTITY_DRIFT
        return self._currentness.current(plan)

    def capture(self) -> object:
        with self._lock:
            if self._consumed or type(self._request) is not ExactConstructionSubjectRequest:
                raise RuntimeError("exact construction source is unavailable.")
            self._consumed = True
            request = self._request
            self._request = None
        # No plugin callback, routing, or authority work may occur between this
        # last host revalidation and schema-first canonical capture.
        if self._currentness.current(self._plan) is not ConstructionAdmissionReason.CURRENT:
            raise RuntimeError("exact construction source is unavailable.")
        try:
            snapshot = self._codec.capture(request)
        except (
            ExactConstructionSubjectCanonicalizationError,
            ExactConstructionSubjectInstanceValidationError,
        ):
            return _INVALID_EXACT_CONSTRUCTION_SOURCE
        return _CapturedConstructionCandidate(
            source_binding_commitment=self._plan.source_binding_commitment,
            source_result_commitment=_commit_fields(
                "construction.exact_subject.source_result",
                (
                    self._plan.source_binding_commitment.value,
                    snapshot.commitment.value,
                ),
            ),
            snapshot=snapshot,
        )


class _ExactConstructionGateAdapter:
    __slots__ = ("_codec", "_currentness", "_plan", "binding")

    def __init__(
        self,
        *,
        plan: SealedConstructionPlan,
        codec: ExactConstructionSubjectCodec,
        currentness: _ExactConstructionOperationCurrentness,
    ) -> None:
        self.binding = plan.gate
        self._plan = plan
        self._codec = codec
        self._currentness = currentness

    def revalidate(self, plan: SealedConstructionPlan) -> ConstructionAdmissionReason:
        if plan is not self._plan or plan.gate is not self.binding:
            return ConstructionAdmissionReason.IDENTITY_DRIFT
        return self._currentness.current(plan)

    def evaluate(self, snapshot: _ConstructionSubjectSnapshot) -> ConstructionGateVerdict:
        self._codec.validate_snapshot(snapshot)
        if self._currentness.current(self._plan) is not ConstructionAdmissionReason.CURRENT:
            raise RuntimeError("exact construction disclosure gate is unavailable.")
        # Preflight the exact local-return wrapper while custody still belongs
        # to the mandatory gate.  A canonical subject can fit its envelope but
        # exceed the bound once wrapped as a released result; that is a known
        # gate failure, not an uncertain sink outcome after a one-use claim.
        self._codec.release(snapshot)
        if self._currentness.current(self._plan) is not ConstructionAdmissionReason.CURRENT:
            raise RuntimeError("exact construction disclosure gate is unavailable.")
        return ConstructionGateVerdict.ALLOW


class _ExactConstructionLocalReturnSink:
    __slots__ = (
        "_claimed",
        "_codec",
        "_currentness",
        "_lock",
        "_plan",
        "_result",
        "_returned",
        "binding",
    )

    def __init__(
        self,
        *,
        plan: SealedConstructionPlan,
        codec: ExactConstructionSubjectCodec,
        currentness: _ExactConstructionOperationCurrentness,
    ) -> None:
        self.binding = plan.sink
        self._plan = plan
        self._codec = codec
        self._currentness = currentness
        self._lock = Lock()
        self._claimed = False
        self._returned = False
        self._result: ExactConstructionSubjectResult | None = None

    @property
    def claimed(self) -> bool:
        with self._lock:
            return self._claimed

    def revalidate(self, plan: SealedConstructionPlan) -> ConstructionAdmissionReason:
        with self._lock:
            if self._claimed:
                return ConstructionAdmissionReason.UNAVAILABLE
        if plan is not self._plan or plan.sink is not self.binding:
            return ConstructionAdmissionReason.IDENTITY_DRIFT
        return self._currentness.current(plan)

    def claim_and_consume(
        self,
        *,
        plan: SealedConstructionPlan,
        action: InvokeSinkAction,
        snapshot: _ConstructionSubjectSnapshot,
    ) -> _ConstructionSinkResult:
        with self._lock:
            reason = self._claim_reason(plan=plan, action=action, snapshot=snapshot)
            if reason is not ConstructionAdmissionReason.CURRENT:
                return _ConstructionSinkResult(
                    ConstructionSinkState.WITHHELD,
                    _sink_withhold_reason(reason),
                )
            try:
                released = self._codec.release(snapshot)
            except (
                ExactConstructionSubjectCanonicalizationError,
                ExactConstructionSubjectSnapshotValidationError,
            ):
                return _ConstructionSinkResult(
                    ConstructionSinkState.WITHHELD,
                    ConstructionWithholdReason.SINK_UNAVAILABLE,
                )
            # Result materialization remains private. Revalidate after it and
            # immediately before opening the operation sink's one-use claim.
            reason = self._claim_reason(plan=plan, action=action, snapshot=snapshot)
            if reason is not ConstructionAdmissionReason.CURRENT:
                return _ConstructionSinkResult(
                    ConstructionSinkState.WITHHELD,
                    _sink_withhold_reason(reason),
                )
            self._claimed = True
            self._result = released
            return _ConstructionSinkResult(ConstructionSinkState.SUCCEEDED)

    def take_result(self) -> ExactConstructionSubjectResult | None:
        with self._lock:
            if self._returned or type(self._result) is not ExactConstructionSubjectResult:
                return None
            self._returned = True
            result = self._result
            self._result = None
            return result

    def _claim_reason(
        self,
        *,
        plan: SealedConstructionPlan,
        action: InvokeSinkAction,
        snapshot: _ConstructionSubjectSnapshot,
    ) -> ConstructionAdmissionReason:
        if self._claimed:
            return ConstructionAdmissionReason.UNAVAILABLE
        if plan is not self._plan or plan.sink is not self.binding:
            return ConstructionAdmissionReason.IDENTITY_DRIFT
        reason = self._currentness.current(plan)
        if reason is not ConstructionAdmissionReason.CURRENT:
            return reason
        try:
            expected_release = approved_release_commitment(
                execution_id=action.execution_id,
                plan_commitment=action.plan_commitment,
                execution_commitment=action.execution_commitment,
                generation_commitment=action.generation.generation_commitment,
                gate_result_commitment=action.gate_result_commitment,
                sink_binding_commitment=action.sink_binding_commitment,
            )
            if (
                action.plan_commitment != plan.plan_commitment
                or action.sink_binding_commitment != plan.sink_binding_commitment
                or action.generation.execution_id != action.execution_id
                or action.generation.ordinal != len(plan.stages)
                or action.generation.subject_contract != plan.subject_contract
                or snapshot.subject_contract != plan.subject_contract
                or action.generation.subject_commitment != snapshot.commitment
                or action.release_commitment != expected_release
            ):
                raise ValueError
            self._codec.validate_snapshot(snapshot)
        except ValueError:
            return ConstructionAdmissionReason.IDENTITY_DRIFT
        except BaseException:
            return ConstructionAdmissionReason.UNAVAILABLE
        return ConstructionAdmissionReason.CURRENT


class _EmptyConstructionConfiguration:
    __slots__ = ()

    def validate(self, configuration: Mapping[str, object]) -> bool:
        return isinstance(configuration, Mapping) and not configuration

    def commit(self, configuration: Mapping[str, object]) -> Sha256Digest:
        if not self.validate(configuration):
            raise ValueError
        return _empty_configuration_commitment()


def construct_exact_subject(
    *,
    request: ExactConstructionSubjectRequest,
    source_records: tuple[SourcePluginRecord, ...],
    mounted_runtime: MountedPluginRuntime,
    runtime_snapshot: PluginRuntimeLoadingResult,
    app_home: Path,
    source_roots: tuple[Path, ...],
    command_origin: str | None,
    initiator_id: str | None,
) -> ExactConstructionSubjectResult:
    """Construct one exact subject synchronously and return it only after the gate."""

    exact_origin = require_exact_construction_subject_command_allowed(command_origin)
    if type(initiator_id) is not str or initiator_id != EXACT_CONSTRUCTION_SUBJECT_CLI_ACTOR_ID:
        raise ExactConstructionSubjectCommandError("exact construction command is not allowed.")
    exact_initiator_id = EXACT_CONSTRUCTION_SUBJECT_CLI_ACTOR_ID

    source: _ExactConstructionSourceAdapter | None = None
    sink: _ExactConstructionLocalReturnSink | None = None
    prepared = None
    try:
        if (
            type(request) is not ExactConstructionSubjectRequest
            or type(source_records) is not tuple
            or any(type(record) is not SourcePluginRecord for record in source_records)
            or type(mounted_runtime) is not MountedPluginRuntime
            or type(runtime_snapshot) is not PluginRuntimeLoadingResult
            or not isinstance(app_home, Path)
            or type(source_roots) is not tuple
            or any(not isinstance(root, Path) for root in source_roots)
        ):
            raise ValueError
        runtime_fence = _bind_construction_runtime(
            mounted_runtime=mounted_runtime,
            runtime_snapshot=runtime_snapshot,
            app_home=app_home,
            source_roots=source_roots,
        )
        retained_records = _exact_source_records(source_records)
        package, evidence = _operation_evidence(
            request=request,
            source_records=retained_records,
            runtime_fence=runtime_fence,
        )
        codec = ExactConstructionSubjectCodec.from_package(package)
        if (
            codec.subject_contract != request.subject.subject_contract
            or codec.request_schema_id != request.subject.contract_schema_id
        ):
            raise ValueError

        operation_id = ConstructionOperationId(f"construction.exact_subject:{uuid4().hex}")
        execution_id = ConstructionExecutionId(f"construction.exact_subject:{uuid4().hex}")
        destination_scope = _destination_scope_commitment(
            operation_id=operation_id,
            request=request,
            command_origin=exact_origin,
            initiator_id=exact_initiator_id,
        )
        authority = ConstructionAuthorityBinding(
            authority_contract=_host_contract(_AUTHORITY_ID),
            scope_commitment=_authority_scope_commitment(
                operation_id=operation_id,
                request=request,
                evidence=evidence,
                destination_scope=destination_scope,
                command_origin=exact_origin,
                initiator_id=exact_initiator_id,
            ),
        )
        plan = _seal_plan(
            operation_id=operation_id,
            request=request,
            evidence=evidence,
            authority=authority,
            destination_scope=destination_scope,
            command_origin=exact_origin,
            initiator_id=exact_initiator_id,
        )
        currentness = _ExactConstructionOperationCurrentness(
            request=request,
            package=package,
            evidence=evidence,
            runtime_fence=runtime_fence,
            codec=codec,
            authority=authority,
            destination_scope=destination_scope,
            command_origin=exact_origin,
            initiator_id=exact_initiator_id,
        )
        currentness.bind_plan(plan)
        host_authority = _ConstructionHostAuthority(
            initiator=plan.initiator,
            binding=authority,
            revalidator=currentness,
        )
        operators = _seal_operators(
            plan=plan,
            evidence=evidence,
            codec=codec,
            authority=host_authority,
            runtime_fence=runtime_fence,
        )
        source = _ExactConstructionSourceAdapter(
            plan=plan,
            request=request,
            codec=codec,
            currentness=currentness,
        )
        gate = _ExactConstructionGateAdapter(
            plan=plan,
            codec=codec,
            currentness=currentness,
        )
        sink = _ExactConstructionLocalReturnSink(
            plan=plan,
            codec=codec,
            currentness=currentness,
        )
        prepared = _prepare_construction_flow(
            plan=plan,
            execution_id=execution_id,
            source=_BoundConstructionSource(plan.source, source),
            operators=operators,
            gate=_BoundConstructionGate(plan.gate, gate),
            sink=_BoundConstructionSink(plan.sink, sink),
            codec=codec,
            claims=_ConstructionFlowClaimRegistry(),
            runtime_fence=runtime_fence,
        )
    except BaseException:
        return _closed_result(ExactConstructionSubjectDisposition.INAPPLICABLE)

    try:
        outcome = prepared.evaluate()
    except BaseException:
        if sink.claimed:
            return _closed_result(ExactConstructionSubjectDisposition.OUTCOME_UNKNOWN)
        if source.consumed:
            return _closed_result(
                ExactConstructionSubjectDisposition.WITHHELD,
                ConstructionWithholdReason.CUSTODY_LOST,
            )
        return _closed_result(ExactConstructionSubjectDisposition.INAPPLICABLE)
    return _result_from_outcome(outcome, sink=sink)


def _seal_plan(
    *,
    operation_id: ConstructionOperationId,
    request: ExactConstructionSubjectRequest,
    evidence: tuple[_ExactConstructionOperatorEvidence, ...],
    authority: ConstructionAuthorityBinding,
    destination_scope: Sha256Digest,
    command_origin: str,
    initiator_id: str,
) -> SealedConstructionPlan:
    subject_contract = request.subject.subject_contract
    port_contract = _host_contract(_PORT_ID)
    sink_contract = _host_contract(_SINK_CONTRACT_ID)
    source = ConstructionSourceBinding(
        adapter=_host_adapter(_SOURCE_ADAPTER_ID),
        source_contract=_host_contract(_SOURCE_ADAPTER_ID),
        subject_contract=subject_contract,
        supported_port_contracts=(port_contract,),
        authority=authority,
    )
    stages = tuple(
        ConstructionStageSelection(
            ordinal=ordinal,
            stage_id=f"construction.exact_subject.stage:{ordinal}",
            operator=item.operator,
            configuration_commitment=_empty_configuration_commitment(),
            reveal_authority=authority,
        )
        for ordinal, item in enumerate(evidence, start=1)
    )
    plan_request = ConstructionPlanRequest(
        operation_id=operation_id,
        initiator=ConstructionInitiatorBinding(
            kind=ConstructionInitiatorKind.HOST,
            initiator_id=initiator_id,
            initiator_revision=_initiator_revision(
                command_origin=command_origin,
                initiator_id=initiator_id,
            ),
            authority=authority,
        ),
        profile=ConstructionProfileIdentity(
            profile_id=_PROFILE_ID,
            profile_revision=_static_revision(_PROFILE_ID),
        ),
        profile_port_contract=port_contract,
        source=source,
        port=ConstructionPortBinding(
            port_contract=port_contract,
            subject_contract=subject_contract,
            transform_protocol=subject_contract,
            sink_contract=sink_contract,
        ),
        stages=stages,
        gate=ConstructionGateBinding(
            adapter=_host_adapter(_GATE_ID),
            gate_contract=_host_contract(_GATE_ID),
            subject_contract=subject_contract,
            authority=authority,
        ),
        sink=ConstructionSinkBinding(
            adapter=_host_adapter(_SINK_ADAPTER_ID),
            sink_contract=sink_contract,
            subject_contract=subject_contract,
            destination_scope_commitment=destination_scope,
            authority=authority,
        ),
    )
    preparation = ConstructionPlanPolicy.prepare(plan_request)
    if type(preparation.plan) is not SealedConstructionPlan:
        raise ValueError
    ConstructionPlanPolicy.require_ready(preparation.plan)
    return preparation.plan


def _seal_operators(
    *,
    plan: SealedConstructionPlan,
    evidence: tuple[_ExactConstructionOperatorEvidence, ...],
    codec: ExactConstructionSubjectCodec,
    authority: _ConstructionHostAuthority,
    runtime_fence: _ConstructionRuntimeFence,
) -> tuple[_BoundConstructionOperator, ...]:
    sealed: list[_BoundConstructionOperator] = []
    configuration_contract = _EmptyConstructionConfiguration()
    for stage, item in zip(plan.stages, evidence, strict=True):
        configuration = _ConstructionOperatorConfiguration(
            payload={},
            commitment=stage.selection.configuration_commitment,
            committer=configuration_contract,
            validator=configuration_contract,
            validation_budget=_VALIDATION_BUDGET,
        )
        binding = _seal_admitted_mounted_construction_operator_binding(
            plan=plan,
            stage=stage,
            package=codec.package,
            provider=item.provider,
            activation=item.activation,
            sidecar=item.sidecar,
            mounted_route=item.mounted_route,
            source_records=item.source_records,
            runtime_fence=runtime_fence,
            configuration=configuration,
            codec=codec,
            authority=authority,
            validation_budget=_VALIDATION_BUDGET,
        )
        if (
            binding.provider is not item.provider
            or binding.activation is not item.activation
            or binding.sidecar is not item.sidecar
            or binding._mounted_generation_witness is not item.mounted_route
            or binding.stage.selection.operator.handler_shape
            is not ConstructionHandlerShape.FROZEN_MAPPING_TRANSFORM_V1
        ):
            raise ValueError
        sealed.append(binding)
    return tuple(sealed)


def _result_from_outcome(
    outcome: ConstructionFlowOutcome,
    *,
    sink: _ExactConstructionLocalReturnSink,
) -> ExactConstructionSubjectResult:
    if type(outcome) is not ConstructionFlowOutcome:
        return _closed_result(ExactConstructionSubjectDisposition.OUTCOME_UNKNOWN)
    if outcome.disposition is ConstructionDisposition.SUCCEEDED:
        result = sink.take_result()
        return (
            result
            if type(result) is ExactConstructionSubjectResult
            else _closed_result(ExactConstructionSubjectDisposition.OUTCOME_UNKNOWN)
        )
    if outcome.disposition is ConstructionDisposition.WITHHELD:
        return _closed_result(
            ExactConstructionSubjectDisposition.WITHHELD,
            outcome.withhold_reason,
        )
    if outcome.disposition is ConstructionDisposition.SINK_FAILED:
        return _closed_result(ExactConstructionSubjectDisposition.FAILED)
    return _closed_result(ExactConstructionSubjectDisposition.OUTCOME_UNKNOWN)


def _closed_result(
    disposition: ExactConstructionSubjectDisposition,
    withhold_reason: ConstructionWithholdReason | None = None,
) -> ExactConstructionSubjectResult:
    return ExactConstructionSubjectResult(
        disposition=disposition,
        withhold_reason=withhold_reason,
    )


def _sink_withhold_reason(reason: ConstructionAdmissionReason) -> ConstructionWithholdReason:
    if reason is ConstructionAdmissionReason.IDENTITY_DRIFT:
        return ConstructionWithholdReason.SINK_IDENTITY_DRIFT
    if reason is ConstructionAdmissionReason.AUTHORITY_DENIED:
        return ConstructionWithholdReason.SINK_AUTHORITY_DENIED
    return ConstructionWithholdReason.SINK_UNAVAILABLE


def _host_contract(contract_id: str) -> ConstructionContractIdentity:
    return ConstructionContractIdentity(
        steward_id=_HOST_STEWARD_ID,
        contract_id=contract_id,
        contract_digest=_static_revision(f"contract:{contract_id}"),
    )


def _host_adapter(adapter_id: str) -> ConstructionAdapterIdentity:
    return ConstructionAdapterIdentity(
        adapter_id=adapter_id,
        adapter_revision=_static_revision(f"adapter:{adapter_id}"),
    )


def _static_revision(identity: str) -> Sha256Digest:
    return _commit_fields("construction.exact_subject.static_identity", (identity,))


__all__ = (
    "EXACT_CONSTRUCTION_SUBJECT_CLI_ACTOR_ID",
    "EXACT_CONSTRUCTION_SUBJECT_COMMAND",
    "EXACT_CONSTRUCTION_SUBJECT_COMMAND_POLICY",
    "ExactConstructionSubjectCommandError",
    "construct_exact_subject",
    "require_exact_construction_subject_command_allowed",
)
