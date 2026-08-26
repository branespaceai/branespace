"""Private content-free checks and immutable custody for construction coordination."""

from __future__ import annotations

from dataclasses import dataclass, field

from branespace.kernel.domain.construction_flows.executions import (
    ConstructionGenerationRef,
    ConstructionSinkRecord,
    InvokeSinkAction,
    StopAction,
)
from branespace.kernel.domain.construction_flows.plans import SealedConstructionPlan
from branespace.kernel.domain.construction_flows.primitives import (
    ConstructionAdmissionReason,
    ConstructionAdmissionState,
    ConstructionContractIdentity,
    ConstructionSinkState,
    ConstructionWithholdReason,
    Sha256Digest,
)
from branespace.kernel.services.construction_flows.evaluation import (
    ConstructionFlowEvaluator,
)

from .contracts import (
    _BoundConstructionGate,
    _BoundConstructionSink,
    _BoundConstructionSource,
    _ConstructionSubjectCodec,
    _ConstructionSubjectSnapshot,
    _verify_subject_snapshot,
)
from .json_custody import _ConstructionCustodyUnavailable


@dataclass(frozen=True, slots=True, repr=False)
class _SubjectCustody:
    subject_contract: ConstructionContractIdentity
    payload: bytes = field(repr=False)
    commitment: Sha256Digest
    snapshot: _ConstructionSubjectSnapshot = field(repr=False, compare=False)
    _commitment_value: str = field(repr=False)
    _subject_identity: tuple[str, str, str] = field(repr=False)

    def __repr__(self) -> str:
        return "<construction subject custody>"


def _custody_from_snapshot(
    *,
    snapshot: object,
    codec: _ConstructionSubjectCodec,
    plan: SealedConstructionPlan,
) -> _SubjectCustody | None:
    try:
        if type(snapshot) is not _ConstructionSubjectSnapshot:
            return None
        retainer = getattr(codec, "_retain_operation_snapshot", None)
        if callable(retainer):
            validation_copy = retainer(snapshot)
            if validation_copy is not snapshot:
                return None
        else:
            validation_copy = _ConstructionSubjectSnapshot(
                subject_contract=snapshot.subject_contract,
                payload=memoryview(snapshot.payload).tobytes(),
            )
        subject_contract = validation_copy.subject_contract
        supplied_commitment = snapshot.commitment
        if (
            subject_contract != plan.subject_contract
            or validation_copy.commitment != supplied_commitment
            or not _verify_subject_snapshot(
                snapshot=validation_copy,
                subject_contract=plan.subject_contract,
                codec=codec,
            )
        ):
            return None
        return _SubjectCustody(
            subject_contract=validation_copy.subject_contract,
            payload=validation_copy.payload,
            commitment=validation_copy.commitment,
            snapshot=validation_copy,
            _commitment_value=validation_copy.commitment.value,
            _subject_identity=(
                validation_copy.subject_contract.steward_id,
                validation_copy.subject_contract.contract_id,
                validation_copy.subject_contract.contract_digest.value,
            ),
        )
    except _ConstructionCustodyUnavailable:
        raise
    except BaseException:
        return None


def _validated_snapshot(
    custody: _SubjectCustody | None,
    codec: _ConstructionSubjectCodec,
) -> _ConstructionSubjectSnapshot | None:
    snapshot = _host_snapshot(custody)
    if snapshot is None:
        return None
    if not _verify_subject_snapshot(
        snapshot=snapshot,
        subject_contract=custody.subject_contract,
        codec=codec,
    ):
        return None
    return _host_snapshot(custody)


def _host_snapshot(
    custody: _SubjectCustody | None,
) -> _ConstructionSubjectSnapshot | None:
    try:
        if type(custody) is not _SubjectCustody or type(custody.payload) is not bytes:
            return None
        snapshot = custody.snapshot
        if (
            type(snapshot) is not _ConstructionSubjectSnapshot
            or snapshot.subject_contract is not custody.subject_contract
            or snapshot.payload is not custody.payload
            or snapshot.commitment is not custody.commitment
            or snapshot.commitment.value != custody._commitment_value
            or (
                snapshot.subject_contract.steward_id,
                snapshot.subject_contract.contract_id,
                snapshot.subject_contract.contract_digest.value,
            )
            != custody._subject_identity
        ):
            return None
        return snapshot
    except BaseException:
        return None


def _custody_matches(
    custody: _SubjectCustody | None,
    generation: ConstructionGenerationRef,
) -> bool:
    try:
        return (
            type(generation) is ConstructionGenerationRef
            and type(custody) is _SubjectCustody
            and custody.subject_contract == generation.subject_contract
            and custody.commitment == generation.subject_commitment
            and _host_snapshot(custody) is not None
        )
    except BaseException:
        return False


