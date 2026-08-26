"""Private typed application contracts for ADR-124 construction custody."""

from __future__ import annotations

import hashlib
from collections.abc import Mapping
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Protocol

from branespace.kernel.domain.capabilities.contract_declarations import (
    CapabilityContractInstanceValidationBudget,
)
from branespace.kernel.domain.construction_flows.executions import InvokeSinkAction
from branespace.kernel.domain.construction_flows.plans import (
    ConstructionAuthorityBinding,
    ConstructionGateBinding,
    ConstructionInitiatorBinding,
    ConstructionSinkBinding,
    ConstructionSourceBinding,
    SealedConstructionPlan,
    SealedConstructionStage,
)
from branespace.kernel.domain.construction_flows.primitives import (
    ConstructionAdmissionReason,
    ConstructionContractIdentity,
    ConstructionFlowValidationError,
    ConstructionGateVerdict,
    ConstructionInitiatorKind,
    ConstructionSinkState,
    ConstructionWithholdReason,
    Sha256Digest,
)

from .json_custody import (
    _ConstructionCustodyUnavailable,
    _freeze_bounded_json_object,
    _require_construction_json_budget,
)


class _ConstructionAuthorityKind(StrEnum):
    HOST = "host"


class _ConstructionAuthorityPhase(StrEnum):
    PREPARATION = "preparation"
    REVEAL = "reveal"


@dataclass(frozen=True, slots=True)
class _ConstructionHostAuthorityCheck:
    phase: _ConstructionAuthorityPhase
    plan: SealedConstructionPlan
    stage: SealedConstructionStage

    def __post_init__(self) -> None:
        if type(self.phase) is not _ConstructionAuthorityPhase:
            raise ConstructionFlowValidationError("phase must be a construction authority phase.")
        if type(self.plan) is not SealedConstructionPlan:
            raise ConstructionFlowValidationError("plan must be a sealed construction plan.")
        if type(self.stage) is not SealedConstructionStage:
            raise ConstructionFlowValidationError("stage must be a sealed construction stage.")


class _ConstructionHostAuthorityRevalidator(Protocol):
    def revalidate(
        self,
        check: _ConstructionHostAuthorityCheck,
    ) -> ConstructionAdmissionReason: ...


@dataclass(frozen=True, slots=True, repr=False, eq=False)
class _ConstructionHostAuthority:
    """Operation-owned host authority; never a synthetic plugin caller."""

    initiator: ConstructionInitiatorBinding
    binding: ConstructionAuthorityBinding
    revalidator: _ConstructionHostAuthorityRevalidator = field(repr=False, compare=False)
    kind: _ConstructionAuthorityKind = _ConstructionAuthorityKind.HOST

    def __post_init__(self) -> None:
        if (
            type(self.initiator) is not ConstructionInitiatorBinding
            or self.initiator.kind is not ConstructionInitiatorKind.HOST
        ):
            raise ConstructionFlowValidationError(
                "initiator must be an exact host construction initiator."
            )
        if type(self.binding) is not ConstructionAuthorityBinding:
            raise ConstructionFlowValidationError(
                "binding must be a construction authority binding."
            )
        if type(self.kind) is not _ConstructionAuthorityKind or (
            self.kind is not _ConstructionAuthorityKind.HOST
        ):
            raise ConstructionFlowValidationError("construction authority must be host-owned.")
        if not _has_callable_member(self.revalidator, "revalidate"):
            raise ConstructionFlowValidationError(
                "revalidator must provide a callable revalidate method."
            )

    def __repr__(self) -> str:
        return "<construction host authority>"


class _ConstructionConfigurationCommitter(Protocol):
    def commit(self, configuration: Mapping[str, object]) -> Sha256Digest: ...


class _ConstructionConfigurationValidator(Protocol):
    def validate(self, configuration: Mapping[str, object]) -> bool: ...


@dataclass(frozen=True, slots=True, repr=False, eq=False)
class _ConstructionOperatorConfiguration:
    """Bounded private configuration with an operation-defined commitment."""

    payload: Mapping[str, object] = field(repr=False, compare=False)
    commitment: Sha256Digest
    committer: _ConstructionConfigurationCommitter = field(repr=False, compare=False)
    validator: _ConstructionConfigurationValidator = field(repr=False, compare=False)
    validation_budget: CapabilityContractInstanceValidationBudget = field(repr=False)

    def __post_init__(self) -> None:
        _require_construction_json_budget(self.validation_budget)
        frozen = _freeze_bounded_json_object(
            self.payload,
            budget=self.validation_budget,
        )
        if type(self.commitment) is not Sha256Digest:
            raise ConstructionFlowValidationError(
                "commitment must be a construction SHA-256 digest."
            )
        if not _has_callable_member(self.committer, "commit"):
            raise ConstructionFlowValidationError(
                "committer must provide a callable commit method."
            )
        if not _has_callable_member(self.validator, "validate"):
            raise ConstructionFlowValidationError(
                "validator must provide a callable validate method."
            )
        actual = _validated_configuration_commitment(
            validator=self.validator,
            committer=self.committer,
            configuration=frozen,
        )
        if actual is None:
            raise ConstructionFlowValidationError(
                "configuration validation or commitment is unavailable."
            )
        if type(actual) is not Sha256Digest or actual != self.commitment:
            raise ConstructionFlowValidationError("configuration commitment does not match.")
        object.__setattr__(self, "payload", frozen)

    def __repr__(self) -> str:
        return "<construction operator configuration>"


