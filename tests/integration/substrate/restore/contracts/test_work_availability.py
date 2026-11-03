"""Fresh local-worker absence is advisory and rejects corrupt native evidence."""

from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from branespace.data_layer.agent_custody.availability.read import AvailabilityNative
from branespace.data_layer.transactions import fact_readers
from branespace.kernel.domain.agents.sessions.pending_inputs import INPUT_EVENT
from branespace.kernel.domain.agents.sessions.personal_turns import TURN_EVENT_TYPES
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.ports.agents.conversation_storage import AgentWorkAvailability
from tests.integration.extensions.authorization.registration_storage import selection_fixture
from tests.integration.extensions.authorization.registration_storage.fixture import storage
from tests.integration.substrate.restore.mysql.fixture import MySQLRestoreFixture
from tests.integration.substrate.restore.native.fixture import PostgreSQLRestoreFixture
from tests.integration.substrate.restore.oracle.fixture import OracleRestoreFixture
from tests.integration.substrate.restore.sqlserver.fixture import SQLServerRestoreFixture


class WorkAvailabilityContract:
    def combined(self, provider):
        return provider.agent_work_availability(due_at="2026-11-03T00:00:00Z")

    def selected_work_provider(self):
        provider = self.provider() if callable(self.provider) else self.provider
        with provider.session(readonly=True) as session, session.read_snapshot():
            history = session.history.current()
        return replace(provider, expected_history=history)

    def test_empty_workers_observe_new_canonical_work_without_authority_or_retention(self):
        provider = self.selected_work_provider()
        # Deliberately no local identity: the negative probe discloses no data
        # and cannot perform the later personal-authority check or claim work.
        self.assertIs(provider.pending_input_work_available(), False)
        self.assertIs(provider.queued_turn_work_available(), False)
        combined = self.combined(provider)
        self.assertIs(type(combined), AgentWorkAvailability)
        self.assertFalse(combined.pending_inputs or combined.queued_turns
            or combined.schedules.due or combined.schedules.active)
        with provider.session() as session, session.transaction():
            session.events.append(event_type=INPUT_EVENT, actor_id=None,
                source="test.worker_availability", payload={"malformed": True})
        # Even malformed canonical evidence must take the full validation path.
        self.assertIs(provider.pending_input_work_available(), True)
        self.assertIs(provider.queued_turn_work_available(), False)
        combined = self.combined(provider)
        self.assertTrue(combined.pending_inputs)
        self.assertFalse(combined.queued_turns)
        with provider.session() as session, session.transaction():
            session.events.append(event_type=TURN_EVENT_TYPES[-1], actor_id=None,
                source="test.worker_availability", payload={"malformed": True})
        self.assertIs(provider.queued_turn_work_available(), True)
        self.assertTrue(self.combined(provider).queued_turns)

    def test_malformed_worker_presence_never_certifies_no_work(self):
        provider = self.selected_work_provider()
        native_read = AvailabilityNative.read

        def malformed(native, *args, **kwargs):
            rows = native_read(native, *args, **kwargs)
            return tuple(dict(row, pending_input_work_available=2)
                if row.get("record_role") == "worker_availability"
                    or native.dialect == "oracle" and "pending_input_work_available" in row
                else row for row in rows)

        with patch.object(AvailabilityNative, "read", malformed), self.assertRaises(CoreStorageUnavailable):
            provider.pending_input_work_available()
        with patch.object(AvailabilityNative, "read", malformed), self.assertRaises(CoreStorageUnavailable):
            self.combined(provider)

    def test_unconfirmed_worker_cleanup_never_certifies_no_work(self):
        provider = self.selected_work_provider()
        phase = fact_readers.closed_read_phase

        @contextmanager
        def unconfirmed(*args, **kwargs):
            with phase(*args, **kwargs) as owner:
                yield owner
            owner._session._fact_cleanup_receipt = SimpleNamespace(confirmed=False)

        with patch.object(fact_readers, "closed_read_phase", unconfirmed):
            for read in (provider.pending_input_work_available, provider.queued_turn_work_available,
                    lambda: self.combined(provider)):
                with self.assertRaises(CoreStorageUnavailable):
                    read()


class PostgreSQLWorkAvailabilityTests(WorkAvailabilityContract, PostgreSQLRestoreFixture):
    pass


class SQLiteWorkAvailabilityTests(WorkAvailabilityContract, selection_fixture.SelectionFixture, TestCase):
    reopen = storage.SQLiteConversationStorageTests.reopen
    setUp = selection_fixture.SelectionFixture.sqlite_setup


class MySQLWorkAvailabilityTests(WorkAvailabilityContract, MySQLRestoreFixture):
    pass


class OracleWorkAvailabilityTests(WorkAvailabilityContract, OracleRestoreFixture):
    pass


class SQLServerWorkAvailabilityTests(WorkAvailabilityContract, SQLServerRestoreFixture):
    pass


class SQLiteSelectedWorkerAvailabilityTests(TestCase):
    def test_initial_selected_home_proves_its_captured_revision_without_history_discovery(self):
        from branespace.app.runtime.storage.selection import select_core_storage
        from tests.support.substrate.home import initialized_home

        root = Path(self.enterContext(TemporaryDirectory()))
        selected = self.enterContext(select_core_storage(initialized_home(root)))
        provider = selected.conversation_storage()
        self.assertIsNone(provider.expected_history)
        self.assertIsNotNone(provider.expected_revision)
        # The real first-launch provider must use the closed query directly;
        # neither a full session nor history discovery supplies its expectation.
        with patch.object(type(provider), "session", side_effect=AssertionError("discovery")):
            self.assertIs(provider.pending_input_work_available(), False)
            self.assertIs(provider.queued_turn_work_available(), False)
        self.assertIsNone(provider.expected_history)

    def test_unselected_provider_does_not_certify_absence_or_discover_history(self):
        from branespace.data_layer.sqlite.agents.conversation_turns.provider import (
            SQLiteConversationStorageProvider,
        )

        root = Path(self.enterContext(TemporaryDirectory()))
        provider = SQLiteConversationStorageProvider(root / "unopened.sqlite3")
        with patch.object(AvailabilityNative, "read", side_effect=AssertionError("discovery")):
            self.assertIs(provider.pending_input_work_available(), True)
            self.assertIs(provider.queued_turn_work_available(), True)
        self.assertFalse(provider.path.exists())

    def test_initial_revision_never_adopts_restored_history(self):
        from tests.integration.substrate.restore.native.test_history import (
            SQLiteStorageHistoryTests,
        )

        fixture = SQLiteStorageHistoryTests()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        provider = fixture.provider()
        self.assertIsNone(provider.expected_history)
        self.assertIs(provider.pending_input_work_available(), False)
        restored = fixture.publish_next(fixture.enroll())
        self.assertNotEqual(restored.history_id, fixture.identity.history_id)
        for read in (provider.pending_input_work_available, provider.queued_turn_work_available):
            with self.assertRaises(CoreStorageUnavailable):
                read()
        self.assertIsNone(provider.expected_history)
