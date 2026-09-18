from __future__ import annotations

import asyncio
import hashlib
import json
import tempfile
import unittest
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from pathlib import Path
from threading import Event, Lock, Thread

from branespace.app.services.construction_flows.claims import (
    _ConstructionFlowClaimRegistry,
)
from branespace.app.services.construction_flows.contracts import (
    _BoundConstructionGate,
    _BoundConstructionSink,
    _BoundConstructionSource,
    _CapturedConstructionCandidate,
    _ConstructionAuthorityPhase,
    _ConstructionHostAuthority,
    _ConstructionHostAuthorityCheck,
    _ConstructionOperatorConfiguration,
    _ConstructionSinkResult,
    _ConstructionSubjectSnapshot,
)
from branespace.app.services.construction_flows.coordinator import (
    ConstructionFlowAlreadyEvaluated,
    ConstructionFlowPreparationUnavailable,
    _prepare_construction_flow,
    _PreparedConstructionFlow,
)
from branespace.app.services.construction_flows.operator_bindings import (
    _BoundConstructionOperator,
    _seal_construction_operator_binding,
)
from branespace.app.services.construction_flows.runtime_fence import (
    _bind_construction_runtime,
    _ConstructionRuntimeFence,
)
from branespace.kernel.domain.capabilities.contract_declarations import (
    CapabilityContractInstanceValidationBudget,
)
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.construction_flows.executions import (
    ConstructionFlowOutcome,
    InvokeSinkAction,
    approved_release_commitment,
)
from branespace.kernel.domain.construction_flows.plans import (
    ConstructionGateBinding,
    ConstructionInitiatorBinding,
    ConstructionOperatorRuntimeIdentity,
    ConstructionPlanRequest,
    ConstructionPortBinding,
    ConstructionSinkBinding,
    ConstructionSourceBinding,
    ConstructionStageSelection,
    SealedConstructionPlan,
    SealedConstructionStage,
    source_binding_commitment,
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
    ConstructionStageResultState,
    ConstructionWithholdReason,
    Sha256Digest,
)
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.services.construction_flows.planning import ConstructionPlanPolicy
from branespace.kernel.services.extensions.plugins.source_catalog import SourcePluginRecord
from tests.system.information_flows.response_operator_binding_experiment import (
    BOMB_PROVIDER_ID,
    BOMB_PROVIDER_PLUGIN_ID,
    CAPABILITY_NAME,
    CONTRACT_ID,
    EXPECTED_CONTRACT_DIGEST,
    LINK_FILTER_PROVIDER_ID,
    LINK_FILTER_PROVIDER_PLUGIN_ID,
    PRIVATE_HTTP_URL,
    PRIVATE_TOKEN,
    REDACTOR_PROVIDER_ID,
    REDACTOR_PROVIDER_PLUGIN_ID,
    STEWARD_PLUGIN_ID,
    RealOperatorBindingFixture,
)

_HOST_STEWARD_ID = "ai.branespace.tests.flow.host"
_SELECTED_PROVIDER_IDS = (REDACTOR_PROVIDER_ID, LINK_FILTER_PROVIDER_ID)
_VALIDATION_BUDGET = CapabilityContractInstanceValidationBudget(
    max_nodes=256,
    max_depth=16,
    max_string_utf8_bytes=65_536,
    max_array_items=256,
    max_integer_bits=256,
)


