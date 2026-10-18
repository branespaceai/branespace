"""Queue promotion reuses the real routing owner and ordinary acceptance transaction."""

import unittest
from contextlib import closing
from unittest.mock import patch
from uuid import uuid4

from branespace.app.server.features.agents.agent_sessions.pending_inputs import (
    AppPendingInputEndpoint,
)
from branespace.app.services.agents.routing.invocation import RoutingInvocationResult
from branespace.data_layer.sqlite.agents.pending_inputs.commands import PersonalCommandContentStore
from branespace.data_layer.sqlite.agents.pending_inputs.store import SQLitePendingInputStore
from branespace.data_layer.sqlite.database.manager import connect_existing_database, database_path
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from tests.integration.agents.routing import test_submission as routing
from tests.support.agents.inputs.routing import persist_synthetic_router


class RoutingQueueTests(unittest.TestCase):
    def fixture(self):
        f = routing.RoutingSubmissionTests()
        self.addCleanup(f.doCleanups)
        f.setUp()
        persist_synthetic_router(f.service, f.profile)
        endpoint = AppPendingInputEndpoint(
            home=f.service.app_home, session=f.sessions, function_tools=f.tools, routing=f.owner
        )
        self.addCleanup(endpoint.close)
        command = {
            key: value
            for key, value in f.command.items()
            if key not in {"session_id", "idempotency_key", "text_blocks", *f.surface}
        }
        command["goal"] = [dict(type="text", text="task")]
        item = endpoint.service.enqueue(
            session_id=f.session,
            input_id=str(uuid4()),
            mode="queue",
            command=dict(family="routing", submission=command, surface=f.surface),
        )
        return f, endpoint, item

    def settle(self, fixture):
        fixture.release.set()
        with fixture.owner._lock:
            threads = [thread for _, thread, _ in fixture.owner._owners.values()]
        for thread in threads:
            thread.join(5)
            self.assertFalse(thread.is_alive())

    def test_update_pause_waits_for_routing_receipt_without_claiming_again(self):
        f, endpoint, item = self.fixture()
        endpoint._poll_once()
        endpoint._futures[f.session].result(timeout=5)
        self.assertTrue(f.started.wait(5))
        hold = endpoint.pause_for_update()
        endpoint._poll_once()
        self.assertFalse(endpoint.update_pause_settled(hold))
        self.settle(f)
        endpoint._poll_once()
        self.assertTrue(endpoint.update_pause_settled(hold))
        self.assertEqual(endpoint.snapshot(session_id=f.session)["items"][0]["state"], "running")
        self.assertIsNone(f.gate.try_pause_for_update())
        endpoint.resume_after_update(hold)
        endpoint._poll_once()
        self.assertEqual(len(f.calls), 1)
        self.assertEqual(f.service.get_session(session_id=f.session).summary.turn_count, 1)

    def test_paused_routing_uncertainty_preserves_review_after_update_resume(self):
        f, endpoint, item = self.fixture()
        f.result = RoutingInvocationResult("outcome_unknown", reason_code="classifier_unknown")
        endpoint._poll_once()
        endpoint._futures[f.session].result(timeout=5)
        self.assertTrue(f.started.wait(5))
        hold = endpoint.pause_for_update()
        self.assertFalse(endpoint.update_pause_settled(hold))
        self.settle(f)
        endpoint._poll_once()
        self.assertTrue(endpoint.update_pause_settled(hold))
        before = endpoint.snapshot(session_id=f.session)
        self.assertEqual(before["items"][0]["state"], "held")
        self.assertTrue(before["control"]["paused"])
        endpoint.resume_after_update(hold)
        endpoint._poll_once()
        self.assertEqual(endpoint.snapshot(session_id=f.session), before)
        self.assertEqual(len(f.calls), 1)
        self.assertEqual(f.service.get_session(session_id=f.session).summary.turn_count, 0)

    def test_routed_handoff_and_restart_keep_one_target(self):
        f, endpoint, item = self.fixture()
        original = PersonalCommandContentStore.read
        reads = []

        def relational_read(store, **kwargs):
            with patch.object(
                store._content, "read", side_effect=AssertionError("Serialized router command read")
            ):
                value = original(store, **kwargs)
            self.assertEqual(value["family"], "routing")
            reads.append(value)
            return value

        self.enterContext(patch.object(PersonalCommandContentStore, "read", relational_read))
        endpoint._dispatch(endpoint.service.claim(f.session))
        self.assertTrue(f.started.wait(5))
        self.settle(f)
        # Simulate process loss before the queue owner observed the routing receipt.
        endpoint.service.recover()
        snapshot = endpoint.snapshot(session_id=f.session)
        self.assertEqual(snapshot["items"][0]["state"], "running")
        self.assertIsNotNone(snapshot["items"][0]["turn_id"])
        self.assertEqual(len(f.calls), 1)
        self.assertIsNone(endpoint.service.claim(f.session))
        self.assertGreater(len(reads), 0)

    def test_routing_uncertainty_pauses_without_fallback_or_retry(self):
        f, endpoint, item = self.fixture()
        f.result = RoutingInvocationResult("outcome_unknown", reason_code="classifier_unknown")
        endpoint._dispatch(endpoint.service.claim(f.session))
        self.assertTrue(f.started.wait(5))
        self.settle(f)
        endpoint._settle_routing(f.session)
        snapshot = endpoint.snapshot(session_id=f.session)
        self.assertTrue(snapshot["control"]["paused"])
        self.assertEqual(snapshot["items"][0]["state"], "held")
        self.assertEqual(len(f.calls), 1)
        self.assertEqual(f.service.get_session(session_id=f.session).turns, ())

    def test_direct_routing_failure_pauses_queued_followups_until_review(self):
        for state in ("failed", "cancelled", "outcome_unknown"):
            with self.subTest(state=state):
                f, endpoint, item = self.fixture()
                f.result = RoutingInvocationResult(state, reason_code="classifier_stopped")
                receipt = f.owner.submit(**f.command)
                self.assertTrue(f.started.wait(5))
                self.assertIsNone(endpoint.service.claim(f.session))
                # Reviewing while classification is still running must not
                # acknowledge a failure/cancellation that happens afterward.
                endpoint.control(session_id=f.session, surface=f.surface, revision=0, paused=True)
                endpoint.control(session_id=f.session, surface=f.surface, revision=1, paused=False)
                if state == "cancelled":
                    f.owner.cancel(
                        session_id=f.session,
                        attempt_id=receipt["attempt_id"],
                        idempotency_key="cancel-original",
                        **f.surface,
                    )
                self.settle(f)
                self.assertIsNone(endpoint.service.claim(f.session))
                snapshot = endpoint.snapshot(session_id=f.session)
                self.assertTrue(snapshot["control"]["paused"])
                self.assertEqual(snapshot["items"][0]["state"], "pending")
                endpoint.control(
                    session_id=f.session,
                    surface=f.surface,
                    revision=snapshot["control"]["revision"],
                    paused=False,
                )
                with (
                    closing(connect_existing_database(database_path(f.service.app_home))) as db,
                    SQLiteUnitOfWork(db).transaction(),
                ):
                    SQLitePendingInputStore(db).rebuild()
                self.assertEqual(endpoint.service.claim(f.session).input_id, item.input_id)
