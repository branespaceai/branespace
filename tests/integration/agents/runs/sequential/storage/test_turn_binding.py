"""Real selected consumption/turn binding and fresh strict application readback."""

import os
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from branespace.app.runtime.storage.selection import initialize_selected_core, select_core_storage
from branespace.app.services.agents.conversations.messages.content import MessageContentReader
from branespace.app.services.agents.runs.function_tools.execution.persistence import RunStorage
from branespace.app.services.agents.sessions.personal.storage import PersonalTurnAccess
from branespace.app.services.agents.sessions.personal.turn_state import (
    cancel_turn_in_current_transaction,
)
from branespace.app.services.agents.sessions.runtime import function_tool_run_binding as binder
from branespace.kernel.domain.agents.sessions.session_turns import AgentSessionTurnValidationError
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageError
from branespace.kernel.ports.agents.sequential_run_challenges import (
    SequentialRunChallengeCompareAndSetError,
)
from branespace.kernel.ports.agents.sequential_run_delegations import (
    SequentialRunDelegationPersistenceError,
)
from branespace.kernel.ports.substrate.transactions import TransactionScopeError
from branespace.kernel.services.permissions.scoped_grants import ScopedPermissionGrantService
from tests.integration.agents.runs.sequential.storage import turn_binding_fixture as fixture
from tests.integration.substrate.persistence import test_conversation_storage as native
from tests.integration.substrate.restore.mysql.fixture import MySQLRestoreFixture
from tests.integration.substrate.restore.native import fixture as restore_fixture
from tests.integration.substrate.restore.native import test_native_tools
from tests.integration.substrate.restore.oracle.fixture import OracleRestoreFixture
from tests.integration.substrate.restore.sqlserver.fixture import SQLServerRestoreFixture