@dataclass(frozen=True, slots=True)
class _PublicTextCodec:
    subject_contract: ConstructionContractIdentity

    def snapshot(self, blocks: tuple[str, ...]) -> _ConstructionSubjectSnapshot:
        snapshot = _ConstructionSubjectSnapshot(
            subject_contract=self.subject_contract,
            payload=canonical_json_bytes({"blocks": list(_require_blocks(blocks))}),
        )
        self.validate_snapshot(snapshot)
        return snapshot

    def validate_snapshot(self, snapshot: _ConstructionSubjectSnapshot) -> None:
        if (
            type(snapshot) is not _ConstructionSubjectSnapshot
            or snapshot.subject_contract != self.subject_contract
        ):
            raise ValueError("public text snapshot identity is invalid")
        blocks = self.blocks(snapshot)
        canonical = canonical_json_bytes({"blocks": list(blocks)})
        if canonical != snapshot.payload:
            raise ValueError("public text snapshot is not canonical")
        recomputed = _ConstructionSubjectSnapshot(
            subject_contract=self.subject_contract,
            payload=memoryview(snapshot.payload).tobytes(),
        )
        if recomputed.commitment != snapshot.commitment:
            raise ValueError("public text snapshot commitment is invalid")

    def encode_request(
        self,
        snapshot: _ConstructionSubjectSnapshot,
        configuration: Mapping[str, object],
    ) -> Mapping[str, object]:
        self.validate_snapshot(snapshot)
        if configuration:
            raise ValueError("the proof profile has no operator configuration")
        return {"blocks": list(self.blocks(snapshot))}

    def decode_response(
        self,
        payload: Mapping[str, object],
    ) -> _ConstructionSubjectSnapshot:
        return self.snapshot(_blocks_from_mapping(payload))

    def blocks(self, snapshot: _ConstructionSubjectSnapshot) -> tuple[str, ...]:
        if type(snapshot) is not _ConstructionSubjectSnapshot:
            raise ValueError("public text snapshot type is not exact")
        try:
            decoded = json.loads(snapshot.payload)
        except UnicodeDecodeError, json.JSONDecodeError:
            raise ValueError("public text snapshot bytes are invalid") from None
        return _blocks_from_mapping(decoded)


class _EmptyConfigurationPolicy:
    def validate(self, configuration: Mapping[str, object]) -> bool:
        return not configuration

    def commit(self, configuration: Mapping[str, object]) -> Sha256Digest:
        if not self.validate(configuration):
            raise ValueError("the proof profile has no operator configuration")
        return _json_digest(configuration)


@dataclass(slots=True, repr=False)
class _RevocableHostAuthority:
    plan: SealedConstructionPlan
    revoked_stage_commitments: set[Sha256Digest] = field(default_factory=set)
    checks: list[_ConstructionHostAuthorityCheck] = field(default_factory=list)

    def revoke(self, stage: SealedConstructionStage) -> None:
        if not any(candidate is stage for candidate in self.plan.stages):
            raise ValueError("revoked stage is outside the exact plan")
        self.revoked_stage_commitments.add(stage.binding_commitment)

    def revalidate(
        self,
        check: _ConstructionHostAuthorityCheck,
    ) -> ConstructionAdmissionReason:
        self.checks.append(check)
        if check.plan is not self.plan or not any(
            stage is check.stage for stage in self.plan.stages
        ):
            return ConstructionAdmissionReason.IDENTITY_DRIFT
        if check.stage.binding_commitment in self.revoked_stage_commitments:
            return ConstructionAdmissionReason.AUTHORITY_DENIED
        return ConstructionAdmissionReason.CURRENT


@dataclass(slots=True, repr=False)
class _SourceAdapter:
    binding: ConstructionSourceBinding
    snapshot: _ConstructionSubjectSnapshot
    calls: int = 0

    def revalidate(self, plan: SealedConstructionPlan) -> ConstructionAdmissionReason:
        return (
            ConstructionAdmissionReason.CURRENT
            if plan.source is self.binding
            else ConstructionAdmissionReason.IDENTITY_DRIFT
        )

    def capture(self) -> _CapturedConstructionCandidate:
        self.calls += 1
        return _CapturedConstructionCandidate(
            source_binding_commitment=source_binding_commitment(self.binding),
            source_result_commitment=_label_digest("source result"),
            snapshot=self.snapshot,
        )


