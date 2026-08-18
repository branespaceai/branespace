from __future__ import annotations

import os
import tempfile
import threading
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from branespace.app.runtime.agent_run_worker import (
    AgentRunSequentialWorkerBootstrapSession,
    _open_agent_run_sequential_worker_response_construction_handoff,
)
from branespace.app.services.agent_runs.sequential import (
    response_construction_prepared_cleanup as prepared_cleanup,
)
from branespace.app.services.agent_runs.sequential import (
    response_construction_production_cleanup as production_cleanup,
)
from branespace.app.services.agent_runs.sequential.coordinator_preparation import (
    _PREPARATION_GUARD,
    _open_sequential_agent_run_execution_response_construction_handoff,
    _SequentialAgentRunExecutionCustody,
    _SequentialPreparedExecution,
)
from branespace.app.services.agent_runs.sequential.foreground_execution import (
    _open_sequential_agent_foreground_execution_owner,
)
from branespace.app.services.agent_runs.sequential.response_construction_local_cli_runtime_fence import (
    _open_local_cli_sequential_response_construction_runtime_fence,
)
from branespace.app.services.agent_runs.sequential.response_construction_production_cleanup import (
    _CLEANUP_GUARD,
    _open_sequential_response_construction_prepared_execution_owner,
    _SequentialResponseConstructionProductionCleanupCustody,
)
from branespace.app.services.agent_runs.sequential.response_construction_production_execution import (
    _claim_initialized_local_cli_sequential_response_construction_production_execution,
    _execute_local_cli_sequential_response_construction_production_owner,
    _open_local_cli_sequential_response_construction_production_execution_owner,
)
from branespace.data_layer.sqlite.database.manager import (
    connect_existing_database,
    database_path,
)
from branespace.data_layer.sqlite.events.store import SQLiteEventStore
from tests.integration.agents.runs import (
    test_sequential_response_construction_production_result as result_fixture,
)


