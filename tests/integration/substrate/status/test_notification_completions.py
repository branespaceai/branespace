"""Turn exceptions notify. Routine replies and index maintenance stay quiet."""

from __future__ import annotations

import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from branespace.app.runtime.storage.selection import select_core_storage
from branespace.app.services.governance.notifications.completions import (
    publish_agent_turn_completion,
)
from branespace.app.services.governance.notifications.storage import notification_session
from branespace.data_layer.sqlite.database.manager import connect_database, database_path
from branespace.kernel.domain.agents.sessions.session_turns import (
    AgentSessionTurnState,
    new_worker_generation_id,
)
from branespace.kernel.domain.extensions.runtime import JobState
from branespace.kernel.domain.governance.commands import LOCAL_HTTP_COMMAND_ORIGIN
from branespace.kernel.domain.substrate.branes import RelationTargetType
from tests.integration.relevance.maintenance import test_service as maintenance_fixture
from tests.integration.relevance.maintenance._fixtures import metadata
from tests.integration.relevance.maintenance.test_service import (
    RelevanceHostProjectionMaintenanceState,
    _MaintenanceHarness,
)
from tests.support.agents.runs.session_service import (
    AUTHORITY_SCOPE,
    _completed_turn_and_claimed_successor,
    configured_service,
    create_and_submit,
)
from tests.support.substrate.home import sqlite_storage_provider

PUBLICATION = "branespace.app.services.governance.notifications.completions._publish_completion"


def notices(home):
    with notification_session(sqlite_storage_provider(home), readonly=True) as (service, _):
        return service.list_page().items


class AgentCompletionNotificationTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.service, self.preset_id, self.preset_revision = configured_service(
            Path(directory.name)
        )
        self.addCleanup(self.service.close)
        self.home = self.service.app_home
        self.provider = self.enterContext(select_core_storage(self.home)).conversation_storage()

    def submit(self):
        return create_and_submit(
            self.service,
            preset_id=self.preset_id,
            preset_revision=self.preset_revision,
            suffix="notification",
        )

    def cancel(self, submitted):
        return self.service.cancel_turn(
            session_id=submitted.session_id,
            turn_id=submitted.turn_id,
            command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
            authority_scope=AUTHORITY_SCOPE,
            idempotency_key="notification-cancel",
        )

    def test_committed_response_stays_in_conversation_without_opening_the_inbox(self):
        with patch(
            "branespace.app.services.governance.notifications.completions.notification_storage"
        ) as inbox:
            completed, _, _ = _completed_turn_and_claimed_successor(
                self.service,
                preset_id=self.preset_id,
                preset_revision=self.preset_revision,
                suffix="notice",
            )
        inbox.assert_not_called()
        view = self.service.get_turn(
            session_id=completed.conversation_id, turn_id=completed.turn_id
        )
        self.assertEqual(view.output_text_blocks, ("Completed answer",))
        publish_agent_turn_completion(completed.turn_id, storage_provider=self.provider)
        self.assertEqual(notices(self.home), ())
        with sqlite_storage_provider(self.home).session() as session, session.transaction():
            session.notifications.rebuild()
        self.assertEqual(notices(self.home), ())

    def test_queued_cancellation_is_notified_once_and_never_dispatches(self):
        submitted = self.submit()
        self.assertEqual(notices(self.home), ())
        self.assertEqual(self.cancel(submitted).turn.state, "cancelled")
        first = notices(self.home)
        self.assertEqual(len(first), 1)
        self.assertEqual(first[0].title, "Agent turn cancelled")
        self.assertTrue(self.cancel(submitted).duplicate)
        self.assertEqual(notices(self.home), first)
        self.assertIsNone(self.service.claim_next_turn(generation_id=new_worker_generation_id()))

    def test_completion_writer_verifies_captured_history_and_reads_private_terminal_facts_once(
        self,
    ):
        from dataclasses import replace
        from uuid import uuid4

        from branespace.data_layer.common.agent_custody.turns.private_owner import (
            read_private_session,
        )
        from branespace.data_layer.sqlite.runtime.history import (
            SQLiteHistoryStore,
            _read_current_admission,
        )
        from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
        from tests.support.agents.performance.timer import StageTimer

        submitted = self.submit()
        with patch(PUBLICATION, side_effect=RuntimeError("delivery unavailable")):
            terminal = self.cancel(submitted).turn
        with self.provider.session(readonly=True) as storage, storage.read_snapshot():
            history = storage.history.current()
            terminal = storage.turns.get(terminal.turn_id)
        self.assertIsNotNone(terminal)
        publish_agent_turn_completion(
            terminal.turn_id,
            storage_provider=self.provider,
            expected_history=replace(
                history, identity=replace(history.identity, store_id=str(uuid4()))
            ),
        )
        self.assertEqual(notices(self.home), ())
        from branespace.data_layer.common.agent_custody.graph_sets.command import _receipt
        from branespace.data_layer.common.agent_custody.graph_sets.notifications import (
            NoticeProjection,
        )
        from branespace.data_layer.common.transactions.connections.leased_handles import (
            LeaseConnection,
        )
        from tests.support.agents.performance.budgets import statement_executions

        timer = StageTimer(capture_statement_callsites=True)
        timer.watch(LeaseConnection._invoke_native, kind="statement", label="native_statement")
        timer.watch(NoticeProjection.write_document, kind="stage", label="notice_write")
        timer.watch(_receipt, kind="stage", label="notice_receipt")
        timer.watch(_read_current_admission, kind="count", label="history_admission")
        timer.watch(SQLiteHistoryStore._heads, kind="count", label="history_heads")
        timer.watch(read_private_session, kind="count", label="private_owner")
        timer.watch(SQLiteEventStore.get_event, kind="count", label="individual_event")
        with timer:
            publish_agent_turn_completion(
                terminal.turn_id,
                storage_provider=self.provider,
                expected_history=history,
                conversation_id=submitted.session_id,
            )
        snapshot = timer.snapshot()
        self.assertEqual(statement_executions(snapshot, stage="notice_write"), 1)
        self.assertEqual(statement_executions(snapshot, stage="notice_receipt"), 1)
        calls = {row["boundary"]: row["calls"] for row in snapshot["calls"]}
        self.assertGreaterEqual(calls.get("history_admission", 0), 1)
        self.assertLessEqual(calls["history_admission"], 3)
        self.assertLessEqual(calls.get("history_heads", 0), 1)
        self.assertEqual(calls.get("private_owner"), 1)
        self.assertEqual(calls.get("individual_event", 0), 0)
        items = notices(self.home)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0].source_key, f"{terminal.turn_id}:{terminal.latest_event_id}")

    def test_supplied_phase_transaction_retains_two_item_iterable_dispatch(self):
        from contextlib import contextmanager
        from types import SimpleNamespace

        submitted = self.submit()
        with patch(PUBLICATION, side_effect=RuntimeError("delivery unavailable")):
            terminal = self.cancel(submitted).turn
        with self.provider.session(readonly=True) as storage, storage.read_snapshot():
            terminal = storage.turns.get(terminal.turn_id)
        self.assertIsNotNone(terminal)
        provider, entered = self.provider, []

        class SuppliedProvider:
            @contextmanager
            def phase_session(self, **options):
                with provider.phase_session(**options) as phase:

                    @contextmanager
                    def transaction():
                        with phase.transaction() as pair:
                            entered.append(True)
                            yield iter(pair)

                    yield SimpleNamespace(transaction=transaction)

        publish_agent_turn_completion(terminal.turn_id, storage_provider=SuppliedProvider())
        self.assertEqual(entered, [True])
        items = notices(self.home)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0].source_key, f"{terminal.turn_id}:{terminal.latest_event_id}")

    def test_requested_cancellation_is_not_a_notice_and_restart_preserves_unknown(self):
        submitted = self.submit()
        self.service.claim_next_turn(generation_id=new_worker_generation_id())
        self.assertEqual(self.cancel(submitted).turn.state, "cancellation_requested")
        self.assertEqual(notices(self.home), ())
        recovered = self.service.reconcile_interrupted_turns()
        self.assertEqual(recovered.outcome_unknown_turn_ids, (submitted.turn_id,))
        first = notices(self.home)
        self.assertEqual(len(first), 1)
        self.assertEqual(first[0].severity, "warning")
        self.assertIn("unknown", first[0].title)
        self.assertEqual(
            self.service.get_turn(session_id=submitted.session_id, turn_id=submitted.turn_id).state,
            "outcome_unknown",
        )
        self.assertEqual(self.service.reconcile_interrupted_turns().outcome_unknown_turn_ids, ())
        self.assertEqual(notices(self.home), first)

    def test_delivery_failure_cannot_change_failed_turn_or_copy_private_reason(self):
        submitted = self.submit()
        generation = new_worker_generation_id()
        claimed = self.service.claim_next_turn(generation_id=generation)
        with patch(PUBLICATION, side_effect=RuntimeError("raw private failure")) as publish:
            failed = self.service.fail_turn(
                claimed=claimed,
                generation_id=generation,
                reason_code="test_rejection",
                reason="private reason must never reach the inbox",
                outcome_unknown=False,
            )
        publish.assert_called_once()
        self.assertIs(failed.state, AgentSessionTurnState.FAILED)
        self.assertEqual(notices(self.home), ())
        publish_agent_turn_completion(submitted.turn_id, storage_provider=self.provider)
        first = notices(self.home)
        self.assertEqual(len(first), 1)
        self.assertEqual(first[0].severity, "error")
        self.assertNotIn("private", first[0].body)
        self.assertEqual(first[0].source_key, f"{failed.turn_id}:{failed.latest_event_id}")
        self.assertEqual(
            {(item.target_type, item.target_id) for item in first[0].evidence},
            {
                (RelationTargetType.BRANE, failed.conversation_id),
                (RelationTargetType.BRANE, failed.turn_id),
                (RelationTargetType.EVENT, failed.latest_event_id),
            },
        )
        self.assertEqual(
            self.service.get_turn(session_id=submitted.session_id, turn_id=submitted.turn_id).state,
            "failed",
        )

    def test_mismatched_terminal_event_evidence_does_not_publish(self):
        submitted = self.submit()
        with patch(PUBLICATION, side_effect=RuntimeError("delivery unavailable")):
            self.cancel(submitted)
        with closing(connect_database(database_path(self.home))) as connection:
            connection.execute(
                "UPDATE conversation_agent_turns SET latest_event_id = accepted_event_id "
                "WHERE turn_id = ?",
                (submitted.turn_id,),
            )
        with patch(PUBLICATION) as publish:
            publish_agent_turn_completion(submitted.turn_id, storage_provider=self.provider)
        publish.assert_not_called()
        self.assertEqual(notices(self.home), ())