@dataclass(slots=True, repr=False)
class _MandatoryGateAdapter:
    binding: ConstructionGateBinding
    codec: _PublicTextCodec
    forbidden_fragments: tuple[str, ...]
    calls: int = 0
    snapshots: list[_ConstructionSubjectSnapshot] = field(default_factory=list)

    def revalidate(self, plan: SealedConstructionPlan) -> ConstructionAdmissionReason:
        return (
            ConstructionAdmissionReason.CURRENT
            if plan.gate is self.binding
            else ConstructionAdmissionReason.IDENTITY_DRIFT
        )

    def evaluate(self, snapshot: _ConstructionSubjectSnapshot) -> ConstructionGateVerdict:
        self.calls += 1
        self.snapshots.append(snapshot)
        text = "".join(self.codec.blocks(snapshot))
        return (
            ConstructionGateVerdict.DENY
            if any(fragment in text for fragment in self.forbidden_fragments)
            else ConstructionGateVerdict.ALLOW
        )


@dataclass(slots=True, repr=False)
class _InMemorySinkAdapter:
    binding: ConstructionSinkBinding
    codec: _PublicTextCodec
    entered: Event | None = field(default=None, repr=False)
    continue_event: Event | None = field(default=None, repr=False)
    calls: int = 0
    snapshots: list[_ConstructionSubjectSnapshot] = field(default_factory=list)
    _claimed: bool = field(default=False, init=False, repr=False)
    _lock: Lock = field(default_factory=Lock, init=False, repr=False)

    def revalidate(self, plan: SealedConstructionPlan) -> ConstructionAdmissionReason:
        return (
            ConstructionAdmissionReason.CURRENT
            if plan.sink is self.binding
            else ConstructionAdmissionReason.IDENTITY_DRIFT
        )

    def claim_and_consume(
        self,
        *,
        plan: SealedConstructionPlan,
        action: InvokeSinkAction,
        snapshot: _ConstructionSubjectSnapshot,
    ) -> _ConstructionSinkResult:
        with self._lock:
            try:
                expected_release = approved_release_commitment(
                    execution_id=action.execution_id,
                    plan_commitment=action.plan_commitment,
                    execution_commitment=action.execution_commitment,
                    generation_commitment=action.generation.generation_commitment,
                    gate_result_commitment=action.gate_result_commitment,
                    sink_binding_commitment=action.sink_binding_commitment,
                )
            except BaseException:
                expected_release = None
            if (
                plan.sink is not self.binding
                or action.plan_commitment != plan.plan_commitment
                or action.sink_binding_commitment != plan.sink_binding_commitment
                or action.generation.execution_id != action.execution_id
                or action.generation.ordinal != len(plan.stages)
                or action.generation.subject_contract != plan.subject_contract
                or snapshot.subject_contract != plan.subject_contract
                or action.generation.subject_commitment != snapshot.commitment
                or action.release_commitment != expected_release
                or self._claimed
            ):
                return _ConstructionSinkResult(
                    ConstructionSinkState.WITHHELD,
                    ConstructionWithholdReason.SINK_IDENTITY_DRIFT,
                )
            self._claimed = True
            self.calls += 1
            self.snapshots.append(snapshot)
            self.codec.validate_snapshot(snapshot)
            if self.entered is not None:
                self.entered.set()
            if self.continue_event is not None and not self.continue_event.wait(timeout=5.0):
                return _ConstructionSinkResult(ConstructionSinkState.OUTCOME_UNKNOWN)
            return _ConstructionSinkResult(ConstructionSinkState.SUCCEEDED)


@dataclass(frozen=True, slots=True)
class _FlowParts:
    plan: SealedConstructionPlan
    execution_id: ConstructionExecutionId
    codec: _PublicTextCodec
    runtime_fence: _ConstructionRuntimeFence
    source: _BoundConstructionSource
    operators: tuple[_BoundConstructionOperator, ...]
    gate: _BoundConstructionGate
    sink: _BoundConstructionSink
    authority: _RevocableHostAuthority
    source_adapter: _SourceAdapter
    gate_adapter: _MandatoryGateAdapter
    sink_adapter: _InMemorySinkAdapter