class SequentialResponseConstructionProductionFenceAuthorityTests(unittest.TestCase):
    def test_fence_cannot_receive_receipt_before_exact_result_publication(self) -> None:
        with (
            tempfile.TemporaryDirectory() as temporary,
            result_fixture._arranged(
                Path(temporary),
                handler_source=result_fixture._FAILURE_SOURCE,
            ) as arranged,
        ):
            owner = _open_local_cli_sequential_response_construction_production_execution_owner()
            destination = owner._result_destination
            publisher, bootstrap_verifier = destination._result_retention_pair
            fence = _open_local_cli_sequential_response_construction_runtime_fence()
            binding = fence._bind(
                mounted_runtime=arranged.mounted,
                process_gates=arranged.base.computer_process_gates,
            )
            owner._bind_local_cli_runtime_fence(binding=binding)
            destination_binding = owner._runtime_fence_destination_binding()
            self.assertIsNone(destination._result_retention_pair[1])
            self.assertIsNot(destination_binding._retention_verifier, bootstrap_verifier)
            self.assertEqual(destination._state, "new")
            self.assertIsNone(destination._result)
            with self.assertRaises(RuntimeError):
                publisher._publish_result_retained(
                    destination_binding=destination_binding,
                )
            with self.assertRaises(RuntimeError):
                owner._claim_runtime_fence_result_retained_receipt()
            _, _, _, evidence = result_fixture._claim_fenced_evidence_parts(
                owner=owner,
                arranged=arranged,
            )
            with self.assertRaises((TypeError, RuntimeError)):
                fence._acknowledge_fenced_evidence(
                    binding=binding,
                    destination_binding=destination_binding,
                    evidence=evidence,
                    result_retained_receipt=object(),
                )
            self.assertFalse(fence._acknowledged)
            self.assertEqual(destination._state, "new")
            self.assertIsNone(destination._result)

    def test_deposited_terminal_result_resumes_without_reexecution(self) -> None:
        with (
            tempfile.TemporaryDirectory() as temporary,
            result_fixture._arranged(
                Path(temporary),
                handler_source=result_fixture._FAILURE_SOURCE,
            ) as arranged,
        ):
            owner = result_fixture._production_owner(
                result_fixture._initialized(arranged),
                arranged,
            )
            destination = owner._result_destination
            retained_results: list[object] = []
            deposit = type(destination)._deposit_result

            def deposit_then_interrupt(
                result_destination,
                *,
                source: object,
                result: object,
            ) -> None:
                deposit(result_destination, source=source, result=result)
                retained_results.append(result_destination._result)
                raise KeyboardInterrupt

            with (
                patch.object(
                    type(destination),
                    "_deposit_result",
                    new=deposit_then_interrupt,
                ),
                closing(
                    connect_existing_database(database_path(arranged.base.app_home))
                ) as connection,
                self.assertRaises(KeyboardInterrupt),
            ):
                _execute_local_cli_sequential_response_construction_production_owner(
                    owner=owner,
                    foreground=_open_sequential_agent_foreground_execution_owner(),
                    computer_process_gates=arranged.base.computer_process_gates,
                    event_reader=SQLiteEventStore(connection),
                )
            retained = destination._result
            self.assertEqual(destination._result_publication.phase, "deposited")
            self.assertIsNotNone(retained)
            self.assertEqual(retained_results, [retained])
            self.assertEqual(owner._terminal_publication_state(), "result_ready")
            self.assertEqual(owner._terminal_publication_state(), "result_ready")
            claim = type(destination)._claim_result

            def claim_then_interrupt(result_destination, *, source: object):
                claim(result_destination, source=source)
                raise KeyboardInterrupt from None

            with (
                patch.object(type(destination), "_claim_result", new=claim_then_interrupt),
                self.assertRaises(KeyboardInterrupt),
            ):
                owner._claim_terminal_result()
            result = owner._claim_terminal_result()
            self.assertIs(result, retained)
            result_fixture._acknowledge_fenced_result(
                owner=owner,
                result=result,
                arranged=arranged,
            )
            self.assertEqual(result.state, "acknowledged")

    def test_stale_or_unfenced_verifier_cannot_authorize_terminal_result(self) -> None:
        with (
            tempfile.TemporaryDirectory() as temporary,
            result_fixture._arranged(
                Path(temporary),
                handler_source=result_fixture._FAILURE_SOURCE,
            ) as arranged,
        ):
            initialized = result_fixture._initialized(arranged)
            owner = _open_local_cli_sequential_response_construction_production_execution_owner()
            destination = owner._result_destination
            bootstrap_verifier = destination._result_retention_pair[1]
            fence = _open_local_cli_sequential_response_construction_runtime_fence()
            binding = fence._bind(
                mounted_runtime=arranged.mounted,
                process_gates=arranged.base.computer_process_gates,
            )
            owner._bind_local_cli_runtime_fence(binding=binding)
            destination_binding = owner._runtime_fence_destination_binding()
            verifier = destination_binding._retention_verifier
            self.assertIsNone(destination._result_retention_pair[1])
            _claim_initialized_local_cli_sequential_response_construction_production_execution(
                initialized.status,
                handoff=initialized.handoff,
                destination=owner,
            )
            with closing(
                connect_existing_database(database_path(arranged.base.app_home))
            ) as connection:
                _execute_local_cli_sequential_response_construction_production_owner(
                    owner=owner,
                    foreground=_open_sequential_agent_foreground_execution_owner(),
                    computer_process_gates=arranged.base.computer_process_gates,
                    event_reader=SQLiteEventStore(connection),
                )
            result = owner._claim_terminal_result()
            receipt = owner._claim_runtime_fence_result_retained_receipt()
            destination_binding, binding, fence, evidence = (
                result_fixture._claim_fenced_evidence_parts(
                    owner=owner,
                    arranged=arranged,
                )
            )
            values = {
                "fence_owner": fence,
                "evidence": evidence,
                "receipt": receipt,
                "expected_retention_binding": destination_binding._retention_binding,
                "expected_destination_binding": destination_binding,
            }
            with self.assertRaises(RuntimeError):
                bootstrap_verifier._claim_result_retained(**values)
            with self.assertRaises((TypeError, RuntimeError)):
                verifier._claim_result_retained(**{**values, "evidence": object()})
            with self.assertRaises(RuntimeError):
                owner._acknowledge_terminal_result(result)
            neutral_state = verifier._state
            exact_neutral_scrub = type(neutral_state)._scrub_acknowledged
            exact_fence_scrub = type(fence)._scrub_acknowledged
            interruptions = {"neutral": False, "fence": False}

            def scrub_receipt_then_interrupt(state) -> None:
                if not interruptions["neutral"]:
                    interruptions["neutral"] = True
                    object.__setattr__(receipt, "_state", None)
                    raise KeyboardInterrupt
                exact_neutral_scrub(state)

            def lose_retry_material_then_interrupt(fence_owner) -> None:
                if not interruptions["fence"]:
                    interruptions["fence"] = True
                    fence_owner._ack_retention_material = None
                    raise KeyboardInterrupt
                exact_fence_scrub(fence_owner)

            arguments = {
                "binding": binding,
                "destination_binding": destination_binding,
                "evidence": evidence,
                "result_retained_receipt": receipt,
            }
            with (
                patch.object(
                    type(neutral_state),
                    "_scrub_acknowledged",
                    new=scrub_receipt_then_interrupt,
                ),
                patch.object(
                    type(fence),
                    "_scrub_acknowledged",
                    new=lose_retry_material_then_interrupt,
                ),
            ):
                for _phase in range(2):
                    with self.assertRaises(KeyboardInterrupt):
                        fence._acknowledge_fenced_evidence(**arguments)
                fence._acknowledge_fenced_evidence(**arguments)
            self.assertEqual(interruptions, {"neutral": True, "fence": True})
            self.assertIsNone(receipt._state)
            self.assertIsNone(receipt._retention_binding)
            self.assertIsNone(receipt._destination_binding)
            owner._acknowledge_terminal_result(result)
            owner._acknowledge_terminal_result(result)
            self.assertEqual(result.state, "acknowledged")
            self.assertIsNone(result.command_result)
            self.assertIsNone(result.operation)

    def test_prepared_cleanup_delegate_replays_install_claim_and_terminal_scrub(self) -> None:
        prepared, custody, owner, cleanup = _prepared_cleanup_fixture()
        install = prepared_cleanup._install_execution_cleanup_delegate

        def install_then_interrupt(*values: object, **named: object) -> None:
            install(*values, **named)
            raise KeyboardInterrupt

        with (
            patch.object(
                prepared_cleanup,
                "_install_execution_cleanup_delegate",
                side_effect=install_then_interrupt,
            ),
            patch.object(production_cleanup, "_cleanup_from_prepared", return_value=cleanup),
            self.assertRaises(KeyboardInterrupt),
        ):
            owner._settle_before_foreground_run()
        self.assertEqual(
            custody._response_construction_cleanup_delegate,
            (prepared, cleanup, "installed"),
        )
        self.assertIs(owner._settle_before_foreground_run(), cleanup)
        self.assertEqual(
            custody._response_construction_cleanup_delegate,
            (None, cleanup, "claimed"),
        )
        self.assertIs(
            prepared_cleanup._claim_execution_cleanup_delegate(custody, expected=cleanup),
            cleanup,
        )

        with cleanup._lock:
            cleanup._state = "settled"
        acknowledge = prepared_cleanup._acknowledge_execution_cleanup_delegate

        def acknowledge_then_interrupt(*values: object, **named: object) -> None:
            acknowledge(*values, **named)
            raise KeyboardInterrupt

        with (
            patch.object(
                prepared_cleanup,
                "_acknowledge_execution_cleanup_delegate",
                side_effect=acknowledge_then_interrupt,
            ),
            self.assertRaises(KeyboardInterrupt),
        ):
            owner._settle_after_foreground_run(
                execution=None,
                coordinator_failed=True,
            )
        self.assertEqual(owner._state, "settled")
        self.assertIs(owner._custody, custody)
        self.assertIs(owner._cleanup, cleanup)
        self.assertIsNone(
            owner._settle_after_foreground_run(
                execution=None,
                coordinator_failed=True,
            )
        )
        self.assertEqual(
            custody._response_construction_cleanup_delegate,
            (None, cleanup._transfer_seal, "acknowledged"),
        )
        self.assertIsNone(owner._custody)
        self.assertIsNone(owner._cleanup)

    def test_coordinator_handoff_replays_deposit_claim_and_ack_return_loss(self) -> None:
        destination = _open_sequential_agent_run_execution_response_construction_handoff()
        destination._bind()
        deposit = type(destination)._deposit_from_constructor

        def deposit_then_interrupt(handoff, custody) -> None:
            deposit(handoff, custody)
            raise KeyboardInterrupt

        with (
            patch.object(
                type(destination),
                "_deposit_from_constructor",
                new=deposit_then_interrupt,
            ),
            self.assertRaises(KeyboardInterrupt),
        ):
            _SequentialAgentRunExecutionCustody(
                prepared=object.__new__(_SequentialPreparedExecution),
                _guard=_PREPARATION_GUARD,
                _response_construction_destination=destination,
            )
        custody = destination._custody[0]
        self.assertTrue(destination._recover_publication())
        claim = type(destination)._claim

        def claim_then_interrupt(handoff):
            claim(handoff)
            raise KeyboardInterrupt from None

        with (
            patch.object(type(destination), "_claim", new=claim_then_interrupt),
            self.assertRaises(KeyboardInterrupt),
        ):
            destination._claim()
        self.assertIs(destination._claim(), custody)
        acknowledge = type(destination)._acknowledge

        def acknowledge_then_interrupt(handoff, exact_custody) -> None:
            acknowledge(handoff, exact_custody)
            raise KeyboardInterrupt

        with (
            patch.object(type(destination), "_acknowledge", new=acknowledge_then_interrupt),
            self.assertRaises(KeyboardInterrupt),
        ):
            destination._acknowledge(custody)
        destination._acknowledge(custody)
        self.assertEqual(
            destination._custody,
            (custody._response_construction_handoff_seal, "acknowledged"),
        )

    def test_worker_handoff_replays_deposit_claim_and_ack_return_loss(self) -> None:
        destination = _open_agent_run_sequential_worker_response_construction_handoff()
        destination._bind()
        session = object.__new__(AgentRunSequentialWorkerBootstrapSession)
        object.__setattr__(session, "_identity", object())
        deposit = type(destination)._deposit

        def deposit_then_interrupt(handoff, exact_session) -> None:
            deposit(handoff, exact_session)
            raise KeyboardInterrupt

        with (
            patch.object(type(destination), "_deposit", new=deposit_then_interrupt),
            self.assertRaises(KeyboardInterrupt),
        ):
            destination._deposit(session)
        self.assertTrue(destination._recover_publication(session))
        claim = type(destination)._claim

        def claim_then_interrupt(handoff):
            claim(handoff)
            raise KeyboardInterrupt from None

        with (
            patch.object(type(destination), "_claim", new=claim_then_interrupt),
            self.assertRaises(KeyboardInterrupt),
        ):
            destination._claim()
        self.assertIs(destination._claim(), session)
        acknowledge = type(destination)._acknowledge

        def acknowledge_then_interrupt(handoff, exact_session) -> None:
            acknowledge(handoff, exact_session)
            raise KeyboardInterrupt

        with (
            patch.object(type(destination), "_acknowledge", new=acknowledge_then_interrupt),
            self.assertRaises(KeyboardInterrupt),
        ):
            destination._acknowledge(session)
        destination._acknowledge(session)
        self.assertEqual(destination._session, (session._identity, "acknowledged"))

    @unittest.skipUnless(hasattr(os, "fork"), "fork is required")
    def test_selected_v2_journal_owners_reject_child_before_inherited_lock(self) -> None:
        owner = _open_local_cli_sequential_response_construction_production_execution_owner()
        foreground = _open_sequential_agent_foreground_execution_owner()
        coordinator = _open_sequential_agent_run_execution_response_construction_handoff()
        worker = _open_agent_run_sequential_worker_response_construction_handoff()
        _prepared, _custody, prepared_owner, _cleanup = _prepared_cleanup_fixture()
        destination = owner._result_destination
        coordinator_result = foreground._response_construction_coordinator_result_destination
        cases = (
            (owner._lock._lock, owner._terminal_result_source_journal),
            (
                destination._lock._lock,
                lambda: destination._operation_factory_seal(live=object()),
            ),
            (foreground._lock, foreground._close_before_response_construction_run),
            (coordinator_result._lock._lock, coordinator_result._claim),
            (coordinator._lock._lock, coordinator._bind),
            (worker._lock, worker._bind),
            (prepared_owner._lock._lock, prepared_owner._claim_for_foreground_run),
        )
        for raw_lock, operation in cases:
            with self.subTest(operation=operation):
                _assert_child_rejected_before_inherited_lock(
                    self,
                    raw_lock=raw_lock,
                    operation=operation,
                )


