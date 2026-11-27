"""Runtime-frontier reads share only their protected writer's admission."""

import subprocess
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

from branespace.data_layer.common.transactions.phase import observed_preparation_cursor
from branespace.data_layer.sqlite.database.manager import database_path
from branespace.data_layer.sqlite.runtime import history
from branespace.kernel.domain.extensions.plugins import (
    PLUGIN_DISABLED_EVENT_TYPE,
    PLUGIN_EVENT_SOURCE,
)
from branespace.kernel.domain.extensions.preparation_changes import (
    ProfilePreparationChangesUnavailable,
)
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageError
from branespace.kernel.ports.substrate.transactions import TransactionScopeError
from tests.integration.agents.function_tools.storage import test_journal as fixture
from tests.integration.extensions.authorization.costs.portable_driver_calls import (
    PortableDriverCalls,
)


class SQLiteWriterFrontierTests(fixture.SelectedJournalFixture, unittest.TestCase):
    setUp = fixture.SQLiteJournalTests.setUp
    reopen = fixture.SQLiteJournalTests.reopen

    def test_writer_clock_changes_after_owned_and_savepoint_rolled_back_writes(self):
        from branespace.data_layer.common.transactions.observations import read_serialized_clock

        self.arrange_runtime()
        meter = PortableDriverCalls(root=Path(__file__).resolve().parents[5])
        with (
            self.assertRaises(TransactionScopeError),
            self.run_storage.write("fixture_writer_clock_segments") as phase,
        ):
            transactions, connection = phase.session.transactions, phase.session._connection

            def read(label, *, callback_boundary=False):
                owner = transactions._storage_phase
                checkpoint = (
                    transactions.phase_checkpoint(phase.scope)
                    if callback_boundary
                    else owner.read_checkpoint(phase.scope)
                )
                with meter.enabled(), meter.measure(label):
                    result = read_serialized_clock(
                        phase.session, dialect="sqlite", scope=phase.scope, checkpoint=checkpoint
                    )[1]
                if callback_boundary:
                    transactions.require_phase_unchanged(phase.scope, checkpoint)
                else:
                    owner.require_read_unchanged(phase.scope, checkpoint)
                return result

            first = read("first")
            self.assertEqual(first, transactions._storage_phase.observation.visit_clock[1])
            self.assertEqual(read("same_cut"), first)
            phase.session.events.append(
                event_type="fixture.owned_clock", source="fixture", actor_id=None, payload={}
            )
            transactions.accept_phase_owned_writes(phase.scope)
            changed = read("owned_write")
            self.assertNotEqual(changed, first)
            self.assertEqual(read("same_owned_cut"), changed)
            self.assertEqual(read("callback_boundary", callback_boundary=True), changed)
            connection.execute("SAVEPOINT clock_callback")
            phase.session.events.append(
                event_type="fixture.rolled_clock", source="fixture", actor_id=None, payload={}
            )
            connection.execute("ROLLBACK TO clock_callback")
            connection.execute("RELEASE clock_callback")
            self.assertEqual(read("rolled_back_write", callback_boundary=True), changed)
        windows = meter.report()["windows"]
        for label in ("owned_write", "callback_boundary", "rolled_back_write"):
            self.assertEqual(windows[label]["product"]["execute"], 1)
        for label in ("first", "same_cut", "same_owned_cut"):
            self.assertEqual(windows.get(label, {}).get("product", {}).get("execute", 0), 0)

    def test_initial_current_head_uses_entry_admission_without_another_statement(self):
        self.arrange_runtime()
        meter = PortableDriverCalls(root=Path(__file__).resolve().parents[5])
        with patch.object(
            history, "_read_current_admission", wraps=history._read_current_admission
        ) as reads:
            with self.run_storage.write("fixture_initial_frontier") as phase:
                initial = reads.call_count
                self.assertGreater(initial, 0)
                original = phase.session.transactions._storage_phase.observation
                with meter.enabled(), meter.measure("frontier"):
                    for _ in range(8):
                        observed = phase.session.preparation_changes.read(
                            cursor=original.cursor, runtime_only=True, scope=phase.scope
                        )
                        self.assertEqual(observed.cursor, original.cursor)
                        self.assertFalse(observed.invalidate_all or observed.changed_keys)
                self.assertEqual(reads.call_count, initial)
            self.assertGreater(
                reads.call_count, initial
            )  # Original writer confirmation remains fresh.
        self.assertEqual(
            meter.report()["windows"].get("frontier", {}).get("product", {}).get("execute", 0), 0
        )

    def test_host_runtime_read_observes_the_same_database_cut_as_the_ordinary_read(self):
        from branespace.kernel.ports.substrate.transactions import CorePromptReadObservation

        self.arrange_runtime()
        with self.run_storage.read("fixture_host_runtime") as phase:
            initial = phase.session.preparation_changes.read(cursor=None, runtime_only=True)
            current = phase.session.observe_prompt_reads()
        observed, proof = self.provider.host_runtime_changes(self.history, initial.cursor)
        self.assertIsInstance(proof, CorePromptReadObservation)
        self.assertEqual(proof, current)
        self.assertEqual(observed.cursor, initial.cursor)
        self.assertFalse(observed.changed_keys or observed.invalidate_all)
        with self.provider.session() as session, session.transaction():
            session.events.append(
                event_type="fixture.unrelated", source="fixture", actor_id=None, payload={}
            )
        observed, after = self.provider.host_runtime_changes(self.history, initial.cursor)
        self.assertNotEqual(after, proof)
        with self.run_storage.read("fixture_later_runtime") as phase:
            self.assertEqual(after, phase.session.observe_prompt_reads())
            self.assertEqual(
                observed,
                phase.session.preparation_changes.read(cursor=initial.cursor, runtime_only=True),
            )

    def test_acknowledged_write_uses_fresh_admission_and_sees_new_head(self):
        self.arrange_runtime()
        with self.run_storage.write("fixture_written_frontier") as phase:
            before = phase.session.transactions._storage_phase.observation.cursor
            event = phase.session.events.append(
                event_type="fixture.frontier", source="fixture", actor_id=None, payload={}
            )
            phase.session.transactions.accept_phase_owned_writes(phase.scope)
            self.assertIsNone(observed_preparation_cursor(phase.session.preparation_changes))
            meter = PortableDriverCalls(root=Path(__file__).resolve().parents[5])
            with meter.enabled(), meter.measure("after_write"):
                observed = phase.session.preparation_changes.read(
                    cursor=before, runtime_only=True, scope=phase.scope
                )
            self.assertEqual(observed.cursor.event_id, event.id)
            self.assertGreater(meter.report()["windows"]["after_write"]["product"]["execute"], 0)

    def _assert_post_acknowledgment_identity_memo_invalidated(self, *, rollback):
        from branespace.app.services.governance.identity.local import (
            initialize_local_identity_in_session,
        )
        from branespace.kernel.domain.governance.identity import LocalIdentityUnavailable

        with self.provider.session() as session, session.transaction() as scope:
            identity = initialize_local_identity_in_session(session, scope=scope)
        self.arrange_runtime()
        meter = PortableDriverCalls(root=Path(__file__).resolve().parents[5])
        with (
            self.assertRaises(TransactionScopeError),
            self.run_storage.write("fixture_post_ack_identity") as current,
        ):
            session, scope = current.session, current.scope
            transactions, connection = session.transactions, session._connection
            phase = transactions._storage_phase
            self.assertIsNotNone(transactions._phase_guard)
            self.assertTrue(transactions._phase_guard_active)
            session.events.append(
                event_type="fixture.identity_memo", source="fixture", actor_id=None, payload={}
            )
            transactions.accept_phase_owned_writes(scope)
            accepted = phase._accepted
            with meter.enabled(), meter.measure("first_after_ack"):
                self.assertEqual(session.local_identity.read(), identity)
            with meter.enabled(), meter.measure("unchanged_after_ack"):
                self.assertEqual(session.local_identity.read(), identity)
            if rollback:
                connection.execute("SAVEPOINT identity_callback")
            connection.execute("DELETE FROM local_identity_bindings")
            if rollback:
                connection.execute("ROLLBACK TO identity_callback")
                connection.execute("RELEASE identity_callback")
            with meter.enabled(), meter.measure("after_raw_write"):
                if rollback:
                    self.assertEqual(session.local_identity.read(), identity)
                else:
                    with self.assertRaises(LocalIdentityUnavailable):
                        session.local_identity.read()
            self.assertIs(phase._accepted, accepted)
            with self.assertRaises(TransactionScopeError):
                phase.finish()
        windows = meter.report()["windows"]
        self.assertGreater(windows["first_after_ack"]["product"]["execute"], 0)
        self.assertEqual(
            windows.get("unchanged_after_ack", {}).get("product", {}).get("execute", 0), 0
        )
        self.assertGreater(windows["after_raw_write"]["product"]["execute"], 0)

    def test_post_acknowledgment_raw_write_discards_identity_memo(self):
        self._assert_post_acknowledgment_identity_memo_invalidated(rollback=False)

    def test_post_acknowledgment_savepoint_rollback_discards_identity_memo(self):
        self._assert_post_acknowledgment_identity_memo_invalidated(rollback=True)

    def test_local_runtime_mutation_cannot_reuse_entry_admission(self):
        self.arrange_runtime()
        mutated, released = [], []
        with (
            self.assertRaises(ProfilePreparationChangesUnavailable),
            self.run_storage.write("fixture_mutated_frontier") as phase,
        ):
            cursor = phase.session.transactions._storage_phase.observation.cursor
            phase.session.preparation_changes.read(cursor=cursor, scope=phase.scope)
            phase.session.events.append(
                event_type=PLUGIN_DISABLED_EVENT_TYPE,
                source=PLUGIN_EVENT_SOURCE,
                actor_id=None,
                payload={"plugin_id": "fixture.changed"},
            )
            mutated.append(True)
            self.assertIsNone(observed_preparation_cursor(phase.session.preparation_changes))
            phase.session.preparation_changes.require_runtime_current(cursor, scope=phase.scope)
            released.append(True)
        self.assertEqual(released, [])
        self.assertEqual(mutated, [True])

    def external_mutation(self, *, blocked=False):
        code = (
            "import sqlite3,sys; c=sqlite3.connect(sys.argv[1],timeout=0); "
            "c.execute('UPDATE core_schema_current SET complete=0'); "
            "c.commit(); c.close()"
        )
        result = subprocess.run(
            [sys.executable, "-c", code, str(database_path(self.home))],
            capture_output=True,
            text=True,
            timeout=5,
        )
        if blocked:
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("database is locked", result.stderr)
        else:
            self.assertEqual(result.returncode, 0, result.stderr)

    def test_savepoint_rollback_cannot_restore_initial_writer_admission(self):
        self.arrange_runtime()
        checked = []
        with (
            self.assertRaises(TransactionScopeError),
            self.run_storage.write("fixture_rolled_back_frontier") as phase,
        ):
            cursor = phase.session.transactions._storage_phase.observation.cursor
            connection = phase.session._connection
            connection.execute("SAVEPOINT frontier_callback")
            phase.session.events.append(
                event_type="fixture.rolled_back", source="fixture", actor_id=None, payload={}
            )
            connection.execute("ROLLBACK TO frontier_callback")
            connection.execute("RELEASE frontier_callback")
            self.assertIsNone(observed_preparation_cursor(phase.session.preparation_changes))
            meter = PortableDriverCalls(root=Path(__file__).resolve().parents[5])
            with meter.enabled(), meter.measure("after_rollback"):
                current = phase.session.preparation_changes.read(cursor=cursor, scope=phase.scope)
            self.assertEqual(current.cursor, cursor)
            self.assertGreater(meter.report()["windows"]["after_rollback"]["product"]["execute"], 0)
            checked.append(True)
        self.assertEqual(checked, [True])

    def test_other_process_is_excluded_and_next_boundary_reads_changed_admission(self):
        self.arrange_runtime()
        with self.run_storage.write("fixture_foreign_frontier") as phase:
            cursor = phase.session.transactions._storage_phase.observation.cursor
            phase.session.preparation_changes.read(cursor=cursor, scope=phase.scope)
            self.external_mutation(blocked=True)
            self.assertEqual(
                phase.session.preparation_changes.read(cursor=cursor, scope=phase.scope).cursor,
                cursor,
            )
        self.external_mutation()
        with (
            self.assertRaises(ConversationStorageError),
            self.run_storage.write("fixture_next_frontier"),
        ):
            self.fail("A changed storage admission reached the next writer callback.")