_MAX_CONSTRUCTION_SUBJECT_SNAPSHOT_BYTES = 4_194_304


@dataclass(frozen=True, slots=True, repr=False)
class _ConstructionSubjectSnapshot:
    """Bounded immutable canonical subject bytes under one exact contract."""

    subject_contract: ConstructionContractIdentity
    payload: bytes = field(repr=False)
    commitment: Sha256Digest = field(init=False)

    def __post_init__(self) -> None:
        if type(self.subject_contract) is not ConstructionContractIdentity:
            raise ConstructionFlowValidationError(
                "subject_contract must be an exact construction contract identity."
            )
        if type(self.payload) is not bytes:
            raise ConstructionFlowValidationError("subject snapshot payload must be exact bytes.")
        if len(self.payload) > _MAX_CONSTRUCTION_SUBJECT_SNAPSHOT_BYTES:
            raise ConstructionFlowValidationError("subject snapshot exceeds the V1 byte limit.")
        object.__setattr__(
            self,
            "commitment",
            _subject_snapshot_commitment(self.subject_contract, self.payload),
        )

    def __repr__(self) -> str:
        return "<construction subject snapshot>"


class _ConstructionSubjectCodec(Protocol):
    """Operation-owned canonical snapshot and ADR-117 payload adapter."""

    @property
    def subject_contract(self) -> ConstructionContractIdentity: ...

    def validate_snapshot(self, snapshot: _ConstructionSubjectSnapshot) -> None: ...

    def encode_request(
        self,
        snapshot: _ConstructionSubjectSnapshot,
        configuration: Mapping[str, object],
    ) -> Mapping[str, object]: ...

    def decode_response(
        self,
        payload: Mapping[str, object],
    ) -> _ConstructionSubjectSnapshot: ...


class _ConstructionSourceAdapter(Protocol):
    """One operation-owned source; its callable is retained by the coordinator."""

    @property
    def binding(self) -> ConstructionSourceBinding: ...

    def revalidate(self, plan: SealedConstructionPlan) -> ConstructionAdmissionReason: ...

    def capture(self) -> _CapturedConstructionCandidate: ...


@dataclass(frozen=True, slots=True, repr=False)
class _CapturedConstructionCandidate:
    """One atomic source-owned result/subject capture under the sealed binding."""

    source_binding_commitment: Sha256Digest
    source_result_commitment: Sha256Digest
    snapshot: _ConstructionSubjectSnapshot = field(repr=False)

    def __post_init__(self) -> None:
        if type(self.source_binding_commitment) is not Sha256Digest:
            raise ConstructionFlowValidationError(
                "source_binding_commitment must be a construction SHA-256 digest."
            )
        if type(self.source_result_commitment) is not Sha256Digest:
            raise ConstructionFlowValidationError(
                "source_result_commitment must be a construction SHA-256 digest."
            )
        if type(self.snapshot) is not _ConstructionSubjectSnapshot:
            raise ConstructionFlowValidationError(
                "snapshot must be an exact construction subject snapshot."
            )

    def __repr__(self) -> str:
        return "<captured construction candidate>"


class _ConstructionGateAdapter(Protocol):
    @property
    def binding(self) -> ConstructionGateBinding: ...

    def revalidate(self, plan: SealedConstructionPlan) -> ConstructionAdmissionReason: ...

    def evaluate(self, snapshot: _ConstructionSubjectSnapshot) -> ConstructionGateVerdict: ...


class _ConstructionSinkAdapter(Protocol):
    @property
    def binding(self) -> ConstructionSinkBinding: ...

    def revalidate(self, plan: SealedConstructionPlan) -> ConstructionAdmissionReason: ...

    def claim_and_consume(
        self,
        *,
        plan: SealedConstructionPlan,
        action: InvokeSinkAction,
        snapshot: _ConstructionSubjectSnapshot,
    ) -> _ConstructionSinkResult: ...


@dataclass(frozen=True, slots=True, repr=False)
class _ConstructionSinkResult:
    """Atomic operation-sink result; WITHHELD proves its claim never opened."""

    state: ConstructionSinkState
    withhold_reason: ConstructionWithholdReason | None = None

    def __post_init__(self) -> None:
        if type(self.state) is not ConstructionSinkState:
            raise ConstructionFlowValidationError("state must be a construction sink state.")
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
                    "withheld sink results require an exact sink withhold reason."
                )
        elif self.withhold_reason is not None:
            raise ConstructionFlowValidationError(
                "non-withheld sink results must not carry a withhold reason."
            )

    def __repr__(self) -> str:
        return f"<construction sink result state={self.state.value!r}>"


