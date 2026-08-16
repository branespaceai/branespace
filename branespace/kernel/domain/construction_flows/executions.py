"""Payload-blind execution values for ADR-124 construction flows."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass

from .plans import SealedConstructionPlan, SealedConstructionStage
from .primitives import (
    MAX_CONSTRUCTION_STAGES,
    ConstructionAdmissionReason,
    ConstructionAdmissionState,
    ConstructionContractIdentity,
    ConstructionDisposition,
    ConstructionExecutionId,
    ConstructionExecutionState,
    ConstructionFlowValidationError,
    ConstructionGateResultState,
    ConstructionGateVerdict,
    ConstructionSinkState,
    ConstructionStageResultState,
    ConstructionWithholdReason,
    Sha256Digest,
    require_exact_type,
    require_opaque_id,
)


@dataclass(frozen=True, slots=True, repr=False)
class ConstructionSourceRecord:
    execution_id: ConstructionExecutionId
    plan_commitment: Sha256Digest
    source_binding_commitment: Sha256Digest
    source_result_commitment: Sha256Digest
    subject_contract: ConstructionContractIdentity
    subject_commitment: Sha256Digest

    def __post_init__(self) -> None:
        require_exact_type("execution_id", self.execution_id, ConstructionExecutionId)
        _require_digest_fields(
            self,
            "plan_commitment",
            "source_binding_commitment",
            "source_result_commitment",
            "subject_commitment",
        )
        require_exact_type(
            "subject_contract",
            self.subject_contract,
            ConstructionContractIdentity,
        )

    def __repr__(self) -> str:
        return "<construction source record>"


@dataclass(frozen=True, slots=True, repr=False)
class ConstructionGenerationRef:
    execution_id: ConstructionExecutionId
    execution_commitment: Sha256Digest
    ordinal: int
    subject_contract: ConstructionContractIdentity
    subject_commitment: Sha256Digest
    predecessor_commitment: Sha256Digest | None
    producing_stage_commitment: Sha256Digest | None
    generation_commitment: Sha256Digest

    def __post_init__(self) -> None:
        require_exact_type("execution_id", self.execution_id, ConstructionExecutionId)
        require_exact_type(
            "execution_commitment",
            self.execution_commitment,
            Sha256Digest,
        )
        if type(self.ordinal) is not int or self.ordinal < 0:
            raise ConstructionFlowValidationError("ordinal must be a non-negative integer.")
        require_exact_type(
            "subject_contract",
            self.subject_contract,
            ConstructionContractIdentity,
        )
        require_exact_type("subject_commitment", self.subject_commitment, Sha256Digest)
        if self.ordinal == 0:
            if self.predecessor_commitment is not None:
                raise ConstructionFlowValidationError(
                    "generation zero must not have a predecessor commitment."
                )
            if self.producing_stage_commitment is not None:
                raise ConstructionFlowValidationError(
                    "generation zero must not have a producing stage commitment."
                )
        else:
            require_exact_type(
                "predecessor_commitment",
                self.predecessor_commitment,
                Sha256Digest,
            )
            require_exact_type(
                "producing_stage_commitment",
                self.producing_stage_commitment,
                Sha256Digest,
            )
        require_exact_type(
            "generation_commitment",
            self.generation_commitment,
            Sha256Digest,
        )
        expected = generation_commitment(
            execution_id=self.execution_id,
            execution_commitment=self.execution_commitment,
            ordinal=self.ordinal,
            subject_contract=self.subject_contract,
            subject_commitment=self.subject_commitment,
            predecessor_commitment=self.predecessor_commitment,
            producing_stage_commitment=self.producing_stage_commitment,
        )
        if self.generation_commitment != expected:
            raise ConstructionFlowValidationError("generation_commitment is not canonical.")

    def __repr__(self) -> str:
        return f"<construction generation ordinal={self.ordinal}>"


@dataclass(frozen=True, slots=True)
class ConstructionStageAdmission:
    execution_id: ConstructionExecutionId
    plan_commitment: Sha256Digest
    stage_binding_commitment: Sha256Digest
    input_generation_commitment: Sha256Digest
    state: ConstructionAdmissionState
    reason: ConstructionAdmissionReason

    def __post_init__(self) -> None:
        _validate_admission(
            self.execution_id,
            self.state,
            self.reason,
        )
        _require_digest_fields(
            self,
            "plan_commitment",
            "stage_binding_commitment",
            "input_generation_commitment",
        )


@dataclass(frozen=True, slots=True, repr=False)
class ConstructionStageRecord:
    execution_id: ConstructionExecutionId
    plan_commitment: Sha256Digest
    stage_binding_commitment: Sha256Digest
    input_generation_commitment: Sha256Digest
    state: ConstructionStageResultState
    output_subject_contract: ConstructionContractIdentity | None = None
    output_subject_commitment: Sha256Digest | None = None

    def __post_init__(self) -> None:
        require_exact_type("execution_id", self.execution_id, ConstructionExecutionId)
        _require_digest_fields(
            self,
            "plan_commitment",
            "stage_binding_commitment",
            "input_generation_commitment",
        )
        if type(self.state) is not ConstructionStageResultState:
            raise ConstructionFlowValidationError("state must be a ConstructionStageResultState.")
        if self.state is ConstructionStageResultState.SUCCEEDED:
            require_exact_type(
                "output_subject_contract",
                self.output_subject_contract,
                ConstructionContractIdentity,
            )
            require_exact_type(
                "output_subject_commitment",
                self.output_subject_commitment,
                Sha256Digest,
            )
        elif self.output_subject_contract is not None or self.output_subject_commitment is not None:
            raise ConstructionFlowValidationError(
                "unsuccessful stage records must not carry an output subject."
            )

    def __repr__(self) -> str:
        return f"<construction stage record state={self.state.value!r}>"


@dataclass(frozen=True, slots=True)
class ConstructionGateAdmission:
    execution_id: ConstructionExecutionId
    plan_commitment: Sha256Digest
    gate_binding_commitment: Sha256Digest
    generation_commitment: Sha256Digest
    state: ConstructionAdmissionState
    reason: ConstructionAdmissionReason

    def __post_init__(self) -> None:
        _validate_admission(
            self.execution_id,
            self.state,
            self.reason,
        )
        _require_digest_fields(
            self,
            "plan_commitment",
            "gate_binding_commitment",
            "generation_commitment",
        )


@dataclass(frozen=True, slots=True)
class ConstructionGateRecord:
    execution_id: ConstructionExecutionId
    plan_commitment: Sha256Digest
    gate_binding_commitment: Sha256Digest
    generation_commitment: Sha256Digest
    state: ConstructionGateResultState
    verdict: ConstructionGateVerdict | None = None

    def __post_init__(self) -> None:
        require_exact_type("execution_id", self.execution_id, ConstructionExecutionId)
        _require_digest_fields(
            self,
            "plan_commitment",
            "gate_binding_commitment",
            "generation_commitment",
        )
        if type(self.state) is not ConstructionGateResultState:
            raise ConstructionFlowValidationError("state must be a ConstructionGateResultState.")
        if self.state is ConstructionGateResultState.SUCCEEDED:
            if type(self.verdict) is not ConstructionGateVerdict:
                raise ConstructionFlowValidationError(
                    "successful gate records must carry a ConstructionGateVerdict."
                )
        elif self.verdict is not None:
            raise ConstructionFlowValidationError(
                "unsuccessful gate records must not carry a verdict."
            )


@dataclass(frozen=True, slots=True)
class ConstructionSinkAdmission:
    execution_id: ConstructionExecutionId
    plan_commitment: Sha256Digest
    sink_binding_commitment: Sha256Digest
    generation_commitment: Sha256Digest
    release_commitment: Sha256Digest
    state: ConstructionAdmissionState
    reason: ConstructionAdmissionReason

    def __post_init__(self) -> None:
        _validate_admission(
            self.execution_id,
            self.state,
            self.reason,
        )
        _require_digest_fields(
            self,
            "plan_commitment",
            "sink_binding_commitment",
            "generation_commitment",
            "release_commitment",
        )


@dataclass(frozen=True, slots=True)
class ConstructionSinkRecord:
    execution_id: ConstructionExecutionId
    plan_commitment: Sha256Digest
    sink_binding_commitment: Sha256Digest
    generation_commitment: Sha256Digest
    release_commitment: Sha256Digest
    state: ConstructionSinkState
    withhold_reason: ConstructionWithholdReason | None = None

    def __post_init__(self) -> None:
        require_exact_type("execution_id", self.execution_id, ConstructionExecutionId)
        _require_digest_fields(
            self,
            "plan_commitment",
            "sink_binding_commitment",
            "generation_commitment",
            "release_commitment",
        )
        if type(self.state) is not ConstructionSinkState:
            raise ConstructionFlowValidationError("state must be a ConstructionSinkState.")
        if self.state is ConstructionSinkState.WITHHELD:
            if type(self.withhold_reason) is not ConstructionWithholdReason or (
                self.withhold_reason
                not in (
                    ConstructionWithholdReason.CUSTODY_LOST,
                    ConstructionWithholdReason.SINK_IDENTITY_DRIFT,
                    ConstructionWithholdReason.SINK_AUTHORITY_DENIED,
                    ConstructionWithholdReason.SINK_UNAVAILABLE,
                )
            ):
                raise ConstructionFlowValidationError(
                    "withheld sink records require an exact sink withhold reason."
                )
        elif self.withhold_reason is not None:
            raise ConstructionFlowValidationError(
                "non-withheld sink records must not carry a withhold reason."
            )


@dataclass(frozen=True, slots=True, repr=False)
class ConstructionStageOutcome:
    ordinal: int
    stage_id: str
    state: ConstructionStageResultState

    def __post_init__(self) -> None:
        if type(self.ordinal) is not int or self.ordinal <= 0:
            raise ConstructionFlowValidationError("ordinal must be a positive integer.")
        require_opaque_id("stage_id", self.stage_id)
        if type(self.state) is not ConstructionStageResultState:
            raise ConstructionFlowValidationError("state must be a ConstructionStageResultState.")

    def __repr__(self) -> str:
        return f"<construction stage outcome ordinal={self.ordinal} state={self.state.value!r}>"


@dataclass(frozen=True, slots=True)
class ConstructionFlowOutcome:
    execution_id: ConstructionExecutionId
    disposition: ConstructionDisposition
    withhold_reason: ConstructionWithholdReason | None
    stage_outcomes: tuple[ConstructionStageOutcome, ...]

    def __post_init__(self) -> None:
        require_exact_type("execution_id", self.execution_id, ConstructionExecutionId)
        if type(self.disposition) is not ConstructionDisposition:
            raise ConstructionFlowValidationError("disposition must be a ConstructionDisposition.")
        if self.disposition is ConstructionDisposition.WITHHELD:
            if type(self.withhold_reason) is not ConstructionWithholdReason:
                raise ConstructionFlowValidationError(
                    "withheld outcomes must carry a ConstructionWithholdReason."
                )
        elif self.withhold_reason is not None:
            raise ConstructionFlowValidationError(
                "non-withheld outcomes must not carry a withhold reason."
            )
        if type(self.stage_outcomes) is not tuple or any(
            type(outcome) is not ConstructionStageOutcome for outcome in self.stage_outcomes
        ):
            raise ConstructionFlowValidationError(
                "stage_outcomes must be a tuple of exact ConstructionStageOutcome values."
            )
        if len(self.stage_outcomes) > MAX_CONSTRUCTION_STAGES:
            raise ConstructionFlowValidationError("stage_outcomes exceeds the V1 plan limit.")


@dataclass(frozen=True, slots=True)
class ConstructionFlowSnapshot:
    execution_id: ConstructionExecutionId
    state: ConstructionExecutionState
    next_stage_ordinal: int | None
    current_generation_ordinal: int | None
    stage_outcomes: tuple[ConstructionStageOutcome, ...]
    outcome: ConstructionFlowOutcome | None

    def __post_init__(self) -> None:
        require_exact_type("execution_id", self.execution_id, ConstructionExecutionId)
        if type(self.state) is not ConstructionExecutionState:
            raise ConstructionFlowValidationError("state must be a ConstructionExecutionState.")
        for field_name in ("next_stage_ordinal", "current_generation_ordinal"):
            value = object.__getattribute__(self, field_name)
            if value is not None and (type(value) is not int or value < 0):
                raise ConstructionFlowValidationError(
                    f"{field_name} must be a non-negative integer or None."
                )
        if type(self.stage_outcomes) is not tuple or any(
            type(outcome) is not ConstructionStageOutcome for outcome in self.stage_outcomes
        ):
            raise ConstructionFlowValidationError(
                "stage_outcomes must be a tuple of exact ConstructionStageOutcome values."
            )
        if len(self.stage_outcomes) > MAX_CONSTRUCTION_STAGES:
            raise ConstructionFlowValidationError("stage_outcomes exceeds the V1 plan limit.")
        if self.outcome is not None:
            require_exact_type("outcome", self.outcome, ConstructionFlowOutcome)


@dataclass(frozen=True, slots=True, repr=False)
class CaptureSourceAction:
    execution_id: ConstructionExecutionId
    plan_commitment: Sha256Digest
    source_binding_commitment: Sha256Digest
    source_contract: ConstructionContractIdentity
    subject_contract: ConstructionContractIdentity

    def __post_init__(self) -> None:
        require_exact_type("execution_id", self.execution_id, ConstructionExecutionId)
        _require_digest_fields(self, "plan_commitment", "source_binding_commitment")
        require_exact_type(
            "source_contract",
            self.source_contract,
            ConstructionContractIdentity,
        )
        require_exact_type(
            "subject_contract",
            self.subject_contract,
            ConstructionContractIdentity,
        )

    def __repr__(self) -> str:
        return "<capture construction source>"


@dataclass(frozen=True, slots=True, repr=False)
class RevalidateStageAction:
    execution_id: ConstructionExecutionId
    plan_commitment: Sha256Digest
    stage: SealedConstructionStage
    input_generation: ConstructionGenerationRef

    def __post_init__(self) -> None:
        _validate_stage_action_fields(self)

    def __repr__(self) -> str:
        return _stage_action_repr("revalidate construction stage", self)


@dataclass(frozen=True, slots=True, repr=False)
class InvokeStageAction:
    execution_id: ConstructionExecutionId
    plan_commitment: Sha256Digest
    stage: SealedConstructionStage
    input_generation: ConstructionGenerationRef

    def __post_init__(self) -> None:
        _validate_stage_action_fields(self)

    def __repr__(self) -> str:
        return _stage_action_repr("invoke construction stage", self)


@dataclass(frozen=True, slots=True, repr=False)
class RevalidateGateAction:
    execution_id: ConstructionExecutionId
    plan_commitment: Sha256Digest
    gate_binding_commitment: Sha256Digest
    generation: ConstructionGenerationRef

    def __post_init__(self) -> None:
        _validate_gate_action_fields(self)

    def __repr__(self) -> str:
        return "<revalidate construction gate>"


@dataclass(frozen=True, slots=True, repr=False)
class EvaluateGateAction:
    execution_id: ConstructionExecutionId
    plan_commitment: Sha256Digest
    gate_binding_commitment: Sha256Digest
    generation: ConstructionGenerationRef

    def __post_init__(self) -> None:
        _validate_gate_action_fields(self)

    def __repr__(self) -> str:
        return "<evaluate construction gate>"


@dataclass(frozen=True, slots=True, repr=False)
class RevalidateSinkAction:
    execution_id: ConstructionExecutionId
    plan_commitment: Sha256Digest
    execution_commitment: Sha256Digest
    generation: ConstructionGenerationRef
    gate_result_commitment: Sha256Digest
    sink_binding_commitment: Sha256Digest
    release_commitment: Sha256Digest

    def __post_init__(self) -> None:
        _validate_sink_action_fields(self)

    def __repr__(self) -> str:
        return "<revalidate construction sink>"


@dataclass(frozen=True, slots=True, repr=False)
class InvokeSinkAction:
    """Process-local, destination-bound sink action; evaluator identity is authority."""

    execution_id: ConstructionExecutionId
    plan_commitment: Sha256Digest
    execution_commitment: Sha256Digest
    generation: ConstructionGenerationRef
    gate_result_commitment: Sha256Digest
    sink_binding_commitment: Sha256Digest
    release_commitment: Sha256Digest

    def __post_init__(self) -> None:
        _validate_sink_action_fields(self)

    def __repr__(self) -> str:
        return "<invoke construction sink>"


@dataclass(frozen=True, slots=True)
class StopAction:
    outcome: ConstructionFlowOutcome

    def __post_init__(self) -> None:
        require_exact_type("outcome", self.outcome, ConstructionFlowOutcome)


ConstructionFlowAction = (
    CaptureSourceAction
    | RevalidateStageAction
    | InvokeStageAction
    | RevalidateGateAction
    | EvaluateGateAction
    | RevalidateSinkAction
    | InvokeSinkAction
    | StopAction
)


def execution_commitment(
    plan: SealedConstructionPlan,
    source: ConstructionSourceRecord,
) -> Sha256Digest:
    require_exact_type("plan", plan, SealedConstructionPlan)
    require_exact_type("source", source, ConstructionSourceRecord)
    return _commit(
        "construction.execution",
        (
            source.execution_id.value,
            plan.plan_commitment.value,
            plan.source_binding_commitment.value,
            source.source_result_commitment.value,
            *_contract_fields(source.subject_contract),
            source.subject_commitment.value,
            plan.gate_binding_commitment.value,
            plan.sink_binding_commitment.value,
        ),
    )


def generation_commitment(
    *,
    execution_id: ConstructionExecutionId,
    execution_commitment: Sha256Digest,
    ordinal: int,
    subject_contract: ConstructionContractIdentity,
    subject_commitment: Sha256Digest,
    predecessor_commitment: Sha256Digest | None,
    producing_stage_commitment: Sha256Digest | None,
) -> Sha256Digest:
    require_exact_type("execution_id", execution_id, ConstructionExecutionId)
    require_exact_type("execution_commitment", execution_commitment, Sha256Digest)
    if type(ordinal) is not int or ordinal < 0:
        raise ConstructionFlowValidationError("ordinal must be a non-negative integer.")
    require_exact_type("subject_contract", subject_contract, ConstructionContractIdentity)
    require_exact_type("subject_commitment", subject_commitment, Sha256Digest)
    if predecessor_commitment is not None:
        require_exact_type("predecessor_commitment", predecessor_commitment, Sha256Digest)
    if producing_stage_commitment is not None:
        require_exact_type(
            "producing_stage_commitment",
            producing_stage_commitment,
            Sha256Digest,
        )
    if (predecessor_commitment is None) is not (producing_stage_commitment is None):
        raise ConstructionFlowValidationError(
            "predecessor and producing-stage commitments must appear together."
        )
    if (ordinal == 0) is not (predecessor_commitment is None):
        raise ConstructionFlowValidationError(
            "only generation zero may omit predecessor and producing-stage commitments."
        )
    fields = (
        execution_id.value,
        execution_commitment.value,
        str(ordinal),
        *_contract_fields(subject_contract),
        subject_commitment.value,
        predecessor_commitment.value if predecessor_commitment is not None else "source",
        producing_stage_commitment.value if producing_stage_commitment is not None else "source",
    )
    return _commit("construction.generation", fields)


def gate_result_commitment(record: ConstructionGateRecord) -> Sha256Digest:
    require_exact_type("record", record, ConstructionGateRecord)
    return _commit(
        "construction.gate_result",
        (
            record.execution_id.value,
            record.plan_commitment.value,
            record.gate_binding_commitment.value,
            record.generation_commitment.value,
            record.state.value,
            record.verdict.value if record.verdict is not None else "none",
        ),
    )


def approved_release_commitment(
    *,
    execution_id: ConstructionExecutionId,
    plan_commitment: Sha256Digest,
    execution_commitment: Sha256Digest,
    generation_commitment: Sha256Digest,
    gate_result_commitment: Sha256Digest,
    sink_binding_commitment: Sha256Digest,
) -> Sha256Digest:
    require_exact_type("execution_id", execution_id, ConstructionExecutionId)
    for field_name, value in (
        ("plan_commitment", plan_commitment),
        ("execution_commitment", execution_commitment),
        ("generation_commitment", generation_commitment),
        ("gate_result_commitment", gate_result_commitment),
        ("sink_binding_commitment", sink_binding_commitment),
    ):
        require_exact_type(field_name, value, Sha256Digest)
    return _commit(
        "construction.approved_release",
        (
            execution_id.value,
            plan_commitment.value,
            execution_commitment.value,
            generation_commitment.value,
            gate_result_commitment.value,
            sink_binding_commitment.value,
        ),
    )


def _validate_admission(
    execution_id: ConstructionExecutionId,
    state: ConstructionAdmissionState,
    reason: ConstructionAdmissionReason,
) -> None:
    require_exact_type("execution_id", execution_id, ConstructionExecutionId)
    if type(state) is not ConstructionAdmissionState:
        raise ConstructionFlowValidationError("state must be a ConstructionAdmissionState.")
    if type(reason) is not ConstructionAdmissionReason:
        raise ConstructionFlowValidationError("reason must be a ConstructionAdmissionReason.")
    if (state is ConstructionAdmissionState.ADMITTED) is not (
        reason is ConstructionAdmissionReason.CURRENT
    ):
        raise ConstructionFlowValidationError(
            "admitted state and current reason must appear together."
        )


def _validate_stage_action_fields(
    action: RevalidateStageAction | InvokeStageAction,
) -> None:
    require_exact_type("execution_id", action.execution_id, ConstructionExecutionId)
    require_exact_type("plan_commitment", action.plan_commitment, Sha256Digest)
    require_exact_type("stage", action.stage, SealedConstructionStage)
    require_exact_type(
        "input_generation",
        action.input_generation,
        ConstructionGenerationRef,
    )


def _validate_gate_action_fields(
    action: RevalidateGateAction | EvaluateGateAction,
) -> None:
    require_exact_type("execution_id", action.execution_id, ConstructionExecutionId)
    require_exact_type("plan_commitment", action.plan_commitment, Sha256Digest)
    require_exact_type(
        "gate_binding_commitment",
        action.gate_binding_commitment,
        Sha256Digest,
    )
    require_exact_type("generation", action.generation, ConstructionGenerationRef)


def _validate_sink_action_fields(
    action: RevalidateSinkAction | InvokeSinkAction,
) -> None:
    require_exact_type("execution_id", action.execution_id, ConstructionExecutionId)
    _require_digest_fields(
        action,
        "plan_commitment",
        "execution_commitment",
        "gate_result_commitment",
        "sink_binding_commitment",
        "release_commitment",
    )
    require_exact_type("generation", action.generation, ConstructionGenerationRef)


def _stage_action_repr(
    prefix: str,
    action: RevalidateStageAction | InvokeStageAction,
) -> str:
    return f"<{prefix} ordinal={action.stage.selection.ordinal}>"


def _require_digest_fields(value: object, *field_names: str) -> None:
    for field_name in field_names:
        require_exact_type(
            field_name,
            object.__getattribute__(value, field_name),
            Sha256Digest,
        )


def _contract_fields(identity: ConstructionContractIdentity) -> tuple[str, ...]:
    return (
        identity.steward_id,
        identity.contract_id,
        identity.contract_digest.value,
    )


def _commit(domain: str, fields: tuple[str, ...]) -> Sha256Digest:
    digest = hashlib.sha256()
    _update_field(digest, domain)
    for field in fields:
        _update_field(digest, field)
    return Sha256Digest("sha256:" + digest.hexdigest())


def _update_field(digest: object, value: str) -> None:
    encoded = value.encode("utf-8", errors="strict")
    digest.update(len(encoded).to_bytes(8, "big"))
    digest.update(encoded)
