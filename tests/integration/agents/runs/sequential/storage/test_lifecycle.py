"""Actual zero-Move application composition, native constraints and fresh reload."""

import os
import sqlite3
import unittest
from collections.abc import Mapping
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from psycopg.errors import RaiseException

from branespace.app.services.agents.runs.function_tools.execution.persistence import RunStorage
from branespace.app.services.agents.runs.sequential.preparation.session.lifecycle import (
    _create_zero_move_lifecycle_in_current_transaction,
)
from branespace.kernel.domain.agents.runs.agent_run_contracts import AgentRunInitiator
from branespace.kernel.domain.agents.sequential.admission.sequential_run_delegations import (
    SequentialRunDelegationState,
    SequentialRunDelegationTerminalReason,
    clear_sequential_run_delegation_active_operation,
    close_sequential_run_delegation,
    reserve_sequential_run_delegation_operation,
    revoke_sequential_run_delegation,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_session_metadata import (
    SequentialAgentRunBinding,
    sequential_agent_run_authority_scope,
)
from branespace.kernel.domain.extensions.runtime import MoveState, RuntimeValidationError
from branespace.kernel.ports.agents.sequential_run_delegations import (
    SequentialRunDelegationCompareAndSetError,
    SequentialRunDelegationPersistenceError,
)
from branespace.kernel.ports.substrate.transactions import TransactionScopeError
from branespace.kernel.services.extensions.runtime.service import RuntimeService
from tests.contract.tools.agent.test_worker_session_v2 import function_session_binding
from tests.integration.agents.runs.sequential.execution import (
    test_session_initialization as fixture,
)
from tests.integration.substrate.persistence import test_conversation_storage as native
from tests.integration.substrate.restore.mysql.fixture import MySQLRestoreFixture
from tests.integration.substrate.restore.oracle.fixture import OracleRestoreFixture
from tests.integration.substrate.restore.sqlserver.fixture import SQLServerRestoreFixture


class SelectedLifecycleContract:
    def initialize(self, session, scope, binding=None):
        binding = binding or fixture._binding()
        initiator = AgentRunInitiator.for_local_operator(command_origin="local.cli")
        return _create_zero_move_lifecycle_in_current_transaction(
            storage=session,
            scope=scope,
            initiator=initiator,
            binding=binding,
            authority_scope=sequential_agent_run_authority_scope(
                initiator=initiator, binding=binding, plan_commitment=fixture._PLAN_COMMITMENT
            ),
            seed=fixture._scope_seed(binding),
            job_id=str(uuid4()),
            run_id=str(uuid4()),
            delegation_id=str(uuid4()),
        )

    def create(self, binding=None):
        with self.provider.session() as session, session.transaction() as scope:
            return self.initialize(session, scope, binding)

    def test_zero_move_and_function_tool_profile_reload_exact_lifecycle(self):
        binding = SequentialAgentRunBinding(function_session_binding())
        job, run, delegation = self.create(binding)
        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            self.assertEqual(reader.runtime.get_job(job.id), job)
            self.assertEqual(reader.runtime.get_run(run.id), run)
            self.assertEqual(
                reader.sequential_delegations.get(delegation.delegation_id), delegation
            )
            self.assertEqual(reader.sequential_delegations.get_move_prefix(run.id).move_count, 0)
            self.assertEqual(reader.runtime.list_moves_for_run(run.id), ())
            events = reader.events.list_events_by_type(
                event_types=(
                    "kernel.job.created",
                    "kernel.job.state_changed",
                    "kernel.run.created",
                    "kernel.run.state_changed",
                )
            )
        self.assertEqual(
            [item.event_type for item in events],
            [
                "kernel.job.created",
                "kernel.job.state_changed",
                "kernel.run.created",
                "kernel.run.state_changed",
            ],
        )
        self.assertEqual(
            events[0].payload["payload"]["delegation_scope_digest"], delegation.scope.digest
        )

    def test_owned_phase_commits_canonical_lifecycle_and_rolls_back_a_failed_creation(self):
        with self.provider.session(readonly=True) as reader, reader.read_snapshot():
            history = reader.history.current()
        from tests.integration.extensions.authorization.costs.portable_driver_calls import (
            PortableDriverCalls,
        )

        meter = PortableDriverCalls(root=Path(__file__).resolve().parents[6])
        with closing(RunStorage(self.provider, history)) as owner:
            with (
                self.assertRaisesRegex(LookupError, "creation interrupted"),
                owner.write("fixture.interrupted_initialize") as phase,
            ):
                self.initialize(phase.session, phase.scope)
                raise LookupError("creation interrupted")
            with (
                owner.write("fixture.initialize") as phase,
                meter.enabled(),
                meter.measure("initialize"),
            ):
                job, run, delegation = self.initialize(phase.session, phase.scope)
            with owner.read("fixture.readback") as phase:
                self.assertEqual(phase.session.runtime.list_jobs(), (job,))
                self.assertEqual(phase.session.runtime.get_run(run.id), run)
                self.assertEqual(
                    phase.session.sequential_delegations.get(delegation.delegation_id),
                    delegation,
                )
                self.assertEqual(
                    len(
                        phase.session.events.list_events_by_type(
                            event_types=("kernel.run.created",),
                        )
                    ),
                    1,
                )

        calls = [
            call
            for call in meter.calls
            if call["method"] == "execute"
            and not call["driver_internal"]
            and any(site.endswith(":initialize_sequential_parents") for site in call["sites"])
        ]
        # Two set mutations and their exact native readbacks. Nested savepoint
        # controls are separate, and remain in the end-to-end performance timer.
        issued = [
            call
            for call in calls
            if any(
                site.endswith((":allocate", ":advance", ":read_receipt")) for site in call["sites"]
            )
        ]
        self.assertEqual(len(issued), 4)
        self.assertTrue(meter.report()["valid"])

    def test_delegation_input_callback_cannot_smuggle_a_write_into_the_command(self):
        with self.provider.session(readonly=True) as reader, reader.read_snapshot():
            history = reader.history.current()
        callbacks = []
        with closing(RunStorage(self.provider, history)) as owner:
            with self.assertRaises(TransactionScopeError), owner.write("fixture.input") as phase:
                store = phase.session.sequential_delegations
                create = store.create

                class CallbackMapping(Mapping):
                    def __init__(self, values):
                        self.values = values

                    def __iter__(self):
                        if not callbacks:
                            callbacks.append(True)
                            phase.session.events.append(
                                event_type="fixture.unowned.input",
                                actor_id="fixture",
                                source="fixture",
                                payload={},
                            )
                        return iter(self.values)

                    def __len__(self):
                        return len(self.values)

                    def __getitem__(self, key):
                        return self.values[key]

                def callback_input(*, scope, delegation):
                    object.__setattr__(
                        delegation.scope,
                        "payload",
                        CallbackMapping(delegation.scope.payload),
                    )
                    return create(scope=scope, delegation=delegation)

                with patch.object(store, "create", side_effect=callback_input):
                    self.initialize(phase.session, phase.scope)
            self.assertEqual(callbacks, [True])
            with owner.read("fixture.readback") as phase:
                self.assertEqual(phase.session.runtime.list_jobs(), ())
                self.assertEqual(
                    phase.session.events.list_events_by_type(
                        event_types=("fixture.unowned.input", "kernel.run.created"),
                    ),
                    (),
                )

    def test_delegation_write_failure_rolls_back_whole_application_lifecycle(self):
        with (
            self.provider.session() as session,
            patch.object(
                session.sequential_delegations, "create", side_effect=LookupError("fault")
            ),
            self.assertRaises(LookupError),
            session.transaction() as scope,
        ):
            self.initialize(session, scope)
        with self.reopen().session(readonly=True) as reader:
            self.assertEqual(reader.runtime.list_jobs(), ())
            self.assertEqual(
                reader.events.list_events_by_type(event_types=("kernel.job.created",)), ()
            )
        self.create()

    def test_foreign_scope_and_participant_cannot_create_lifecycle(self):
        with self.provider.session() as first, self.provider.session() as second:
            with first.transaction() as scope:
                with self.assertRaises(TransactionScopeError):
                    self.initialize(second, scope)
                original = first.sequential_delegations
                first.sequential_delegations = second.sequential_delegations
                with self.assertRaises(TransactionScopeError):
                    self.initialize(first, scope)
                first.sequential_delegations = original
            with self.assertRaises(TransactionScopeError):
                self.initialize(first, scope)
        with self.provider.session(readonly=True) as reader:
            self.assertEqual(reader.runtime.list_jobs(), ())

    def test_foreign_read_participant_cannot_enter_snapshot(self):
        with self.provider.session() as first, self.provider.session() as second:
            first.sequential_delegations = second.sequential_delegations
            with self.assertRaises(TransactionScopeError), first.read_snapshot():
                self.fail("foreign read custody")

    def test_factory_cannot_escape_its_exact_writer_or_reuse_job_identity(self):
        with self.provider.session() as session:
            with session.transaction() as scope:
                runtime = session.sequential_initialization_commands(
                    scope=scope, job_id=str(uuid4()), run_id=str(uuid4())
                )
                job = runtime.create_job_in_current_transaction(
                    scope=scope,
                    job_type="fixture",
                    payload={},
                    actor_id="fixture.operator",
                )
                with self.assertRaises(RuntimeValidationError):
                    runtime.create_job_in_current_transaction(
                        scope=scope,
                        job_type="fixture",
                        payload={},
                        actor_id="fixture.operator",
                    )
            with session.transaction(), self.assertRaises(TransactionScopeError):
                runtime.create_run_in_current_transaction(
                    scope=scope,
                    job_id=job.id,
                    actor_id="fixture.operator",
                )

    def test_concurrent_revocation_has_one_winner_and_no_silent_retry(self):
        _, _, delegation = self.create()
        revoked = revoke_sequential_run_delegation(
            delegation, transitioned_at="2026-08-01T12:00:03Z"
        )

        def compete(_):
            with self.provider.session() as session, session.transaction() as scope:
                try:
                    session.sequential_delegations.compare_and_set(
                        scope=scope,
                        expected_revision=1,
                        expected_state=SequentialRunDelegationState.ACTIVE,
                        replacement=revoked,
                    )
                    return True
                except SequentialRunDelegationCompareAndSetError:
                    return False

        with ThreadPoolExecutor(max_workers=2) as workers:
            self.assertEqual(sorted(workers.map(compete, range(2))), [False, True])
        closed = close_sequential_run_delegation(
            revoked,
            transitioned_at="2026-08-01T12:00:04Z",
            terminal_reason=SequentialRunDelegationTerminalReason.RUN_CANCELLED,
        )
        with self.provider.session() as session, session.transaction() as scope:
            self.assertEqual(
                session.sequential_delegations.compare_and_set(
                    scope=scope,
                    expected_revision=2,
                    expected_state=SequentialRunDelegationState.REVOKED,
                    replacement=closed,
                ),
                closed,
            )
        with self.reopen().session(readonly=True) as reader:
            self.assertEqual(reader.sequential_delegations.get(delegation.delegation_id), closed)

    def test_real_runtime_moves_enforce_one_active_tail_and_completed_prefix(self):
        _, run, _ = self.create()
        with self.provider.session() as session:
            runtime = RuntimeService(
                runtime=session.runtime, events=session.events, transactions=session.transactions
            )
            first = runtime.create_move(
                run_id=run.id, move_type="model", payload={}, actor_id="fixture"
            )
            runtime.transition_move(move_id=first.id, state=MoveState.RUNNING, actor_id="fixture")
            with self.assertRaises(
                (sqlite3.IntegrityError, RaiseException, RuntimeValidationError)
            ):
                runtime.create_move(
                    run_id=run.id, move_type="model", payload={}, actor_id="fixture"
                )
            runtime.transition_move(move_id=first.id, state=MoveState.COMPLETED, actor_id="fixture")
            second = runtime.create_move(
                run_id=run.id, move_type="model", payload={}, actor_id="fixture"
            )
            prefix = session.sequential_delegations.get_move_prefix(run.id)
            self.assertEqual(
                (prefix.move_count, prefix.last_move_id, prefix.last_move_state),
                (2, second.id, MoveState.PENDING),
            )
        with self.reopen().session(readonly=True) as reader:
            self.assertEqual(len(reader.runtime.list_moves_for_run(run.id)), 2)

    def test_native_move_identity_change_and_deletion_reject(self):
        _, run, _ = self.create()
        with self.provider.session() as session:
            runtime = RuntimeService(
                runtime=session.runtime, events=session.events, transactions=session.transactions
            )
            move = runtime.create_move(
                run_id=run.id, move_type="model", payload={}, actor_id="fixture"
            )
            for sql in (
                "DELETE FROM moves WHERE id = ?",
                "UPDATE moves SET move_type = 'other' WHERE id = ?",
                "UPDATE moves SET state = 'completed' WHERE id = ?",
            ):
                if self.engine == "postgresql":
                    sql = sql.replace("?", "%s")
                with (
                    self.subTest(sql=sql),
                    self.assertRaises(
                        (sqlite3.IntegrityError, RaiseException, RuntimeValidationError)
                    ),
                    session.transaction(),
                ):
                    session._connection.execute(sql, (move.id,))
        with self.reopen().session(readonly=True) as reader:
            self.assertEqual(reader.runtime.get_move(move.id), move)

    def test_native_delegation_delete_scope_change_and_revision_jump_reject(self):
        _, _, delegation = self.create()
        with self.provider.session() as session:
            for sql in (
                "DELETE FROM agent_run_sequential_delegations WHERE delegation_id = ?",
                "UPDATE agent_run_sequential_delegations SET delegation_scope_digest = 'sha256:' || ? "
                "WHERE delegation_id = ?",
                "UPDATE agent_run_sequential_delegations SET revision = 3 WHERE delegation_id = ?",
            ):
                if self.engine == "postgresql":
                    sql = sql.replace("?", "%s")
                args = (
                    ("f" * 64, delegation.delegation_id)
                    if "digest" in sql
                    else (delegation.delegation_id,)
                )
                with (
                    self.subTest(sql=sql),
                    self.assertRaises(
                        (sqlite3.IntegrityError, RaiseException, RuntimeValidationError)
                    ),
                    session.transaction(),
                ):
                    session._connection.execute(sql, args)
        with self.reopen().session(readonly=True) as reader:
            self.assertEqual(
                reader.sequential_delegations.get(delegation.delegation_id), delegation
            )

    def test_reserved_allowance_survives_settlement_and_cannot_be_refunded(self):
        _, _, initial = self.create()
        operation = str(uuid4())
        reserved = reserve_sequential_run_delegation_operation(
            initial,
            expected_revision=1,
            operation_id=operation,
            transitioned_at="2026-08-01T12:00:03Z",
        )
        cleared = clear_sequential_run_delegation_active_operation(
            reserved,
            expected_revision=2,
            operation_id=operation,
            transitioned_at="2026-08-01T12:00:04Z",
        )
        for previous, current in ((initial, reserved), (reserved, cleared)):
            with self.provider.session() as session, session.transaction() as scope:
                self.assertEqual(
                    session.sequential_delegations.compare_and_set(
                        scope=scope,
                        expected_revision=previous.revision,
                        expected_state=previous.state,
                        replacement=current,
                    ),
                    current,
                )
        refund = replace(cleared, revision=4, allowance_reserved=0, next_allowance_ordinal=1)
        with (
            self.provider.session() as session,
            self.assertRaises(SequentialRunDelegationPersistenceError),
            session.transaction() as scope,
        ):
            session.sequential_delegations.compare_and_set(
                scope=scope,
                expected_revision=3,
                expected_state=cleared.state,
                replacement=refund,
            )
        with self.reopen().session(readonly=True) as reader:
            self.assertEqual(reader.sequential_delegations.get(initial.delegation_id), cleared)


class SQLiteSelectedLifecycleTests(SelectedLifecycleContract, unittest.TestCase):
    engine = "sqlite"
    setUp = native.SQLiteConversationStorageTests.setUp
    reopen = native.SQLiteConversationStorageTests.reopen


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"), "disposable PostgreSQL required"
)
class PostgreSQLSelectedLifecycleTests(SelectedLifecycleContract, unittest.TestCase):
    engine = "postgresql"
    setUp = native.PostgreSQLConversationStorageTests.setUp
    reopen = native.PostgreSQLConversationStorageTests.reopen