class ResponseOperatorBindingExperimentTests(unittest.TestCase):
    def test_real_contract_sidecars_and_permission_bind_only_selected_operators(self) -> None:
        """Keep the historical test ID while replacing its ADR-010 experiment."""

        source_text = f"alpha {PRIVATE_TOKEN} visit {PRIVATE_HTTP_URL} omega"
        expected_text = "alpha [redacted] visit [link removed] omega"

        with tempfile.TemporaryDirectory() as temporary:
            fixture = RealOperatorBindingFixture(Path(temporary))
            runtime_fence = _runtime_fence(fixture)
            claims = _ConstructionFlowClaimRegistry()
            self.assertTrue(runtime_fence.static_current())
            self.assertEqual(_active_runtime_scope_count(fixture), 0)
            self.assertEqual(
                {record.manifest.id for record in fixture.discovery_records},
                {
                    STEWARD_PLUGIN_ID,
                    BOMB_PROVIDER_PLUGIN_ID,
                    LINK_FILTER_PROVIDER_PLUGIN_ID,
                    REDACTOR_PROVIDER_PLUGIN_ID,
                },
            )
            self.assertTrue(fixture.runtime_snapshot.active_capabilities.sealed)
            self.assertEqual(
                {
                    descriptor.provider_id
                    for descriptor in fixture.runtime_snapshot.active_capabilities.descriptors_for(
                        CAPABILITY_NAME
                    )
                },
                {BOMB_PROVIDER_ID, LINK_FILTER_PROVIDER_ID, REDACTOR_PROVIDER_ID},
            )
            self.assertEqual(dict(fixture.call_counts), _zero_provider_calls())

            with self.subTest("ordered host-authorized flow and one-use sink"):
                entered = Event()
                continue_sink = Event()
                parts = _build_flow_parts(
                    fixture,
                    runtime_fence=runtime_fence,
                    suffix="success",
                    source_blocks=(source_text,),
                    sink_entered=entered,
                    sink_continue=continue_sink,
                )
                x0 = parts.source_adapter.snapshot
                x0_payload = x0.payload
                x0_commitment = x0.commitment
                self.assertEqual(
                    [stage.selection.operator.provider_id for stage in parts.plan.stages],
                    [REDACTOR_PROVIDER_ID, LINK_FILTER_PROVIDER_ID],
                )
                self.assertTrue(
                    all(
                        object.__getattribute__(operator, "_runtime_fence") is runtime_fence
                        for operator in parts.operators
                    )
                )
                prepared = _prepare(parts, claims=claims)
                replay = _prepare(parts, claims=claims)
                self.assertIsNot(prepared, replay)
                outcomes: list[ConstructionFlowOutcome] = []
                errors: list[Exception] = []

                def evaluate(flow: _PreparedConstructionFlow) -> None:
                    try:
                        outcomes.append(flow.evaluate())
                    except Exception as exc:  # fixed failure is part of the proof
                        errors.append(exc)

                first = Thread(target=evaluate, args=(prepared,), daemon=True)
                second = Thread(target=evaluate, args=(replay,), daemon=True)
                first.start()
                try:
                    self.assertTrue(entered.wait(timeout=5.0), "sink was not reached")
                    self.assertEqual(_active_runtime_scope_count(fixture), 1)
                    second.start()
                    second.join(timeout=5.0)
                    self.assertFalse(second.is_alive(), "replay evaluation did not fail closed")
                    self.assertEqual(_active_runtime_scope_count(fixture), 1)
                finally:
                    continue_sink.set()
                    first.join(timeout=5.0)
                self.assertFalse(first.is_alive(), "first evaluation did not finish")
                self.assertEqual(_active_runtime_scope_count(fixture), 0)

                self.assertEqual(len(outcomes), 1)
                self.assertEqual(len(errors), 1)
                self.assertIs(type(errors[0]), ConstructionFlowAlreadyEvaluated)
                self.assertEqual(str(errors[0]), "construction_flow_already_evaluated")
                outcome = outcomes[0]
                self.assertIs(outcome.disposition, ConstructionDisposition.SUCCEEDED)
                self.assertIsNone(outcome.withhold_reason)
                self.assertEqual(
                    [stage.state for stage in outcome.stage_outcomes],
                    [
                        ConstructionStageResultState.SUCCEEDED,
                        ConstructionStageResultState.SUCCEEDED,
                    ],
                )
                self.assertEqual(parts.source_adapter.calls, 1)
                self.assertEqual(parts.gate_adapter.calls, 1)
                self.assertEqual(parts.sink_adapter.calls, 1)
                expected_snapshot = parts.codec.snapshot((expected_text,))
                self.assertEqual(parts.gate_adapter.snapshots, [expected_snapshot])
                self.assertEqual(parts.sink_adapter.snapshots, [expected_snapshot])
                self.assertIsNot(
                    parts.gate_adapter.snapshots[0],
                    parts.sink_adapter.snapshots[0],
                )
                self.assertEqual(
                    dict(fixture.call_counts),
                    {
                        BOMB_PROVIDER_ID: 0,
                        LINK_FILTER_PROVIDER_ID: 1,
                        REDACTOR_PROVIDER_ID: 1,
                    },
                )
                self.assertTrue(
                    any(
                        check.phase is _ConstructionAuthorityPhase.REVEAL
                        for check in parts.authority.checks
                    )
                )
                self.assertEqual(x0.payload, x0_payload)
                self.assertEqual(x0.commitment, x0_commitment)
                self.assertEqual(parts.codec.blocks(x0), (source_text,))
                self._assert_content_free(
                    outcome,
                    source_text,
                    expected_text,
                    PRIVATE_TOKEN,
                    PRIVATE_HTTP_URL,
                )
                self.assertFalse(hasattr(outcome, "subject"))
                self.assertFalse(hasattr(outcome, "release"))
                self.assertFalse(hasattr(outcome, "released_subject"))

            calls_after_success = dict(fixture.call_counts)
            with self.subTest("swapped stage identity and runtime route"):
                parts = _build_flow_parts(
                    fixture,
                    runtime_fence=runtime_fence,
                    suffix="swapped",
                    source_blocks=(source_text,),
                )
                second_route = object.__getattribute__(parts.operators[1], "_route_seal")
                swapped_first = replace(parts.operators[0], _route_seal=second_route)
                with self.assertRaisesRegex(
                    ConstructionFlowPreparationUnavailable,
                    "^construction_flow_preparation_unavailable$",
                ) as raised:
                    _prepare(
                        parts,
                        claims=_ConstructionFlowClaimRegistry(),
                        operators=(swapped_first, parts.operators[1]),
                    )
                self.assertEqual(parts.source_adapter.calls, 0)
                self.assertEqual(parts.gate_adapter.calls, 0)
                self.assertEqual(parts.sink_adapter.calls, 0)
                self.assertEqual(dict(fixture.call_counts), calls_after_success)
                self.assertEqual(_active_runtime_scope_count(fixture), 0)
                self._assert_content_free(raised.exception, source_text, expected_text)

            with self.subTest("revoked host reveal authority"):
                parts = _build_flow_parts(
                    fixture,
                    runtime_fence=runtime_fence,
                    suffix="revoked",
                    source_blocks=(source_text,),
                )
                prepared = _prepare(parts, claims=_ConstructionFlowClaimRegistry())
                parts.authority.revoke(parts.plan.stages[0])
                outcome = prepared.evaluate()
                self.assertIs(outcome.disposition, ConstructionDisposition.WITHHELD)
                self.assertIs(
                    outcome.withhold_reason,
                    ConstructionWithholdReason.CUSTODY_LOST,
                )
                self.assertEqual(parts.source_adapter.calls, 0)
                self.assertEqual(parts.gate_adapter.calls, 0)
                self.assertEqual(parts.sink_adapter.calls, 0)
                self.assertEqual(dict(fixture.call_counts), calls_after_success)
                self.assertEqual(outcome.stage_outcomes, ())
                self.assertIs(
                    parts.authority.checks[-1].phase,
                    _ConstructionAuthorityPhase.PREPARATION,
                )
                self.assertIs(parts.authority.checks[-1].stage, parts.plan.stages[0])
                self.assertEqual(_active_runtime_scope_count(fixture), 0)
                self._assert_content_free(
                    outcome,
                    source_text,
                    expected_text,
                    PRIVATE_TOKEN,
                    PRIVATE_HTTP_URL,
                )
                self.assertFalse(hasattr(outcome, "release"))

            asyncio.run(fixture.mounted_runtime.stop())
            self.assertEqual(_active_runtime_scope_count(fixture), 0)

        with (
            self.subTest("mounted runtime stopped after preparation"),
            tempfile.TemporaryDirectory() as stopped_temporary,
        ):
            stopped_fixture = RealOperatorBindingFixture(Path(stopped_temporary))
            stopped_fence = _runtime_fence(stopped_fixture)
            stopped_parts = _build_flow_parts(
                stopped_fixture,
                runtime_fence=stopped_fence,
                suffix="runtime-stopped",
                source_blocks=(source_text,),
            )
            stopped_prepared = _prepare(
                stopped_parts,
                claims=_ConstructionFlowClaimRegistry(),
            )
            asyncio.run(stopped_fixture.mounted_runtime.stop())
            outcome = stopped_prepared.evaluate()
            self.assertIs(outcome.disposition, ConstructionDisposition.WITHHELD)
            self.assertIs(outcome.withhold_reason, ConstructionWithholdReason.CUSTODY_LOST)
            self.assertEqual(stopped_parts.source_adapter.calls, 0)
            self.assertEqual(stopped_parts.gate_adapter.calls, 0)
            self.assertEqual(stopped_parts.sink_adapter.calls, 0)
            self.assertEqual(dict(stopped_fixture.call_counts), _zero_provider_calls())
            self.assertEqual(_active_runtime_scope_count(stopped_fixture), 0)
            self._assert_content_free(outcome, source_text, PRIVATE_TOKEN, PRIVATE_HTTP_URL)

    def _assert_content_free(self, value: object, *forbidden: str) -> None:
        rendered = f"{value!r}\n{value!s}"
        for fragment in forbidden:
            self.assertNotIn(fragment, rendered)


