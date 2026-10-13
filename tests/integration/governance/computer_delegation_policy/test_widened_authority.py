"""Configured authority survives persistence and admits every approved ordinal."""

import tempfile
import unittest
from contextlib import closing
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

from branespace.app.services.agents.runs.sequential.callbacks.computer.execution.contracts import (
    SequentialComputerCallbackUnavailable,
)
from branespace.app.services.agents.runs.sequential.callbacks.computer.execution.facts import (
    SequentialComputerMoveFacts,
)
from branespace.app.services.agents.runs.sequential.execution.coordinator.computer import (
    _compose_sequential_computer_callback,
)
from branespace.app.services.agents.runs.sequential.execution.lifecycle.lifecycle import (
    SequentialAgentMoveLifecycleOwner,
)
from branespace.data_layer.sqlite.agents.delegations.store import (
    SQLiteSequentialRunDelegationStore,
)
from branespace.data_layer.sqlite.database.manager import (
    connect_existing_database,
    database_path,
)
from branespace.data_layer.sqlite.extensions.runtime.store import SQLiteRuntimeStore
from branespace.data_layer.sqlite.governance.computer_delegation_policy import (
    read_computer_delegation_policy,
)
from branespace.data_layer.sqlite.substrate.branes.store import SQLiteBraneStore
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.substrate.relations.store import SQLiteRelationStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.agents.sequential.contracts.sequential_session_metadata import (
    validate_sequential_agent_run_job_metadata,
)
from branespace.kernel.domain.governance.computer_delegation_policy import MAX_EXACT_INTEGER
from branespace.kernel.domain.substrate.json_values import to_json_compatible
from branespace.kernel.services.branes.service import BraneRegistryService
from branespace.kernel.services.extensions.runtime.service import RuntimeService
from tests.support.agents.sequential.public_preparation import prepare_disabled_fixture
from tests.support.agents.sequential.runtime import sequential_runtime_fixture
from tests.support.substrate.home import sqlite_session


