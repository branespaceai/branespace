"""Test-only public-response construction-flow experiment.

This module is package-excluded feasibility evidence.  Its ``test.flow.*``
identities are not Branespace contracts, plugin APIs, permissions, or
production-eligibility claims.  It supplies response-specific declarations and
adapters to the bounded shared test evaluator; it adds no production executor.
"""

from __future__ import annotations

import hashlib
import inspect
import json
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import NoReturn

from branespace.kernel.domain.agents.sequential.contracts.sequential_lifecycle_contracts import (
    AgentRunSequentialResponse,
)
from tests.system.information_flows.linear_flow_experiment import (
    FlowEvaluationFailure,
    FlowGateVerdict,
    LinearFlowStage,
    LinearFlowStageOutcome,
    PreparedLinearFlow,
)

PUBLIC_RESPONSE_PORT_ID = "test.flow.public_response.before_disclosure.v1"
PUBLIC_TEXT_SUBJECT_ID = "test.flow.public_text_blocks.v1"
IMMUTABLE_TRANSFORM_PROTOCOL_ID = "test.flow.immutable_transform.v1"
MANDATORY_GATE_PROTOCOL_ID = "test.flow.mandatory_disclosure_gate.v1"

_MAX_PUBLIC_TEXT_BYTES = 1_048_576
_FAILURE_POLICY = "withhold"


class FlowPreparationError(ValueError):
    """A content-free failure raised before the source may yield X0."""

    def __init__(self, reason_code: str) -> None:
        self.reason_code = reason_code
        super().__init__(reason_code)


GateVerdict = FlowGateVerdict


@dataclass(frozen=True, slots=True, repr=False)
class PublicTextSubject:
    """One immutable, bounded, test-only candidate information subject."""

    blocks: tuple[str, ...]

    def __post_init__(self) -> None:
        if type(self.blocks) is not tuple or not self.blocks:
            raise ValueError("public_text_subject_invalid")
        if any(type(block) is not str or not block for block in self.blocks):
            raise ValueError("public_text_subject_invalid")
        if sum(len(block.encode("utf-8")) for block in self.blocks) > _MAX_PUBLIC_TEXT_BYTES:
            raise ValueError("public_text_subject_over_limit")

    def __repr__(self) -> str:
        return "<test public text subject: redacted>"


@dataclass(frozen=True, slots=True)
class ResponseSourceDeclaration:
    source_id: str
    runtime_revision: str
    supported_ports: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class ResponseSourceRuntime:
    source_id: str
    runtime_revision: str
    yield_response: Callable[[], AgentRunSequentialResponse] = field(
        repr=False,
        compare=False,
    )


@dataclass(frozen=True, slots=True)
class ResponseOperatorDeclaration:
    operator_id: str
    runtime_revision: str
    port_id: str
    protocol_id: str
    input_subject_id: str
    output_subject_id: str
    runtime_binding_digest: str


@dataclass(frozen=True, slots=True)
class ResponseOperatorRuntime:
    operator_id: str
    runtime_revision: str
    transform: Callable[[PublicTextSubject], PublicTextSubject] = field(
        repr=False,
        compare=False,
    )


@dataclass(frozen=True, slots=True)
class ResponseStageSelection:
    stage_id: str
    operator_id: str
    runtime_revision: str
    configuration_digest: str
    runtime_binding_digest: str


@dataclass(frozen=True, slots=True)
class ResponseProcessingProfile:
    profile_id: str
    profile_revision: str
    port_id: str
    stages: tuple[ResponseStageSelection, ...]


@dataclass(frozen=True, slots=True)
class ResponseGateDeclaration:
    gate_id: str
    runtime_revision: str
    port_id: str
    protocol_id: str
    subject_id: str


@dataclass(frozen=True, slots=True)
class ResponseGateRuntime:
    gate_id: str
    runtime_revision: str
    decide: Callable[[PublicTextSubject], GateVerdict] = field(
        repr=False,
        compare=False,
    )


@dataclass(frozen=True, slots=True)
class ResponseFlowAuthority:
    operation_id: str
    stage_grants: tuple[tuple[str, str, str], ...]
    gate_grant: tuple[str, str]


