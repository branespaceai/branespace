"""Real owner commits produce safe notices independently of their work outcomes."""

from __future__ import annotations

import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from branespace.app.runtime.storage.selection import select_core_storage
from branespace.app.services.governance.notifications.completions import (
    publish_agent_turn_completion,
    publish_index_completion,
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

PUBLICATION = (
    "branespace.app.services.governance.notifications.completions._publish_completion"
)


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

    def test_committed_response_has_one_notice_with_exact_durable_evidence(self):
        completed, _, _ = _completed_turn_and_claimed_successor(
            self.service,
            preset_id=self.preset_id,
            preset_revision=self.preset_revision,
            suffix="notice",
        )
        first = notices(self.home)
        self.assertEqual(len(first), 1)
        notice = first[0]
        self.assertEqual(notice.title, "Agent turn completed")
        self.assertEqual(notice.severity, "success")
        self.assertEqual(notice.source_key, f"{completed.turn_id}:{completed.latest_event_id}")
        self.assertEqual(
            {(item.target_type, item.target_id) for item in notice.evidence},
            {
                (RelationTargetType.BRANE, completed.conversation_id),
                (RelationTargetType.BRANE, completed.turn_id),
                (RelationTargetType.EVENT, completed.latest_event_id),
            },
        )
        self.assertNotIn("Completed question", notice.body)
        self.assertNotIn("Completed answer", notice.body)
        publish_agent_turn_completion(
            completed.turn_id, storage_provider=self.provider
        )
        self.assertEqual(notices(self.home), first)
        with sqlite_storage_provider(self.home).session() as session, session.transaction():
            session.notifications.rebuild()
        self.assertEqual(notices(self.home), first)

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
        publish_agent_turn_completion(
            submitted.turn_id, storage_provider=self.provider
        )
        first = notices(self.home)
        self.assertEqual(len(first), 1)
        self.assertEqual(first[0].severity, "error")
        self.assertNotIn("private", first[0].body)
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
            publish_agent_turn_completion(
                submitted.turn_id, storage_provider=self.provider
            )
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

    def test_completion_reads_only_bounded_job_state_facts(self):
        from branespace.app.runtime.storage.selection import select_core_storage
        from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
        from tests.integration.relevance.performance.meter import SQLiteMeter

        with patch(PUBLICATION):
            self.assertIs(
                self.advance_to_promotion().state, RelevanceHostProjectionMaintenanceState.PROMOTED
            )
        meter = SQLiteMeter(root=Path.cwd())
        counts, publications = [], []
        history_read = SQLiteEventStore.list_events_for_job_or_run
        typed_read = SQLiteEventStore.list_events_by_type
        returned = []

        def observe(read):
            def wrapped(store, **values):
                events = read(store, **values)
                if values.get("job_id") == self.record.job_id:
                    returned.append(len(events))
                return events

            return wrapped

        with (
            meter.enabled(),
            patch.object(SQLiteEventStore, "list_events_for_job_or_run", observe(history_read)),
            patch.object(SQLiteEventStore, "list_events_by_type", observe(typed_read)),
        ):
            with meter.measure("setup"):
                selected = select_core_storage(self.home)
                provider = selected.conversation_storage()
            try:
                previous = 0
                for total in (0, 32, 512):
                    if total > previous:
                        with (
                            meter.measure(f"seed.{total}"),
                            provider.session() as session,
                            session.transaction(),
                        ):
                            for index in range(previous, total):
                                session.events.append(
                                    event_type="fixture.index.progress",
                                    source="fixture.index",
                                    actor_id=None,
                                    payload={
                                        "job_id": self.record.job_id,
                                        "run_id": self.record.job_id,
                                        "ordinal": index,
                                    },
                                )
                    returned.clear()
                    with meter.measure(f"completion.{total}"), patch(PUBLICATION) as publish:
                        publish_index_completion(self.record.job_id, storage_provider=provider)
                    publish.assert_called_once()
                    publications.append(publish.call_args.kwargs["source_key"])
                    counts.append(sum(returned))
                    previous = total
            finally:
                with meter.measure("cleanup"):
                    selected.close()
        self.completion_work_report = meter.report()
        self.completion_payload_rows = counts
        self.assertTrue(self.completion_work_report["valid"])
        self.assertEqual(self.completion_work_report["lifecycle"]["live"], 0)
        self.assertEqual(len(set(publications)), 1)
        self.assertEqual(counts, [2, 2, 2])

    def test_duplicate_job_terminal_withholds_completion_notice(self):
        from branespace.app.runtime.storage.selection import select_core_storage
        from branespace.kernel.domain.extensions.runtime import (
            JOB_STATE_CHANGED_EVENT_TYPE,
            RUNTIME_EVENT_SOURCE,
        )

        with patch(PUBLICATION):
            self.assertIs(
                self.advance_to_promotion().state, RelevanceHostProjectionMaintenanceState.PROMOTED
            )
        with select_core_storage(self.home) as selected:
            provider = selected.conversation_storage()
            with provider.session() as session, session.transaction():
                session.events.append(
                    event_type=JOB_STATE_CHANGED_EVENT_TYPE,
                    source=RUNTIME_EVENT_SOURCE,
                    actor_id=None,
                    payload={
                        "job_id": self.record.job_id,
                        "from_state": JobState.RUNNING.value,
                        "to_state": JobState.COMPLETED.value,
                    },
                )
            with patch(PUBLICATION) as publish:
                publish_index_completion(self.record.job_id, storage_provider=provider)
            publish.assert_not_called()
        self.assertIs(self.fixture._job(self.record.job_id).state, JobState.COMPLETED)

    def test_only_promoted_completed_index_is_notified_and_reobservation_is_idempotent(self):
        self.assertIs(
            self.advance_to_promotion().state, RelevanceHostProjectionMaintenanceState.PROMOTED
        )
        first = notices(self.home)
        self.assertEqual(len(first), 1)
        self.assertEqual(first[0].title, "Local index updated")
        self.assertIn(
            (RelationTargetType.JOB, self.record.job_id),
            {(item.target_type, item.target_id) for item in first[0].evidence},
        )
        requests = len(self.owner.requests)
        publish_index_completion(
            self.record.job_id,
            storage_provider=self.provider,
        )
        self.assertEqual(notices(self.home), first)
        self.assertIs(self.owner.run_once().state, RelevanceHostProjectionMaintenanceState.IDLE)
        self.assertEqual(len(self.owner.requests), requests)

    def test_delivery_failure_preserves_index_and_job_success_without_repeating_effects(self):
        with patch(PUBLICATION, side_effect=RuntimeError("inbox write failed")) as publish:
            result = self.advance_to_promotion()
        self.assertIs(result.state, RelevanceHostProjectionMaintenanceState.PROMOTED)
        publish.assert_called_once()
        self.assertIs(self.fixture._job(self.record.job_id).state, JobState.COMPLETED)
        self.assertEqual(notices(self.home), ())
        self.assertIs(self.owner.run_once().state, RelevanceHostProjectionMaintenanceState.IDLE)
        publish_index_completion(
            self.record.job_id,
            storage_provider=self.provider,
        )
        self.assertEqual(len(notices(self.home)), 1)
        self.assertEqual(len(self.owner.requests), 2)


if __name__ == "__main__":
    unittest.main()
