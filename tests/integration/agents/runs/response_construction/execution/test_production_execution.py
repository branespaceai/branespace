from __future__ import annotations

import copy
import pickle
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, suppress
from pathlib import Path
from unittest.mock import patch

from branespace.app.runtime.agent_worker import session as worker_runtime
from branespace.app.runtime.agent_worker.evidence import (
    _AgentRunSequentialWorkerProcessTermination,
)
from branespace.app.runtime.agent_worker.session import (
    AgentRunSequentialWorkerUnavailableError,
    launch_agent_run_sequential_worker,
)
from branespace.app.services.agents.runs.sequential.construction.local_cli.runtime import (
    result as local_production_result,
)
from branespace.app.services.agents.runs.sequential.construction.local_cli.runtime.fence import (
    _open_local_cli_sequential_response_construction_runtime_fence,
)
from branespace.app.services.agents.runs.sequential.construction.operation.operation import (
    _PreparedSequentialResponseConstructionOperation,
)
from branespace.app.services.agents.runs.sequential.construction.production import (
    execution as production,
)
from branespace.app.services.agents.runs.sequential.construction.production.execution import (
    LocalCliSequentialResponseConstructionProductionExecutionOwner,
    _claim_initialized_local_cli_sequential_response_construction_production_execution,
    _execute_local_cli_sequential_response_construction_production_owner,
    _open_local_cli_sequential_response_construction_production_execution_owner,
)
from branespace.app.services.agents.runs.sequential.construction.production.launch_owner import (
    _open_sequential_response_construction_production_launch_owner,
    _SequentialResponseConstructionProductionLaunchOwner,
)
from branespace.app.services.agents.runs.sequential.construction.session.cleanup import (
    SequentialResponseConstructionSessionInitializationHandoff,
)
from branespace.app.services.agents.runs.sequential.execution.coordinator import (
    production_preparation as production_preparation,
)
from branespace.app.services.agents.runs.sequential.execution.foreground.execution import (
    _open_sequential_agent_foreground_execution_owner,
    _SequentialAgentForegroundExecutionOwner,
    create_sequential_agent_run_live_cancellation,
)
from branespace.app.services.agents.runs.sequential.http.owner.live_execution import (
    _open_sequential_http_live_execution_slot,
)
from branespace.app.services.agents.runs.sequential.preparation.session.initialization import (
    SequentialAgentSessionInitializationResult,
)
from branespace.data_layer.sqlite.database.manager import (
    connect_existing_database,
    database_path,
)
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.kernel.domain.agents.construction.sequential_response_construction_command_results import (
    AgentRunSequentialDisclosureDisposition,
    AgentRunSequentialResponseConstructionCommandResultState,
)
from tests.integration.agents.runs.response_construction.execution.test_production_result import (
    _FAILURE_SOURCE,
    _REQUEST_CANARY,
    _SUCCESS_SOURCE,
    _TOKEN,
    _acknowledge_fenced_result,
    _arranged,
    _contains_private_text,
    _initialized,
    _production_owner,
    _reaches_private_material,
)