def _prepared_cleanup_fixture():
    prepared = object.__new__(_SequentialPreparedExecution)
    custody = _SequentialAgentRunExecutionCustody(
        prepared=prepared,
        _guard=_PREPARATION_GUARD,
    )
    owner = _open_sequential_response_construction_prepared_execution_owner(custody)
    worker = object.__new__(AgentRunSequentialWorkerBootstrapSession)
    cleanup = _SequentialResponseConstructionProductionCleanupCustody(
        _guard=_CLEANUP_GUARD,
        computer=None,
        worker=worker,
        memory_run=None,
        memory_runtime=None,
        memory_currentness=None,
        memory_generation_fence=None,
        memory_recall=None,
        memory_observe=None,
        computer_cleanup="revoke",
    )
    return prepared, custody, owner, cleanup


def _assert_child_rejected_before_inherited_lock(
    case: unittest.TestCase,
    *,
    raw_lock: object,
    operation: object,
) -> None:
    lock_held = threading.Event()
    release_lock = threading.Event()

    def hold_lock() -> None:
        with raw_lock:
            lock_held.set()
            release_lock.wait(5)

    thread = threading.Thread(target=hold_lock, daemon=True)
    thread.start()
    case.assertTrue(lock_held.wait(2))
    read_fd, write_fd = os.pipe()
    child = os.fork()
    if child == 0:
        os.close(read_fd)
        try:
            operation()
        except RuntimeError:
            os.write(write_fd, b"rejected")
        except BaseException:
            os.write(write_fd, b"wrong")
        else:
            os.write(write_fd, b"accepted")
        os.close(write_fd)
        os._exit(0)
    os.close(write_fd)
    try:
        _, status = os.waitpid(child, 0)
        outcome = os.read(read_fd, 16)
    finally:
        os.close(read_fd)
        release_lock.set()
        thread.join(2)
    case.assertEqual(status, 0)
    case.assertEqual(outcome, b"rejected")


if __name__ == "__main__":
    unittest.main()
