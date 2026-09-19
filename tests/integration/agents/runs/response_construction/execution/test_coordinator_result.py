from __future__ import annotations

import tempfile
import unittest
from contextlib import closing, suppress
from pathlib import Path
from unittest.mock import patch

from branespace.app.services.agents.runs.sequential.construction.local_cli.publication.foreground_handoff import (
    _acknowledge_foreground_response_construction_cleanup,
    _mint_foreground_run_journal,
    _reconcile_foreground_response_construction_cleanup,
)
from branespace.app.services.agents.runs.sequential.construction.local_cli.runtime import (
    result as local_production_result,
)
from branespace.app.services.agents.runs.sequential.construction.operation.operation import (
    _PreparedSequentialResponseConstructionOperation,
)
from branespace.app.services.agents.runs.sequential.construction.production import (
    execution as production,
)
from branespace.app.services.agents.runs.sequential.construction.production.cleanup import (
    _SequentialResponseConstructionPreparedExecutionOwner,
)
from branespace.app.services.agents.runs.sequential.construction.production.coordinator_result_handoff import (
    _open_sequential_response_construction_coordinator_result_handoff,
    _SequentialResponseConstructionCoordinatorResultHandoff,
)
from branespace.app.services.agents.runs.sequential.construction.production.execution import (
    _execute_local_cli_sequential_response_construction_production_owner,
    _open_local_cli_sequential_response_construction_production_execution_owner,
)
from branespace.app.services.agents.runs.sequential.execution.coordinator.coordinator import (
    SequentialAgentRunCoordinator,
)
from branespace.app.services.agents.runs.sequential.execution.coordinator.preparation import (
    _SequentialAgentRunExecutionCustody,
)
from branespace.app.services.agents.runs.sequential.execution.coordinator.results import (
    SequentialAgentRunExecutionResult,
)
from branespace.app.services.agents.runs.sequential.execution.foreground.execution import (
    _open_sequential_agent_foreground_execution_owner,
)
from branespace.data_layer.sqlite.database.manager import (
    connect_existing_database,
    database_path,
)
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from tests.integration.agents.runs.response_construction.execution.test_production_result import (
    _SUCCESS_SOURCE,
    _acknowledge_fenced_result,
    _arranged,
    _initialized,
    _production_owner,
)


