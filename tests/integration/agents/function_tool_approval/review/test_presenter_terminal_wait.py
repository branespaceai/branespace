"""An admitted transport waiter can finish when its live owner closes."""

from __future__ import annotations

import unittest
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import datetime
from threading import Event
from unittest.mock import Mock, patch
from uuid import uuid4

from fastapi.testclient import TestClient

from branespace.app.server.features.agents.agent_sessions.function_tools import (
    AppFunctionToolWebEndpoint,
)
from branespace.app.services.governance.local_access.web_shell_presenter.tool_operation_delivery import (
    FunctionToolPresenterUnavailable,
)
from branespace.surfaces.http.application.asgi import create_asgi_app
from tests.integration.agents.function_tool_approval.review import test_presenter_bridge as fixture
from tests.integration.agents.function_tools.profiles.test_http_presets import (
    AUTHORIZATION,
    services,
)
from tests.support.http.fakes import FakeAuthorityVerifier


class FunctionToolPresenterTerminalWaitTests(unittest.TestCase):
    setUp = fixture.FunctionToolOperationPresenterTests.setUp

    def during_wait(self, close, *, revision=0, read=None):
        """Hold one authenticated read outside both owner locks until teardown."""
        admitted, resume = Event(), Event()
        original = self.presenter._active_call

        def active(operation):
            result = original(operation)
            if not admitted.is_set():
                admitted.set()
                self.assertTrue(resume.wait(timeout=5))
            return result

        def wait():
            if read is not None:
                return read()
            return self.presenter.wait_for_approval(
                **self.selectors, after_revision=revision, wait_ms=5000
            )

        with (
            ThreadPoolExecutor(max_workers=1) as pool,
            patch.object(self.presenter, "_active_call", side_effect=active),
        ):
            response = pool.submit(wait)
            try:
                self.assertTrue(admitted.wait(timeout=5))
                close()
            finally:
                resume.set()
            return response.result(timeout=5)

    def assert_closed(self, snapshot, *, revision):
        self.assertEqual(snapshot.state, "closed")
        self.assertEqual(snapshot.approval_revision, revision)
        self.assertIsNone(snapshot.approval_id)
        self.assertIsNone(snapshot.review)
        self.assertIsNone(
            self.f.registry.resolve_tool_operation_session(
                job_id=self.f.h.job.id,
                presenter_session_id=self.f.session.presenter_session_id,
            )
        )
        self.f.assert_no_tool_move()

    def test_admitted_idle_wait_finishes_after_authority_retirement(self):
        snapshot = self.during_wait(self.presenter.close)
        self.assert_closed(snapshot, revision=1)
        # The content-free receipt is not a lease for a new read or wrong selector.
        for changes in (
            {},
            {"job_id": str(uuid4())},
            {"presenter_session_id": str(uuid4())},
            {"shell_origin": "http://127.0.0.1:9876"},
            {"command_origin": "plugin"},
        ):
            with self.subTest(changes=changes), self.assertRaises(FunctionToolPresenterUnavailable):
                self.presenter.wait_for_approval(
                    **(self.selectors | changes), after_revision=0, wait_ms=0
                )
        self.assertEqual(self.presenter._waiters, 0)

    def test_new_read_is_rejected_before_the_closed_child_is_retired(self):
        original = self.f.owner.close

        def retire():
            self.assertIsNotNone(
                self.f.registry.resolve_tool_operation_session(
                    job_id=self.f.h.job.id,
                    presenter_session_id=self.f.session.presenter_session_id,
                )
            )
            with self.assertRaises(FunctionToolPresenterUnavailable):
                self.presenter.wait_for_approval(**self.selectors, after_revision=0, wait_ms=0)
            original()

        with patch.object(self.f.owner, "close", side_effect=retire):
            self.presenter.close()
        self.f.assert_no_tool_move()

    def test_pending_review_is_redacted_when_its_admitted_waiter_closes(self):
        review = self.f.owner.prepare(**self.f.command)
        identity = review.approval.payload["approval_id"]
        self.presenter._publish("pending", identity, review)
        snapshot = self.during_wait(self.presenter.close, revision=1)
        self.assert_closed(snapshot, revision=2)
        self.assertIsNone(self.presenter._snapshot.approval_id)
        self.assertIsNone(self.presenter._snapshot.review)
        self.assertEqual(self.f.owner._store.get_by_id(identity).payload["state"], "prepared")

    def test_revocation_before_close_withholds_the_waiter_receipt(self):
        def revoke_and_close():
            self.assertTrue(
                self.f.registry.retire_tool_operation_session(
                    job_id=self.f.h.job.id,
                    presenter_session_id=self.f.session.presenter_session_id,
                )
            )
            self.presenter.close()

        with self.assertRaises(FunctionToolPresenterUnavailable):
            self.during_wait(revoke_and_close)
        self.assertIsNone(self.presenter._closed_receipt)
        self.f.assert_no_tool_move()

    def test_expiry_before_close_withholds_the_waiter_receipt(self):
        def expire_and_close():
            self.f.h.now = datetime.fromisoformat(self.f.session.expires_at)
            self.presenter.close()

        with self.assertRaises(FunctionToolPresenterUnavailable):
            self.during_wait(expire_and_close)
        self.assertIsNone(self.presenter._closed_receipt)
        self.f.assert_no_tool_move()

    def test_failed_close_check_retires_authority_without_a_receipt(self):
        def fail_and_close():
            with (
                patch.object(
                    type(self.f.registry),
                    "run_while_tool_operation_session_active",
                    side_effect=RuntimeError("fixture_close_check_failed"),
                ),
            ):
                self.presenter.close()

        with self.assertRaises(FunctionToolPresenterUnavailable):
            self.during_wait(fail_and_close)
        self.assertTrue(self.presenter._closed)
        self.assertIsNone(self.presenter._closed_receipt)
        self.assertIsNone(
            self.f.registry.resolve_tool_operation_session(
                job_id=self.f.h.job.id,
                presenter_session_id=self.f.session.presenter_session_id,
            )
        )
        self.f.assert_no_tool_move()

    def test_http_admitted_poll_returns_closed_without_request_or_approval_contents(self):
        endpoint = AppFunctionToolWebEndpoint(
            app_home=self.f.h.home,
            plugin_source_roots=(self.f.h.root,),
            mounted_runtime=self.f.h.mounted,
            remote_catalog=None,
            presenter_registry=self.f.registry,
            shell_origin=self.f.parent.shell_origin,
            computer_process_gates=None,
        )
        self.addCleanup(endpoint.close)
        owner = Mock()
        owner.tool_presentation.return_value = (self.presenter, self.f.session)
        client = TestClient(
            create_asgi_app(
                services=replace(
                    services(
                        None,
                        verifier=FakeAuthorityVerifier(
                            authority_scope=self.f.parent.authority_scope
                        ),
                    ),
                    function_tool_web_endpoint=endpoint,
                )
            )
        )
        self.addCleanup(client.close)
        path = f"/api/v1/agent-runs/{self.f.h.job.id}/function-tool-operation-approval"
        headers = AUTHORIZATION | {
            "Branespace-Presenter-Session-Id": self.f.parent.presenter_session_id
        }
        query = {
            "after_revision": 0,
            "wait_ms": 5000,
            "tool_presenter_session_id": self.f.session.presenter_session_id,
        }
        with patch.object(endpoint, "_owner", return_value=owner):
            response = self.during_wait(
                self.presenter.close,
                read=lambda: client.get(path, headers=headers, params=query),
            )
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(response.headers.get("cache-control"), "no-store")
            self.assertEqual(
                response.json(),
                {
                    "job_id": self.f.h.job.id,
                    "presenter_session_id": self.f.session.presenter_session_id,
                    "state": "closed",
                    "approval_revision": 1,
                    "approval_id": None,
                    "approval": None,
                    "rendering": None,
                    "remember_scopes": [],
                },
            )
            fresh = client.get(path, headers=headers, params=query | {"wait_ms": 0})
        self.assertEqual(fresh.status_code, 503)
        self.f.assert_no_tool_move()

    def test_concurrent_close_publishes_one_receipt_before_owner_retirement(self):
        published, retiring = Event(), Event()
        original_close = self.presenter._close_delivery
        original_owner_close = self.f.owner.close

        def delivery(*, deliver_receipt):
            original_close(deliver_receipt=deliver_receipt)
            if deliver_receipt:
                published.set()
                self.assertTrue(retiring.wait(timeout=5))

        def owner_close():
            retiring.set()
            return original_owner_close()

        def competing_close():
            self.assertTrue(published.wait(timeout=5))
            # present() finally can attempt this while close still holds the
            # registry lock. The receipt must already exist and stay unchanged.
            self.f.owner.close()
            self.presenter.close()

        def close():
            with (
                ThreadPoolExecutor(max_workers=1) as pool,
                patch.object(self.presenter, "_close_delivery", side_effect=delivery),
                patch.object(self.f.owner, "close", side_effect=owner_close),
            ):
                concurrent = pool.submit(competing_close)
                self.presenter.close()
                concurrent.result(timeout=5)
            self.presenter.close()

        snapshot = self.during_wait(close)
        self.assert_closed(snapshot, revision=1)
        self.assertEqual(self.presenter._snapshot.approval_revision, 1)
