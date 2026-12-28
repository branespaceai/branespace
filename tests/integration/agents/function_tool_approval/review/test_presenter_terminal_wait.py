"""An admitted transport waiter can finish when its live owner closes."""

from __future__ import annotations

import asyncio
import unittest
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import datetime
from threading import Condition, Event, current_thread
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

import httpx

from branespace.app.server.features.agents.agent_sessions.function_tools import (
    AppFunctionToolWebEndpoint,
)
from branespace.app.services.agents.sessions.runtime.function_tool_closed_presentation import (
    retain_approval_closure,
)
from branespace.app.services.agents.sessions.runtime.function_tool_web import (
    FunctionToolWebTurn,
    FunctionToolWebTurnUnavailable,
)
from branespace.app.services.agents.tools.artifact_approvals.presenter import (
    ComputerArtifactApprovalSnapshot,
)
from branespace.app.services.governance.local_access.web_shell_presenter.tool_operation_delivery import (
    FunctionToolPresenterUnavailable,
)
from branespace.app.services.governance.local_access.web_shell_presenter.waiting import ReviewWake
from branespace.surfaces.http.application.asgi import create_asgi_app
from tests.integration.agents.function_tool_approval.review import test_presenter_bridge as fixture
from tests.integration.agents.function_tools.profiles.test_http_presets import AUTHORIZATION
from tests.support.http.agent_presets import services
from tests.support.http.fakes import FakeAuthorityVerifier
from tests.support.substrate.home import sqlite_storage_provider


