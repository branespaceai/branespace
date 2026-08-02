from __future__ import annotations

import argparse
import io
import json
import signal
import tempfile
import threading
import time
import unittest
from contextlib import ExitStack
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from branespace.app.cli import sequential_agent_run_runtime as runtime_module
from branespace.app.cli import sequential_agent_runs as cli_module
from branespace.app.services.agent_runs.sequential import (
    execution_command_projection as projection_module,
)
from branespace.app.services.agent_runs.sequential.foreground_execution import (
    LocalCliSequentialRunInitialOutcome,
    LocalCliSequentialRunInitialReason,
)
from branespace.app.services.agent_runs.sequential.initial_challenge import (
    SequentialRunInitialChallengePreparationState,
    SequentialRunInitialChallengeState,
)
from branespace.app.services.computer_executions.process_gate_primitives import (
    ComputerExecutionProcessGateShutdownResult,
    ComputerExecutionProcessGateShutdownState,
)
from branespace.kernel.domain.agents.sequential_contracts import (
    AGENT_RUN_SEQUENTIAL_COMMAND_RESULT_SCHEMA_ID,
    AGENT_RUN_SEQUENTIAL_RESPONSE_SCHEMA_ID,
    AgentRunSequentialCommandNamespace,
    AgentRunSequentialCommandResultState,
    parse_agent_run_sequential_command_result,
)
from branespace.kernel.domain.agents.sequential_run_challenges import (
    SEQUENTIAL_RUN_PREPARE_REQUEST_SCHEMA_ID,
    SequentialRunPrepareRequest,
)

CHALLENGE_ID = "00000000-0000-4000-8000-000000000101"
INVOCATION_ID = "00000000-0000-4000-8000-000000000102"
JOB_ID = "00000000-0000-4000-8000-000000000103"
RUN_ID = "00000000-0000-4000-8000-000000000104"
DELEGATION_ID = "00000000-0000-4000-8000-000000000105"
LIVE_RESOURCE_REFERENCE = "00000000-0000-4000-8000-000000000106"
FINAL_MOVE_ID = "00000000-0000-4000-8000-000000000107"
OTHER_RESOURCE_REFERENCE = "00000000-0000-4000-8000-000000000108"
PRIVATE_REQUEST = "PRIVATE_SEQUENTIAL_RUNTIME_REQUEST"
PRIVATE_RESPONSE = "PRIVATE_SEQUENTIAL_RUNTIME_RESPONSE"
_DEFAULT = object()


class _FakePreparation:
    def __init__(self, *, prepared: object) -> None:
        self.state = SequentialRunInitialChallengePreparationState.PREPARED
        self.prepared = prepared


class _FakeExecution:
    def __init__(
        self,
        *,
        state: str = "succeeded",
        reason_code: str = "succeeded",
        response: dict[str, object] | None = None,
    ) -> None:
        self.state = state
        self.reason_code = reason_code
        self.job_id = JOB_ID
        self.run_id = RUN_ID
        self.response = response


class _FakeInspection:
    def __init__(
        self,
        record: dict[str, object] | None,
        *,
        classification: str,
        reason_code: str | None,
    ) -> None:
        self.record = record
        self.classification = classification
        self.reason_code = reason_code


class _FakeRuntime:
    def __init__(self, events: list[str]) -> None:
        self.events = events
        self.computer_resources = object()
        self.scope = _FakeScope(events)

    async def start(self) -> None:
        self.events.append("runtime.start")

    def open_operation_scope(self) -> _FakeScope:
        self.events.append("scope.open")
        return self.scope

    async def stop(self) -> None:
        self.events.append("runtime.stop")


class _FakeScope:
    def __init__(self, events: list[str]) -> None:
        self.events = events

    def revoke(self) -> None:
        self.events.append("scope.revoke")


class _FakeGates:
    def __init__(
        self,
        events: list[str],
        *,
        shutdown_state: ComputerExecutionProcessGateShutdownState,
        begin_error: BaseException | None = None,
        finish_error: BaseException | None = None,
        finish_result: object = _DEFAULT,
    ) -> None:
        self.events = events
        self.shutdown_state = shutdown_state
        self.begin_error = begin_error
        self.finish_error = finish_error
        self.finish_result = finish_result

    def begin_shutdown(self) -> None:
        self.events.append("gates.begin")
        if self.begin_error is not None:
            raise self.begin_error

    def finish_shutdown(self, *, timeout_seconds: float) -> object:
        self.events.append(f"gates.finish:{timeout_seconds}")
        if self.finish_error is not None:
            raise self.finish_error
        if self.finish_result is not _DEFAULT:
            return self.finish_result
        incomplete = self.shutdown_state is ComputerExecutionProcessGateShutdownState.INCOMPLETE
        return ComputerExecutionProcessGateShutdownResult(
            state=self.shutdown_state,
            active_http_leases=int(incomplete),
            active_physical_leases=0,
            newly_quarantined_physical_resources=0,
        )