class SequentialResponseConstructionCoordinatorResultTests(unittest.TestCase):
    def test_exact_coordinator_result_replays_every_return_boundary_without_rerun(self) -> None:
        with (
            tempfile.TemporaryDirectory() as temporary,
            _arranged(Path(temporary), handler_source=_SUCCESS_SOURCE) as arranged,
        ):
            owner = _production_owner(_initialized(arranged), arranged)
            foreground = _open_sequential_agent_foreground_execution_owner()
            result_type = local_production_result._LocalCliSequentialResponseConstructionProductionResultHandoff
            coordinator_type = _SequentialResponseConstructionCoordinatorResultHandoff
            exact_run = SequentialAgentRunCoordinator._run_for_response_construction
            exact_deposit = coordinator_type._deposit_from_constructor
            exact_publish = coordinator_type._publish
            exact_claim = coordinator_type._claim
            exact_ack = coordinator_type._acknowledge
            exact_ack_none = coordinator_type._acknowledge_no_result
            result_deposit = result_type._deposit_foreground_outcome
            result_publish = result_type._publish_foreground_outcome
            result_claim = result_type._claim_foreground_outcome
            calls = {
                name: 0
                for name in (
                    "run",
                    "deposit",
                    "publish",
                    "claim",
                    "ack",
                    "result_deposit",
                    "result_publish",
                    "result_claim",
                )
            }
            claims: list[object] = []
            sources: list[object] = []

            def run_then_interrupt(coordinator, custody, *, destination) -> None:
                exact_run(coordinator, custody, destination=destination)
                calls["run"] += 1
                sources.append(destination)
                raise KeyboardInterrupt

            def deposit_then_interrupt(destination, result) -> None:
                exact_deposit(destination, result)
                calls["deposit"] += 1
                raise KeyboardInterrupt

            def publish_then_interrupt(destination) -> None:
                exact_publish(destination)
                calls["publish"] += 1
                if calls["publish"] == 1:
                    raise KeyboardInterrupt

            def claim_then_interrupt(destination):
                claim = exact_claim(destination)
                claims.append(claim)
                calls["claim"] += 1
                if calls["claim"] == 1:
                    raise KeyboardInterrupt
                return claim

            def ack_then_interrupt(handoff, claim, **values) -> None:
                exact_ack(handoff, claim, **values)
                calls["ack"] += 1
                if calls["ack"] == 1:
                    raise KeyboardInterrupt

            def ack_none(handoff, **values) -> None:
                exact_ack_none(handoff, **values)

            def result_deposit_then_interrupt(destination, **values) -> None:
                result_deposit(destination, **values)
                calls["result_deposit"] += 1
                if calls["result_deposit"] == 1:
                    raise KeyboardInterrupt

            def result_publish_then_interrupt(destination, *, foreground) -> None:
                result_publish(destination, foreground=foreground)
                calls["result_publish"] += 1
                if calls["result_publish"] == 1:
                    raise KeyboardInterrupt

            def result_claim_then_interrupt(destination, *, source):
                execution = result_claim(destination, source=source)
                calls["result_claim"] += 1
                if calls["result_claim"] == 1:
                    raise KeyboardInterrupt
                return execution

            with (
                patch.object(
                    SequentialAgentRunCoordinator,
                    "_run_for_response_construction",
                    new=run_then_interrupt,
                ),
                patch.object(
                    coordinator_type, "_deposit_from_constructor", new=deposit_then_interrupt
                ),
                patch.object(coordinator_type, "_publish", new=publish_then_interrupt),
                patch.object(coordinator_type, "_claim", new=claim_then_interrupt),
                patch.object(coordinator_type, "_acknowledge", new=ack_then_interrupt),
                patch.object(coordinator_type, "_acknowledge_no_result", new=ack_none),
                patch.object(
                    result_type, "_deposit_foreground_outcome", new=result_deposit_then_interrupt
                ),
                patch.object(
                    result_type, "_publish_foreground_outcome", new=result_publish_then_interrupt
                ),
                patch.object(
                    result_type, "_claim_foreground_outcome", new=result_claim_then_interrupt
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
                    foreground=foreground,
                    computer_process_gates=arranged.base.computer_process_gates,
                    event_reader=SQLiteEventStore(connection),
                )

            self.assertEqual(
                calls,
                {
                    "run": 1,
                    "deposit": 1,
                    "publish": 3,
                    "claim": 2,
                    "ack": 3,
                    "result_deposit": 3,
                    "result_publish": 2,
                    "result_claim": 2,
                },
            )
            self.assertIs(claims[0], claims[1])
            source = sources[0]
            self.assertIsNone(source._binding)
            self.assertEqual(source._publication[1], "acknowledged")
            foreign = _open_sequential_response_construction_coordinator_result_handoff()
            with self.assertRaises(RuntimeError):
                foreign._acknowledge(claims[0], destination=foreground)
            self.assertEqual(operation_adapter.call_count, 1)
            result = owner._claim_terminal_result()
            self.assertEqual(result.state, "construction_ready")
            self.assertIs(type(result.operation), _PreparedSequentialResponseConstructionOperation)
            with suppress(BaseException):
                result.operation._source.adapter.revoke()
            _acknowledge_fenced_result(owner=owner, result=result, arranged=arranged)

    def test_acknowledged_cleanup_replays_started_without_rebinding(self) -> None:
        foreground = _open_sequential_agent_foreground_execution_owner()
        source = _open_local_cli_sequential_response_construction_production_execution_owner()
        destination = source._result_destination
        custody = object.__new__(_SequentialAgentRunExecutionCustody)
        prepared_owner = object.__new__(_SequentialResponseConstructionPreparedExecutionOwner)
        coordinator_destination = foreground._response_construction_coordinator_result_destination
        coordinator_destination._bind(
            source=foreground,
            coordinator=foreground._coordinator,
            custody=custody,
        )
        foreground._response_construction_run_journal = _mint_foreground_run_journal(
            coordinator_claim=None,
            coordinator_destination=coordinator_destination,
            custody=custody,
            destination=destination,
            execution=None,
            phase="started",
        )
        foreground._response_construction_started = False

        def require_destination(*_values, **_named) -> None:
            return None

        def interrupt_before_completion(*_values, **_named) -> None:
            self.assertTrue(foreground._response_construction_started)
            raise KeyboardInterrupt

        with (
            patch.object(
                _SequentialResponseConstructionPreparedExecutionOwner,
                "_claim_for_foreground_run",
                return_value=custody,
            ),
            patch.object(
                type(destination), "_require_foreground_destination", new=require_destination
            ),
            patch(
                "branespace.app.services.agents.runs.sequential.construction.local_cli.publication.foreground_handoff._complete_foreground_coordinator_publication",
                new=interrupt_before_completion,
            ),
            self.assertRaises(KeyboardInterrupt),
        ):
            _reconcile_foreground_response_construction_cleanup(
                foreground,
                prepared_owner=prepared_owner,
                destination=destination,
                source=source,
            )
        self.assertTrue(foreground._response_construction_started)
        self.assertEqual(foreground._response_construction_run_journal.phase, "started")

        with (
            patch.object(
                _SequentialResponseConstructionPreparedExecutionOwner,
                "_claim_for_foreground_run",
                return_value=custody,
            ),
            patch.object(
                type(destination), "_require_foreground_destination", new=require_destination
            ),
        ):
            state, execution = _reconcile_foreground_response_construction_cleanup(
                foreground,
                prepared_owner=prepared_owner,
                destination=destination,
                source=source,
            )
        self.assertEqual(state, "started")
        self.assertIsNone(execution)
        self.assertTrue(foreground._response_construction_started)

        exact_ack = _acknowledge_foreground_response_construction_cleanup

        def ack_then_interrupt(*values, **named) -> None:
            exact_ack(*values, **named)
            raise KeyboardInterrupt

        with (
            patch.object(
                type(destination), "_require_foreground_destination", new=require_destination
            ),
            self.assertRaises(KeyboardInterrupt),
        ):
            ack_then_interrupt(foreground, destination=destination)
        with patch.object(
            type(destination),
            "_require_foreground_destination",
            new=require_destination,
        ):
            state, execution = _reconcile_foreground_response_construction_cleanup(
                foreground,
                prepared_owner=prepared_owner,
                destination=destination,
                source=object(),
            )
        self.assertEqual(state, "started")
        self.assertIsNone(execution)
        self.assertTrue(foreground._response_construction_started)
        self.assertEqual(foreground._response_construction_settlement_kind, "cleanup")

    def test_pending_coordinator_result_deposit_remains_started_until_recovered(self) -> None:
        foreground = _open_sequential_agent_foreground_execution_owner()
        source = _open_local_cli_sequential_response_construction_production_execution_owner()
        destination = source._result_destination
        custody = object.__new__(_SequentialAgentRunExecutionCustody)
        prepared_owner = object.__new__(_SequentialResponseConstructionPreparedExecutionOwner)
        coordinator_destination = foreground._response_construction_coordinator_result_destination
        coordinator_destination._bind(
            source=foreground,
            coordinator=foreground._coordinator,
            custody=custody,
        )
        result = object.__new__(SequentialAgentRunExecutionResult)
        coordinator_destination._deposit_from_constructor(result)
        foreground._response_construction_run_journal = _mint_foreground_run_journal(
            coordinator_claim=None,
            coordinator_destination=coordinator_destination,
            custody=custody,
            destination=destination,
            execution=None,
            phase="started",
        )
        exact_recover = type(coordinator_destination)._recover_publication
        recover_calls = 0

        def recover_after_pending(handoff) -> bool:
            nonlocal recover_calls
            recover_calls += 1
            if recover_calls == 1:
                return False
            return exact_recover(handoff)

        def require_destination(*_values, **_named) -> None:
            return None

        with (
            patch.object(
                _SequentialResponseConstructionPreparedExecutionOwner,
                "_claim_for_foreground_run",
                return_value=custody,
            ),
            patch.object(
                type(destination), "_require_foreground_destination", new=require_destination
            ),
            patch.object(
                type(coordinator_destination),
                "_recover_publication",
                new=recover_after_pending,
            ),
            self.assertRaises(RuntimeError),
        ):
            _reconcile_foreground_response_construction_cleanup(
                foreground,
                prepared_owner=prepared_owner,
                destination=destination,
                source=source,
            )
        self.assertTrue(foreground._response_construction_started)
        self.assertEqual(foreground._response_construction_run_journal.phase, "started")
        self.assertEqual(coordinator_destination._publication[1], "deposited")
        self.assertIs(coordinator_destination._publication[0].result, result)

        with (
            patch.object(
                _SequentialResponseConstructionPreparedExecutionOwner,
                "_claim_for_foreground_run",
                return_value=custody,
            ),
            patch.object(
                type(destination), "_require_foreground_destination", new=require_destination
            ),
            patch.object(
                type(coordinator_destination),
                "_recover_publication",
                new=recover_after_pending,
            ),
        ):
            state, execution = _reconcile_foreground_response_construction_cleanup(
                foreground,
                prepared_owner=prepared_owner,
                destination=destination,
                source=source,
            )
        self.assertEqual(state, "started")
        self.assertIsNone(execution)
        journal = foreground._response_construction_run_journal
        self.assertEqual(journal.phase, "executed")
        self.assertIs(journal.execution, result)
        self.assertIsNotNone(journal.coordinator_claim)
        self.assertEqual(coordinator_destination._publication[1], "acknowledged")
        self.assertEqual(recover_calls, 2)


if __name__ == "__main__":
    unittest.main()
