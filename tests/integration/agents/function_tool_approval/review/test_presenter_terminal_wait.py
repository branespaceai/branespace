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
from fastapi.testclient import TestClient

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
from tests.integration.agents.function_tools.profiles.test_http_presets import (
    AUTHORIZATION,
    services,
)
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

    def test_idle_reads_are_preliminary_but_review_delivery_rechecks_authority(self):
        original = self.f.registry.run_while_tool_operation_session_active
        checks = []

        def active(_registry, **values):
            checks.append((values.get("preliminary", False), values.get("for_review", False)))
            return original(**values)

        with patch.object(type(self.f.registry), "run_while_tool_operation_session_active", active):
            idle = self.presenter.wait_for_approval(**self.selectors, after_revision=0, wait_ms=0)
            self.assertEqual(idle.state, "idle")
            self.assertEqual(checks, [(True, False)])
            review = self.f.owner.prepare(**self.f.command)
            self.presenter._publish("pending", review.approval.payload["approval_id"], review)
            checks.clear()
            result = self.presenter.wait_for_approval(**self.selectors, after_revision=0, wait_ms=0)
            self.assertIs(result.review, review)
            self.assertEqual(checks, [(True, False), (False, True)])

    def test_remembered_active_binding_cannot_deliver_a_review_after_fresh_denial(self):
        from branespace.app.services.governance.local_access.web_shell_presenter import (
            WebShellPresenterUnavailableError,
        )

        review = self.f.owner.prepare(**self.f.command)
        self.presenter._publish("pending", review.approval.payload["approval_id"], review)
        original = self.f.registry.run_while_tool_operation_session_active

        def denied_at_delivery(_registry, **values):
            if values.get("for_review"):
                raise WebShellPresenterUnavailableError("fixture_binding_revoked")
            return original(**values)

        with (
            patch.object(
                type(self.f.registry), "run_while_tool_operation_session_active", denied_at_delivery
            ),
            self.assertRaises(FunctionToolPresenterUnavailable),
        ):
            self.presenter.wait_for_approval(**self.selectors, after_revision=0, wait_ms=0)
        self.f.assert_no_tool_move()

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

    def test_retention_cannot_invent_missing_owner_closure_proof(self):
        owner, values = self.closed_web_owner()
        self.f.registry.retire_tool_operation_session(
            job_id=self.f.h.job.id, presenter_session_id=self.f.session.presenter_session_id
        )
        self.presenter.close()
        self.assertIsNone(self.presenter._closed_receipt)
        retain_approval_closure(owner)
        self.assertIsNone(getattr(owner, "_approval_closure", None))
        owner._presenter = owner._tool_session = owner._artifact_presenter = None
        owner._finished.set()
        with self.assertRaises(FunctionToolWebTurnUnavailable):
            owner.closed_approval_presentation(**values)
        self.f.assert_no_tool_move()

    def test_http_observation_keeps_proved_closure_across_hosted_owner_teardown(self):
        owner, values = self.closed_web_owner()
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
        endpoint._owner = lambda **_: owner
        app = create_asgi_app(
            services=replace(
                services(
                    None,
                    verifier=FakeAuthorityVerifier(authority_scope=self.f.parent.authority_scope),
                ),
                function_tool_web_endpoint=endpoint,
            )
        )
        headers = AUTHORIZATION | {
            "Branespace-Presenter-Session-Id": self.f.parent.presenter_session_id
        }
        query = {
            "after_revision": 0,
            "wait_ms": 5000,
            "tool_presenter_session_id": self.f.session.presenter_session_id,
        }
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

    def test_http_closed_projection_requires_the_known_hosted_owner(self):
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
        owner, _ = self.closed_web_owner()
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
        with patch.object(endpoint, "_owner", return_value=owner) as lookup:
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
            lookup.side_effect = FunctionToolWebTurnUnavailable()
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

    def test_parent_can_inspect_owned_closed_channels_without_child_authority(self):
        owner, values = self.closed_web_owner()
        self.presenter.close()
        for artifact in (False, True):
            with self.subTest(artifact=artifact):
                result = owner.closed_approval_presentation(**values, artifact=artifact)
                self.assertEqual((result.state, result.revision), ("closed", 1))
                self.assertEqual(result.run_id, self.f.h.run.id)
                self.assertEqual(result.worker_generation, self.f.h.worker)
        with self.assertRaises(FunctionToolPresenterUnavailable):
            self.presenter.wait_for_approval(**self.selectors, after_revision=0, wait_ms=0)
        self.f.assert_no_tool_move()

    def test_closed_observation_requires_proof_not_missing_child_authority(self):
        owner, values = self.closed_web_owner()
        with self.assertRaises(FunctionToolWebTurnUnavailable):
            owner.closed_approval_presentation(**values)
        self.f.registry.retire_tool_operation_session(
            job_id=self.f.h.job.id, presenter_session_id=self.f.session.presenter_session_id
        )
        self.presenter.close()
        self.assertIsNone(self.presenter._closed_receipt)
        for artifact in (False, True):
            with self.subTest(artifact=artifact), self.assertRaises(FunctionToolWebTurnUnavailable):
                owner.closed_approval_presentation(**values, artifact=artifact)
        self.f.assert_no_tool_move()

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

    def test_closed_observation_preserves_independent_file_uncertainty(self):
        owner, values = self.closed_web_owner()
        self.presenter.close()
        for state, uncertain in (("outcome_unknown", False), ("pending", True)):
            with self.subTest(state=state, uncertain=uncertain):
                owner._artifact_presenter = SimpleNamespace(
                    _condition=Condition(),
                    _snapshot=ComputerArtifactApprovalSnapshot(3, state, str(uuid4())),
                    _owner=SimpleNamespace(_uncertain=uncertain),
                )
                result = owner.closed_approval_presentation(**values, artifact=True)
                self.assertEqual(result.state, "outcome_unknown")
                self.assertGreaterEqual(result.revision, 3)
                self.assertFalse(hasattr(result, "approval_id"))
                self.assertFalse(hasattr(result, "review"))
        self.f.assert_no_tool_move()
