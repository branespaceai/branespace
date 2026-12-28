"""Actual zero-Move application composition, native constraints and fresh reload."""

import os
import unittest
from collections.abc import Mapping
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from branespace.app.services.agents.runs.function_tools.execution.persistence import RunStorage
from branespace.app.services.agents.runs.sequential.preparation.session.lifecycle import (
    _create_zero_move_lifecycle_in_current_transaction,
)
from branespace.kernel.domain.agents.runs.agent_run_contracts import AgentRunInitiator
from branespace.kernel.domain.agents.sequential.admission.sequential_run_delegations import (
    SequentialRunDelegationState,
    SequentialRunDelegationTerminalReason,
    close_sequential_run_delegation,
    revoke_sequential_run_delegation,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_session_metadata import (
    sequential_agent_run_authority_scope,
)
from branespace.kernel.domain.extensions.runtime import RuntimeValidationError
from branespace.kernel.ports.agents.sequential_run_delegations import (
    SequentialRunDelegationCompareAndSetError,
)
from branespace.kernel.ports.substrate.transactions import TransactionScopeError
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