class FunctionToolPresenterTerminalWaitTests(unittest.TestCase):
    setUp = fixture.FunctionToolOperationPresenterTests.setUp

    def test_published_review_parks_until_decision_without_another_read(self):
        parked, reads = Event(), []
        refresh, wait = self.f.owner.refresh, self.presenter._wake.wait

        def checked():
            reads.append(self.presenter._snapshot.state)
            return refresh()

        def waiting(checkpoint, deadline):
            if current_thread() is self.presenter._thread:
                self.assertEqual(reads, ["idle"])
                self.assertEqual(self.presenter._snapshot.state, "pending")
                self.assertEqual(checkpoint, self.presenter._wake.version())
                parked.set()
            return wait(checkpoint, deadline)

        def browser():
            self.assertTrue(parked.wait(timeout=5))
            snapshot = fixture.FunctionToolOperationPresenterTests.pending(self)
            command = fixture.FunctionToolOperationPresenterTests.command(
                self, snapshot, decision="deny"
            )
            return self.presenter.submit_decision(**command)

        with (
            ThreadPoolExecutor(max_workers=1) as pool,
            patch.object(self.f.owner, "refresh", side_effect=checked),
            patch.object(self.presenter._wake, "wait", side_effect=waiting),
        ):
            response = pool.submit(
                fixture.FunctionToolOperationPresenterTests.browser, self, browser
            )
            result = self.presenter.present(**self.f.command)
            self.assertEqual(response.result(timeout=5).state, "denied")
        self.assertEqual(reads, ["idle"])
        self.assertEqual(result.observation.payload["diagnostic_code"], "approval_denied")
        self.f.assert_no_tool_move()

    def test_nonholding_snapshot_does_not_compete_with_waiters(self):
        self.presenter._waiters = 16
        try:
            value = self.presenter.wait_for_approval(**self.selectors, after_revision=0, wait_ms=0)
            self.assertEqual(value.state, "idle")
            self.assertEqual(self.presenter._waiters, 16)
        finally:
            self.presenter._waiters = 0

    def test_retained_artifact_uncertainty_survives_private_owner_erasure(self):
        owner, values = self.closed_web_owner()
        self.presenter.close()
        owner._artifact_presenter = SimpleNamespace(
            _condition=Condition(),
            _snapshot=ComputerArtifactApprovalSnapshot(3, "pending", str(uuid4())),
            _owner=SimpleNamespace(_uncertain=True),
        )
        retain_approval_closure(owner)
        owner._presenter = owner._tool_session = owner._artifact_presenter = None
        owner._finished.set()
        result = owner.closed_approval_presentation(**values, artifact=True)
        self.assertEqual((result.state, result.revision), ("outcome_unknown", 4))
        self.assertFalse(hasattr(result, "approval_id"))
        self.assertFalse(hasattr(result, "review"))
        self.f.registry.close()
        with self.assertRaises(FunctionToolWebTurnUnavailable):
            owner.closed_approval_presentation(**values, artifact=True)
        self.f.assert_no_tool_move()

    def _web_endpoint(self):
        endpoint = AppFunctionToolWebEndpoint(
            storage_provider=sqlite_storage_provider(self.f.h.home),
            app_home=self.f.h.home,
            plugin_source_roots=(self.f.h.root,),
            mounted_runtime=self.f.h.mounted,
            remote_catalog=None,
            presenter_registry=self.f.registry,
            shell_origin=self.f.parent.shell_origin,
            computer_process_gates=None,
        )
        self.addCleanup(endpoint.close)
        return endpoint

    def _web_app(self, endpoint):
        return create_asgi_app(
            services=replace(
                services(
                    None,
                    verifier=FakeAuthorityVerifier(authority_scope=self.f.parent.authority_scope),
                ),
                function_tool_web_endpoint=endpoint,
            )
        )

    def _approval_request(self):
        headers = AUTHORIZATION | {
            "Branespace-Presenter-Session-Id": self.f.parent.presenter_session_id
        }
        query = {
            "after_revision": 0,
            "wait_ms": 5000,
            "tool_presenter_session_id": self.f.session.presenter_session_id,
        }
        return headers, query

    def test_http_observation_keeps_proved_closure_across_hosted_owner_teardown(self):
        owner, values = self.closed_web_owner()
        endpoint = self._web_endpoint()
        endpoint._owner = lambda **_: owner
        app = self._web_app(endpoint)
        headers, query = self._approval_request()
        paths = [
            f"/api/v1/agent-runs/{self.f.h.job.id}/{suffix}"
            for suffix in ("function-tool-operation-approval", "computer-artifact-approval")
        ]

        async def scenario():
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://fixture"
            ) as client:
                with (
                    patch.object(
                        endpoint, "tool_approval", wraps=endpoint.tool_approval
                    ) as tool_reads,
                    patch.object(
                        endpoint, "artifact_approval", wraps=endpoint.artifact_approval
                    ) as file_reads,
                ):
                    pending = [
                        asyncio.create_task(client.get(path, headers=headers, params=query))
                        for path in paths
                    ]
                    try:
                        async with asyncio.timeout(2):
                            while not tool_reads.call_count or not file_reads.call_count:
                                await asyncio.sleep(0.001)
                        await asyncio.sleep(0.01)
                        self.presenter.close()
                        retain_approval_closure(owner)
                        self.assertIsNotNone(owner._approval_closure)
                        with owner._condition:
                            owner._presenter = owner._tool_session = owner._artifact_presenter = (
                                None
                            )
                            owner._finished.set()
                        results = await asyncio.wait_for(asyncio.gather(*pending), timeout=2)
                        for path, result in zip(paths, results, strict=True):
                            self.assertEqual(result.status_code, 200, result.text)
                            self.assertEqual(result.json()["state"], "closed")
                            self.assertIsNone(result.json()["approval_id"])
                            self.assertIsNone(result.json().get("review"))
                            self.assertIsNone(result.json().get("approval"))
                            # A browser can open its next wait after both live
                            # presenters have gone, even at the last revision.
                            again = await asyncio.wait_for(
                                client.get(
                                    path,
                                    headers=headers,
                                    params=query
                                    | {
                                        "after_revision": result.json()["approval_revision"],
                                    },
                                ),
                                timeout=2,
                            )
                            self.assertEqual(again.status_code, 200, again.text)
                            self.assertEqual(again.json(), result.json())
                        for changes in (
                            {"after_revision": 2},
                            {"tool_presenter_session_id": str(uuid4())},
                        ):
                            denied = await client.get(
                                paths[0], headers=headers, params=query | changes
                            )
                            self.assertEqual(denied.status_code, 503)
                        self.f.registry.close()
                        for path in paths:
                            denied = await client.get(path, headers=headers, params=query)
                            self.assertEqual(denied.status_code, 503)
                    finally:
                        for task in pending:
                            task.cancel()
                        await asyncio.gather(*pending, return_exceptions=True)

        asyncio.run(scenario())
        self.f.assert_no_tool_move()

    def during_wait(self, close, *, revision=0, read=None):
        """Hold one authenticated read outside both owner locks until teardown."""
        admitted, resume = Event(), Event()
        original = self.presenter._active_call

        def active(operation, **values):
            result = original(operation, **values)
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

    def test_pending_review_is_redacted_when_its_admitted_waiter_closes(self):
        review = self.f.owner.prepare(**self.f.command)
        identity = review.approval.payload["approval_id"]
        self.presenter._publish("pending", identity, review)
        snapshot = self.during_wait(self.presenter.close, revision=1)
        self.assert_closed(snapshot, revision=2)
        self.assertIsNone(self.presenter._snapshot.approval_id)
        self.assertIsNone(self.presenter._snapshot.review)
        with sqlite_storage_provider(self.f.h.home).session(readonly=True) as session:
            self.assertEqual(
                session.tool_approvals.get_by_id(identity).payload["state"], "prepared"
            )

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

    def closed_web_owner(self):
        # Retain the real Run, registry, child and explicit presenter receipt.
        # Only the outer Web thread's already-composed state is supplied here.
        owner = object.__new__(FunctionToolWebTurn)
        owner._home, owner._presenters = self.f.h.home, self.f.registry
        owner._surface = dict(
            authority_scope=self.f.parent.authority_scope,
            shell_origin=self.f.parent.shell_origin,
            presenter_session_id=self.f.parent.presenter_session_id,
        )
        owner._mounted = SimpleNamespace(
            computer_resources=SimpleNamespace(
                host_generation_id=self.f.h.binding.payload["host_generation_id"]
            )
        )
        owner._condition, owner._stop, owner._finished = Condition(), Event(), Event()
        owner._wake = ReviewWake(owner._condition)
        self.addCleanup(owner._wake.close)
        self.addCleanup(
            self.presenter._wake.subscribe(
                lambda: owner._wake.signal("publication"),
            )
        )
        owner._turn = SimpleNamespace(job_id=self.f.h.job.id, run_id=self.f.h.run.id)
        owner._presenter, owner._tool_session = self.presenter, self.f.session
        owner._artifact_presenter = None
        values = dict(
            job_id=self.f.h.job.id,
            tool_presenter_session_id=self.f.session.presenter_session_id,
            after_revision=0,
            wait_ms=0,
            **owner._surface,
        )
        return owner, values

    def test_closed_observation_rejects_wrong_selector_and_retired_parent(self):
        owner, values = self.closed_web_owner()
        self.presenter.close()
        for change in (
            {"job_id": str(uuid4())},
            {"after_revision": 2},
            {"after_revision": -1},
            {"after_revision": True},
            {"wait_ms": 30_001},
            {"tool_presenter_session_id": str(uuid4())},
            {"presenter_session_id": str(uuid4())},
            {"shell_origin": "http://127.0.0.1:9999"},
        ):
            with self.subTest(change=change), self.assertRaises(FunctionToolWebTurnUnavailable):
                owner.closed_approval_presentation(**(values | change))
        self.f.registry.close()
        with self.assertRaises(FunctionToolWebTurnUnavailable):
            owner.closed_approval_presentation(**values)
        self.f.assert_no_tool_move()