def _snapshot_matches_custody(
    snapshot: object,
    custody: _SubjectCustody | None,
) -> bool:
    try:
        if (
            type(snapshot) is not _ConstructionSubjectSnapshot
            or type(custody) is not _SubjectCustody
            or snapshot is not custody.snapshot
            or snapshot.subject_contract != custody.subject_contract
            or type(snapshot.payload) is not bytes
            or snapshot.payload is not custody.payload
            or snapshot.commitment is not custody.commitment
            or snapshot.commitment.value != custody._commitment_value
        ):
            return False
        return (
            snapshot.subject_contract.steward_id,
            snapshot.subject_contract.contract_id,
            snapshot.subject_contract.contract_digest.value,
        ) == custody._subject_identity
    except BaseException:
        return False


def _source_reason(
    source: _BoundConstructionSource,
    plan: SealedConstructionPlan,
) -> ConstructionAdmissionReason:
    return _bound_adapter_reason(source, plan=plan, expected=plan.source)


def _gate_reason(
    gate: _BoundConstructionGate,
    plan: SealedConstructionPlan,
) -> ConstructionAdmissionReason:
    return _bound_adapter_reason(gate, plan=plan, expected=plan.gate)


def _sink_reason(
    sink: _BoundConstructionSink,
    plan: SealedConstructionPlan,
) -> ConstructionAdmissionReason:
    return _bound_adapter_reason(sink, plan=plan, expected=plan.sink)


def _bound_adapter_reason(
    bound: object,
    *,
    plan: SealedConstructionPlan,
    expected: object,
) -> ConstructionAdmissionReason:
    try:
        binding = bound.binding
        adapter = bound.adapter
        if binding is not expected or getattr(adapter, "binding", None) is not binding:
            return ConstructionAdmissionReason.IDENTITY_DRIFT
        reason = _adapter_reason(adapter, plan)
        if (
            reason is ConstructionAdmissionReason.CURRENT
            and getattr(adapter, "binding", None) is not binding
        ):
            return ConstructionAdmissionReason.IDENTITY_DRIFT
        return reason
    except BaseException:
        return ConstructionAdmissionReason.UNAVAILABLE


def _adapter_reason(adapter: object, plan: SealedConstructionPlan) -> ConstructionAdmissionReason:
    try:
        reason = adapter.revalidate(plan)
    except BaseException:
        return ConstructionAdmissionReason.UNAVAILABLE
    if reason not in (
        ConstructionAdmissionReason.CURRENT,
        ConstructionAdmissionReason.IDENTITY_DRIFT,
        ConstructionAdmissionReason.AUTHORITY_DENIED,
        ConstructionAdmissionReason.UNAVAILABLE,
    ):
        return ConstructionAdmissionReason.UNAVAILABLE
    return reason


def _admission_state(reason: ConstructionAdmissionReason) -> ConstructionAdmissionState:
    return (
        ConstructionAdmissionState.ADMITTED
        if reason is ConstructionAdmissionReason.CURRENT
        else ConstructionAdmissionState.WITHHELD
    )


def _codec_current(
    codec: _ConstructionSubjectCodec,
    plan: SealedConstructionPlan,
) -> bool:
    try:
        if codec.subject_contract != plan.subject_contract:
            return False
        return all(
            callable(getattr(codec, method_name, None))
            for method_name in (
                "validate_snapshot",
                "encode_request",
                "decode_response",
            )
        )
    except BaseException:
        return False


def _sink_record(
    action: InvokeSinkAction,
    state: ConstructionSinkState,
    withhold_reason: ConstructionWithholdReason | None = None,
) -> ConstructionSinkRecord:
    return ConstructionSinkRecord(
        execution_id=action.execution_id,
        plan_commitment=action.plan_commitment,
        sink_binding_commitment=action.sink_binding_commitment,
        generation_commitment=action.generation.generation_commitment,
        release_commitment=action.release_commitment,
        state=state,
        withhold_reason=withhold_reason,
    )


def _record_sink_after_dispatch(
    *,
    evaluator: ConstructionFlowEvaluator,
    action: InvokeSinkAction,
    record: ConstructionSinkRecord,
    unknown_record: ConstructionSinkRecord,
    fallback: StopAction,
) -> object:
    try:
        return evaluator.record_sink_result(action, record)
    except BaseException:
        try:
            return evaluator.record_sink_result(action, unknown_record)
        except BaseException:
            return fallback