class _OwnedLifecycleNativeContract:
    initialize = SelectedLifecycleContract.initialize

    def test_owned_phase_commits_canonical_lifecycle_and_rolls_back_a_failed_creation(self):
        SelectedLifecycleContract.test_owned_phase_commits_canonical_lifecycle_and_rolls_back_a_failed_creation(
            self
        )

    test_factory_cannot_escape_its_exact_writer_or_reuse_job_identity = (
        SelectedLifecycleContract.test_factory_cannot_escape_its_exact_writer_or_reuse_job_identity
    )

    def test_delegation_input_callback_cannot_smuggle_a_write_into_the_command(self):
        SelectedLifecycleContract.test_delegation_input_callback_cannot_smuggle_a_write_into_the_command(
            self
        )

    def setUp(self):
        fixture = self.fixture_type()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        self.provider = fixture.provider()


class MySQLOwnedLifecycleTests(_OwnedLifecycleNativeContract, MySQLRestoreFixture):
    fixture_type = MySQLRestoreFixture


class OracleOwnedLifecycleTests(_OwnedLifecycleNativeContract, OracleRestoreFixture):
    fixture_type = OracleRestoreFixture


class SQLServerOwnedLifecycleTests(_OwnedLifecycleNativeContract, SQLServerRestoreFixture):
    fixture_type = SQLServerRestoreFixture
