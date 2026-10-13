import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from threading import Event, Thread
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient

from branespace.app.server.features.agents.agent_sessions.composition import AppAgentSessionEndpoint
from branespace.app.server.features.agents.agent_sessions.pending_inputs import (
    AppPendingInputEndpoint,
)
from branespace.surfaces.http.application.asgi import create_asgi_app
from tests.integration.agents.sessions import http_session_fixtures as http
from tests.support.agents.runs.session_service import AUTHORITY_SCOPE, configured_service


class Surface:
    def require_surface(self, **surface):
        if surface["presenter_session_id"] != http.PRESENTER_SESSION_ID:
            raise ValueError("unavailable")
        return surface


class HttpQueueTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.service, profile, revision = configured_service(Path(temporary.name))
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

    def test_http_enqueue_then_actual_ordinary_handoff_and_receipt(self):
        result = self.client.post(self.path, json=self.command, headers=self.headers)
        self.assertEqual(result.status_code, 202, result.text)
        self.assertEqual(result.headers["cache-control"], "no-store")
        self.assertEqual(result.json()["items"][0]["state"], "pending")
        self.assertNotIn("surface", result.json()["items"][0]["command"])
        claimed = self.endpoint.service.claim(self.session_id)
        self.endpoint._dispatch(claimed)
        read = self.client.get(self.path, headers=self.headers)
        self.assertEqual(read.status_code, 200, read.text)
        item = read.json()["items"][0]
        self.assertEqual(item["state"], "running", item)
        turn = self.service.get_turn(session_id=self.session_id, turn_id=item["turn_id"])
        self.assertEqual(turn.submitted_text_blocks, ("Work after this turn",))
        duplicate = self.client.post(self.path, json=self.command, headers=self.headers)
        self.assertEqual(duplicate.status_code, 202, duplicate.text)
        self.assertEqual(self.service.get_session(session_id=self.session_id).summary.turn_count, 1)

    def test_missing_origin_and_presenter_are_rejected_before_admission(self):
        for missing in ("Origin", "Branespace-Presenter-Session-Id"):
            headers = {k: v for k, v in self.headers.items() if k != missing}
            result = self.client.post(self.path, json=self.command, headers=headers)
            self.assertGreaterEqual(result.status_code, 400)
        self.assertEqual(self.endpoint.snapshot(session_id=self.session_id)["items"], [])

    def test_closed_submission_and_unsupported_steering(self):
        self.command["submission"]["grant_permissions"] = True
        self.assertEqual(
            self.client.post(self.path, json=self.command, headers=self.headers).status_code, 422
        )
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

    def test_capture_preserves_explicit_nullable_run_controls(self):
        self.command["submission"].update(
            sequential_preset_id=str(uuid4()), sequential_preset_revision=str(uuid4())
        )
        self.command["submission"]["run_defaults"] = dict(
            computer_allowance=1,
            delegation_lifetime_seconds=600,
            response_operators=None,
        )
        result = self.client.post(self.path, json=self.command, headers=self.headers)
        self.assertEqual(result.status_code, 202, result.text)
        self.assertEqual(
            result.json()["items"][0]["command"]["run_defaults"],
            self.command["submission"]["run_defaults"],
        )

    def test_archived_queue_cannot_block_another_conversation(self):
        self.assertEqual(
            self.client.post(self.path, json=self.command, headers=self.headers).status_code, 202
        )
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
            patch.object(self.endpoint._stop, "wait", side_effect=(False, True)),
        ):
            self.endpoint._run()
        self.assertIn(other, self.endpoint._futures)
        self.endpoint._futures[other].result(timeout=5)
        self.assertEqual(self.endpoint.snapshot(session_id=other)["items"][0]["state"], "running")

    def test_shutdown_drains_an_admitted_handoff_before_returning(self):
        self.assertEqual(
            self.client.post(self.path, json=self.command, headers=self.headers).status_code, 202
        )
        entered, release, closed = Event(), Event(), Event()
        submit = self.session.submit_turn

        def blocked_submit(**command):
            entered.set()
            if not release.wait(5):
                raise RuntimeError("test handoff timed out")
            return submit(**command)

        with patch.object(self.session, "submit_turn", side_effect=blocked_submit):
            item = self.endpoint.service.claim(self.session_id)
            future = self.endpoint._executor.submit(self.endpoint._dispatch, item)
            self.assertTrue(entered.wait(5))
            closing = Thread(target=lambda: (self.endpoint.close(), closed.set()))
            closing.start()
            try:
                self.assertFalse(closed.wait(0.05), "Shutdown returned with live admission custody")
            finally:
                release.set()
                closing.join(5)
                future.result(timeout=5)
            self.assertTrue(closed.is_set())
        self.assertEqual(
            self.endpoint.snapshot(session_id=self.session_id)["items"][0]["state"], "running"
        )

    def test_pause_after_claim_does_not_cancel_owned_handoff(self):
        response = self.client.post(self.path, json=self.command, headers=self.headers)
        self.assertEqual(response.status_code, 202, response.text)
        claim = self.endpoint.service.claim(self.session_id)
        paused = self.client.post(
            self.path + "/control", json={"revision": 0, "paused": True}, headers=self.headers
        )
        self.assertEqual(paused.status_code, 200, paused.text)
        self.endpoint._dispatch(claim)
        snapshot = self.client.get(self.path, headers=self.headers).json()
        self.assertTrue(snapshot["control"]["paused"])
        self.assertEqual(snapshot["items"][0]["state"], "running")
        self.assertEqual(self.service.get_session(session_id=self.session_id).summary.turn_count, 1)

    def test_presenter_is_rechecked_inside_selected_acceptance(self):
        response = self.client.post(self.path, json=self.command, headers=self.headers)
        self.assertEqual(response.status_code, 202, response.text)
        claim = self.endpoint.service.claim(self.session_id)
        surface = self.endpoint.require_surface
        calls = []

        def expire_after_dispatch_check(**arguments):
            calls.append(True)
            if len(calls) > 1:
                raise ValueError("presenter expired")
            return surface(**arguments)

        with patch.object(
            self.endpoint, "require_surface", side_effect=expire_after_dispatch_check
        ):
            self.endpoint._dispatch(claim)
        self.assertEqual(len(calls), 2)
        self.assertEqual(self.service.get_session(session_id=self.session_id).summary.turn_count, 0)
        self.assertEqual(
            self.endpoint.snapshot(session_id=self.session_id)["items"][0]["state"], "held"
        )

    def test_admission_cannot_change_captured_ordinary_prompt(self):
        response = self.client.post(self.path, json=self.command, headers=self.headers)
        self.assertEqual(response.status_code, 202, response.text)
        claim = self.endpoint.service.claim(self.session_id)
        submit = self.session.submit_turn

        def changed_submission(**arguments):
            return submit(**{**arguments, "text_blocks": ("different captured prompt",)})

        with patch.object(self.session, "submit_turn", side_effect=changed_submission):
            self.endpoint._dispatch(claim)
        self.assertEqual(self.service.get_session(session_id=self.session_id).summary.turn_count, 0)
        self.assertEqual(
            self.endpoint.snapshot(session_id=self.session_id)["items"][0]["state"], "held"
        )

    def test_acknowledged_queue_write_with_close_fault_requires_inspection(self):
        from contextlib import contextmanager

        original = self.endpoint.service.execution

        class LostClose:
            @contextmanager
            def session(self, **kwargs):
                with original.provider.session(**kwargs) as session:
                    yield session
                raise OSError("synthetic private native detail")

        self.endpoint.service.execution = replace(original, provider=LostClose())
        try:
            response = self.client.post(self.path, json=self.command, headers=self.headers)
        finally:
            self.endpoint.service.execution = original
        self.assertEqual(response.status_code, 503, response.text)
        self.assertIn("Inspect the queue", response.text)
        self.assertNotIn("synthetic private native detail", response.text)
        snapshot = self.client.get(self.path, headers=self.headers)
        self.assertEqual(snapshot.status_code, 200, snapshot.text)
        self.assertEqual(len(snapshot.json()["items"]), 1)
        self.assertEqual(snapshot.json()["items"][0]["input_id"], self.command["input_id"])
        self.assertEqual(self.service.get_session(session_id=self.session_id).summary.turn_count, 0)

    def test_pending_endpoint_cannot_pair_foreign_object_home_or_execution(self):
        with self.assertRaises(ValueError):
            AppPendingInputEndpoint(
                home=self.service.app_home / "other",
                session=self.session,
                function_tools=Surface(),
                routing=None,
            )
        with self.assertRaises(ValueError):
            AppPendingInputEndpoint(
                home=self.service.app_home,
                session=self.session,
                function_tools=Surface(),
                routing=None,
                execution=replace(self.service._execution),
            )