class SequentialResponseConstructionProductionExecutionTests(unittest.TestCase):
    def test_selected_v2_worker_cleanup_retries_closed_unproven_reap(self) -> None:
        with (
            tempfile.TemporaryDirectory() as temporary,
            _arranged(
                Path(temporary),
                handler_source=_SUCCESS_SOURCE,
            ) as arranged,
        ):
            initialized = _initialized(arranged)
            live = initialized.live_custody
            assert live is not None
            initialized.handoff.acknowledge_initialized(live)
            launch_owner = _open_sequential_response_construction_production_launch_owner()
            live._claim_for_worker_launch(destination=launch_owner)
            launch_owner._claim_for_preparation()
            launch, _session, memory = launch_owner._preparation_inputs()
            self.assertIsNone(memory)
            worker = launch_agent_run_sequential_worker(
                app_home=launch.app_home,
                recipe=launch.worker_recipe,
            )
            real_finish = worker_runtime._bounded_finish_process
            calls = 0

            def first_unreaped_then_real(process):
                nonlocal calls
                calls += 1
                if calls == 1:
                    return _AgentRunSequentialWorkerProcessTermination(
                        reaped=False,
                        exit_status=None,
                        normal_exit=False,
                        forced_termination=True,
                    )
                return real_finish(process)

            try:
                with patch.object(
                    worker_runtime,
                    "_bounded_finish_process",
                    side_effect=first_unreaped_then_real,
                ):
                    with self.assertRaises(AgentRunSequentialWorkerUnavailableError):
                        worker.terminate()
                    self.assertTrue(worker.is_closed)
                    self.assertIsNone(worker.termination_evidence)
                    worker.terminate()
                    self.assertIsNone(worker.termination_evidence)
                    worker._retry_termination_for_response_construction_cleanup()
                self.assertIsNotNone(worker.termination_evidence)
                self.assertEqual(calls, 2)
            finally:
                if worker.termination_evidence is None:
                    worker._retry_termination_for_response_construction_cleanup()
                launch.computer._revoke_initial_challenge_preparation()
                live._revoke_after_execution()

    def test_initialized_live_publication_recovers_before_and_after_deposit_commit(self) -> None:
        with (
            tempfile.TemporaryDirectory() as temporary,
            _arranged(Path(temporary), handler_source=_SUCCESS_SOURCE) as arranged,
        ):
            initialized = _initialized(arranged)
            owner = _open_local_cli_sequential_response_construction_production_execution_owner()
            fence = _open_local_cli_sequential_response_construction_runtime_fence()
            binding = fence._bind(
                mounted_runtime=arranged.mounted,
                process_gates=arranged.base.computer_process_gates,
            )
            owner._bind_local_cli_runtime_fence(binding=binding)
            deposit = type(owner)._deposit_initialized_live
            calls = 0

            def interrupt_around_deposit(destination, custody) -> None:
                nonlocal calls
                calls += 1
                if calls == 1:
                    raise KeyboardInterrupt
                deposit(destination, custody)
                if calls == 2:
                    raise KeyboardInterrupt

            with (
                patch.object(
                    type(owner),
                    "_deposit_initialized_live",
                    new=interrupt_around_deposit,
                ),
                self.assertRaisesRegex(RuntimeError, "local\\.cli"),
            ):
                _claim_initialized_local_cli_sequential_response_construction_production_execution(
                    initialized.status,
                    handoff=initialized.handoff,
                    destination=owner,
                )
            self.assertEqual(calls, 2)
            publication = owner._initialized_live_publication
            self.assertEqual(publication.phase, "deposited")
            self.assertIs(publication.value, initialized.live_custody)

            _claim_initialized_local_cli_sequential_response_construction_production_execution(
                initialized.status,
                handoff=initialized.handoff,
                destination=owner,
            )
            self.assertEqual(owner._initialized_live_publication.phase, "published")
            live, launch_owner = owner._claim_for_execution()
            self.assertIs(live, initialized.live_custody)
            live._claim_for_worker_launch(destination=launch_owner)
            launch_owner._claim_for_preparation()
            owner._acknowledge_launch_destination(launch_owner)
            launch, _session, memory = launch_owner._preparation_inputs()
            self.assertIsNone(memory)
            launch.computer._revoke_initial_challenge_preparation()
            live._revoke_after_execution()

    def test_strict_success_excludes_v2_fields_and_hands_off_once(self) -> None:
        with (
            tempfile.TemporaryDirectory() as temporary,
            _arranged(
                Path(temporary),
                handler_source=_SUCCESS_SOURCE,
            ) as arranged,
        ):
            initialized = _initialized(arranged)
            live_custody = initialized.live_custody
            self.assertIsNotNone(live_custody)
            identity = live_custody._claim_identity_facts()
            owner = _production_owner(initialized, arranged)
            cancellation = create_sequential_agent_run_live_cancellation()
            cancellation_slot = cancellation._claim_for_invocation()
            foreground = _open_sequential_agent_foreground_execution_owner(
                cancellation_slot=cancellation_slot,
            )

            class ForeignForeground(_SequentialAgentForegroundExecutionOwner):
                pass

            with self.assertRaisesRegex(TypeError, "local\\.cli"):
                _execute_local_cli_sequential_response_construction_production_owner(
                    owner=owner,
                    foreground=object.__new__(ForeignForeground),
                    computer_process_gates=arranged.base.computer_process_gates,
                    event_reader=_EventReaderStub(),
                )
            foreign_gates = type(arranged.base.computer_process_gates)()
            try:
                with self.assertRaisesRegex(RuntimeError, "local\\.cli"):
                    _execute_local_cli_sequential_response_construction_production_owner(
                        owner=owner,
                        foreground=foreground,
                        computer_process_gates=foreign_gates,
                        event_reader=_EventReaderStub(),
                    )
            finally:
                foreign_gates.begin_shutdown()
                foreign_gates.finish_shutdown(timeout_seconds=0.0)

            original_operation = production._prepare_sequential_response_construction_operation
            operation_states: list[tuple[str, bool]] = []

            def prepare_operation_once(**values: object):
                custody = values["live_custody"]
                operation_states.append((custody._state, arranged.runtime_scope.active))
                return original_operation(**values)

            with (
                patch.object(
                    production_preparation,
                    "_prepare_consumed_live_sequential_agent_run_execution_into_response_construction_handoff",
                    wraps=production_preparation._prepare_consumed_live_sequential_agent_run_execution_into_response_construction_handoff,
                ) as worker_preparation,
                patch.object(
                    production,
                    "_prepare_sequential_response_construction_operation",
                    side_effect=prepare_operation_once,
                ) as operation_adapter,
                closing(
                    connect_existing_database(database_path(arranged.base.app_home))
                ) as connection,
            ):
                _execute_local_cli_sequential_response_construction_production_owner(
                    owner=owner,
                    foreground=foreground,
                    computer_process_gates=arranged.base.computer_process_gates,
                    event_reader=SQLiteEventStore(connection),
                )
                result = owner._claim_terminal_result()

            self.assertEqual(result.state, "construction_ready")
            self.assertEqual(cancellation_slot._state, "closed")
            self.assertIsNone(cancellation_slot._control)
            self.assertIsNone(foreground._response_construction_live_cancellation_slot)
            self.assertIsNone(result.command_result)
            self.assertIs(type(result.operation), _PreparedSequentialResponseConstructionOperation)
            self.assertEqual(worker_preparation.call_count, 1)
            self.assertEqual(operation_adapter.call_count, 1)
            self.assertEqual(operation_states, [("launched", True)])
            self.assertIs(operation_adapter.call_args.kwargs["live_custody"], live_custody)
            self.assertEqual(live_custody._state, "revoked")
            self.assertIsNone(owner._launch_destination._launch)
            self.assertIsNone(owner._launch_destination._session)
            self.assertIsNone(owner._launch_destination._memory)

            semantic_input = worker_preparation.call_args.kwargs["prebuilt_semantic_input"]
            self.assertEqual(semantic_input.request, arranged.base.request.payload)
            self.assertEqual(semantic_input.run_id, identity.run_id)
            self.assertEqual(
                tuple(semantic_input.provider_context),
                (
                    "schema_id",
                    "schema_version",
                    "execution_profile",
                    "binding_digest",
                    "memory_mode",
                    "plugin_settings",
                    "computer_plan",
                ),
            )
            self.assertIn(_REQUEST_CANARY, repr(semantic_input.request))
            semantic_repr = repr(semantic_input.provider_context)
            for forbidden in (
                "response_construction",
                "selection",
                "display_digest",
                "challenge_token",
                _TOKEN,
            ):
                self.assertNotIn(forbidden, semantic_repr)

            operation = result.operation
            assert operation is not None
            lifecycle = operation._sink_lifecycle
            self.assertEqual(lifecycle.challenge_id, identity.challenge_id)
            self.assertEqual(lifecycle.invocation_id, identity.invocation_id)
            self.assertEqual(lifecycle.job_id, identity.job_id)
            self.assertEqual(lifecycle.run_id, identity.run_id)
            self.assertEqual(lifecycle.delegation_id, identity.delegation_id)
            self.assertFalse(
                _reaches_private_material(
                    operation,
                    prepare_result=arranged.prepare_result,
                )
            )
            with suppress(BaseException):
                operation._source.adapter.revoke()
            _acknowledge_fenced_result(owner=owner, result=result, arranged=arranged)
            self.assertEqual(result.state, "acknowledged")
            self.assertIsNone(result.command_result)
            self.assertIsNone(result.operation)
            self.assertFalse(
                _reaches_private_material(
                    result,
                    prepare_result=arranged.prepare_result,
                )
            )
            self.assertFalse(
                _reaches_private_material(
                    owner,
                    prepare_result=arranged.prepare_result,
                )
            )
            foreign_owner = (
                _open_local_cli_sequential_response_construction_production_execution_owner()
            )
            with self.assertRaises(RuntimeError):
                owner._result_destination._acknowledge_result(
                    source=foreign_owner,
                    result=result,
                )
            owner._acknowledge_terminal_result(result)

    def test_worker_failure_returns_exact_content_free_v2_projection(self) -> None:
        with (
            tempfile.TemporaryDirectory() as temporary,
            _arranged(
                Path(temporary),
                handler_source=_FAILURE_SOURCE,
            ) as arranged,
        ):
            initialized = _initialized(arranged)
            live_custody = initialized.live_custody
            self.assertIsNotNone(live_custody)
            identity = live_custody._claim_identity_facts()
            owner = _production_owner(initialized, arranged)
            with (
                patch.object(
                    production,
                    "_prepare_sequential_response_construction_operation",
                    wraps=production._prepare_sequential_response_construction_operation,
                ) as operation_adapter,
                closing(
                    connect_existing_database(database_path(arranged.base.app_home))
                ) as connection,
            ):
                _execute_local_cli_sequential_response_construction_production_owner(
                    owner=owner,
                    foreground=_open_sequential_agent_foreground_execution_owner(),
                    computer_process_gates=arranged.base.computer_process_gates,
                    event_reader=SQLiteEventStore(connection),
                )
                result = owner._claim_terminal_result()

            self.assertEqual(result.state, "projected")
            self.assertIsNone(result.operation)
            projected = result.command_result
            self.assertIsNotNone(projected)
            self.assertIs(
                projected.state,
                AgentRunSequentialResponseConstructionCommandResultState.FAILED,
            )
            self.assertIs(
                projected.disclosure_disposition,
                AgentRunSequentialDisclosureDisposition.NOT_APPLICABLE,
            )
            self.assertIsNone(projected.disclosure)
            self.assertEqual(projected.challenge_id, identity.challenge_id)
            self.assertEqual(projected.invocation_id, identity.invocation_id)
            self.assertEqual(projected.job_id, identity.job_id)
            self.assertEqual(projected.run_id, identity.run_id)
            self.assertEqual(projected.delegation_id, identity.delegation_id)
            self.assertEqual(operation_adapter.call_count, 0)
            self.assertEqual(live_custody._state, "revoked")
            self.assertIsNone(owner._launch_destination._launch)
            self.assertIsNone(owner._launch_destination._session)
            self.assertIsNone(owner._launch_destination._memory)
            self.assertFalse(
                _reaches_private_material(
                    result,
                    prepare_result=arranged.prepare_result,
                )
            )
            _acknowledge_fenced_result(owner=owner, result=result, arranged=arranged)

    def test_operation_deposit_and_claim_interruptions_replay_exact_operation(self) -> None:
        with (
            tempfile.TemporaryDirectory() as temporary,
            _arranged(Path(temporary), handler_source=_SUCCESS_SOURCE) as arranged,
        ):
            owner = _production_owner(_initialized(arranged), arranged)
            handoff_type = local_production_result._LocalCliSequentialResponseConstructionProductionResultHandoff
            deposit = handoff_type._deposit_operation
            claim = handoff_type._claim_operation
            calls = {"deposit": 0, "claim": 0}

            def deposit_then_interrupt(destination, **values: object) -> None:
                deposit(destination, **values)
                calls["deposit"] += 1
                if calls["deposit"] == 1:
                    raise KeyboardInterrupt

            def claim_then_interrupt(destination, *, source):
                operation = claim(destination, source=source)
                calls["claim"] += 1
                if calls["claim"] == 1:
                    raise KeyboardInterrupt
                return operation

            with (
                patch.object(handoff_type, "_deposit_operation", new=deposit_then_interrupt),
                patch.object(handoff_type, "_claim_operation", new=claim_then_interrupt),
                patch.object(
                    production,
                    "_prepare_sequential_response_construction_operation",
                    wraps=production._prepare_sequential_response_construction_operation,
                ) as operation_adapter,
                closing(
                    connect_existing_database(database_path(arranged.base.app_home))
                ) as connection,
            ):
                _execute_local_cli_sequential_response_construction_production_owner(
                    owner=owner,
                    foreground=_open_sequential_agent_foreground_execution_owner(),
                    computer_process_gates=arranged.base.computer_process_gates,
                    event_reader=SQLiteEventStore(connection),
                )

            result = owner._claim_terminal_result()
            self.assertEqual(calls, {"deposit": 2, "claim": 2})
            self.assertEqual(operation_adapter.call_count, 1)
            self.assertEqual(result.state, "construction_ready")
            self.assertIs(type(result.operation), _PreparedSequentialResponseConstructionOperation)
            with suppress(BaseException):
                result.operation._source.adapter.revoke()
            _acknowledge_fenced_result(owner=owner, result=result, arranged=arranged)

    def test_launch_result_deposit_interruption_reuses_exact_adoption(self) -> None:
        with (
            tempfile.TemporaryDirectory() as temporary,
            _arranged(Path(temporary), handler_source=_SUCCESS_SOURCE) as arranged,
        ):
            owner = _production_owner(_initialized(arranged), arranged)
            deposit = (
                _SequentialResponseConstructionProductionLaunchOwner._deposit_preparation_result
            )
            calls = 0

            def deposit_then_interrupt(destination, result) -> None:
                nonlocal calls
                calls += 1
                deposit(destination, result)
                if calls == 1:
                    raise KeyboardInterrupt

            with (
                patch.object(
                    _SequentialResponseConstructionProductionLaunchOwner,
                    "_deposit_preparation_result",
                    new=deposit_then_interrupt,
                ),
                patch.object(
                    production,
                    "_prepare_sequential_response_construction_operation",
                    wraps=production._prepare_sequential_response_construction_operation,
                ) as operation_adapter,
                closing(
                    connect_existing_database(database_path(arranged.base.app_home))
                ) as connection,
            ):
                _execute_local_cli_sequential_response_construction_production_owner(
                    owner=owner,
                    foreground=_open_sequential_agent_foreground_execution_owner(),
                    computer_process_gates=arranged.base.computer_process_gates,
                    event_reader=SQLiteEventStore(connection),
                )
            result = owner._claim_terminal_result()
            self.assertEqual(calls, 1)
            self.assertEqual(operation_adapter.call_count, 1)
            self.assertEqual(result.state, "construction_ready")
            with suppress(BaseException):
                result.operation._source.adapter.revoke()
            _acknowledge_fenced_result(owner=owner, result=result, arranged=arranged)

    def test_live_and_foreground_owners_are_thread_affine_one_use_and_opaque(self) -> None:
        with (
            tempfile.TemporaryDirectory() as temporary,
            _arranged(
                Path(temporary),
                handler_source=_SUCCESS_SOURCE,
            ) as arranged,
        ):
            owner = _production_owner(_initialized(arranged), arranged)
            self.assertIs(
                type(owner),
                LocalCliSequentialResponseConstructionProductionExecutionOwner,
            )
            for operation in (
                lambda: copy.copy(owner),
                lambda: copy.deepcopy(owner),
                lambda: pickle.dumps(owner),
            ):
                with self.assertRaises(TypeError) as caught:
                    operation()
                _assert_fixed_failure(self, caught.exception)

            with ThreadPoolExecutor(max_workers=1) as executor:
                wrong_thread = executor.submit(_claim_error, owner).result()
            self.assertIs(type(wrong_thread), RuntimeError)
            _assert_fixed_failure(self, wrong_thread)
            first_claim = owner._claim_for_execution()
            repeated_claim = owner._claim_for_execution()
            self.assertIs(repeated_claim[0], first_claim[0])
            self.assertIs(repeated_claim[1], first_claim[1])
            live_custody, launch_owner = first_claim
            live_custody._claim_for_worker_launch(destination=launch_owner)
            launch_owner._claim_for_preparation()
            owner._acknowledge_launch_destination(launch_owner)
            with self.assertRaises(RuntimeError) as duplicate:
                owner._claim_for_execution()
            _assert_fixed_failure(self, duplicate.exception)
            launch, _session, memory = launch_owner._preparation_inputs()
            self.assertIsNone(memory)
            launch.computer._revoke_initial_challenge_preparation()
            live_custody._revoke_after_execution()

        local_cleanup_foreground = _open_sequential_agent_foreground_execution_owner()
        local_cleanup_foreground._close_before_response_construction_run()
        local_cleanup_foreground._close_before_response_construction_run()

        slot = _open_sequential_http_live_execution_slot()

        def presenter_factory(*_values: object) -> None:
            return None

        def ready(*_values: object) -> None:
            return None

        foreground = _open_sequential_agent_foreground_execution_owner(
            cancellation_slot=slot,
            approval_presenter_factory=presenter_factory,
            live_control_ready=ready,
        )
        self.assertIs(foreground._coordinator._live_control_slot, slot)
        self.assertIs(
            foreground._coordinator._http_hooks.approval_presenter_factory,
            presenter_factory,
        )
        self.assertIs(foreground._coordinator._http_hooks.live_control_ready, ready)
        for operation in (lambda: copy.copy(foreground), lambda: pickle.dumps(foreground)):
            with self.assertRaises(TypeError):
                operation()
        with ThreadPoolExecutor(max_workers=1) as executor:
            wrong_thread = executor.submit(_close_error, foreground).result()
        self.assertIs(type(wrong_thread), RuntimeError)
        foreground._close_before_run()
        with self.assertRaises(RuntimeError):
            foreground._close_before_run()
        with self.assertRaises(TypeError):
            _open_sequential_agent_foreground_execution_owner(
                approval_presenter_factory=presenter_factory,
            )

    def test_v1_initialization_result_cannot_enter_local_cli_v2_owner(self) -> None:
        v1 = SequentialAgentSessionInitializationResult(
            state="unavailable",
            reason="v1 control",
            custody=None,
            consumed_challenge=None,
        )
        with self.assertRaisesRegex(RuntimeError, "local\\.cli") as caught:
            _claim_initialized_local_cli_sequential_response_construction_production_execution(
                v1,  # type: ignore[arg-type]
                handoff=SequentialResponseConstructionSessionInitializationHandoff(),
                destination=(
                    _open_local_cli_sequential_response_construction_production_execution_owner()
                ),
            )
        _assert_fixed_failure(self, caught.exception)


