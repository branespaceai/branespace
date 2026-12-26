from __future__ import annotations

import asyncio
import io
import json
import tempfile
import unittest
from collections.abc import Mapping
from contextlib import closing, contextmanager, suppress
from pathlib import Path
from threading import RLock, get_ident
from traceback import walk_tb
from unittest.mock import patch

from branespace.app.cli.sequential.sequential_response_construction_output import (
    LocalCliSequentialResponseConstructionOutput,
)
from branespace.app.cli.sequential.sequential_response_construction_sink import (
    LocalCliSequentialResponseConstructionCompletionState,
    _execute_local_cli_sequential_response_construction,
)
from branespace.app.runtime.plugins.sources import discover_source_plugins
from branespace.app.runtime.storage.selection import select_core_storage
from branespace.app.services.agents.runs.sequential.construction.local_cli.runtime.fence import (
    _open_local_cli_sequential_response_construction_runtime_fence,
)
from branespace.app.services.agents.runs.sequential.construction.operation import (
    operation as operation_module,
)
from branespace.app.services.agents.runs.sequential.construction.operation import (
    source as source_module,
)
from branespace.app.services.agents.runs.sequential.construction.operation.operation import (
    SequentialResponseConstructionOperationUnavailable,
    _prepare_local_http_sequential_response_construction_operation,
    _prepare_sequential_response_construction_operation,
)
from branespace.app.services.agents.runs.sequential.construction.operation.source import (
    SequentialResponseConstructionSourceUnavailable,
)
from branespace.app.services.agents.runs.sequential.construction.preparation.preflight import (
    _resolve_sequential_response_construction_preflight,
)
from branespace.app.services.agents.runs.sequential.construction.production.execution import (
    _open_local_cli_sequential_response_construction_production_execution_owner,
)
from branespace.app.services.agents.runs.sequential.construction.session.consumed_live import (
    SequentialRunResponseConstructionConsumedLiveCustody,
    _SequentialRunResponseConstructionOperationFacts,
    _SequentialRunResponseConstructionOperationSeal,
    _SequentialRunResponseConstructionPlanSeal,
)
from branespace.app.services.agents.runs.sequential.execution.coordinator.results import (
    SequentialAgentRunExecutionResult,
)
from branespace.app.services.agents.runs.sequential.execution.foreground.command_projection import (
    _SequentialExecutionStrictReadbackEvidence,
)
from branespace.app.services.agents.runs.sequential.execution.foreground.execution import (
    _open_sequential_agent_foreground_execution_owner,
)
from branespace.app.services.agents.runs.sequential.inspection.selected import (
    SelectedSequentialInspectionReader,
)
from branespace.app.services.computer_executions.custody.gates import (
    ComputerExecutionProcessGates,
)
from branespace.app.services.construction_flows.contracts import (
    _ConstructionSubjectSnapshot,
)
from branespace.app.services.extensions.management.lifecycle.commands import (
    activate_plugin,
    enable_plugin,
    install_plugin,
)
from branespace.app.services.extensions.runtime import (
    PluginRuntimeLoadingResult,
    load_plugin_runtime_providers,
    mount_plugin_runtime,
)
from branespace.kernel.domain.agents.construction import (
    sequential_response_construction as contract,
)
from branespace.kernel.domain.agents.construction.sequential_response_construction_challenge_plans import (
    SequentialRunResponseConstructionApprovalDecision,
    SequentialRunResponseConstructionDisplayedPlan,
    SequentialRunResponseConstructionPrepareRequest,
    build_sequential_run_response_construction_prepare_result,
    new_sequential_run_response_construction_challenge_packet,
    sequential_run_response_construction_cli_approval_phrase,
)
from branespace.kernel.domain.agents.construction.sequential_response_construction_challenge_states import (
    approve_sequential_run_response_construction_challenge,
    consume_sequential_run_response_construction_challenge,
    decide_sequential_run_response_construction_challenge_verified_web,
    new_prepared_sequential_run_response_construction_challenge,
)
from branespace.kernel.domain.agents.construction.sequential_response_construction_command_results import (
    parse_agent_run_sequential_response_construction_command_result,
)
from branespace.kernel.domain.agents.runs.agent_run_contracts import AgentRunInitiator
from branespace.kernel.domain.agents.sequential.admission.sequential_run_challenge_plans import (
    SequentialRunDisplayedPlan,
    sequential_run_plan_commitment,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_run_challenge_primitives import (
    SequentialRunApprovalDecisionValue,
    SequentialRunChallengeToken,
)
from branespace.kernel.domain.agents.sequential.computer.sequential_computer_executions import (
    SEQUENTIAL_RUN_COMPUTER_WEB_APPROVAL_METHOD,
    SEQUENTIAL_RUN_COMPUTER_WEB_PRESENTER_ID,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_lifecycle_contracts import (
    AgentRunSequentialResponse,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_session_metadata import (
    SequentialAgentRunAuthorityScope,
    SequentialAgentRunBinding,
    sequential_agent_run_authority_scope,
)
from branespace.kernel.domain.substrate.json_values import to_json_compatible
from tests.integration.agents.runs.sequential.execution.test_session_initialization import (
    _binding as _disabled_binding,
)
from tests.support.computer.resources.descriptors import _descriptor
from tests.support.plugins.catalog import PLUGIN_SOURCE_ROOTS
from tests.support.substrate.home import initialized_home, sqlite_storage_provider
from tests.unit.agents.run_contracts.test_sequential_response_construction_challenge_plans import (
    _TOKEN,
    _plan_payload,
    _prepare_payload,
)
from tests.unit.agents.run_contracts.test_sequential_run_challenges import (
    _plan_payload as _v1_plan_payload,
)

CHALLENGE_ID = "00000000-0000-4000-8000-000000000001"
INVOCATION_ID = "00000000-0000-4000-8000-000000000002"
JOB_ID = "00000000-0000-4000-8000-000000000020"
RUN_ID = "00000000-0000-4000-8000-000000000021"
FINAL_MOVE_ID = "00000000-0000-4000-8000-000000000022"
DELEGATION_ID = "00000000-0000-4000-8000-000000000023"
PRESENTER_SESSION_ID = "00000000-0000-4000-8000-000000000024"
SOURCE_VECTOR = "sha256:a45fae2418d4e28bdaee9bf543f6b02cad5c4dcbc7c26958521746eb7878d58c"
PRIVATE_CANARY = "response-construction-private-canary-must-not-escape"
REQUEST_CANARY = "response-construction-request-canary-must-not-escape"
_DIGEST = "sha256:" + ("8" * 64)
PLUGIN_ID = "ai.branespace.provider.public_text_link_filter"
PROVIDER_ID = "ai.branespace.provider.public_text_link_filter.default"


class _AttemptStream(io.BytesIO):
    def __init__(self, *, mode: str = "full") -> None:
        super().__init__()
        self.mode = mode
        self.write_calls = 0
        self.flush_calls = 0

    def write(self, value: bytes) -> int:
        self.write_calls += 1
        if self.mode == "unknown":
            raise BaseException(PRIVATE_CANARY)
        if self.mode == "short":
            return super().write(value[:1])
        return super().write(value)

    def flush(self) -> None:
        self.flush_calls += 1
        super().flush()


class _CanaryError(BaseException):
    pass


class _OperationFixture:
    def __init__(
        self,
        *,
        text: str = "vector response",
        provider_ids: tuple[str, ...] = (),
        command_origin: str = "local.cli",
    ) -> None:
        self.runtime = _PreflightRuntimeFixture(with_provider=bool(provider_ids))
        self._operation_roots: list[object] = []
        self.descriptor = _descriptor()
        self.binding = _bound_memory_binding(descriptor=self.descriptor)
        selection = contract.AgentRunSequentialResponseConstructionSelection(
            {
                "schema_id": (
                    contract.AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_SELECTION_SCHEMA_ID
                ),
                "schema_version": 1,
                "operator_provider_ids": list(provider_ids),
            }
        )
        self.preflight = _resolve_sequential_response_construction_preflight(
            selection=selection,
            command_origin=command_origin,
            source_records=self.runtime.records,
            mounted_runtime=self.runtime.mounted_runtime,
            runtime_snapshot=self.runtime.runtime_snapshot,
            app_home=self.runtime.app_home,
            source_roots=self.runtime.source_roots,
        )
        display = self.preflight.display
        prepare_payload = _prepare_payload()
        prepare_payload.update(
            {
                "request": {
                    "schema_version": 1,
                    "goal": [{"type": "text", "text": REQUEST_CANARY}],
                },
                "memory_mode": self.binding.payload["memory_mode"],
                "memory_recall_provider_id": self.binding.payload["memory_recall_provider_id"],
                "memory_observe_provider_id": self.binding.payload["memory_observe_provider_id"],
                "memory_scope_id": self.binding.payload["memory_scope_id"],
                "resource_reference": self.descriptor.resource_reference,
                "response_construction_selection": to_json_compatible(selection.payload),
                "presenter_session_id": (
                    PRESENTER_SESSION_ID if command_origin == "local.http" else None
                ),
            }
        )
        request = SequentialRunResponseConstructionPrepareRequest(prepare_payload)
        packet = new_sequential_run_response_construction_challenge_packet(
            challenge_id=CHALLENGE_ID,
            safe_computer_resource_descriptor=self.descriptor,
            prepare_request=request,
            challenge_token=SequentialRunChallengeToken.from_transport_value(_TOKEN),
        )
        plan_payload = _plan_payload(descriptor_digest=self.descriptor.descriptor_digest)
        computer = self.binding.computer_binding
        plan_payload.update(
            {
                "request": {
                    "schema_version": 1,
                    "goal": [{"type": "text", "text": REQUEST_CANARY}],
                },
                "authority_scope": f"app_home:{self.runtime.app_home}",
                "command_origin": command_origin,
                "presenter_id": (
                    SEQUENTIAL_RUN_COMPUTER_WEB_PRESENTER_ID
                    if command_origin == "local.http"
                    else plan_payload["presenter_id"]
                ),
                "approval_method": (
                    SEQUENTIAL_RUN_COMPUTER_WEB_APPROVAL_METHOD
                    if command_origin == "local.http"
                    else plan_payload["approval_method"]
                ),
                "presenter_session_id": (
                    PRESENTER_SESSION_ID if command_origin == "local.http" else None
                ),
                "host_generation_id": self.binding.payload["host_generation_id"],
                "agent_provider_id": self.binding.payload["agent_provider_id"],
                "agent_provider_plugin_id": self.binding.payload["agent_provider_plugin_id"],
                "agent_runtime_artifact_revision": self.binding.payload[
                    "agent_runtime_artifact_revision"
                ],
                "model_provider_id": self.binding.payload["model_provider_id"],
                "model_provider_plugin_id": self.binding.payload["model_provider_plugin_id"],
                "model_id": self.binding.payload["model_id"],
                "memory_mode": self.binding.payload["memory_mode"],
                "memory_plugin_id": self.binding.payload["memory_plugin_id"],
                "memory_recall_provider_id": self.binding.payload["memory_recall_provider_id"],
                "memory_observe_provider_id": self.binding.payload["memory_observe_provider_id"],
                "memory_scope_id": self.binding.payload["memory_scope_id"],
                "resource_reference": self.descriptor.resource_reference,
                "agent_binding_digest": self.binding.digest,
                "computer_binding_digest": self.binding.computer_binding_digest,
                "policy_digest": computer["policy_digest"],
                "limits_digest": computer["limits_digest"],
                "response_construction": to_json_compatible(display.payload),
                "response_construction_display_digest": self.preflight.display_digest,
            }
        )
        plan = SequentialRunResponseConstructionDisplayedPlan(plan_payload)
        self.prepare_result = build_sequential_run_response_construction_prepare_result(
            packet,
            plan,
        )
        prepared = new_prepared_sequential_run_response_construction_challenge(
            self.prepare_result,
            physical_resource_lock_id=computer["physical_resource_lock_id"],
        )
        if command_origin == "local.http":
            approved = decide_sequential_run_response_construction_challenge_verified_web(
                prepared,
                prepare_result=self.prepare_result,
                decision=SequentialRunApprovalDecisionValue.APPROVE,
                transitioned_at="2026-07-26T12:00:01Z",
            )
        else:
            decision = SequentialRunResponseConstructionApprovalDecision(
                challenge_packet=packet,
                decision=SequentialRunApprovalDecisionValue.APPROVE,
            )
            approved = approve_sequential_run_response_construction_challenge(
                prepared,
                prepare_result=self.prepare_result,
                decision=decision,
                approval_phrase=sequential_run_response_construction_cli_approval_phrase(
                    self.prepare_result.plan_commitment
                ),
                transitioned_at="2026-07-26T12:00:01Z",
            )
        self.challenge = consume_sequential_run_response_construction_challenge(
            approved,
            prepare_result=self.prepare_result,
            job_id=JOB_ID,
            run_id=RUN_ID,
            delegation_id=DELEGATION_ID,
            transitioned_at="2026-07-26T12:00:02Z",
        )
        initiator = AgentRunInitiator.for_local_operator(command_origin=command_origin)
        self.authority_scope = sequential_agent_run_authority_scope(
            initiator=initiator,
            binding=self.binding,
            plan_commitment=self.prepare_result.plan_commitment,
        )
        self.response = AgentRunSequentialResponse(
            {
                "schema_id": "agent.run.sequential.response.v1",
                "schema_version": 1,
                "job_id": JOB_ID,
                "run_id": RUN_ID,
                "move_count": 1,
                "final_move_id": FINAL_MOVE_ID,
                "output": [{"type": "text", "text": text}],
            }
        )
        self.evidence = _SequentialExecutionStrictReadbackEvidence(
            state="succeeded",
            lifecycle_present=True,
            invocation_id=INVOCATION_ID,
            job_id=JOB_ID,
            run_id=RUN_ID,
            delegation_id=DELEGATION_ID,
            reason_code=None,
            resource_quarantined=False,
            response=self.response,
            observation_lane_state="succeeded",
        )
        self.execution = _execution(response=self.response.payload)

    def operation(
        self,
        *,
        authority_scope: SequentialAgentRunAuthorityScope | None = None,
        live_custody: SequentialRunResponseConstructionConsumedLiveCustody | None = None,
        http_release_authority: object | None = None,
    ):
        if live_custody is not None and authority_scope is not None:
            raise ValueError
        custody = (
            self.live_custody(authority_scope=authority_scope)
            if live_custody is None
            else live_custody
        )
        with patch.object(
            source_module,
            "_strictly_read_sequential_execution_evidence",
            return_value=self.evidence,
        ):
            if http_release_authority is not None:
                return _prepare_local_http_sequential_response_construction_operation(
                    live_custody=custody,
                    execution=self.execution,
                    http_release_authority=http_release_authority,  # type: ignore[arg-type]
                )
            owner = _open_local_cli_sequential_response_construction_production_execution_owner()
            owner._deposit_initialized_live(custody)
            owner._publish_initialized_live()
            self._bind_local_cli_operation_root(owner)
            _prepare_sequential_response_construction_operation(
                live_custody=custody,
                execution=self.execution,
                destination=owner._result_destination,
            )
            operation = owner._result_destination._claim_operation(source=owner)
            return operation

    def _bind_local_cli_operation_root(self, owner):
        gates = ComputerExecutionProcessGates()
        fence = _open_local_cli_sequential_response_construction_runtime_fence()
        binding = fence._bind(
            mounted_runtime=self.runtime.mounted_runtime,
            process_gates=gates,
        )
        owner._bind_local_cli_runtime_fence(binding=binding)
        foreground = _open_sequential_agent_foreground_execution_owner()
        self._operation_roots.append((owner, foreground, fence, binding, gates))
        owner._bind_terminal_destination(foreground=foreground, gates=gates)
        return foreground

    def live_custody(
        self,
        *,
        authority_scope: SequentialAgentRunAuthorityScope | None = None,
    ) -> SequentialRunResponseConstructionConsumedLiveCustody:
        plan_seal = _SequentialRunResponseConstructionPlanSeal(
            plan_commitment=self.prepare_result.plan_commitment,
            fingerprint=self.prepare_result.fingerprint,
            display_digest=self.preflight.display_digest,
        )
        operation_facts = _SequentialRunResponseConstructionOperationFacts(
            inspection_reader=SelectedSequentialInspectionReader(
                storage_provider=sqlite_storage_provider(self.runtime.app_home)
            ),
            app_home=self.runtime.app_home,
            preflight=self.preflight,
            binding=self.binding,
            authority_scope=(self.authority_scope if authority_scope is None else authority_scope),
            consumed_challenge=self.challenge,
            plan_seal=plan_seal,
        )
        operation_seal = object.__new__(_SequentialRunResponseConstructionOperationSeal)
        operation_seal._facts = operation_facts
        operation_seal._owner_thread_id = get_ident()
        operation_seal._lock = RLock()
        operation_seal._claimed = False
        custody = object.__new__(SequentialRunResponseConstructionConsumedLiveCustody)
        custody._launch = None
        custody._operation = operation_seal
        custody._session = None
        custody._memory = None
        custody._owner_thread_id = get_ident()
        custody._lock = RLock()
        custody._state = "launched"
        return custody

    def close(self) -> None:
        for _owner, _foreground, _fence, binding, gates in reversed(self._operation_roots):
            with suppress(BaseException):
                binding._runtime_scope.revoke()
            with suppress(BaseException):
                gates.begin_shutdown()
            with suppress(BaseException):
                gates.finish_shutdown(timeout_seconds=1.0)
        self._operation_roots.clear()
        self.runtime.close()

    def valid_v1_plan_commitment(self) -> str:
        v2 = self.prepare_result.plan.payload
        payload = _v1_plan_payload(descriptor_digest=self.descriptor.descriptor_digest)
        for field_name in tuple(payload):
            if field_name not in {"schema_id", "schema_version", "warning_id"}:
                payload[field_name] = to_json_compatible(v2[field_name])
        return sequential_run_plan_commitment(
            SequentialRunDisplayedPlan(payload),
            challenge_token=_TOKEN,
        )


class SequentialResponseConstructionOperationTests(unittest.TestCase):
    def test_valid_v1_scope_is_rejected_before_strict_source_claim(self) -> None:
        with closing(_OperationFixture(text=PRIVATE_CANARY)) as fixture:
            v1_scope = sequential_agent_run_authority_scope(
                initiator=AgentRunInitiator.for_local_operator(command_origin="local.cli"),
                binding=fixture.binding,
                plan_commitment=fixture.valid_v1_plan_commitment(),
            )
            with (
                patch.object(
                    source_module,
                    "_strictly_read_sequential_execution_evidence",
                ) as strict_readback,
                _assert_private_error(
                    self,
                    SequentialResponseConstructionOperationUnavailable,
                    module_name=operation_module.__name__,
                    pattern="^sequential_response_construction_operation_unavailable$",
                ),
            ):
                fixture.operation(authority_scope=v1_scope)
            strict_readback.assert_not_called()

    def test_claimed_cli_short_and_unknown_handoffs_are_never_replaced(self) -> None:
        for mode, expected, flush_calls in (
            (
                "short",
                LocalCliSequentialResponseConstructionCompletionState.FAILED,
                1,
            ),
            (
                "unknown",
                LocalCliSequentialResponseConstructionCompletionState.OUTCOME_UNKNOWN,
                0,
            ),
        ):
            with self.subTest(mode=mode), closing(_OperationFixture()) as fixture:
                stream = _AttemptStream(mode=mode)
                operation = fixture.operation()
                completion = _execute_local_cli_sequential_response_construction(
                    operation=operation,
                    output=LocalCliSequentialResponseConstructionOutput(stream),
                )

                with _assert_private_error(
                    self,
                    operation_module.SequentialResponseConstructionOperationConsumed,
                    module_name=operation_module.__name__,
                ):
                    operation._evaluate_with_sink(PRIVATE_CANARY)
                self.assertIs(completion.state, expected)
                self.assertEqual(stream.write_calls, 1)
                self.assertEqual(stream.flush_calls, flush_calls)

    def test_source_and_codec_failures_have_no_private_exception_reachability(self) -> None:
        with closing(_OperationFixture(text=PRIVATE_CANARY)) as fixture:
            operation = fixture.operation()

            def explode(value: object) -> object:
                raise _CanaryError(PRIVATE_CANARY, value)

            with (
                patch.object(
                    source_module,
                    "agent_run_sequential_response_source_result_commitment",
                    new=explode,
                ),
                _assert_private_error(
                    self,
                    SequentialResponseConstructionSourceUnavailable,
                    module_name=source_module.__name__,
                ),
            ):
                operation._source.adapter.capture()

            invalid = _ConstructionSubjectSnapshot(
                subject_contract=operation._sink_codec.subject_contract,
                payload=json.dumps({"private": PRIVATE_CANARY}).encode(),
            )
            with _assert_private_error(
                self,
                source_module.ConstructionFlowValidationError,
                module_name=source_module.__name__,
            ):
                operation._sink_codec.validate_snapshot(invalid)

    def test_execution_id_failure_clears_response_before_fixed_error(self) -> None:
        with closing(_OperationFixture(text=PRIVATE_CANARY)) as fixture:
            operation = fixture.operation()

            def explode(*args: object, **kwargs: object) -> object:
                raise _CanaryError(PRIVATE_CANARY, args, kwargs)

            with (
                patch.object(
                    source_module,
                    "agent_run_sequential_response_construction_execution_id",
                    new=explode,
                ),
                _assert_private_error(
                    self,
                    SequentialResponseConstructionSourceUnavailable,
                    module_name=source_module.__name__,
                ),
            ):
                operation._source.adapter._custody.construction_execution_id()

    def test_selected_real_provider_transforms_before_the_same_gate_and_sink(self) -> None:
        fixture = _OperationFixture(
            text="before https://private.example/path after",
            provider_ids=(PROVIDER_ID,),
        )
        stream = _AttemptStream()
        try:
            operation = fixture.operation()

            completion = _execute_local_cli_sequential_response_construction(
                operation=operation,
                output=LocalCliSequentialResponseConstructionOutput(stream),
            )

            result = _result_from_stream(stream)
            self.assertIs(
                completion.state,
                LocalCliSequentialResponseConstructionCompletionState.RELEASED,
            )
            assert result.disclosure is not None
            self.assertEqual(
                result.disclosure.payload["blocks"],
                [{"type": "text", "text": "before [link removed] after"}],
            )
            self.assertNotIn(b"private.example", stream.getvalue())
            self.assertEqual(len(operation._sink_plan.stages), 1)
            self.assertEqual(operation._sink_plan.stages[0].selection.stage_id, "stage:1")
        finally:
            fixture.close()


class _PreflightRuntimeFixture:
    def __init__(self, *, with_provider: bool) -> None:
        self._temporary = tempfile.TemporaryDirectory()
        self.app_home = initialized_home(Path(self._temporary.name))
        self.source_roots = PLUGIN_SOURCE_ROOTS
        if with_provider:
            with select_core_storage(self.app_home) as selected:
                storage_provider = selected.conversation_storage()
                install_plugin(
                    home=self.app_home,
                    storage_provider=storage_provider,
                    plugin_id=PLUGIN_ID,
                    plugin_source_roots=self.source_roots,
                    command_origin="local.cli",
                    actor_id="test-user",
                )
                enable_plugin(
                    home=self.app_home,
                    storage_provider=storage_provider,
                    plugin_id=PLUGIN_ID,
                    command_origin="local.cli",
                    actor_id="test-user",
                )
                activation = activate_plugin(
                    home=self.app_home,
                    storage_provider=storage_provider,
                    plugin_id=PLUGIN_ID,
                    plugin_source_roots=self.source_roots,
                    command_origin="local.cli",
                    actor_id="test-user",
                )
                if not activation.activated:
                    raise AssertionError("response-construction provider activation failed")
            self.runtime_snapshot = load_plugin_runtime_providers(
                home=self.app_home,
                plugin_source_roots=self.source_roots,
            )
        else:
            self.runtime_snapshot = PluginRuntimeLoadingResult.empty()
        self.mounted_runtime = mount_plugin_runtime(
            home=self.app_home,
            loading_result=self.runtime_snapshot,
            source_roots=self.source_roots,
        )
        discovery = discover_source_plugins(self.source_roots)
        if discovery.errors or discovery.conflicts:
            raise AssertionError("response-construction fixture discovery failed")
        self.records = discovery.records

    def stop(self) -> None:
        asyncio.run(self.mounted_runtime.stop())

    def close(self) -> None:
        self.stop()
        self._temporary.cleanup()


def _bound_memory_binding(*, descriptor) -> SequentialAgentRunBinding:
    payload = to_json_compatible(_disabled_binding().payload)
    computer = payload["computer_binding"]
    assert isinstance(computer, dict)
    computer.update(
        {
            "resource_reference": descriptor.resource_reference,
            "resource_descriptor_revision": descriptor.payload["descriptor_revision"],
            "resource_descriptor_digest": descriptor.descriptor_digest,
        }
    )
    payload.update(
        {
            "memory_mode": "bound",
            "memory_plugin_id": "plugin.memory.example",
            "memory_scope_id": "memory.scope.example",
            "memory_scope_digest": _DIGEST,
            "memory_recall_provider_id": "memory.recall.example",
            "memory_recall_binding_digest": _DIGEST,
            "memory_recall_authority_scope_digest": _DIGEST,
            "memory_observe_provider_id": "memory.observe.example",
            "memory_observe_binding_digest": _DIGEST,
            "memory_observe_authority_scope_digest": _DIGEST,
            "memory_recipient_id": "agent.memory_recipient.sequential_agent.v1",
            "memory_downstream_flow_id": ("agent.memory_downstream_flow.sequential_bound_model.v1"),
            "memory_policy_id": "agent.memory_policy.persistence_admitted.v1",
            "memory_limits_id": "agent.memory_limits.bounded.v1",
            "memory_recall_dependency_id": "agent.memory_dependency.recall.v1",
            "memory_observe_dependency_id": "agent.memory_dependency.observe.v1",
            "computer_binding": computer,
        }
    )
    return SequentialAgentRunBinding(payload)


def _execution(*, response: Mapping[str, object]) -> SequentialAgentRunExecutionResult:
    value = object.__new__(SequentialAgentRunExecutionResult)
    object.__setattr__(value, "state", "succeeded")
    object.__setattr__(value, "reason_code", "succeeded")
    object.__setattr__(value, "job_id", JOB_ID)
    object.__setattr__(value, "run_id", RUN_ID)
    object.__setattr__(value, "response", response)
    object.__setattr__(value, "terminalization", None)
    object.__setattr__(value, "observation", None)
    object.__setattr__(value, "_cancellation_continuation", None)
    return value


def _result_from_stream(stream: _AttemptStream):
    payload = json.loads(stream.getvalue().removesuffix(b"\n"))
    return parse_agent_run_sequential_response_construction_command_result(payload)


@contextmanager
def _assert_private_error(case, expected, *, module_name, pattern=None):
    # unittest clears the traceback when assertRaises exits.
    try:
        yield
    except expected as error:
        if pattern is not None:
            case.assertRegex(str(error), pattern)
        case.assertIsNone(error.__cause__)
        case.assertIsNone(error.__context__)
        case.assertNotIn(PRIVATE_CANARY, str(error))
        case.assertNotIn(PRIVATE_CANARY, repr(error))
        inspected = False
        for frame, _ in walk_tb(error.__traceback__):
            if frame.f_globals.get("__name__") == module_name:
                inspected = True
                for value in frame.f_locals.values():
                    case.assertFalse(_reachable_canary(value))
        case.assertTrue(inspected, module_name)
    else:
        case.fail(f"{expected.__name__} not raised")


def _reachable_canary(value: object, *, depth: int = 0, seen: set[int] | None = None) -> bool:
    if depth > 12:
        return False
    if isinstance(value, str):
        return PRIVATE_CANARY in value or REQUEST_CANARY in value or _TOKEN in value
    if isinstance(value, bytes):
        return (
            PRIVATE_CANARY.encode() in value
            or REQUEST_CANARY.encode() in value
            or _TOKEN.encode() in value
        )
    if value is None or isinstance(value, int | float | bool):
        return False
    visited = set() if seen is None else seen
    identity = id(value)
    if identity in visited:
        return False
    visited.add(identity)
    if isinstance(value, Mapping):
        children = (*value.keys(), *value.values())
    elif isinstance(value, list | tuple | set | frozenset):
        children = tuple(value)
    elif isinstance(value, BaseException):
        children = (*value.args, value.__cause__, value.__context__)
    else:
        slots = getattr(type(value), "__slots__", ())
        names = (slots,) if isinstance(slots, str) else slots
        children = tuple(
            getattr(value, name) for name in names if isinstance(name, str) and hasattr(value, name)
        )
    return any(_reachable_canary(child, depth=depth + 1, seen=visited) for child in children)