@dataclass(frozen=True, slots=True, repr=False, eq=False)
class _BoundConstructionSource:
    binding: ConstructionSourceBinding
    adapter: _ConstructionSourceAdapter = field(repr=False, compare=False)

    def __post_init__(self) -> None:
        if type(self.binding) is not ConstructionSourceBinding or not _adapter_matches(
            self.adapter,
            binding=self.binding,
            methods=("revalidate", "capture"),
        ):
            raise ConstructionFlowValidationError(
                "construction source adapter does not match its exact binding."
            )

    def __repr__(self) -> str:
        return "<bound construction source>"


@dataclass(frozen=True, slots=True, repr=False, eq=False)
class _BoundConstructionGate:
    binding: ConstructionGateBinding
    adapter: _ConstructionGateAdapter = field(repr=False, compare=False)

    def __post_init__(self) -> None:
        if type(self.binding) is not ConstructionGateBinding or not _adapter_matches(
            self.adapter,
            binding=self.binding,
            methods=("revalidate", "evaluate"),
        ):
            raise ConstructionFlowValidationError(
                "construction gate adapter does not match its exact binding."
            )

    def __repr__(self) -> str:
        return "<bound construction gate>"


@dataclass(frozen=True, slots=True, repr=False, eq=False)
class _BoundConstructionSink:
    binding: ConstructionSinkBinding
    adapter: _ConstructionSinkAdapter = field(repr=False, compare=False)

    def __post_init__(self) -> None:
        if type(self.binding) is not ConstructionSinkBinding or not _adapter_matches(
            self.adapter,
            binding=self.binding,
            methods=("revalidate", "claim_and_consume"),
        ):
            raise ConstructionFlowValidationError(
                "construction sink adapter does not match its exact binding."
            )

    def __repr__(self) -> str:
        return "<bound construction sink>"


def _subject_snapshot_commitment(
    subject_contract: ConstructionContractIdentity,
    payload: bytes,
) -> Sha256Digest:
    digest = hashlib.sha256()
    digest.update(b"branespace.construction.subject_snapshot.v1\0")
    for value in (
        subject_contract.steward_id.encode("utf-8"),
        subject_contract.contract_id.encode("utf-8"),
        subject_contract.contract_digest.value.encode("ascii"),
        payload,
    ):
        digest.update(len(value).to_bytes(8, "big"))
        digest.update(value)
    return Sha256Digest("sha256:" + digest.hexdigest())


def _has_callable_member(value: object, name: str) -> bool:
    try:
        return callable(getattr(value, name, None))
    except BaseException:
        return False


def _adapter_matches(
    adapter: object,
    *,
    binding: object,
    methods: tuple[str, ...],
) -> bool:
    try:
        return getattr(adapter, "binding", None) is binding and all(
            callable(getattr(adapter, name, None)) for name in methods
        )
    except BaseException:
        return False


def _validated_configuration_commitment(
    *,
    validator: _ConstructionConfigurationValidator,
    committer: _ConstructionConfigurationCommitter,
    configuration: Mapping[str, object],
) -> Sha256Digest | None:
    try:
        if validator.validate(configuration) is not True:
            return None
        commitment = committer.commit(configuration)
        return commitment if type(commitment) is Sha256Digest else None
    except BaseException:
        return None


def _verify_subject_snapshot(
    *,
    snapshot: object,
    subject_contract: ConstructionContractIdentity,
    codec: _ConstructionSubjectCodec,
) -> bool:
    try:
        if (
            type(snapshot) is not _ConstructionSubjectSnapshot
            or snapshot.subject_contract != subject_contract
            or snapshot.subject_contract != codec.subject_contract
            or type(snapshot.payload) is not bytes
            or len(snapshot.payload) > _MAX_CONSTRUCTION_SUBJECT_SNAPSHOT_BYTES
        ):
            return False
        before = (
            snapshot.subject_contract,
            snapshot.payload,
            snapshot.commitment,
        )
        codec.validate_snapshot(snapshot)
        retained = False
        retainer = getattr(codec, "_retain_operation_snapshot", None)
        if callable(retainer):
            retained = retainer(snapshot) is snapshot
        return (
            type(snapshot.subject_contract) is ConstructionContractIdentity
            and type(snapshot.payload) is bytes
            and type(snapshot.commitment) is Sha256Digest
            and (
                snapshot.subject_contract,
                snapshot.payload,
                snapshot.commitment,
            )
            == before
            and (
                retained
                or _subject_snapshot_commitment(snapshot.subject_contract, snapshot.payload)
                == snapshot.commitment
            )
        )
    except _ConstructionCustodyUnavailable:
        raise
    except ValueError:
        return False
    except BaseException:
        raise _ConstructionCustodyUnavailable from None