def _build_flow_parts(
    fixture: RealOperatorBindingFixture,
    *,
    runtime_fence: _ConstructionRuntimeFence,
    suffix: str,
    source_blocks: tuple[str, ...],
    sink_entered: Event | None = None,
    sink_continue: Event | None = None,
) -> _FlowParts:
    subject_contract = _contract("test.flow.subject.public_text.v1")
    port_contract = _contract("test.flow.port.public_response.v1")
    transform_contract = _contract("test.flow.protocol.immutable_transform.v1")
    source_contract = _contract("test.flow.source.agent_response.v1")
    gate_contract = _contract("test.flow.gate.public_disclosure.v1")
    sink_contract = _contract("test.flow.sink.in_memory.v1")
    operator_contract = ConstructionContractIdentity(
        steward_id=STEWARD_PLUGIN_ID,
        contract_id=CONTRACT_ID,
        contract_digest=Sha256Digest(EXPECTED_CONTRACT_DIGEST),
    )
    configuration_policy = _EmptyConfigurationPolicy()
    configuration_commitment = configuration_policy.commit({})
    initiator = ConstructionInitiatorBinding(
        kind=ConstructionInitiatorKind.HOST,
        initiator_id="ai.branespace.tests.flow.response_operation",
        initiator_revision=_label_digest("response operation adapter revision"),
        authority=_authority("initiate response flow"),
    )
    stages = tuple(
        ConstructionStageSelection(
            ordinal=ordinal,
            stage_id=f"test.flow.stage.{ordinal}.{provider_id.rsplit('.', 1)[-1]}",
            operator=ConstructionOperatorRuntimeIdentity(
                provider_id=provider_id,
                provider_plugin_id=fixture.provider_plugin_id(provider_id),
                capability_name=CAPABILITY_NAME,
                risk_class=RiskClass.HIGH,
                activated_manifest_digest=Sha256Digest(
                    fixture.activated_manifest_digests[provider_id]
                ),
                runtime_artifact_revision=Sha256Digest(fixture.artifact_revisions[provider_id]),
                operator_contract=operator_contract,
                transform_protocol=transform_contract,
                input_subject_contract=subject_contract,
                output_subject_contract=subject_contract,
                handler_shape=ConstructionHandlerShape.IMMUTABLE_SUBJECT_TRANSFORM_V1,
            ),
            configuration_commitment=configuration_commitment,
            reveal_authority=_authority(f"reveal stage {ordinal}"),
        )
        for ordinal, provider_id in enumerate(_SELECTED_PROVIDER_IDS, start=1)
    )
    request = ConstructionPlanRequest(
        operation_id=ConstructionOperationId(f"test.flow.operation.{suffix}"),
        initiator=initiator,
        profile=ConstructionProfileIdentity(
            profile_id="test.flow.profile.real_operators.v1",
            profile_revision=_label_digest("real operator profile revision"),
        ),
        profile_port_contract=port_contract,
        source=ConstructionSourceBinding(
            adapter=ConstructionAdapterIdentity(
                adapter_id="test.flow.adapter.agent_response.v1",
                adapter_revision=_label_digest("source adapter revision"),
            ),
            source_contract=source_contract,
            subject_contract=subject_contract,
            supported_port_contracts=(port_contract,),
            authority=_authority("capture source"),
        ),
        port=ConstructionPortBinding(
            port_contract=port_contract,
            subject_contract=subject_contract,
            transform_protocol=transform_contract,
            sink_contract=sink_contract,
        ),
        stages=stages,
        gate=ConstructionGateBinding(
            adapter=ConstructionAdapterIdentity(
                adapter_id="test.flow.adapter.public_gate.v1",
                adapter_revision=_label_digest("gate adapter revision"),
            ),
            gate_contract=gate_contract,
            subject_contract=subject_contract,
            authority=_authority("evaluate mandatory gate"),
        ),
        sink=ConstructionSinkBinding(
            adapter=ConstructionAdapterIdentity(
                adapter_id="test.flow.adapter.in_memory_sink.v1",
                adapter_revision=_label_digest("sink adapter revision"),
            ),
            sink_contract=sink_contract,
            subject_contract=subject_contract,
            destination_scope_commitment=_label_digest("in-memory destination"),
            authority=_authority("consume approved response"),
        ),
    )
    preparation = ConstructionPlanPolicy.prepare(request)
    plan = preparation.plan
    if type(plan) is not SealedConstructionPlan:
        raise AssertionError("test construction plan did not seal")

    codec = _PublicTextCodec(subject_contract)
    authority = _RevocableHostAuthority(plan)
    operators: list[_BoundConstructionOperator] = []
    for stage in plan.stages:
        provider_id = stage.selection.operator.provider_id
        host_authority = _ConstructionHostAuthority(
            initiator=plan.initiator,
            binding=stage.selection.reveal_authority,
            revalidator=authority,
        )
        configuration = _ConstructionOperatorConfiguration(
            payload={},
            commitment=configuration_commitment,
            committer=configuration_policy,
            validator=configuration_policy,
            validation_budget=_VALIDATION_BUDGET,
        )
        operators.append(
            _seal_construction_operator_binding(
                plan=plan,
                stage=stage,
                source_records=_selected_source_records(fixture, provider_id),
                runtime_fence=runtime_fence,
                configuration=configuration,
                codec=codec,
                authority=host_authority,
                validation_budget=_VALIDATION_BUDGET,
            )
        )

    source_adapter = _SourceAdapter(plan.source, codec.snapshot(source_blocks))
    gate_adapter = _MandatoryGateAdapter(
        plan.gate,
        codec,
        (PRIVATE_TOKEN, PRIVATE_HTTP_URL),
    )
    sink_adapter = _InMemorySinkAdapter(
        plan.sink,
        codec,
        entered=sink_entered,
        continue_event=sink_continue,
    )
    return _FlowParts(
        plan=plan,
        execution_id=ConstructionExecutionId(f"test.flow.execution.{suffix}"),
        codec=codec,
        runtime_fence=runtime_fence,
        source=_BoundConstructionSource(plan.source, source_adapter),
        operators=tuple(operators),
        gate=_BoundConstructionGate(plan.gate, gate_adapter),
        sink=_BoundConstructionSink(plan.sink, sink_adapter),
        authority=authority,
        source_adapter=source_adapter,
        gate_adapter=gate_adapter,
        sink_adapter=sink_adapter,
    )


