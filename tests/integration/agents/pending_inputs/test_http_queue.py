import asyncio
import unittest
from dataclasses import replace
from threading import Event, Thread
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient

from branespace.app.server.features.agents.agent_sessions.composition import AppAgentSessionEndpoint
from branespace.app.server.features.agents.agent_sessions.pending_inputs import (
    AppPendingInputEndpoint,
)
from branespace.kernel.domain.agents.sessions.pending_inputs import PendingInputConflict
from branespace.surfaces.http.application.asgi import create_asgi_app
from tests.integration.agents.pending_inputs import test_queue
from tests.integration.agents.sessions import http_session_fixtures as http
from tests.support.agents.inputs.queue_lifecycle import (
    QueueLifecycleChecks,
)
from tests.support.agents.inputs.queue_prompt_domains import (
    QueuePromptDomainChecks,
)
from tests.support.agents.runs.session_service import AUTHORITY_SCOPE, managed_session_service


class Surface:
    def require_surface(self, **surface):
        if surface["presenter_session_id"] != http.PRESENTER_SESSION_ID:
            raise ValueError("unavailable")
        return surface


class HttpQueueTests(QueueLifecycleChecks, unittest.TestCase):
    def _post_command(self):
        return self.client.post(self.path, json=self.command, headers=self.headers)

    def _enqueue(self):
        response = self._post_command()
        self.assertEqual(response.status_code, 202, response.text)
        return response

    def setUp(self):
        self.service, profile, revision = self.enterContext(managed_session_service())
        self.session_id = self.service.create_session(
            command_origin="local.http",
            authority_scope=AUTHORITY_SCOPE,
            idempotency_key="http-queue",
        ).session.session_id
        self.session = AppAgentSessionEndpoint(service=self.service, worker=None)
        self.endpoint = AppPendingInputEndpoint(
            home=self.service.app_home, session=self.session, function_tools=Surface(), routing=None
        )
        self.addCleanup(self.endpoint.close)
        self.client = TestClient(
            create_asgi_app(
                services=replace(
                    http.route_services(self.session), pending_input_endpoint=self.endpoint
                )
            )
        )
        self.addCleanup(self.client.close)
        self.path = f"{http.PATH}/{self.session_id}/inputs"
        self.headers = {
            **http.AUTHORIZATION,
            "Branespace-Presenter-Session-Id": http.PRESENTER_SESSION_ID,
            "Origin": http.SHELL_ORIGIN,
        }
        self.command = dict(
            input_id=str(uuid4()),
            mode="queue",
            family="ordinary",
            submission=dict(
                preset_id=profile,
                preset_revision=revision,
                model_id=None,
                goal=[dict(type="text", text="Work after this turn")],
            ),
        )

    def _assert_inconsistent_projection(self):
        with self.endpoint.service.transaction(readonly=True) as reader:
            self.assertFalse(reader.ledger_is_empty())
        with self.assertRaises(PendingInputConflict):
            self.endpoint.service.sessions()

    def test_canonical_input_without_projection_cannot_be_treated_as_empty(self):
        self._enqueue()
        # Corrupt the projection in a separate fixture writer. An admitted
        # operation correctly rejects unregistered raw mutation before commit.
        with self.endpoint.service.execution.provider.session() as writer, writer.transaction():
            writer._connection.execute("DELETE FROM conversation_pending_inputs")
        self._assert_inconsistent_projection()

    def test_pause_only_reconciliation_returns_updated_control(self):
        submission = self.command["submission"]
        result = self.service.submit_turn(
            session_id=self.session_id,
            preset_id=submission["preset_id"],
            preset_revision=submission["preset_revision"],
            model_id=None,
            text_blocks=("Synthetic pending turn",),
            command_origin="local.http",
            authority_scope=AUTHORITY_SCOPE,
            idempotency_key="queue-pause-only",
        )
        self.service.cancel_turn(
            session_id=self.session_id,
            turn_id=result.turn.turn_id,
            command_origin="local.http",
            authority_scope=AUTHORITY_SCOPE,
            idempotency_key="queue-pause-only-cancel",
        )
        snapshot = self.endpoint.snapshot(session_id=self.session_id)
        self.assertEqual(snapshot["items"], [])
        self.assertTrue(snapshot["control"]["paused"])
        self.assertEqual(snapshot["control"]["revision"], 1)

    def test_answer_commits_the_exact_running_input_before_notifying_the_scheduler(self):
        self._finish_queued_answer(stale=False)

    def test_stale_queue_locator_allows_answer_and_leaves_ordinary_recovery_available(self):
        self._finish_queued_answer(stale=True)

    def test_restart_uses_the_durable_queue_link_to_settle_with_the_answer(self):
        self._finish_queued_answer(stale=False, restarted=True)

    def _claim_for_worker(self):
        from branespace.app.server.features.agents.agent_sessions.worker import AgentSessionWorker
        from tests.support.agents.runs.session_service import _SuccessfulAgentRunCommand

        command = _SuccessfulAgentRunCommand(app_home=self.service.app_home)
        generation = str(uuid4())
        worker = AgentSessionWorker(
            service=self.service,
            command=command,
            authority_scope=AUTHORITY_SCOPE,
            generation_id=generation,
        )
        self.assertEqual(self._post_command().status_code, 202)
        item = self.endpoint.service.claim(self.session_id)
        return command, generation, worker, item

    def _finish_queued_answer(self, *, stale, restarted=False):
        command, generation, worker, item = self._claim_for_worker()
        self.assertTrue(self.endpoint._dispatch(item))
        turn = self.service.claim_next_turn(generation_id=generation)
        key = self.session_id, turn.turn_id
        locator = self.endpoint.linked_input_for_answer(*key)
        self.assertEqual(locator, (item.input_id, 3))
        if restarted:
            del self.endpoint._linked_turns[key]
        if stale:
            self.endpoint._linked_turns[key] = item.input_id, 2
        self.service.queued_answer_owner = self.endpoint
        received = []
        notify = self.endpoint.offer_terminal_turn

        def observe(session_id, turn_id, **values):
            with self.endpoint.service.transaction(readonly=True) as reader:
                received.append((reader.get(item.input_id), values.get("settled")))
            return notify(session_id, turn_id, **values)

        with (
            patch.object(self.endpoint, "offer_terminal_turn", observe),
            patch.object(self.service, "terminal_turn_listener", self.endpoint.offer_terminal_turn),
        ):
            asyncio.run(worker._execute_claim(turn))
        self.assertEqual(command.invocation_count, 1)
        self.assertEqual(
            self.service.get_turn(session_id=self.session_id, turn_id=turn.turn_id).state,
            "completed",
        )
        self.assertEqual(len(received), 1)
        observed, receipt = received[0]
        if stale:
            self.assertIsNone(receipt)
            self.assertEqual((observed.state, observed.revision), ("running", 3))
            with self.endpoint.service.transaction() as writer:
                recovered, _ = writer.settle_linked_input(self.session_id, *locator, turn.turn_id)
            self.assertEqual((recovered.state, recovered.revision), ("completed", 4))
        else:
            self.assertEqual(
                (observed.state, observed.revision, observed.turn_id),
                ("completed", 4, turn.turn_id),
            )
            self.assertEqual(receipt, observed)
            self.assertNotIn(key, self.endpoint._linked_turns)

    def test_closed_submission_and_unsupported_steering(self):
        self.command["submission"]["grant_permissions"] = True
        self.assertEqual(self._post_command().status_code, 422)
        command = dict(
            input_id=str(uuid4()),
            mode="steer",
            family="steer",
            submission=dict(text="Change this"),
            target_turn_id=str(uuid4()),
        )
        self.assertEqual(
            self.client.post(self.path, json=command, headers=self.headers).status_code, 409
        )

    def test_archived_queue_cannot_block_another_conversation(self):
        self.assertEqual(self._post_command().status_code, 202)
        self.service.archive_session(
            session_id=self.session_id,
            command_origin="local.http",
            authority_scope=AUTHORITY_SCOPE,
            idempotency_key="archive-queued-session",
        )
        other = self.service.create_session(
            command_origin="local.http",
            authority_scope=AUTHORITY_SCOPE,
            idempotency_key="other-queued-session",
        ).session.session_id
        response = self.client.post(
            f"{http.PATH}/{other}/inputs",
            json={**self.command, "input_id": str(uuid4())},
            headers=self.headers,
        )
        self.assertEqual(response.status_code, 202, response.text)
        # One poll pass, with the unavailable conversation deliberately first.
        with (
            patch.object(self.endpoint.service, "sessions", return_value=(self.session_id, other)),
        ):
            self.endpoint._poll_once()
        self.assertIn(other, self.endpoint._futures)
        self.endpoint._futures[other].result(timeout=5)
        self.assertEqual(self.endpoint.snapshot(session_id=other)["items"][0]["state"], "running")

    def test_shutdown_drains_an_admitted_handoff_before_returning(self):
        self.assertEqual(self._post_command().status_code, 202)
        entered, release, closed = Event(), Event(), Event()
        submit = self.session.submit_turn

        def blocked_submit(**command):
            entered.set()
            if not release.wait(5):
                raise RuntimeError("test handoff timed out")
            return submit(**command)

        with patch.object(self.session, "submit_turn", side_effect=blocked_submit):
            item = self.endpoint.service.claim(self.session_id)
            future = closing = None
            try:
                future = self.endpoint._executor.submit(self.endpoint._dispatch, item)
                self.assertTrue(entered.wait(5))
                closing = Thread(target=lambda: (self.endpoint.close(), closed.set()))
                closing.start()
                self.assertFalse(closed.wait(0.05), "Shutdown returned with live admission custody")
            finally:
                release.set()
                if closing is not None and closing.ident is not None:
                    closing.join(5)
                if future is not None:
                    future.result(timeout=5)
            self.assertTrue(closed.is_set())
        self.assertEqual(
            self.endpoint.snapshot(session_id=self.session_id)["items"][0]["state"], "running"
        )


class QueuePromptDomainTests(QueuePromptDomainChecks, unittest.TestCase):
    initialize = test_queue.PersonalPendingContract.initialize
    args = test_queue.PersonalPendingContract.args
    conversation = test_queue.PersonalPendingContract.conversation
    record = test_queue.PersonalPendingContract.record
    transaction = test_queue.PersonalPendingContract.transaction

    def setUp(self):
        test_queue.SQLitePersonalPendingTests.setUp(self)
        with self.storage.session(readonly=True) as session, session.read_snapshot():
            history = session.history.current()
        self.storage = replace(self.storage, expected_history=history)
        for kind in ("history", "catalog", "authorization"):
            self.addCleanup(self.storage.local_changes.track_prompt_dependency(kind))
