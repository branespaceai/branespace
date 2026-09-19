from __future__ import annotations

import asyncio
import json
import tempfile
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from threading import RLock
from types import SimpleNamespace

from branespace.app.services.construction_flows.claims import (
    _ConstructionFlowClaimRegistry,
)
from branespace.app.services.construction_flows.contracts import (
    _BoundConstructionGate,
    _BoundConstructionSink,
    _BoundConstructionSource,
    _CapturedConstructionCandidate,
    _ConstructionOperatorConfiguration,
    _ConstructionSinkResult,
    _ConstructionSubjectSnapshot,
)
from branespace.app.services.construction_flows.coordinator import (
    _prepare_construction_flow,
    _PreparedConstructionFlow,
)
from branespace.app.services.construction_flows.operator_bindings import (
    _BoundConstructionOperator,
)
from branespace.app.services.construction_flows.runtime_fence import (
    _bind_construction_runtime,
    _ConstructionRuntimeFence,
)
from branespace.app.services.extensions.runtime import (
    MountedPluginRuntime,
    PluginRuntimeLoadingResult,
    mount_plugin_runtime,
)
from branespace.kernel.domain.capabilities.contract_declarations import (
    CapabilityContractInstanceValidationBudget,
)
from branespace.kernel.domain.construction_flows.executions import (
    InvokeSinkAction,
    approved_release_commitment,
)
from branespace.kernel.domain.construction_flows.plans import (
    ConstructionGateBinding,
    ConstructionSinkBinding,
    ConstructionSourceBinding,
    SealedConstructionPlan,
    SealedConstructionStage,
)
from branespace.kernel.domain.construction_flows.primitives import (
    ConstructionAdmissionReason,
    ConstructionExecutionId,
    ConstructionGateVerdict,
    ConstructionSinkState,
    ConstructionWithholdReason,
    Sha256Digest,
)

from .fixtures import SUBJECT, digest

CANARY = "CANARY_PRIVATE_EXCEPTION_TEXT_MUST_NOT_ESCAPE"
BUDGET = CapabilityContractInstanceValidationBudget(
    max_nodes=128,
    max_depth=8,
    max_string_utf8_bytes=4_096,
    max_array_items=128,
    max_integer_bits=128,
)