class SelectedTurnBindingContract:
    def consume(self):
        with (
            closing(RunStorage(self.provider, self.history)) as owner,
            owner.write("fixture.initialize") as phase,
        ):
            return fixture.consume_and_bind(self, phase.session, phase.scope)

    def read(self, consumed):
        return binder.read_bound_function_tool_turn(
            consent=self.consent,
            challenge=consumed,
            storage_provider=self.reopen(),
            expected_history=self.history,
        )

    def assert_unconsumed(self):
        with self.reopen().session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(
                session.sequential_challenges.get(self.approved.challenge_id), self.approved
            )
            self.assertEqual(session.runtime.list_jobs(), ())
            self.assertEqual(session.turns.get(self.turn.turn_id), self.turn)

    def test_atomic_consumption_binding_and_fresh_readback(self):
        job, run, consumed, bound = self.consume()
        self.assertEqual(self.read(consumed), bound)
        self.assertEqual((bound.job_id, bound.run_id), (job.id, run.id))
        self.assertIsNone(bound.move_id)
        with self.reopen().session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(session.turns.get(bound.turn_id), bound)
            active = session.personal_turns.active_for_conversation(
                bound.conversation_id,
                principal_scope=self.principal,
                allowed_profiles=(bound.execution_profile,),
            )
            self.assertEqual(active, bound)
            self.assertEqual(session.function_tool_turns.by_id(bound.turn_id).challenge, consumed)
            self.assertEqual(session.runtime.read_moves_for_run(run_id=run.id, limit=1), ())

    def test_turn_compare_and_set_failure_rolls_back_entire_consumption(self):
        with self.provider.session() as session:
            store_type = type(session.function_tool_turns)
        with (
            patch.object(
                store_type,
                "mark_run_bound",
                side_effect=AgentSessionTurnValidationError("injected"),
            ),
            self.assertRaises(AgentSessionTurnValidationError),
        ):
            self.consume()
        self.assert_unconsumed()

    def test_revoked_context_grant_denies_binding_and_rolls_back(self):
        with self.provider.session() as session:
            ScopedPermissionGrantService(
                grants=session.scoped_permissions, events=session.events, transactions=session
            ).revoke(**self.grants[-1], actor_id=fixture.ACTOR)
        with self.assertRaises(binder.FunctionToolTurnBindingUnavailable):
            self.consume()
        self.assert_unconsumed()

    def test_wrong_submitted_bytes_do_not_consume(self):
        with (
            patch.object(MessageContentReader, "get_bounded", return_value=b"wrong") as read,
            self.assertRaises(binder.FunctionToolTurnBindingUnavailable),
        ):
            self.consume()
        read.assert_called_once()
        self.assert_unconsumed()

    def test_duplicate_context_event_denies_binding(self):
        with self.provider.session() as session, session.transaction():
            event = session.function_tool_turns.context_events(self.turn.turn_id)[0]
            session.events.append(
                event_type=event.event_type,
                source=event.source,
                actor_id=event.actor_id,
                payload=event.payload,
            )
        with self.assertRaises(binder.FunctionToolTurnBindingUnavailable):
            self.consume()
        self.assert_unconsumed()

    def test_competing_consumers_cannot_replay_approval_or_binding(self):
        def compete():
            try:
                return self.consume()
            except (
                SequentialRunChallengeCompareAndSetError,
                SequentialRunDelegationPersistenceError,
                binder.FunctionToolTurnBindingUnavailable,
            ):
                return None

        with ThreadPoolExecutor(max_workers=2) as workers:
            results = tuple(workers.map(lambda _: compete(), range(2)))
        self.assertEqual(sum(result is not None for result in results), 1)
        with self.reopen().session(readonly=True) as session:
            self.assertEqual(len(session.runtime.list_jobs()), 1)

    def test_failed_fresh_readback_never_replays_consumption(self):
        _, _, consumed, bound = self.consume()
        with (
            patch.object(
                MessageContentReader, "get_bounded", side_effect=OSError("unavailable")
            ) as read,
            self.assertRaises(binder.FunctionToolTurnBindingUnavailable),
        ):
            self.read(consumed)
        read.assert_called_once()
        self.assertEqual(self.read(consumed), bound)
        with self.assertRaises(SequentialRunDelegationPersistenceError):
            self.consume()
        with self.reopen().session(readonly=True) as session:
            self.assertEqual(len(session.runtime.list_jobs()), 1)

    def test_missing_ownership_projection_is_denied_before_reading_objects(self):
        with self.provider.session() as session, session.transaction():
            marker = {"sqlite": "?", "sqlserver": "?", "oracle": ":1"}.get(self.engine, "%s")
            if self.engine == "sqlserver":
                from branespace.data_layer.sqlserver.database.statements import execute

                # SQL Server requires its owned cursor; exposing a raw cursor
                # intentionally retires the selected transport.
                execute(
                    session.transactions._connection,
                    "DELETE FROM resource_ownerships WHERE resource_id = %(1)s",
                    (self.turn.conversation_id,),
                )
            else:
                with closing(session.transactions._connection.cursor()) as cursor:
                    cursor.execute(
                        "DELETE FROM resource_ownerships WHERE resource_id = " + marker,
                        (self.turn.conversation_id,),
                    )
        with patch.object(
            MessageContentReader, "get_bounded", side_effect=AssertionError("private bytes")
        ) as read:
            with self.assertRaises(binder.FunctionToolTurnBindingUnavailable):
                self.consume()
            read.assert_not_called()
        self.assert_unconsumed()

    def test_cancellation_after_commit_prevents_launch_readback(self):
        _, _, consumed, bound = self.consume()
        with self.provider.session() as session, session.transaction() as scope:
            turns = PersonalTurnAccess(
                session.personal_turns, self.principal, (bound.execution_profile,), scope
            )
            cancelled, _ = cancel_turn_in_current_transaction(
                events=session.events,
                turns=turns,
                idempotency=session.idempotency,
                clock=lambda: datetime.now(UTC),
                session_id=bound.conversation_id,
                turn_id=bound.turn_id,
                authority_scope="selected-cancel",
                idempotency_key=str(uuid4()),
                actor_id=fixture.ACTOR,
                origin="local.cli",
            )
        self.assertEqual(cancelled.state, "cancellation_requested")
        with self.assertRaises(binder.FunctionToolTurnBindingUnavailable):
            self.read(consumed)
        with self.provider.session(readonly=True) as session:
            self.assertEqual(session.sequential_challenges.get(consumed.challenge_id), consumed)

    def test_mismatched_history_blocks_binding_before_object_reads(self):
        self.history = replace(
            self.history, identity=replace(self.history.identity, store_id=str(uuid4()))
        )
        with patch.object(
            MessageContentReader, "get_bounded", side_effect=AssertionError("private bytes")
        ) as read:
            with self.assertRaises(
                (CoreStorageUnavailable, ConversationStorageError, TransactionScopeError)
            ):
                self.consume()
            read.assert_not_called()
        self.assert_unconsumed()

    def test_foreign_participant_and_expired_scope_cannot_bind(self):
        with self.provider.session() as session:
            with session.transaction() as expired:
                pass
            with self.assertRaises(TransactionScopeError):
                session.function_tool_turns.mark_run_bound(
                    scope=expired,
                    expected=self.turn,
                    payload={},
                    event_id=str(uuid4()),
                    event_sequence=1,
                    timestamp=self.turn.updated_at,
                )
        with self.provider.session() as session, self.reopen().session(readonly=True) as foreign:
            original = session.function_tool_turns
            with session.transaction() as scope:
                session.function_tool_turns = foreign.function_tool_turns
                try:
                    with self.assertRaises(TransactionScopeError):
                        binder.bind_consumed_function_tool_turn(
                            storage=session,
                            scope=scope,
                            consent=self.consent,
                            challenge=self.approved,
                            expected_history=self.history,
                        )
                finally:
                    session.function_tool_turns = original
        self.assert_unconsumed()

    def test_fresh_readback_requires_exact_history_pin(self):
        _, _, consumed, _ = self.consume()
        foreign = replace(
            self.history, identity=replace(self.history.identity, store_id=str(uuid4()))
        )
        for history in (None, foreign):
            with (
                self.subTest(history_missing=history is None),
                self.assertRaises(binder.FunctionToolTurnBindingUnavailable),
            ):
                binder.read_bound_function_tool_turn(
                    consent=self.consent,
                    challenge=consumed,
                    storage_provider=self.reopen(),
                    expected_history=history,
                )