@dataclass(frozen=True, slots=True)
class SealedResponseStage:
    ordinal: int
    stage_id: str
    operator_id: str
    runtime_revision: str
    configuration_digest: str
    runtime_binding_digest: str


@dataclass(frozen=True, slots=True, repr=False)
class SealedResponseFlowPlan:
    source_id: str
    source_runtime_revision: str
    profile_id: str
    profile_revision: str
    operation_id: str
    port_id: str
    stages: tuple[SealedResponseStage, ...]
    gate_id: str
    gate_runtime_revision: str
    failure_policy: str
    plan_digest: str

    def __repr__(self) -> str:
        return f"<sealed test response flow digest={self.plan_digest} stages={len(self.stages)}>"


ResponseStageOutcome = LinearFlowStageOutcome


@dataclass(frozen=True, slots=True, repr=False)
class ResponseFlowResult:
    state: str
    reason_code: str | None
    released_subject: PublicTextSubject | None
    final_generation: int | None
    stage_outcomes: tuple[ResponseStageOutcome, ...]

    def __post_init__(self) -> None:
        if self.state == "released":
            if self.reason_code is not None or self.released_subject is None:
                raise ValueError("released flow result is inconsistent")
        elif self.state == "withheld":
            if self.reason_code is None or self.released_subject is not None:
                raise ValueError("withheld flow result is inconsistent")
        else:
            raise ValueError("flow result state is invalid")

    def __repr__(self) -> str:
        return (
            "<test response flow result "
            f"state={self.state} reason={self.reason_code!r} "
            f"stages={len(self.stage_outcomes)}>"
        )


class PreparedResponseFlow:
    """One-shot ownership of the already sealed test-only operation plan."""

    __slots__ = "_linear", "plan"

    def __init__(
        self,
        *,
        plan: SealedResponseFlowPlan,
        source: ResponseSourceRuntime,
        operators: tuple[ResponseOperatorRuntime, ...],
        gate: ResponseGateRuntime,
    ) -> None:
        self.plan = plan
        self._linear = PreparedLinearFlow(
            source=_response_source(source),
            stages=tuple(
                LinearFlowStage(
                    ordinal=stage.ordinal,
                    stage_id=stage.stage_id,
                    operator_id=stage.operator_id,
                    transform=_response_transform(runtime),
                )
                for stage, runtime in zip(plan.stages, operators, strict=True)
            ),
            gate=_response_gate(gate),
            exact_subject_type=PublicTextSubject,
        )

    def evaluate(self) -> ResponseFlowResult:
        try:
            result = self._linear.evaluate()
        except RuntimeError as error:
            if str(error) == "linear_flow_already_evaluated":
                raise RuntimeError("response_flow_already_evaluated") from None
            raise
        return ResponseFlowResult(
            state=result.state,
            reason_code=result.reason_code,
            released_subject=result.released_subject,
            final_generation=result.final_generation,
            stage_outcomes=result.stage_outcomes,
        )