def _prepare(
    parts: _FlowParts,
    *,
    claims: _ConstructionFlowClaimRegistry,
    operators: tuple[_BoundConstructionOperator, ...] | None = None,
) -> _PreparedConstructionFlow:
    return _prepare_construction_flow(
        plan=parts.plan,
        execution_id=parts.execution_id,
        source=parts.source,
        operators=parts.operators if operators is None else operators,
        gate=parts.gate,
        sink=parts.sink,
        codec=parts.codec,
        claims=claims,
    )


def _runtime_fence(fixture: RealOperatorBindingFixture) -> _ConstructionRuntimeFence:
    return _bind_construction_runtime(
        mounted_runtime=fixture.mounted_runtime,
        runtime_snapshot=fixture.runtime_snapshot,
        app_home=fixture.app_home,
        source_roots=fixture.source_roots,
    )


def _active_runtime_scope_count(fixture: RealOperatorBindingFixture) -> int:
    registry = object.__getattribute__(fixture.mounted_runtime, "_operation_scope_registry")
    lock = object.__getattribute__(registry, "_lock")
    scopes = object.__getattribute__(registry, "_scopes")
    with lock:
        return len(scopes)


def _selected_source_records(
    fixture: RealOperatorBindingFixture,
    provider_id: str,
) -> tuple[SourcePluginRecord, ...]:
    selected_ids = {STEWARD_PLUGIN_ID, fixture.provider_plugin_id(provider_id)}
    records = tuple(
        record for record in fixture.discovery_records if record.manifest.id in selected_ids
    )
    if len(records) != 2:
        raise AssertionError("selected provider evidence is incomplete")
    return records