class _FakeConnection:
    def __init__(self, events: list[str]) -> None:
        self.events = events

    def close(self) -> None:
        self.events.append("connection.close")


class _FakeCancellation:
    def __init__(self, *, accessor_error: BaseException | None = None) -> None:
        self.call_count = 0
        self.thread_ids: list[int] = []
        self.interrupt_event = threading.Event()
        self.accessor_error = accessor_error

    def interrupt_event_for_owner(self) -> threading.Event:
        if self.accessor_error is not None:
            raise self.accessor_error
        return self.interrupt_event

    def cancel(self) -> None:
        self.call_count += 1
        self.thread_ids.append(threading.get_ident())


class SequentialAgentRunCliRuntimeTests(unittest.TestCase):
    def test_disabled_composition_selects_live_resource_and_cleans_up_in_order(self) -> None:
        arranged = self._run_composition(memory_mode="disabled")

        self.assertIsNone(arranged.error)
        self.assertEqual(
            arranged.result.state,
            AgentRunSequentialCommandResultState.SUCCEEDED,
        )
        self.assertEqual(arranged.bound_resource_references, [LIVE_RESOURCE_REFERENCE])
        self.assertIs(arranged.prepare_arguments["vault"], arranged.vault)
        self.assertEqual(
            arranged.prepare_arguments["resource_reference"],
            LIVE_RESOURCE_REFERENCE,
        )
        self.assertEqual(arranged.prepare_arguments["mounted_runtime"], arranged.runtime)
        self.assertEqual(arranged.prepare_arguments["runtime_scope"], arranged.runtime.scope)
        self.assertEqual(arranged.cancellation.call_count, 0)
        self.assertEqual(arranged.signal_handlers[-1], arranged.previous_signal_handler)
        self.assertEqual(
            arranged.events,
            [
                "runtime.load",
                "runtime.start",
                "resources.list",
                "resources.payloads",
                "resources.select",
                "request.bind",
                "scope.open",
                "vault.create",
                "gates.create",
                "connection.open",
                "event_store.create",
                "prepare.disabled",
                "cancellation.create",
                "present.disabled",
                "signal.install",
                "execute",
                "signal.restore",
                "inspection.reader",
                "inspection.inspect",
                "gates.begin",
                "gates.finish:5.0",
                "scope.revoke",
                "connection.close",
                "runtime.stop",
            ],
        )

    def test_bound_composition_passes_one_vault_and_exact_memory_selection(self) -> None:
        arranged = self._run_composition(memory_mode="bound")

        self.assertIsNone(arranged.error)
        self.assertEqual(arranged.events.count("runtime.load"), 1)
        self.assertEqual(arranged.events.count("runtime.start"), 1)
        self.assertEqual(arranged.events.count("runtime.stop"), 1)
        self.assertIn("prepare.bound", arranged.events)
        self.assertNotIn("prepare.disabled", arranged.events)
        self.assertIs(arranged.prepare_arguments["vault"], arranged.vault)
        self.assertEqual(
            (
                arranged.prepare_arguments["memory_recall_provider_id"],
                arranged.prepare_arguments["memory_observe_provider_id"],
                arranged.prepare_arguments["memory_scope_id"],
            ),
            ("memory.recall", "memory.observe", "memory.scope"),
        )

    def test_incomplete_gates_retain_every_borrowed_runtime_dependency(self) -> None:
        arranged = self._run_composition(
            memory_mode="disabled",
            gate_shutdown_state=ComputerExecutionProcessGateShutdownState.INCOMPLETE,
        )

        self.assertIsInstance(arranged.error, RuntimeError)
        self.assertEqual(str(arranged.error), runtime_module._RUNTIME_CLEANUP_FAILED)
        self.assertEqual(arranged.events[-2:], ["gates.begin", "gates.finish:5.0"])
        for forbidden in ("scope.revoke", "connection.close", "runtime.stop"):
            self.assertNotIn(forbidden, arranged.events)

    def test_binder_cannot_substitute_the_selected_live_resource(self) -> None:
        arranged = self._run_composition(
            memory_mode="disabled",
            bound_request_resource_reference=OTHER_RESOURCE_REFERENCE,
        )

        self.assertIsInstance(arranged.error, ValueError)
        self.assertNotIn("scope.open", arranged.events)
        self.assertEqual(arranged.events[-1], "runtime.stop")

    def test_success_output_is_withheld_without_matching_terminal_readback(self) -> None:
        for classification in ("running", "failed"):
            with self.subTest(classification=classification):
                arranged = self._run_composition(
                    memory_mode="disabled",
                    inspection_classification=classification,
                )

                self.assertIsNone(arranged.error)
                self.assertEqual(
                    arranged.result.state,
                    AgentRunSequentialCommandResultState.OUTCOME_UNKNOWN,
                )
                self.assertIsNone(arranged.result.response)
                self.assertNotIn(PRIVATE_RESPONSE, json.dumps(arranged.result.to_payload()))

    def test_initial_denial_expiry_and_uncertainty_follow_the_exact_start_matrix(self) -> None:
        cases = (
            (
                SequentialRunInitialChallengeState.DENIED,
                AgentRunSequentialCommandResultState.APPROVAL_DENIED,
                "approval_denied",
                True,
            ),
            (
                SequentialRunInitialChallengeState.EXPIRED,
                AgentRunSequentialCommandResultState.CHALLENGE_EXPIRED,
                "challenge_expired",
                True,
            ),
            (
                SequentialRunInitialChallengeState.OUTCOME_UNKNOWN,
                AgentRunSequentialCommandResultState.OUTCOME_UNKNOWN,
                "outcome_unknown",
                False,
            ),
        )
        for initial_state, command_state, reason_code, retains_pair in cases:
            with self.subTest(initial_state=initial_state.value):
                arranged = self._run_composition(
                    memory_mode="disabled",
                    initial_state=initial_state,
                )

                self.assertIsNone(arranged.error)
                self.assertIs(arranged.result.state, command_state)
                self.assertFalse(arranged.result.lifecycle_present)
                self.assertEqual(arranged.result.reason_code, reason_code)
                self.assertEqual(
                    (arranged.result.challenge_id, arranged.result.invocation_id),
                    ((CHALLENGE_ID, INVOCATION_ID) if retains_pair else (None, None)),
                )
                self.assertIsNone(arranged.result.response)
                self.assertNotIn("execute", arranged.events)
                self.assertEqual(arranged.signal_handlers, [])

    def test_failed_and_cancelled_require_matching_fresh_terminal_readback(self) -> None:
        cases = (
            ("failed", "model_inference_failed", "failed"),
            ("cancelled", "operator_cancelled", "cancelled"),
        )
        for execution_state, reason_code, classification in cases:
            with self.subTest(execution_state=execution_state, readback="matching"):
                arranged = self._run_composition(
                    memory_mode="disabled",
                    execution_state=execution_state,
                    execution_reason_code=reason_code,
                    inspection_classification=classification,
                    inspection_reason_code=reason_code,
                )

                self.assertIsNone(arranged.error)
                self.assertEqual(arranged.result.state.value, execution_state)
                self.assertTrue(arranged.result.lifecycle_present)
                self.assertEqual(arranged.result.reason_code, reason_code)
                self.assertIsNone(arranged.result.response)

            mismatch_classification = (
                "running" if execution_state == "cancelled" else classification
            )
            mismatch_reason = reason_code if execution_state == "cancelled" else "other_failure"
            with self.subTest(execution_state=execution_state, readback="mismatching"):
                arranged = self._run_composition(
                    memory_mode="disabled",
                    execution_state=execution_state,
                    execution_reason_code=reason_code,
                    inspection_classification=mismatch_classification,
                    inspection_reason_code=mismatch_reason,
                )

                self.assertIsNone(arranged.error)
                self.assertIs(
                    arranged.result.state,
                    AgentRunSequentialCommandResultState.OUTCOME_UNKNOWN,
                )
                self.assertTrue(arranged.result.lifecycle_present)
                self.assertEqual(arranged.result.reason_code, "outcome_unknown")
                self.assertIsNone(arranged.result.response)

    def test_uncertain_execution_uses_lifecycle_only_when_strict_readback_exists(self) -> None:
        for execution_state in ("unavailable", "outcome_unknown"):
            for record_present in (True, False):
                with self.subTest(
                    execution_state=execution_state,
                    record_present=record_present,
                ):
                    arranged = self._run_composition(
                        memory_mode="disabled",
                        execution_state=execution_state,
                        execution_reason_code="private_internal_reason",
                        inspection_classification="running",
                        inspection_reason_code="run_in_progress",
                        inspection_record_present=record_present,
                    )

                    self.assertIsNone(arranged.error)
                    self.assertEqual(arranged.result.state.value, execution_state)
                    self.assertIs(arranged.result.lifecycle_present, record_present)
                    self.assertEqual(arranged.result.reason_code, execution_state)
                    self.assertEqual(
                        arranged.result.job_id,
                        JOB_ID if record_present else None,
                    )
                    self.assertIsNone(arranged.result.response)

    def test_cleanup_requires_exact_gate_settlement_evidence(self) -> None:
        failures = (
            ("finish_error", RuntimeError("finish failed")),
            ("wrong_type", object()),
        )
        for seam, value in failures:
            with self.subTest(seam=seam):
                arranged = self._run_composition(
                    memory_mode="disabled",
                    gate_finish_error=(value if seam == "finish_error" else None),
                    gate_finish_result=(value if seam == "wrong_type" else _DEFAULT),
                )

                self.assertIsInstance(arranged.error, RuntimeError)
                for retained in ("scope.revoke", "connection.close", "runtime.stop"):
                    self.assertNotIn(retained, arranged.events)

        arranged = self._run_composition(
            memory_mode="disabled",
            gate_begin_error=RuntimeError("begin failed"),
        )
        self.assertIsInstance(arranged.error, RuntimeError)
        for released in ("scope.revoke", "connection.close", "runtime.stop"):
            self.assertIn(released, arranged.events)

    def test_pre_live_keyboard_interrupt_uses_no_live_signal_bridge_and_preserves_cleanup(
        self,
    ) -> None:
        interrupt = KeyboardInterrupt()
        arranged = self._run_composition(
            memory_mode="disabled",
            presentation_error=interrupt,
        )

        self.assertIs(arranged.error, interrupt)
        self.assertEqual(arranged.signal_handlers, [])
        self.assertEqual(arranged.cancellation.call_count, 0)
        self.assertNotIn("execute", arranged.events)
        self.assertEqual(
            arranged.events[-5:],
            [
                "gates.begin",
                "gates.finish:5.0",
                "scope.revoke",
                "connection.close",
                "runtime.stop",
            ],
        )

    def test_pre_consumption_live_control_setup_failures_abandon_before_execution(self) -> None:
        for seam in ("interrupt_accessor", "signal_install"):
            failure = RuntimeError(f"{seam} failed")
            with self.subTest(seam=seam):
                arranged = self._run_composition(
                    memory_mode="disabled",
                    interrupt_accessor_error=(failure if seam == "interrupt_accessor" else None),
                    signal_install_error=(failure if seam == "signal_install" else None),
                )

                self.assertIs(arranged.error, failure)
                self.assertNotIn("execute", arranged.events)
                self.assertEqual(arranged.cancellation.call_count, 0)

    def test_control_thread_start_failure_precedes_presentation_and_lifecycle(self) -> None:
        failure = RuntimeError("control thread start failed")
        arranged = self._run_composition(
            memory_mode="disabled",
            control_start_error=failure,
        )

        self.assertIs(arranged.error, failure)
        self.assertNotIn("cancellation.create", arranged.events)
        self.assertNotIn("present.disabled", arranged.events)

    def _run_composition(
        self,
        *,
        memory_mode: str,
        initial_state: SequentialRunInitialChallengeState | None = None,
        presentation_error: BaseException | None = None,
        gate_shutdown_state: ComputerExecutionProcessGateShutdownState = (
            ComputerExecutionProcessGateShutdownState.COMPLETE
        ),
        gate_begin_error: BaseException | None = None,
        gate_finish_error: BaseException | None = None,
        gate_finish_result: object = _DEFAULT,
        execution_state: str = "succeeded",
        execution_reason_code: str = "succeeded",
        inspection_classification: str = "completed",
        inspection_reason_code: str | None | object = _DEFAULT,
        inspection_record_present: bool = True,
        bound_request_resource_reference: str = LIVE_RESOURCE_REFERENCE,
        interrupt_accessor_error: BaseException | None = None,
        signal_install_error: BaseException | None = None,
        control_start_error: BaseException | None = None,
    ) -> SimpleNamespace:
        events: list[str] = []
        bound_resource_references: list[str] = []
        prepare_arguments: dict[str, object] = {}
        vault = object()
        runtime = _FakeRuntime(events)
        gates = _FakeGates(
            events,
            shutdown_state=gate_shutdown_state,
            begin_error=gate_begin_error,
            finish_error=gate_finish_error,
            finish_result=gate_finish_result,
        )
        connection = _FakeConnection(events)
        cancellation = _FakeCancellation(accessor_error=interrupt_accessor_error)
        event_reader = object()
        previous_signal_handler = object()
        signal_handlers: list[object] = []
        selected_record = SimpleNamespace(
            descriptor=SimpleNamespace(resource_reference=LIVE_RESOURCE_REFERENCE)
        )
        records = (selected_record,)
        request = _prepare_request(
            memory_mode=memory_mode,
            resource_reference=bound_request_resource_reference,
        )
        plan = SimpleNamespace(
            payload={
                "challenge_id": CHALLENGE_ID,
                "invocation_id": INVOCATION_ID,
                "memory_mode": memory_mode,
            }
        )
        prepared = SimpleNamespace(
            prepare_result=SimpleNamespace(
                plan=plan,
                challenge_packet=SimpleNamespace(challenge_id=CHALLENGE_ID),
            )
        )
        preparation = _FakePreparation(prepared=prepared)
        response = {
            "schema_id": AGENT_RUN_SEQUENTIAL_RESPONSE_SCHEMA_ID,
            "schema_version": 1,
            "job_id": JOB_ID,
            "run_id": RUN_ID,
            "move_count": 1,
            "final_move_id": FINAL_MOVE_ID,
            "output": [{"type": "text", "text": PRIVATE_RESPONSE}],
        }
        execution = _FakeExecution(
            state=execution_state,
            reason_code=execution_reason_code,
            response=(response if execution_state == "succeeded" else None),
        )
        inspection_record = (
            {
                "invocation_id": INVOCATION_ID,
                "job_id": JOB_ID,
                "run_id": RUN_ID,
                "delegation_id": DELEGATION_ID,
                "memory_mode": memory_mode,
                "resource_quarantined": False,
                "observation_lane_state": (
                    "disabled" if memory_mode == "disabled" else "succeeded"
                ),
            }
            if inspection_record_present
            else None
        )
        if inspection_reason_code is _DEFAULT:
            inspection_reason_code = {
                "completed": None,
                "running": "run_in_progress",
                "failed": "model_callback_failed",
                "cancelled": "cancel_requested",
            }[inspection_classification]
        inspection = _FakeInspection(
            inspection_record,
            classification=inspection_classification,
            reason_code=inspection_reason_code,
        )

        def bind_resource(resource_reference: str) -> SequentialRunPrepareRequest:
            events.append("request.bind")
            bound_resource_references.append(resource_reference)
            self.assertEqual(resource_reference, LIVE_RESOURCE_REFERENCE)
            return request

        def load_runtime(**kwargs: object) -> _FakeRuntime:
            events.append("runtime.load")
            self.assertEqual(kwargs["plugin_source_roots"], (self.source_root.resolve(),))
            return runtime

        def list_resources(**kwargs: object) -> tuple[object, ...]:
            events.append("resources.list")
            self.assertIs(kwargs["catalog"], runtime.computer_resources)
            return records

        def resource_payloads(value: object) -> list[dict[str, object]]:
            events.append("resources.payloads")
            self.assertIs(value, records)
            return [{"safe": True}]

        def select_resource(**kwargs: object) -> int:
            events.append("resources.select")
            self.assertIs(kwargs["records"], records)
            self.assertEqual(kwargs["record_payloads"], [{"safe": True}])
            return 0

        def prepare_disabled(**kwargs: object) -> _FakePreparation:
            events.append("prepare.disabled")
            prepare_arguments.update(kwargs)
            return preparation

        def prepare_bound(**kwargs: object) -> _FakePreparation:
            events.append("prepare.bound")
            prepare_arguments.update(kwargs)
            return preparation

        def invoke_disabled(**kwargs: object) -> object:
            events.append("present.disabled")
            if presentation_error is not None:
                raise presentation_error
            if initial_state is not None:
                return initial_outcome(initial_state)
            return invoke_owner(kwargs)

        def invoke_bound(**kwargs: object) -> object:
            events.append("present.bound")
            if presentation_error is not None:
                raise presentation_error
            if initial_state is not None:
                return initial_outcome(initial_state)
            return invoke_owner(kwargs)

        def initial_outcome(
            state: SequentialRunInitialChallengeState,
        ) -> LocalCliSequentialRunInitialOutcome:
            return LocalCliSequentialRunInitialOutcome(
                state=state,
                reason={
                    SequentialRunInitialChallengeState.DENIED: (
                        LocalCliSequentialRunInitialReason.APPROVAL_DENIED
                    ),
                    SequentialRunInitialChallengeState.EXPIRED: (
                        LocalCliSequentialRunInitialReason.CHALLENGE_EXPIRED
                    ),
                    SequentialRunInitialChallengeState.OUTCOME_UNKNOWN: (
                        LocalCliSequentialRunInitialReason.OUTCOME_UNKNOWN
                    ),
                }[state],
            )

        def invoke_owner(kwargs: dict[str, object]) -> _FakeExecution:
            self.assertIs(kwargs["prepared"], prepared)
            self.assertIs(kwargs["computer_process_gates"], gates)
            self.assertIs(kwargs["event_reader"], event_reader)
            self.assertIs(kwargs["live_cancellation"], cancellation)
            kwargs["on_live_custody"]()  # type: ignore[operator]
            events.append("execute")
            return execution

        def create_gates() -> _FakeGates:
            events.append("gates.create")
            return gates

        def open_connection(_path: Path) -> _FakeConnection:
            events.append("connection.open")
            return connection

        def create_event_store(value: object) -> object:
            events.append("event_store.create")
            self.assertIs(value, connection)
            return event_reader

        def create_cancellation() -> _FakeCancellation:
            events.append("cancellation.create")
            return cancellation

        def set_signal(_signal_number: int, handler: object) -> object:
            if signal_install_error is not None and not signal_handlers:
                raise signal_install_error
            signal_handlers.append(handler)
            if len(signal_handlers) == 1:
                events.append("signal.install")
                return previous_signal_handler
            events.append("signal.restore")
            self.assertIs(handler, previous_signal_handler)
            return signal.SIG_DFL

        class _SnapshotReader:
            def __init__(nested_self, *, app_home: Path) -> None:
                del nested_self
                events.append("inspection.reader")
                self.assertEqual(app_home, self.app_home.resolve())

        class _Inspector:
            def __init__(nested_self, reader: object) -> None:
                nested_self.reader = reader

            def inspect(
                nested_self,
                *,
                job_id: str,
                after_sequence: int,
                page_limit: int,
            ) -> _FakeInspection:
                del nested_self
                events.append("inspection.inspect")
                self.assertEqual((job_id, after_sequence, page_limit), (JOB_ID, 0, 1))
                return inspection

        with tempfile.TemporaryDirectory() as tmpdir:
            base = Path(tmpdir)
            self.app_home = base / "home"
            self.source_root = base / "plugins" / ".." / "plugins"
            with ExitStack() as stack:
                stack.enter_context(
                    patch.object(runtime_module, "load_and_mount_plugin_runtime", load_runtime)
                )
                stack.enter_context(
                    patch.object(runtime_module, "list_mounted_computer_resources", list_resources)
                )
                stack.enter_context(
                    patch.object(runtime_module, "_resource_record_payloads", resource_payloads)
                )
                stack.enter_context(
                    patch.object(
                        runtime_module,
                        "_select_current_generation_resource",
                        select_resource,
                    )
                )
                stack.enter_context(
                    patch.object(
                        runtime_module,
                        "default_secret_vault_registry",
                        side_effect=lambda: (events.append("vault.create"), vault)[1],
                    )
                )
                stack.enter_context(
                    patch.object(runtime_module, "ComputerExecutionProcessGates", create_gates)
                )
                stack.enter_context(
                    patch.object(runtime_module, "connect_existing_database", open_connection)
                )
                stack.enter_context(
                    patch.object(runtime_module, "SQLiteEventStore", create_event_store)
                )
                stack.enter_context(
                    patch.object(
                        runtime_module,
                        "prepare_memory_disabled_local_cli_sequential_run",
                        prepare_disabled,
                    )
                )
                stack.enter_context(
                    patch.object(
                        runtime_module,
                        "prepare_memory_bound_local_cli_sequential_run",
                        prepare_bound,
                    )
                )
                stack.enter_context(
                    patch.object(
                        runtime_module,
                        "invoke_prepared_memory_disabled_local_cli_sequential_run",
                        invoke_disabled,
                    )
                )
                stack.enter_context(
                    patch.object(
                        runtime_module,
                        "invoke_prepared_memory_bound_local_cli_sequential_run",
                        invoke_bound,
                    )
                )
                stack.enter_context(
                    patch.object(
                        runtime_module,
                        "create_sequential_agent_run_live_cancellation",
                        create_cancellation,
                    )
                )
                stack.enter_context(
                    patch.object(
                        runtime_module,
                        "signal",
                        SimpleNamespace(
                            SIGINT=signal.SIGINT,
                            getsignal=lambda _signal_number: previous_signal_handler,
                            signal=set_signal,
                        ),
                    )
                )
                stack.enter_context(
                    patch.object(
                        projection_module,
                        "SQLiteSequentialInspectionSnapshotReader",
                        _SnapshotReader,
                    )
                )
                stack.enter_context(
                    patch.object(projection_module, "SequentialAgentRunInspector", _Inspector)
                )
                stack.enter_context(
                    patch.object(
                        runtime_module, "LocalCliSequentialRunPreparationResult", _FakePreparation
                    )
                )
                stack.enter_context(
                    patch.object(
                        runtime_module, "SequentialAgentRunExecutionResult", _FakeExecution
                    )
                )
                stack.enter_context(
                    patch.object(
                        projection_module,
                        "SequentialAgentRunExecutionResult",
                        _FakeExecution,
                    )
                )
                stack.enter_context(
                    patch.object(
                        projection_module,
                        "SequentialAgentRunInspection",
                        _FakeInspection,
                    )
                )
                if control_start_error is not None:
                    stack.enter_context(
                        patch.object(
                            runtime_module._SequentialRunLiveSigintControl,
                            "start",
                            side_effect=control_start_error,
                        )
                    )
                result = None
                error = None
                try:
                    result = runtime_module.invoke_local_cli_sequential_agent_run(
                        home=self.app_home,
                        plugin_source_roots=(self.source_root,),
                        prepare_request_for_resource=bind_resource,
                    )
                except BaseException as exc:
                    error = exc

        return SimpleNamespace(
            result=result,
            error=error,
            events=events,
            runtime=runtime,
            vault=vault,
            cancellation=cancellation,
            prepare_arguments=prepare_arguments,
            bound_resource_references=bound_resource_references,
            previous_signal_handler=previous_signal_handler,
            signal_handlers=signal_handlers,
        )