def prepare_response_flow(
    *,
    source_declaration: ResponseSourceDeclaration,
    source_runtime: ResponseSourceRuntime,
    operator_declarations: tuple[ResponseOperatorDeclaration, ...],
    operator_runtimes: tuple[ResponseOperatorRuntime, ...],
    profile: ResponseProcessingProfile,
    gate_declaration: ResponseGateDeclaration,
    gate_runtime: ResponseGateRuntime,
    authority: ResponseFlowAuthority,
) -> PreparedResponseFlow:
    """Resolve and seal every content-free fact before permitting X0."""

    _require_exact_types(
        (source_declaration, ResponseSourceDeclaration),
        (source_runtime, ResponseSourceRuntime),
        (profile, ResponseProcessingProfile),
        (gate_declaration, ResponseGateDeclaration),
        (gate_runtime, ResponseGateRuntime),
        (authority, ResponseFlowAuthority),
    )
    if type(operator_declarations) is not tuple or any(
        type(item) is not ResponseOperatorDeclaration for item in operator_declarations
    ):
        _reject("operator_declaration_invalid")
    if type(operator_runtimes) is not tuple or any(
        type(item) is not ResponseOperatorRuntime for item in operator_runtimes
    ):
        _reject("operator_runtime_invalid")
    if profile.port_id != PUBLIC_RESPONSE_PORT_ID:
        _reject("profile_port_mismatch")
    if type(profile.stages) is not tuple or any(
        type(stage) is not ResponseStageSelection for stage in profile.stages
    ):
        _reject("profile_stages_invalid")
    if len({stage.stage_id for stage in profile.stages}) != len(profile.stages):
        _reject("profile_stage_duplicate")
    if profile.stages and PUBLIC_RESPONSE_PORT_ID not in source_declaration.supported_ports:
        _reject("source_port_closed")
    if (
        source_runtime.source_id != source_declaration.source_id
        or source_runtime.runtime_revision != source_declaration.runtime_revision
    ):
        _reject("source_runtime_identity_mismatch")
    _require_arity(source_runtime.yield_response, 0, "source_runtime_invalid")

    declarations = _unique_by_identity(
        operator_declarations,
        label="operator",
    )
    runtimes = _unique_by_identity(operator_runtimes, label="operator_runtime")
    selected_runtimes: list[ResponseOperatorRuntime] = []
    sealed_stages: list[SealedResponseStage] = []
    for ordinal, selection in enumerate(profile.stages, start=1):
        identity = (selection.operator_id, selection.runtime_revision)
        declaration = declarations.get(identity)
        if declaration is None:
            _reject("operator_unknown")
        if (
            declaration.port_id != PUBLIC_RESPONSE_PORT_ID
            or declaration.protocol_id != IMMUTABLE_TRANSFORM_PROTOCOL_ID
            or declaration.input_subject_id != PUBLIC_TEXT_SUBJECT_ID
            or declaration.output_subject_id != PUBLIC_TEXT_SUBJECT_ID
        ):
            _reject("operator_incompatible")
        if not _is_sha256_digest(declaration.runtime_binding_digest) or not _is_sha256_digest(
            selection.runtime_binding_digest
        ):
            _reject("operator_runtime_binding_invalid")
        if declaration.runtime_binding_digest != selection.runtime_binding_digest:
            _reject("operator_runtime_binding_mismatch")
        runtime = runtimes.get(identity)
        if runtime is None:
            if any(item.operator_id == selection.operator_id for item in operator_runtimes):
                _reject("operator_runtime_identity_mismatch")
            _reject("operator_runtime_missing")
        grant = (selection.stage_id, *identity)
        if grant not in authority.stage_grants:
            _reject("operator_authority_denied")
        _require_arity(runtime.transform, 1, "operator_runtime_invalid")
        selected_runtimes.append(runtime)
        sealed_stages.append(
            SealedResponseStage(
                ordinal=ordinal,
                stage_id=selection.stage_id,
                operator_id=selection.operator_id,
                runtime_revision=selection.runtime_revision,
                configuration_digest=selection.configuration_digest,
                runtime_binding_digest=selection.runtime_binding_digest,
            )
        )

    if (
        gate_declaration.port_id != PUBLIC_RESPONSE_PORT_ID
        or gate_declaration.protocol_id != MANDATORY_GATE_PROTOCOL_ID
        or gate_declaration.subject_id != PUBLIC_TEXT_SUBJECT_ID
    ):
        _reject("gate_incompatible")
    if (
        gate_runtime.gate_id != gate_declaration.gate_id
        or gate_runtime.runtime_revision != gate_declaration.runtime_revision
    ):
        _reject("gate_runtime_identity_mismatch")
    if authority.gate_grant != (
        gate_declaration.gate_id,
        gate_declaration.runtime_revision,
    ):
        _reject("gate_authority_denied")
    _require_arity(gate_runtime.decide, 1, "gate_runtime_invalid")

    plan_fields = {
        "source": [source_declaration.source_id, source_declaration.runtime_revision],
        "profile": [profile.profile_id, profile.profile_revision],
        "operation": authority.operation_id,
        "port": profile.port_id,
        "stages": [
            [
                stage.ordinal,
                stage.stage_id,
                stage.operator_id,
                stage.runtime_revision,
                stage.configuration_digest,
                stage.runtime_binding_digest,
            ]
            for stage in sealed_stages
        ],
        "gate": [gate_declaration.gate_id, gate_declaration.runtime_revision],
        "failure_policy": _FAILURE_POLICY,
    }
    plan_digest = hashlib.sha256(
        json.dumps(
            plan_fields,
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
        ).encode("utf-8")
    ).hexdigest()
    return PreparedResponseFlow(
        plan=SealedResponseFlowPlan(
            source_id=source_declaration.source_id,
            source_runtime_revision=source_declaration.runtime_revision,
            profile_id=profile.profile_id,
            profile_revision=profile.profile_revision,
            operation_id=authority.operation_id,
            port_id=profile.port_id,
            stages=tuple(sealed_stages),
            gate_id=gate_declaration.gate_id,
            gate_runtime_revision=gate_declaration.runtime_revision,
            failure_policy=_FAILURE_POLICY,
            plan_digest=plan_digest,
        ),
        source=source_runtime,
        operators=tuple(selected_runtimes),
        gate=gate_runtime,
    )