def _blocks_from_mapping(value: object) -> tuple[str, ...]:
    if not isinstance(value, Mapping) or set(value) != {"blocks"}:
        raise ValueError("public text value must be a closed object")
    blocks = value["blocks"]
    if not isinstance(blocks, Sequence) or isinstance(blocks, str | bytes | bytearray):
        raise ValueError("public text blocks must be a sequence")
    return _require_blocks(tuple(blocks))


def _require_blocks(blocks: tuple[object, ...]) -> tuple[str, ...]:
    if (
        type(blocks) is not tuple
        or not 1 <= len(blocks) <= 64
        or any(type(block) is not str or not block for block in blocks)
    ):
        raise ValueError("public text blocks are invalid")
    return blocks


def _contract(contract_id: str) -> ConstructionContractIdentity:
    return ConstructionContractIdentity(
        steward_id=_HOST_STEWARD_ID,
        contract_id=contract_id,
        contract_digest=_label_digest(f"contract:{contract_id}"),
    )


def _authority(scope: str) -> ConstructionAuthorityBinding:
    return ConstructionAuthorityBinding(
        authority_contract=_contract("test.flow.authority.host_operation.v1"),
        scope_commitment=_label_digest(f"scope:{scope}"),
    )


def _label_digest(value: str) -> Sha256Digest:
    return Sha256Digest("sha256:" + hashlib.sha256(value.encode("utf-8")).hexdigest())


def _json_digest(value: Mapping[str, object]) -> Sha256Digest:
    return Sha256Digest("sha256:" + hashlib.sha256(canonical_json_bytes(value)).hexdigest())


def _zero_provider_calls() -> dict[str, int]:
    return {
        BOMB_PROVIDER_ID: 0,
        LINK_FILTER_PROVIDER_ID: 0,
        REDACTOR_PROVIDER_ID: 0,
    }


if __name__ == "__main__":
    unittest.main()