class SQLiteRunPromptOwnerTests(unittest.TestCase):
    def launch_case(self):
        from dataclasses import replace

        from branespace.app.services.agents.tools.preparation.observations import (
            PreparationObservations,
        )
        from tests.integration.agents.function_tools.storage.test_launch import SQLiteLaunchTests

        case = SQLiteLaunchTests("test_public_launch_returns_only_a_committed_selected_run")
        self.addCleanup(case.doCleanups)
        case.setUp()
        prepare = case.prepare_context
        owners = []

        def prepare_with_owner():
            consent = prepare()
            observed = PreparationObservations.for_profile(consent.profile)
            self.addCleanup(observed.close)
            owners.append(observed)
            source = consent.conversation_source
            # Web preparation supplies this same explicit owner before initial
            # consent. Keep the real CLI approval and coordinator in this slice.
            source = replace(
                source, context_owner=replace(source.context_owner, prompt_observations=observed)
            )
            return replace(consent, conversation_source=source)

        self.enterContext(patch.object(case, "prepare_context", prepare_with_owner))
        return case, owners

    def test_public_launch_binds_the_preparation_owner_until_run_cleanup(self):
        from contextlib import contextmanager

        from branespace.app.services.agents.runs.function_tools.execution import coordinator
        from branespace.app.services.agents.tools.preparation.observations import (
            PreparationObservations,
        )

        case, _ = self.launch_case()
        custody = case.consume()
        source = custody._prepared.conversation_source
        observed = source.context_owner.prompt_observations
        self.assertIs(type(observed), PreparationObservations)
        self.assertFalse(observed._closed)
        bind, present = PreparationObservations.bind_session, coordinator._operation_presenter
        sessions, admissions = [], []

        @contextmanager
        def bound(owner, session):
            with bind(owner, session):
                if owner is observed:
                    self.assertIs(session._prompt_observations, observed)
                    sessions.append(session)
                yield

        def presenter(**kwargs):
            admission = kwargs["admission"]
            self.assertIs(admission._prompt_observations, observed)
            self.assertIs(admission._history_observations, observed)
            self.assertIs(admission._storage._prompt_observations, observed)
            admissions.append(admission)
            return present(**kwargs)

        with (
            patch.object(PreparationObservations, "bind_session", bound),
            patch.object(coordinator, "_operation_presenter", presenter),
        ):
            result = coordinator.execute_function_tool_cli_launch(custody)
        self.assertEqual(result.state, "succeeded", result.reason_code)
        self.assertEqual(len(case.source.requests()), 1)
        self.assertEqual(len(admissions), 1)
        self.assertGreater(len(sessions), 3)
        self.assertTrue(observed._closed)
        self.assertEqual(observed._prompt_answers, {})
        self.assertIsNone(admissions[0]._storage._prompt_observations)
        self.assertTrue(
            all(getattr(session, "_prompt_observations", None) is None for session in sessions)
        )

    def test_reused_run_owner_still_refuses_a_revoked_model_grant(self):
        case, owners = self.launch_case()
        case.test_public_launch_denies_grant_revoked_between_model_observations()
        self.assertEqual(len(owners), 1)
        self.assertTrue(owners[0]._closed)
        self.assertEqual(owners[0]._prompt_answers, {})

    def test_closed_optional_owner_uses_fresh_run_reads(self):
        from branespace.app.services.agents.runs.function_tools.execution import coordinator

        case, owners = self.launch_case()
        custody = case.consume()
        owners[0].close()
        result = coordinator.execute_function_tool_cli_launch(custody)
        self.assertEqual(result.state, "succeeded", result.reason_code)
        self.assertEqual(len(case.source.requests()), 1)
