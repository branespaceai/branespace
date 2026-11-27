"""Fresh local-worker absence is advisory and rejects corrupt native evidence."""

from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from branespace.data_layer.common.agent_custody.availability.read import AvailabilityNative
from branespace.data_layer.common.transactions import fact_readers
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

    def test_settled_turn_chain_stops_waking_but_invalid_terminal_remains_work(self):
        from tests.integration.substrate.persistence.test_personal_turn_storage import (
            PersonalTurnContract,
        )

        class TurnFixture(PersonalTurnContract, TestCase):
            pass

        provider = self.selected_work_provider()
        fixture = TurnFixture()
        fixture.storage = provider
        fixture.home = Path(self.enterContext(TemporaryDirectory()))
        fixture.initialize()
        turn = fixture.create()
        self.assertTrue(self.combined(provider).queued_turns)
        fixture._cancel_for_history(turn)
        self.assertFalse(self.combined(provider).queued_turns)
        with provider.session() as session, session.transaction():
            session.events.append(
                event_type="kernel.conversation.turn.cancelled",
                actor_id="local.node.operator",
                source="kernel.conversation.runtime",
                payload={
                    "schema_version": 1,
                    "conversation_id": turn.conversation_id,
                    "turn_id": turn.turn_id,
                    "previous_revision": 7,
                },
            )
        self.assertTrue(self.combined(provider).queued_turns)

    def test_rollback_does_not_publish_work_or_wake_revision(self):
        provider = self.selected_work_provider()
        initial = self.combined(provider)
        with (
            self.assertRaisesRegex(RuntimeError, "rollback fixture"),
            provider.session() as session,
            session.transaction(),
        ):
            session.events.append(
                event_type=INPUT_EVENT,
                actor_id=None,
                source="test.worker_availability",
                payload={"malformed": True},
            )
            raise RuntimeError("rollback fixture")
        current = self.combined(provider)
        self.assertEqual(current.pending_revision, initial.pending_revision)
        self.assertFalse(current.pending_inputs)

    def test_wake_heads_distinguish_bookkeeping_from_new_input_and_configuration(self):
        from branespace.kernel.domain.extensions.plugin_settings import (
            PLUGIN_SETTINGS_REPLACED_EVENT_TYPE,
        )

        provider = self.selected_work_provider()
        initial = self.combined(provider)
        if initial.pending_revision is None:
            self.skipTest("Adapter uses conservative shared wake observations.")
        for kind, pending_changed, relevance_changed in (
            ("fixture.internal_progress", False, False),
            (INPUT_EVENT, True, False),
            (PLUGIN_SETTINGS_REPLACED_EVENT_TYPE, True, True),
        ):
            with self.subTest(kind=kind):
                with provider.session() as session, session.transaction():
                    session.events.append(
                        event_type=kind,
                        actor_id=None,
                        source="test.worker_availability",
                        payload={"malformed": True},
                    )
                value = self.combined(provider)
                self.assertNotEqual(initial.change_clock, value.change_clock)
                self.assertEqual(
                    initial.pending_revision != value.pending_revision, pending_changed
                )
                self.assertEqual(
                    initial.relevance_revision != value.relevance_revision, relevance_changed
                )
                initial = value

    def test_empty_workers_observe_new_canonical_work_without_authority_or_retention(self):
        provider = self.selected_work_provider()
        # Deliberately no local identity: the negative probe discloses no data
        # and cannot perform the later personal-authority check or claim work.
        self.assertIs(provider.pending_input_work_available(), False)
        self.assertIs(provider.queued_turn_work_available(), False)
        combined = self.combined(provider)
        self.assertIs(type(combined), AgentWorkAvailability)
        self.assertFalse(
            combined.pending_inputs
            or combined.queued_turns
            or combined.schedules.due
            or combined.schedules.active
        )
        with provider.session() as session, session.transaction():
            session.events.append(
                event_type=INPUT_EVENT,
                actor_id=None,
                source="test.worker_availability",
                payload={"malformed": True},
            )
        # Even malformed canonical evidence must take the full validation path.
        self.assertIs(provider.pending_input_work_available(), True)
        self.assertIs(provider.queued_turn_work_available(), False)
        combined = self.combined(provider)
        self.assertTrue(combined.pending_inputs)
        self.assertFalse(combined.queued_turns)
        with provider.session() as session, session.transaction():
            session.events.append(
                event_type=TURN_EVENT_TYPES[-1],
                actor_id=None,
                source="test.worker_availability",
                payload={"malformed": True},
            )
        self.assertIs(provider.queued_turn_work_available(), True)
        self.assertTrue(self.combined(provider).queued_turns)

    def test_routing_progress_does_not_wake_intake_but_settlement_does(self):
        from branespace.kernel.domain.agents.routing.attempts import ROUTING_ATTEMPT_EVENT

        provider = self.selected_work_provider()
        initial = self.combined(provider)
        if initial.pending_revision is None:
            self.skipTest("Adapter uses conservative shared wake observations.")
        for state, wakes in (
            ("reserved", False),
            ("classifying", False),
            ("selected", False),
            ("dispatching", False),
            ("submitted", True),
            ("unexpected", True),
            (None, True),
        ):
            with self.subTest(state=state):
                with provider.session() as session, session.transaction():
                    session.events.append(
                        event_type=ROUTING_ATTEMPT_EVENT,
                        actor_id="local.node.operator",
                        source="kernel.profile_routing",
                        payload={"state": state},
                    )
                current = self.combined(provider)
                self.assertEqual(initial.pending_revision != current.pending_revision, wakes)
                initial = current

    def test_owned_input_progress_does_not_rescan_the_whole_intake(self):
        provider = self.selected_work_provider()
        initial = self.combined(provider)
        if initial.pending_revision is None:
            self.skipTest("Adapter uses conservative shared wake observations.")
        for state, wakes in (
            ("pending", True),
            ("dispatching", False),
            ("running", False),
            ("applied", False),
            ("completed", False),
            ("held", True),
            ("removed", True),
            ("unknown", True),
            (None, True),
        ):
            with self.subTest(state=state):
                with provider.session() as session, session.transaction():
                    session.events.append(
                        event_type=INPUT_EVENT,
                        actor_id="local.node.operator",
                        source="kernel.conversation_inputs",
                        payload={"state": state},
                    )
                current = self.combined(provider)
                self.assertEqual(initial.pending_revision != current.pending_revision, wakes)
                # The deliberately incomplete event remains candidate work even
                # when its progress hint is suppressed. No authority is cached.
                self.assertTrue(current.pending_inputs)
                initial = current

    def test_malformed_worker_presence_never_certifies_no_work(self):
        provider = self.selected_work_provider()
        native_read = AvailabilityNative.read

        def malformed(native, *args, **kwargs):
            rows = native_read(native, *args, **kwargs)
            return tuple(
                dict(row, pending_input_work_available=2)
                if row.get("record_role") == "worker_availability"
                or native.dialect == "oracle"
                and "pending_input_work_available" in row
                else row
                for row in rows
            )

        with (
            patch.object(AvailabilityNative, "read", malformed),
            self.assertRaises(CoreStorageUnavailable),
        ):
            provider.pending_input_work_available()
        with (
            patch.object(AvailabilityNative, "read", malformed),
            self.assertRaises(CoreStorageUnavailable),
        ):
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
            for read in (
                provider.pending_input_work_available,
                provider.queued_turn_work_available,
                lambda: self.combined(provider),
            ):
                with self.assertRaises(CoreStorageUnavailable):
                    read()


class PostgreSQLWorkAvailabilityTests(WorkAvailabilityContract, PostgreSQLRestoreFixture):
    pass


class SQLiteWorkAvailabilityTests(
    WorkAvailabilityContract, selection_fixture.SelectionFixture, TestCase
):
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