class SequentialAgentRunLiveSignalTests(unittest.TestCase):
    def test_sigint_notifies_one_non_owner_cancellation_and_restores_exact_handler(
        self,
    ) -> None:
        previous_handler = object()
        handlers: list[object] = []
        cancellation_called = threading.Event()
        cancellation = _FakeCancellation()
        owner_thread_id = threading.get_ident()

        def set_signal(_signal_number: int, handler: object) -> object:
            handlers.append(handler)
            return previous_handler

        def cancel() -> None:
            cancellation.call_count += 1
            cancellation.thread_ids.append(threading.get_ident())
            cancellation_called.set()

        cancellation.cancel = cancel  # type: ignore[method-assign]

        with patch.object(
            runtime_module,
            "signal",
            SimpleNamespace(
                SIGINT=signal.SIGINT,
                getsignal=lambda _signal_number: previous_handler,
                signal=set_signal,
            ),
        ):
            control = runtime_module._SequentialRunLiveSigintControl()
            control.start()
            control.bind_live_cancellation(cancellation)
            handler = handlers[0]
            self.assertTrue(callable(handler))
            handler(signal.SIGINT, None)
            handler(signal.SIGINT, None)
            self.assertTrue(cancellation_called.wait(1.0))
            self.assertFalse(control.settle())

        self.assertEqual(cancellation.call_count, 1)
        self.assertEqual(len(cancellation.thread_ids), 1)
        self.assertNotEqual(cancellation.thread_ids[0], owner_thread_id)
        self.assertIs(handlers[-1], previous_handler)

    def test_normal_foreground_completion_never_cancels_and_restores_handler(self) -> None:
        previous_handler = object()
        handlers: list[object] = []
        cancellation = _FakeCancellation()

        def set_signal(_signal_number: int, handler: object) -> object:
            handlers.append(handler)
            return previous_handler

        with patch.object(
            runtime_module,
            "signal",
            SimpleNamespace(
                SIGINT=signal.SIGINT,
                getsignal=lambda _signal_number: previous_handler,
                signal=set_signal,
            ),
        ):
            control = runtime_module._SequentialRunLiveSigintControl()
            control.start()
            control.bind_live_cancellation(cancellation)
            self.assertFalse(control.settle())

        self.assertEqual(cancellation.call_count, 0)
        self.assertIs(handlers[-1], previous_handler)

    def test_control_thread_start_exception_occurs_before_any_handler(self) -> None:
        failure = RuntimeError("control thread start failed")

        class _StartFailureThread:
            def __init__(self, **_kwargs: object) -> None:
                pass

            def start(self) -> None:
                raise failure

            def is_alive(self) -> bool:
                return False

        with patch.object(runtime_module.threading, "Thread", _StartFailureThread):
            control = runtime_module._SequentialRunLiveSigintControl()
            with self.assertRaises(RuntimeError) as raised:
                control.start()

        self.assertIs(raised.exception, failure)

    def test_slow_control_settles_before_return_and_handler_restoration(self) -> None:
        previous_handler = object()
        handlers: list[object] = []
        release = threading.Event()
        started = threading.Event()
        finished = threading.Event()

        class _SlowCancellation(_FakeCancellation):
            def __init__(self) -> None:
                super().__init__()

            def cancel(self) -> None:
                try:
                    started.set()
                    release.wait(1.0)
                finally:
                    finished.set()

        def set_signal(_signal_number: int, handler: object) -> object:
            handlers.append(handler)
            return previous_handler

        def release_after_initial_join_bound() -> None:
            self.assertTrue(started.wait(1.0))
            time.sleep(0.05)
            release.set()

        releaser = threading.Thread(target=release_after_initial_join_bound)
        releaser.start()
        try:
            with (
                patch.object(
                    runtime_module,
                    "signal",
                    SimpleNamespace(
                        SIGINT=signal.SIGINT,
                        getsignal=lambda _signal_number: previous_handler,
                        signal=set_signal,
                    ),
                ),
                patch.object(runtime_module, "_CONTROL_THREAD_JOIN_TIMEOUT_SECONDS", 0.01),
            ):
                control = runtime_module._SequentialRunLiveSigintControl()
                control.start()
                control.bind_live_cancellation(_SlowCancellation())
                handler = handlers[0]
                self.assertTrue(callable(handler))
                handler(signal.SIGINT, None)
                self.assertTrue(started.wait(1.0))
                self.assertFalse(control.settle())
        finally:
            release.set()
            releaser.join(1.0)
            self.assertFalse(releaser.is_alive())
            self.assertTrue(finished.wait(1.0))

        self.assertIs(handlers[-1], previous_handler)