def _require_exact_types(*pairs: tuple[object, type[object]]) -> None:
    for value, expected in pairs:
        if type(value) is not expected:
            _reject("flow_declaration_invalid")


def _unique_by_identity(
    values: tuple[ResponseOperatorDeclaration, ...] | tuple[ResponseOperatorRuntime, ...],
    *,
    label: str,
) -> dict[tuple[str, str], ResponseOperatorDeclaration | ResponseOperatorRuntime]:
    indexed: dict[
        tuple[str, str],
        ResponseOperatorDeclaration | ResponseOperatorRuntime,
    ] = {}
    for value in values:
        identity = (value.operator_id, value.runtime_revision)
        if identity in indexed:
            _reject(f"{label}_ambiguous")
        indexed[identity] = value
    return indexed


def _require_arity(handler: Callable[..., object], arity: int, reason: str) -> None:
    try:
        signature = inspect.signature(handler)
    except TypeError, ValueError:
        _reject(reason)
    parameters = tuple(signature.parameters.values())
    if len(parameters) != arity or any(
        parameter.kind
        not in {inspect.Parameter.POSITIONAL_ONLY, inspect.Parameter.POSITIONAL_OR_KEYWORD}
        for parameter in parameters
    ):
        _reject(reason)


def _is_sha256_digest(value: object) -> bool:
    return (
        type(value) is str
        and len(value) == 71
        and value.startswith("sha256:")
        and all(character in "0123456789abcdef" for character in value[7:])
    )


def _response_source(
    runtime: ResponseSourceRuntime,
) -> Callable[[], PublicTextSubject]:
    def yield_subject() -> PublicTextSubject:
        try:
            response = runtime.yield_response()
        except Exception:
            raise RuntimeError("test response source failed") from None
        if type(response) is not AgentRunSequentialResponse:
            raise FlowEvaluationFailure("source_result_invalid")
        try:
            return PublicTextSubject(tuple(block["text"] for block in response.payload["output"]))
        except KeyError, TypeError, ValueError:
            raise FlowEvaluationFailure("source_result_invalid") from None

    return yield_subject


def _response_transform(
    runtime: ResponseOperatorRuntime,
) -> Callable[[PublicTextSubject], PublicTextSubject]:
    def transform(subject: PublicTextSubject) -> PublicTextSubject:
        try:
            return runtime.transform(subject)
        except Exception:
            raise RuntimeError("test response operator failed") from None

    return transform


def _response_gate(
    runtime: ResponseGateRuntime,
) -> Callable[[PublicTextSubject], FlowGateVerdict]:
    def decide(subject: PublicTextSubject) -> FlowGateVerdict:
        try:
            return runtime.decide(subject)
        except Exception:
            raise RuntimeError("test response gate failed") from None

    return decide


def _reject(reason_code: str) -> NoReturn:
    raise FlowPreparationError(reason_code)
