"""Runtime-frontier reads share only their protected writer's admission."""

import subprocess
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

from branespace.data_layer.common.transactions.phase import observed_preparation_cursor
from branespace.data_layer.sqlite.database.manager import database_path
from branespace.kernel.ports.substrate.transactions import TransactionScopeError
from tests.integration.agents.function_tools.storage import test_journal as fixture
from tests.integration.extensions.authorization.costs.portable_driver_calls import (
    PortableDriverCalls,
)


class SQLiteWriterFrontierTests(fixture.SelectedJournalFixture, unittest.TestCase):
    setUp = fixture.SQLiteJournalTests.setUp
    reopen = fixture.SQLiteJournalTests.reopen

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