class SequentialAgentRunCliRenderingTests(unittest.TestCase):
    def test_cli_prints_only_canonical_result_and_succeeds_only_for_succeeded(self) -> None:
        class _BinaryStdin:
            def __init__(self, value: bytes) -> None:
                self.buffer = io.BytesIO(value)

        success = _public_success_result()
        unavailable = _public_unavailable_result()
        args = argparse.Namespace(
            home=Path("/tmp/sequential-cli-runtime-home"),
            plugin_source_roots=(Path("/tmp/sequential-cli-runtime-plugins"),),
        )
        expected_success = _public_success_payload()
        for result, expected_code in ((success, 0), (unavailable, 1)):
            with self.subTest(state=result.state.value):
                stdout = io.StringIO()
                stderr = io.StringIO()
                binder = Mock()
                with (
                    patch("sys.stdin", _BinaryStdin(PRIVATE_REQUEST.encode("utf-8"))),
                    patch("sys.stdout", stdout),
                    patch("sys.stderr", stderr),
                    patch.object(
                        cli_module,
                        "_sequential_agent_run_prepare_request_binder_from_args",
                        return_value=binder,
                    ),
                    patch.object(
                        cli_module,
                        "invoke_local_cli_sequential_agent_run",
                        return_value=result,
                    ) as invoke,
                ):
                    code = cli_module.run_agent_runs_sequential_invoke(args)

                self.assertEqual(code, expected_code)
                self.assertEqual(stderr.getvalue(), "")
                self.assertNotIn(PRIVATE_REQUEST, stdout.getvalue())
                invoke.assert_called_once_with(
                    home=args.home,
                    plugin_source_roots=args.plugin_source_roots,
                    prepare_request_for_resource=binder,
                )
                if result.state is AgentRunSequentialCommandResultState.SUCCEEDED:
                    self.assertEqual(json.loads(stdout.getvalue()), expected_success)
                else:
                    self.assertEqual(json.loads(stdout.getvalue()), _public_unavailable_payload())