class _EventReaderStub:
    def get_event(self, *_values: object) -> None:
        return None

    def list_events_by_type(self, *_values: object) -> tuple[()]:
        return ()


def _claim_error(owner: object) -> BaseException:
    try:
        owner._claim_for_execution()
    except BaseException as exc:
        return exc
    raise AssertionError("wrong-thread owner claim unexpectedly succeeded")


def _close_error(owner: object) -> BaseException:
    try:
        owner._close_before_run()
    except BaseException as exc:
        return exc
    raise AssertionError("wrong-thread foreground close unexpectedly succeeded")


def _assert_fixed_failure(case: unittest.TestCase, error: BaseException) -> None:
    case.assertIsNone(error.__cause__)
    case.assertIsNone(error.__context__)
    case.assertNotIn(_REQUEST_CANARY, str(error))
    case.assertNotIn(_TOKEN, str(error))
    traceback = error.__traceback__
    while traceback is not None:
        module = traceback.tb_frame.f_globals.get("__name__", "")
        if module.endswith("response_construction_production_execution") or module.endswith(
            "foreground_execution"
        ):
            values = tuple(traceback.tb_frame.f_locals.values())
            case.assertFalse(any(_contains_private_text(value) for value in values))
        traceback = traceback.tb_next


if __name__ == "__main__":
    unittest.main()