class SQLiteSelectedTurnBindingTests(SelectedTurnBindingContract, unittest.TestCase):
    engine = "sqlite"

    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        initialize_selected_core(self.home)
        self.reopen = lambda: self.enterContext(
            select_core_storage(self.home)
        ).conversation_storage()
        self.provider = self.reopen()
        fixture.arrange(self)


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"), "disposable PostgreSQL required"
)
class PostgreSQLSelectedTurnBindingTests(SelectedTurnBindingContract, unittest.TestCase):
    engine = "postgresql"

    reopen = native.PostgreSQLConversationStorageTests.reopen

    def setUp(self):
        native.PostgreSQLConversationStorageTests.setUp(self)
        fixture.arrange(self)


class _NativeTurnBindingSetup:
    def setUp(self):
        native_fixture = self.fixture_type()
        self.addCleanup(native_fixture.doCleanups)
        native_fixture.setUp()
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.provider = native_fixture.provider()
        self.reopen = native_fixture.provider
        fixture.arrange(self)


class MySQLSelectedTurnBindingTests(
    SelectedTurnBindingContract,
    _NativeTurnBindingSetup,
    MySQLRestoreFixture,
):
    engine, fixture_type = "mysql", MySQLRestoreFixture


class OracleSelectedTurnBindingTests(
    SelectedTurnBindingContract,
    _NativeTurnBindingSetup,
    OracleRestoreFixture,
):
    engine, fixture_type = "oracle", OracleRestoreFixture


class SQLServerSelectedTurnBindingTests(
    SelectedTurnBindingContract,
    _NativeTurnBindingSetup,
    SQLServerRestoreFixture,
):
    engine, fixture_type = "sqlserver", SQLServerRestoreFixture


# Exercise populated native backup/replacement at the adapter boundary. The
# administrator's restore review/disposition workflow is a separate integration.


class PostgreSQLTurnBindingRestoreTests(restore_fixture.PostgreSQLRestoreFixture):
    prepare = test_native_tools.PostgreSQLNativeToolsTests.prepare
    export = test_native_tools.PostgreSQLNativeToolsTests.export

    def test_restored_binding_cannot_reuse_departed_history_or_gain_new_execution(self):
        from types import SimpleNamespace

        from branespace.data_layer.postgresql.database.native_tools import prepare_replacement

        history, namespace, departed, path, tools = self.prepare()
        selected = [self.provider(history, operator=True)]

        class CurrentProvider:
            def phase_session(self, **values):
                return selected[0].phase_session(**values)

            def session(self, *, readonly=False):
                return selected[0].session(readonly=readonly)

        proof = SimpleNamespace(home=path.parent, provider=CurrentProvider())
        fixture.arrange(proof)
        with proof.provider.session() as session, session.transaction() as scope:
            _, _, consumed, bound = fixture.consume_and_bind(proof, session, scope)
        artifact = self.export(history, namespace, departed, path, tools)
        transition = replace(
            self.transition(history, departed),
            backup_digest=artifact.archive_digest,
            fingerprint_digest=artifact.fingerprint.digest,
        )
        with namespace.restoration(expected_history=history, departed=departed) as lease:
            with prepare_replacement(
                lease, tools, self.operator, path, artifact.archive_digest, artifact.fingerprint
            ) as prepared:
                self.assertEqual(prepared.replace(), artifact.fingerprint)
            with lease.transaction() as (_, scope):
                current = lease.publish_history(transition, scope=scope)
        namespace.finish_restoration(transition, current)
        selected[0] = self.provider(current)
        for pin in (history, current):
            with (
                self.subTest(pin_is_current=pin == current),
                self.assertRaises(binder.FunctionToolTurnBindingUnavailable),
            ):
                binder.read_bound_function_tool_turn(
                    consent=proof.consent,
                    challenge=consumed,
                    storage_provider=proof.provider,
                    expected_history=pin,
                )
        with proof.provider.session(readonly=True) as reader, reader.read_snapshot():
            self.assertEqual(reader.turns.get(bound.turn_id), bound)
            self.assertEqual(reader.sequential_challenges.get(consumed.challenge_id), consumed)
            self.assertEqual(len(reader.runtime.list_jobs()), 1)