def _prepare_request(
    *,
    memory_mode: str,
    resource_reference: str,
) -> SequentialRunPrepareRequest:
    bound = memory_mode == "bound"
    return SequentialRunPrepareRequest(
        {
            "schema_id": SEQUENTIAL_RUN_PREPARE_REQUEST_SCHEMA_ID,
            "schema_version": 1,
            "agent_provider_id": "agent.provider",
            "model_provider_id": "model.provider",
            "model_id": "model.id",
            "presenter_session_id": None,
            "memory_mode": memory_mode,
            "memory_recall_provider_id": "memory.recall" if bound else None,
            "memory_observe_provider_id": "memory.observe" if bound else None,
            "memory_scope_id": "memory.scope" if bound else None,
            "resource_reference": resource_reference,
            "computer_cwd": "/tmp",
            "computer_predicates": [
                {
                    "schema_id": "computer.execute.predicate.run_delegated.v1",
                    "schema_version": 1,
                    "predicate_ordinal": 1,
                    "approval_requirement": "run_delegated",
                    "predicate_kind": "exact_executable",
                    "executable": "/bin/echo",
                }
            ],
            "computer_allowance": 1,
            "delegation_lifetime_seconds": 60,
            "request": {
                "schema_version": 1,
                "goal": [{"type": "text", "text": PRIVATE_REQUEST}],
                "metadata": {},
            },
        }
    )