class WidenedComputerAuthorityTests(unittest.TestCase):
    def test_unrepresentable_deadline_rejects_preparation_without_new_authority(self):
        with (
            tempfile.TemporaryDirectory() as directory,
            sequential_runtime_fixture(
                Path(directory),
                handler_source="def handle(request, context):\n    return {'schema_version': 1, 'output': []}\n",
                computer_policy={
                    "maximum_computer_allowance": 42,
                    "maximum_delegation_lifetime_seconds": MAX_EXACT_INTEGER,
                },
            ) as arranged,
            closing(connect_existing_database(database_path(arranged.app_home))) as connection,
        ):
            tables = (
                "events",
                "jobs",
                "runs",
                "agent_run_sequential_delegations",
                "agent_run_sequential_supervised_challenges",
                "agent_run_sequential_computer_operations",
            )

            def counts():
                return tuple(
                    connection.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
                    for table in tables
                )

            before = counts()
            with patch.object(
                SequentialComputerMoveFacts,
                "execute_effect",
                side_effect=AssertionError("unexpected effect"),
            ):
                result = prepare_disabled_fixture(
                    arranged,
                    goal_text="Check representable deadline",
                    computer_allowance=42,
                    delegation_lifetime_seconds=MAX_EXACT_INTEGER,
                )
            self.assertIsNone(result.prepared)
            self.assertNotEqual(result.state.value, "prepared")
            self.assertEqual(counts(), before)
            self.assertFalse(arranged.model_call_log.exists())

    def test_all_42_approved_operations_persist_and_the_43rd_is_denied(self):
        with (
            tempfile.TemporaryDirectory() as directory,
            sequential_runtime_fixture(
                Path(directory),
                handler_source="def handle(request, context):\n    return {'schema_version': 1, 'output': []}\n",
                computer_allowance=42,
                delegation_lifetime_seconds=7200,
                computer_policy={
                    "maximum_computer_allowance": 42,
                    "maximum_delegation_lifetime_seconds": 7200,
                },
            ) as arranged,
            closing(connect_existing_database(database_path(arranged.app_home))) as connection,
        ):
            prepared = arranged.custody._claim_execution()
            claim = prepared.session
            metadata = validate_sequential_agent_run_job_metadata(claim.job.payload)
            runtime_store = SQLiteRuntimeStore(connection)
            events = SQLiteEventStore(connection)
            relations = SQLiteRelationStore(connection)
            transactions = SQLiteUnitOfWork(connection)
            delegations = SQLiteSequentialRunDelegationStore(connection, transactions=transactions)
            runtime = RuntimeService(
                runtime=runtime_store, events=events, transactions=transactions
            )
            branes = BraneRegistryService(
                branes=SQLiteBraneStore(connection),
                relations=relations,
                events=events,
                transactions=transactions,
            )
            predicate = claim.bind_move_session_predicate(
                currentness=prepared.currentness,
                storage=sqlite_session(connection, transactions),
            )
            lifecycle = SequentialAgentMoveLifecycleOwner(
                job=claim.job,
                run=claim.run,
                actor_id=metadata["agent_provider_plugin_id"],
                runtime_store=runtime_store,
                runtime=runtime,
                transactions=transactions,
                session=predicate,
            )
            with predicate._storage.read_snapshot():
                history = predicate._storage.history.current()
            computer = _compose_sequential_computer_callback(
                prepared=prepared,
                metadata=metadata,
                transactions=predicate._storage.transactions,
                delegations=predicate._storage.sequential_delegations,
                lifecycle=lifecycle,
                events=predicate._storage.events,
                relations=predicate._storage.relations,
                branes=branes,
                storage=predicate._storage,
                expected_history=history,
            )
            callback = computer.callback
            self.addCleanup(callback.freeze)
            sealed = claim.delegation.scope.payload
            self.assertEqual(sealed["allowance_total"], 42)
            self.assertEqual(
                (
                    datetime.fromisoformat(sealed["expires_at"])
                    - datetime.fromisoformat(sealed["consumed_at"])
                ).total_seconds(),
                7200,
            )
            self.assertEqual(
                read_computer_delegation_policy(connection).policy.maximum_computer_allowance, 42
            )
            request = {
                "schema_version": 1,
                "executable": "/bin/printf",
                "arguments": ["%s", "fixture"],
                "cwd": "/tmp",
            }
            calls = []
            execute = SequentialComputerMoveFacts.execute_effect

            def observed_fake_effect(facts, **values):
                self.assertTrue(facts.t1_confirmed)
                calls.append(True)
                # The fixture provider returns launch_failed without executing any command.
                return execute(facts, **values)

            with patch.object(SequentialComputerMoveFacts, "execute_effect", observed_fake_effect):
                for ordinal in range(1, 43):
                    with self.subTest(ordinal=ordinal):
                        result = callback.invoke(request)
                        delivered = to_json_compatible(result.materialize_for_callback_delivery())
                        self.assertEqual(delivered["allowance_ordinal"], ordinal)
                        self.assertEqual(delivered["allowance_remaining"], 42 - ordinal)
                        self.assertEqual(delivered["response"]["outcome"], "launch_failed")
                before_denial = tuple(events.list_events())
                with self.assertRaises(SequentialComputerCallbackUnavailable):
                    callback.invoke(request)
                self.assertEqual(tuple(events.list_events()), before_denial)
            self.assertEqual(len(calls), 42)
            current = delegations.get(claim.delegation.delegation_id)
            self.assertEqual(current.scope.payload, sealed)
            self.assertEqual(current.allowance_reserved, 42)
            self.assertEqual(current.next_allowance_ordinal, 43)
            self.assertEqual(current.state.value, "exhausted")
            rows = connection.execute(
                "SELECT operation_id, allowance_ordinal "
                "FROM agent_run_sequential_computer_operations ORDER BY allowance_ordinal"
            ).fetchall()
            self.assertEqual([row["allowance_ordinal"] for row in rows], list(range(1, 43)))
            for row in rows:
                self.assertEqual(
                    computer.operations.get_operation(row["operation_id"]).payload[
                        "allowance_ordinal"
                    ],
                    row["allowance_ordinal"],
                )
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM moves").fetchone()[0], 42)
            self.assertEqual(
                connection.execute(
                    "SELECT COUNT(*) FROM computer_execution_physical_resource_reservations"
                ).fetchone()[0],
                0,
            )
            self.assertEqual(connection.execute("PRAGMA foreign_key_check").fetchall(), [])