def canonical_payload(blocks: Sequence[str]) -> bytes:
    if any(type(block) is not str for block in blocks):
        raise ValueError("test blocks must be exact strings")
    return json.dumps(
        {"blocks": list(blocks)},
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")


def snapshot(*blocks: str) -> _ConstructionSubjectSnapshot:
    return _ConstructionSubjectSnapshot(
        subject_contract=SUBJECT,
        payload=canonical_payload(blocks),
    )


def snapshot_blocks(value: _ConstructionSubjectSnapshot) -> tuple[str, ...]:
    if type(value) is not _ConstructionSubjectSnapshot:
        raise ValueError("test snapshot type is not exact")
    try:
        decoded = json.loads(value.payload)
    except UnicodeDecodeError, json.JSONDecodeError:
        raise ValueError("test snapshot bytes are invalid") from None
    if type(decoded) is not dict or tuple(decoded) != ("blocks",):
        raise ValueError("test snapshot root is invalid")
    blocks = decoded["blocks"]
    if type(blocks) is not list or any(type(block) is not str for block in blocks):
        raise ValueError("test snapshot blocks are invalid")
    return tuple(blocks)


class SnapshotCodec:
    subject_contract = SUBJECT

    def __init__(
        self,
        *,
        on_validate: Callable[[_ConstructionSubjectSnapshot], None] | None = None,
        on_encode: Callable[[_ConstructionSubjectSnapshot], None] | None = None,
        on_decode: Callable[[Mapping[str, object]], None] | None = None,
    ) -> None:
        self._on_validate = on_validate
        self._on_encode = on_encode
        self._on_decode = on_decode

    def validate_snapshot(self, value: _ConstructionSubjectSnapshot) -> None:
        if self._on_validate is not None:
            self._on_validate(value)
        blocks = snapshot_blocks(value)
        if value.subject_contract != self.subject_contract:
            raise ValueError("test snapshot contract is invalid")
        if canonical_payload(blocks) != value.payload:
            raise ValueError("test snapshot is not canonical")
        recomputed = _ConstructionSubjectSnapshot(
            subject_contract=value.subject_contract,
            payload=memoryview(value.payload).tobytes(),
        )
        if recomputed.commitment != value.commitment:
            raise ValueError("test snapshot commitment is invalid")

    def encode_request(
        self,
        value: _ConstructionSubjectSnapshot,
        configuration: Mapping[str, object],
    ) -> Mapping[str, object]:
        del configuration
        if self._on_encode is not None:
            self._on_encode(value)
        return {"blocks": list(snapshot_blocks(value))}

    def decode_response(
        self,
        payload: Mapping[str, object],
    ) -> _ConstructionSubjectSnapshot:
        if self._on_decode is not None:
            self._on_decode(payload)
        blocks = payload.get("blocks")
        if isinstance(blocks, (str, bytes)) or not isinstance(blocks, Sequence):
            raise ValueError("test response blocks are invalid")
        if any(type(block) is not str for block in blocks):
            raise ValueError("test response blocks are invalid")
        return snapshot(*blocks)


class ReasonSchedule:
    def __init__(self, *reasons: ConstructionAdmissionReason) -> None:
        self._reasons = reasons or (ConstructionAdmissionReason.CURRENT,)
        self.calls = 0

    def next(self) -> ConstructionAdmissionReason:
        index = min(self.calls, len(self._reasons) - 1)
        self.calls += 1
        return self._reasons[index]


@dataclass(slots=True, repr=False)
class SourceAdapter:
    binding: ConstructionSourceBinding
    value: _ConstructionSubjectSnapshot
    reasons: ReasonSchedule = field(default_factory=ReasonSchedule)
    failure: BaseException | None = field(default=None, repr=False)
    after_capture: Callable[[], None] | None = field(default=None, repr=False)
    calls: int = 0
    _binding_commitment: Sha256Digest = field(init=False, repr=False)

    def revalidate(self, plan: SealedConstructionPlan) -> ConstructionAdmissionReason:
        if plan.source is not self.binding:
            return ConstructionAdmissionReason.IDENTITY_DRIFT
        return self.reasons.next()

    def capture(self) -> _CapturedConstructionCandidate:
        self.calls += 1
        if self.failure is not None:
            raise self.failure
        candidate = _CapturedConstructionCandidate(
            source_binding_commitment=self._binding_commitment,
            source_result_commitment=digest("source-result"),
            snapshot=self.value,
        )
        if self.after_capture is not None:
            self.after_capture()
        return candidate

    def install_binding_commitment(self, value: Sha256Digest) -> None:
        self._binding_commitment = value


@dataclass(slots=True, repr=False)
class GateAdapter:
    binding: ConstructionGateBinding
    verdict: ConstructionGateVerdict = ConstructionGateVerdict.ALLOW
    reasons: ReasonSchedule = field(default_factory=ReasonSchedule)
    callback: Callable[[_ConstructionSubjectSnapshot], ConstructionGateVerdict] | None = field(
        default=None,
        repr=False,
    )
    calls: int = 0
    payloads: list[bytes] = field(default_factory=list)

    def revalidate(self, plan: SealedConstructionPlan) -> ConstructionAdmissionReason:
        if plan.gate is not self.binding:
            return ConstructionAdmissionReason.IDENTITY_DRIFT
        return self.reasons.next()

    def evaluate(self, value: _ConstructionSubjectSnapshot) -> ConstructionGateVerdict:
        self.calls += 1
        self.payloads.append(memoryview(value.payload).tobytes())
        if self.callback is not None:
            return self.callback(value)
        return self.verdict


@dataclass(slots=True, repr=False)
class SinkAdapter:
    binding: ConstructionSinkBinding
    state: ConstructionSinkState = ConstructionSinkState.SUCCEEDED
    withhold_reason: ConstructionWithholdReason | None = None
    reasons: ReasonSchedule = field(default_factory=ReasonSchedule)
    callback: Callable[[_ConstructionSubjectSnapshot], object] | None = field(
        default=None,
        repr=False,
    )
    failure: BaseException | None = field(default=None, repr=False)
    calls: int = 0
    destination_claims: int = 0
    payloads: list[bytes] = field(default_factory=list)
    _claimed: bool = field(default=False, init=False, repr=False)
    _lock: RLock = field(default_factory=RLock, init=False, repr=False)

    def revalidate(self, plan: SealedConstructionPlan) -> ConstructionAdmissionReason:
        with self._lock:
            if plan.sink is not self.binding:
                return ConstructionAdmissionReason.IDENTITY_DRIFT
            return self.reasons.next()

    def claim_and_consume(
        self,
        *,
        plan: SealedConstructionPlan,
        action: InvokeSinkAction,
        snapshot: _ConstructionSubjectSnapshot,
    ) -> _ConstructionSinkResult:
        with self._lock:
            reason = self.revalidate(plan)
            if reason is not ConstructionAdmissionReason.CURRENT:
                return _ConstructionSinkResult(
                    ConstructionSinkState.WITHHELD,
                    _sink_withhold_reason(reason),
                )
            if (
                plan.sink is not self.binding
                or not _sink_action_matches(plan=plan, action=action, snapshot=snapshot)
                or self._claimed
            ):
                return _ConstructionSinkResult(
                    ConstructionSinkState.WITHHELD,
                    (
                        ConstructionWithholdReason.SINK_UNAVAILABLE
                        if self._claimed
                        else ConstructionWithholdReason.SINK_IDENTITY_DRIFT
                    ),
                )
            if self.state is ConstructionSinkState.WITHHELD:
                return _ConstructionSinkResult(self.state, self.withhold_reason)
            self._claimed = True
            self.destination_claims += 1
            self.calls += 1
            self.payloads.append(memoryview(snapshot.payload).tobytes())
            if self.failure is not None:
                raise self.failure
            if self.callback is not None:
                candidate = self.callback(snapshot)
                if type(candidate) is _ConstructionSinkResult:
                    return (
                        _ConstructionSinkResult(ConstructionSinkState.OUTCOME_UNKNOWN)
                        if candidate.state is ConstructionSinkState.WITHHELD
                        else candidate
                    )
                if type(candidate) is ConstructionSinkState:
                    return _ConstructionSinkResult(candidate)
                return candidate  # type: ignore[return-value]
            return _ConstructionSinkResult(self.state)


def _sink_withhold_reason(
    reason: ConstructionAdmissionReason,
) -> ConstructionWithholdReason:
    if reason is ConstructionAdmissionReason.IDENTITY_DRIFT:
        return ConstructionWithholdReason.SINK_IDENTITY_DRIFT
    if reason is ConstructionAdmissionReason.AUTHORITY_DENIED:
        return ConstructionWithholdReason.SINK_AUTHORITY_DENIED
    return ConstructionWithholdReason.SINK_UNAVAILABLE


def _sink_action_matches(
    *,
    plan: SealedConstructionPlan,
    action: InvokeSinkAction,
    snapshot: _ConstructionSubjectSnapshot,
) -> bool:
    try:
        expected_release = approved_release_commitment(
            execution_id=action.execution_id,
            plan_commitment=action.plan_commitment,
            execution_commitment=action.execution_commitment,
            generation_commitment=action.generation.generation_commitment,
            gate_result_commitment=action.gate_result_commitment,
            sink_binding_commitment=action.sink_binding_commitment,
        )
        return (
            action.plan_commitment == plan.plan_commitment
            and action.sink_binding_commitment == plan.sink_binding_commitment
            and action.generation.execution_id == action.execution_id
            and action.generation.ordinal == len(plan.stages)
            and action.generation.subject_contract == plan.subject_contract
            and snapshot.subject_contract == plan.subject_contract
            and action.generation.subject_commitment == snapshot.commitment
            and action.release_commitment == expected_release
        )
    except BaseException:
        return False


@dataclass(slots=True)
class Harness:
    prepared: _PreparedConstructionFlow
    source: SourceAdapter
    gate: GateAdapter
    sink: SinkAdapter


class RuntimeFixture:
    def __init__(self) -> None:
        self._temporary = tempfile.TemporaryDirectory()
        root = Path(self._temporary.name).resolve()
        self.app_home = (root / ".branespace").resolve()
        self.source_roots = ((root / "plugins").resolve(),)
        self.app_home.mkdir(parents=True)
        self.source_roots[0].mkdir(parents=True)
        self.runtime_snapshot = PluginRuntimeLoadingResult.empty()
        self.mounted_runtime: MountedPluginRuntime = mount_plugin_runtime(
            home=self.app_home,
            loading_result=self.runtime_snapshot,
            source_roots=self.source_roots,
        )
        self.fence: _ConstructionRuntimeFence = _bind_construction_runtime(
            mounted_runtime=self.mounted_runtime,
            runtime_snapshot=self.runtime_snapshot,
            app_home=self.app_home,
            source_roots=self.source_roots,
        )
        self._stopped = False

    def stop(self) -> None:
        if not self._stopped:
            asyncio.run(self.mounted_runtime.stop())
            self._stopped = True

    def close(self) -> None:
        self.stop()
        self._temporary.cleanup()

    def active_scope_count(self) -> int:
        registry = object.__getattribute__(self.mounted_runtime, "_operation_scope_registry")
        lock = object.__getattribute__(registry, "_lock")
        scopes = object.__getattribute__(registry, "_scopes")
        with lock:
            return len(scopes)


class FixedCommitter:
    def __init__(self, commitment: Sha256Digest) -> None:
        self._commitment = commitment

    def commit(self, configuration: Mapping[str, object]) -> Sha256Digest:
        del configuration
        return self._commitment


class AcceptingConfigurationValidator:
    def validate(self, configuration: Mapping[str, object]) -> bool:
        del configuration
        return True


class RejectingConfigurationValidator:
    def validate(self, configuration: Mapping[str, object]) -> bool:
        del configuration
        raise RuntimeError(CANARY)


def configuration(stage: SealedConstructionStage) -> _ConstructionOperatorConfiguration:
    commitment = stage.selection.configuration_commitment
    return _ConstructionOperatorConfiguration(
        payload={},
        commitment=commitment,
        committer=FixedCommitter(commitment),
        validator=AcceptingConfigurationValidator(),
        validation_budget=BUDGET,
    )


def coordinator_operator(
    *,
    plan: SealedConstructionPlan,
    stage: SealedConstructionStage,
    codec: SnapshotCodec,
    runtime_fence: _ConstructionRuntimeFence,
) -> _BoundConstructionOperator:
    binding = object.__new__(_BoundConstructionOperator)
    object.__setattr__(binding, "plan", plan)
    object.__setattr__(binding, "stage", stage)
    object.__setattr__(binding, "codec", codec)
    object.__setattr__(binding, "_runtime_fence", runtime_fence)
    return binding


def invocation_operator(
    *,
    plan: SealedConstructionPlan,
    stage: SealedConstructionStage,
    codec: SnapshotCodec,
    runtime_fence: _ConstructionRuntimeFence,
    handler: Callable[[object], object],
) -> _BoundConstructionOperator:
    binding = coordinator_operator(
        plan=plan,
        stage=stage,
        codec=codec,
        runtime_fence=runtime_fence,
    )
    object.__setattr__(
        binding,
        "package",
        SimpleNamespace(request_schema=object(), response_schema=object()),
    )
    object.__setattr__(binding, "configuration", configuration(stage))
    object.__setattr__(binding, "validation_budget", BUDGET)
    object.__setattr__(binding, "_runtime_snapshot", runtime_fence.runtime_snapshot)
    object.__setattr__(binding, "_handler_callable", handler)
    return binding


def prepare_harness(
    *,
    plan: SealedConstructionPlan,
    codec: SnapshotCodec,
    value: _ConstructionSubjectSnapshot,
    operators: tuple[_BoundConstructionOperator, ...] = (),
    runtime_fence: _ConstructionRuntimeFence | None = None,
    execution_id: ConstructionExecutionId | None = None,
    claims: _ConstructionFlowClaimRegistry | None = None,
    source_reasons: ReasonSchedule | None = None,
    gate_reasons: ReasonSchedule | None = None,
    sink_reasons: ReasonSchedule | None = None,
    source_failure: BaseException | None = None,
    source_after_capture: Callable[[], None] | None = None,
    gate_callback: Callable[[_ConstructionSubjectSnapshot], ConstructionGateVerdict] | None = None,
    sink_callback: Callable[[_ConstructionSubjectSnapshot], object] | None = None,
    sink_failure: BaseException | None = None,
) -> Harness:
    source_adapter, gate_adapter, sink_adapter = make_adapters(
        plan=plan,
        value=value,
        source_reasons=source_reasons,
        gate_reasons=gate_reasons,
        sink_reasons=sink_reasons,
        source_failure=source_failure,
        source_after_capture=source_after_capture,
        gate_callback=gate_callback,
        sink_callback=sink_callback,
        sink_failure=sink_failure,
    )
    prepared = prepare_from_adapters(
        plan=plan,
        codec=codec,
        operators=operators,
        runtime_fence=runtime_fence,
        source=source_adapter,
        gate=gate_adapter,
        sink=sink_adapter,
        execution_id=execution_id,
        claims=claims,
    )
    return Harness(prepared, source_adapter, gate_adapter, sink_adapter)


def make_adapters(
    *,
    plan: SealedConstructionPlan,
    value: _ConstructionSubjectSnapshot,
    source_reasons: ReasonSchedule | None = None,
    gate_reasons: ReasonSchedule | None = None,
    sink_reasons: ReasonSchedule | None = None,
    source_failure: BaseException | None = None,
    source_after_capture: Callable[[], None] | None = None,
    gate_callback: Callable[[_ConstructionSubjectSnapshot], ConstructionGateVerdict] | None = None,
    sink_callback: Callable[[_ConstructionSubjectSnapshot], object] | None = None,
    sink_failure: BaseException | None = None,
) -> tuple[SourceAdapter, GateAdapter, SinkAdapter]:
    source_adapter = SourceAdapter(
        binding=plan.source,
        value=value,
        reasons=source_reasons or ReasonSchedule(),
        failure=source_failure,
        after_capture=source_after_capture,
    )
    source_adapter.install_binding_commitment(plan.source_binding_commitment)
    gate_adapter = GateAdapter(
        binding=plan.gate,
        reasons=gate_reasons or ReasonSchedule(),
        callback=gate_callback,
    )
    sink_adapter = SinkAdapter(
        binding=plan.sink,
        reasons=sink_reasons or ReasonSchedule(),
        callback=sink_callback,
        failure=sink_failure,
    )
    return source_adapter, gate_adapter, sink_adapter


def prepare_from_adapters(
    *,
    plan: SealedConstructionPlan,
    codec: SnapshotCodec,
    operators: tuple[_BoundConstructionOperator, ...],
    runtime_fence: _ConstructionRuntimeFence | None = None,
    source: SourceAdapter,
    gate: GateAdapter,
    sink: SinkAdapter,
    execution_id: ConstructionExecutionId | None = None,
    claims: _ConstructionFlowClaimRegistry | None = None,
) -> _PreparedConstructionFlow:
    prepared = _prepare_construction_flow(
        plan=plan,
        execution_id=execution_id or ConstructionExecutionId("execution:app-coordinator-test"),
        source=_BoundConstructionSource(plan.source, source),
        operators=operators,
        gate=_BoundConstructionGate(plan.gate, gate),
        sink=_BoundConstructionSink(plan.sink, sink),
        codec=codec,
        claims=claims or _ConstructionFlowClaimRegistry(),
        runtime_fence=runtime_fence,
    )
    return prepared