class IndexCompletionNotificationTests(unittest.TestCase):
    def setUp(self):
        self.fixture = maintenance_fixture.HostProjectionMaintenanceServiceTests()
        self.fixture.setUp()
        self.addCleanup(self.fixture.tearDown)
        self.home = self.fixture.home
        self.provider = self.enterContext(select_core_storage(self.home)).conversation_storage()
        self.record = self.fixture._create(metadata(1), target=2)
        self.owner = _MaintenanceHarness(home=self.home, current_revision=2)

    def advance_to_promotion(self):
        for state in (
            RelevanceHostProjectionMaintenanceState.APPLIED,
            RelevanceHostProjectionMaintenanceState.FINALIZED,
            RelevanceHostProjectionMaintenanceState.PROMOTION_RESERVED,
        ):
            self.assertIs(self.owner.run_once().state, state)
            self.assertEqual(notices(self.home), ())
        return self.owner.run_once()

    def test_successful_indexing_is_quiet_and_keeps_its_completed_owner_facts(self):
        self.assertIs(
            self.advance_to_promotion().state, RelevanceHostProjectionMaintenanceState.PROMOTED
        )
        self.assertEqual(notices(self.home), ())
        self.assertIs(self.fixture._job(self.record.job_id).state, JobState.COMPLETED)
        promoted = self.fixture._record(self.record.job_id)
        self.assertIsNotNone(promoted.promotion.promoted_at)
        requests = len(self.owner.requests)
        self.assertIs(self.owner.run_once().state, RelevanceHostProjectionMaintenanceState.IDLE)
        self.assertEqual(len(self.owner.requests), requests)
        self.assertEqual(notices(self.home), ())

    def test_successful_indexing_never_opens_a_notification_writer(self):
        with patch(
            "branespace.app.services.governance.notifications.completions.notification_storage",
            side_effect=AssertionError("routine indexing must not open the inbox"),
        ) as inbox:
            result = self.advance_to_promotion()
        self.assertIs(result.state, RelevanceHostProjectionMaintenanceState.PROMOTED)
        inbox.assert_not_called()
        self.assertIs(self.fixture._job(self.record.job_id).state, JobState.COMPLETED)
        self.assertEqual(notices(self.home), ())


if __name__ == "__main__":
    unittest.main()