def _public_success_result() -> object:
    return parse_agent_run_sequential_command_result(
        _public_success_payload(),
        command_namespace=AgentRunSequentialCommandNamespace.START,
    )


def _public_success_payload() -> dict[str, object]:
    return {
        "schema_id": AGENT_RUN_SEQUENTIAL_COMMAND_RESULT_SCHEMA_ID,
        "schema_version": 1,
        "state": "succeeded",
        "lifecycle_present": True,
        "challenge_id": CHALLENGE_ID,
        "invocation_id": INVOCATION_ID,
        "job_id": JOB_ID,
        "run_id": RUN_ID,
        "delegation_id": DELEGATION_ID,
        "reason_code": None,
        "duplicate_state": None,
        "resource_quarantined": False,
        "response": {
            "schema_id": AGENT_RUN_SEQUENTIAL_RESPONSE_SCHEMA_ID,
            "schema_version": 1,
            "job_id": JOB_ID,
            "run_id": RUN_ID,
            "move_count": 1,
            "final_move_id": FINAL_MOVE_ID,
            "output": [{"type": "text", "text": "public result"}],
        },
        "observation_lane_state": "disabled",
    }


def _public_unavailable_result() -> object:
    return parse_agent_run_sequential_command_result(
        _public_unavailable_payload(),
        command_namespace=AgentRunSequentialCommandNamespace.START,
    )


def _public_unavailable_payload() -> dict[str, object]:
    return {
        "schema_id": AGENT_RUN_SEQUENTIAL_COMMAND_RESULT_SCHEMA_ID,
        "schema_version": 1,
        "state": "unavailable",
        "lifecycle_present": False,
        "challenge_id": None,
        "invocation_id": None,
        "job_id": None,
        "run_id": None,
        "delegation_id": None,
        "reason_code": "unavailable",
        "duplicate_state": None,
        "resource_quarantined": False,
        "response": None,
        "observation_lane_state": None,
    }


if __name__ == "__main__":
    unittest.main()
