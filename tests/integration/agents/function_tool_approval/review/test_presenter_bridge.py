"""A real Run owner parks while a separate synthetic browser thread decides."""

from __future__ import annotations

import copy
import pickle
import unittest
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from unittest.mock import patch
from uuid import uuid4

from branespace.app.services.agents.tools.authority.operation_approval import (
    FunctionToolOperationApprovalOutcomeUnknown,
)
from branespace.app.services.governance.local_access.web_shell_presenter.tool_operation_delivery import (
    FunctionToolOperationPresenter,
    FunctionToolPresenterUnavailable,
)
from branespace.kernel.domain.tools.agent.authority.approvals import ToolOperationApproval
from tests.integration.agents.function_tool_approval.review import test_remote_review as fixture
from tests.support.extensions.mcp_gateway import fault_server, reply


class FunctionToolOperationPresenterTests(unittest.TestCase):
    def setUp(self):
        self.f = fixture.RemoteToolOperationReviewTests()
        self.addCleanup(self.f.doCleanups)
        self.f.setUp()
        self.presenter = FunctionToolOperationPresenter(approvals=self.f.owner)
        self.addCleanup(self.presenter.close)
        self.selectors = {
            "command_origin": "local.http",
            "job_id": self.f.h.job.id,
            "presenter_session_id": self.f.session.presenter_session_id,
            "shell_origin": self.f.session.shell_origin,
        }

    def pending(self):
        return self.presenter.wait_for_approval(**self.selectors, after_revision=0, wait_ms=5000)

    def command(self, snapshot, *, decision="approve"):
        return {
            **self.selectors,
            "approval_revision": snapshot.approval_revision,
            "approval_id": snapshot.approval_id,
            "run_id": self.f.h.run.id,
            "worker_generation": self.f.h.worker,
            "idempotency_key": str(uuid4()),
            "proof": self.f.proof(snapshot.review, decision=decision),
            "wait_ms": 5000,
        }

    def browser(self, callback):
        try:
            return callback()
        except BaseException:
            self.presenter.close()
            raise

    def test_browser_decision_resumes_real_mcp_execution_on_the_run_thread(self):
        def browser():
            snapshot = self.pending()
            self.assertEqual(snapshot.state, "pending")
            command = self.command(snapshot)
            receipt = self.presenter.submit_decision(**command)
            self.assertEqual(receipt.state, "approved")
            return receipt

        with ThreadPoolExecutor(max_workers=1) as pool:
            response = pool.submit(self.browser, browser)
            try:
                approved = self.presenter.present(**self.f.command)
            finally:
                receipt = response.result(timeout=10)
        self.assertIs(type(approved), ToolOperationApproval)
        self.assertEqual(approved.payload["approval_id"], receipt.approval_id)
        with fault_server(
            self.f.base.base.http,
            lambda body, _: reply(
                body,
                {
                    "content": [{"type": "text", "text": "private bridge result"}],
                },
            ),
        ) as seen:
            result = self.f.base.executor.invoke(**self.f.command, approval=approved)
        self.assertEqual(len(seen), 1)
        self.assertEqual(result.observation.payload["settlement"], "succeeded")
        snapshot = self.presenter.wait_for_approval(**self.selectors, after_revision=0, wait_ms=0)
        self.assertEqual(snapshot.state, "approved")
        self.assertIsNone(snapshot.review)
        for changes in (
            {"command_origin": "plugin"},
            {"job_id": str(uuid4())},
            {"shell_origin": "http://127.0.0.1:9876"},
        ):
            with self.assertRaises(FunctionToolPresenterUnavailable):
                self.presenter.wait_for_approval(
                    **(self.selectors | changes), after_revision=0, wait_ms=0
                )

    def test_wait_timeout_leaves_request_pending_and_denial_replay_is_metadata_only(self):
        def browser():
            snapshot = self.pending()
            resumed = self.presenter.wait_for_approval(
                **self.selectors,
                after_revision=snapshot.approval_revision,
                wait_ms=20,
            )
            self.assertEqual(resumed, snapshot)
            command = self.command(snapshot, decision="deny")
            receipt = self.presenter.submit_decision(**command)
            self.assertEqual(receipt.state, "denied")
            self.assertEqual(self.presenter.submit_decision(**command), receipt)
            return snapshot

        with ThreadPoolExecutor(max_workers=1) as pool:
            response = pool.submit(self.browser, browser)
            try:
                refused = self.presenter.present(**self.f.command)
            finally:
                snapshot = response.result(timeout=10)
        self.assertEqual(refused.observation.payload["diagnostic_code"], "approval_denied")
        self.assertEqual(self.f.owner._read_approval(snapshot.approval_id).payload["revision"], 2)
        self.f.assert_no_tool_move()

    def test_refresh_discards_the_shared_run_facts_immediately_before_waiting(self):
        from branespace.app.services.agents.tools.preparation.observations import (
            PreparationObservations,
        )

        storage, admission = self.f.h.run_storage, self.f.h.admission
        refresh, refreshed, waited = self.f.owner.refresh, [], []
        with PreparationObservations(
            provider=storage.provider, history=storage.history, require_local=lambda: None
        ) as observed:

            def refresh_and_read():
                result = refresh()
                with storage.read("fixture_wait_observation") as phase:
                    self.assertIs(phase.session._prompt_observations, observed)
                    observed.read_in_session(
                        phase.session,
                        "fixture-wait-catalog",
                        phase.session.connections.list_records,
                        dependency="catalog",
                    )
                self.assertIn("fixture-wait-catalog", observed._prompt_answers)
                refreshed.append(True)
                return result

            def wait(*args):
                self.assertEqual(refreshed, [True])
                self.assertEqual(observed._prompt_answers, {})
                observed.require_open()
                waited.append(True)
                raise RuntimeError("fixture stopped at the human wait")

            with storage.observe_prompt(observed):
                admission._prompt_observations = admission._history_observations = observed
                try:
                    with (
                        patch.object(self.f.owner, "refresh", refresh_and_read),
                        patch.object(self.presenter._wake, "wait", wait),
                        self.assertRaisesRegex(RuntimeError, "fixture stopped"),
                    ):
                        self.presenter.present(**self.f.command)
                finally:
                    admission._prompt_observations = admission._history_observations = None
            observed.require_open()
        self.assertEqual(waited, [True])
        self.f.assert_no_tool_move()

    def test_rejected_proof_can_be_replaced_but_an_idempotency_key_cannot_change_request(self):
        def browser():
            snapshot = self.pending()
            valid = self.command(snapshot)
            wrong = valid | {
                "proof": self.f.proof(snapshot.review, shell_origin="http://127.0.0.1:9876")
            }
            self.assertEqual(self.presenter.submit_decision(**wrong).state, "rejected")
            with self.assertRaises(FunctionToolPresenterUnavailable):
                self.presenter.submit_decision(**valid)
            fresh = self.presenter.wait_for_approval(
                **self.selectors, after_revision=snapshot.approval_revision, wait_ms=5000
            )
            self.assertGreater(fresh.approval_revision, snapshot.approval_revision)
            self.assertEqual(fresh.review, snapshot.review)
            with self.assertRaises(FunctionToolPresenterUnavailable):
                self.presenter.submit_decision(**(valid | {"idempotency_key": str(uuid4())}))
            good = self.command(fresh)
            initial = self.presenter.submit_decision(**(good | {"wait_ms": 0}))
            self.assertIn(initial.state, ("pending", "approved"))
            self.assertEqual(self.presenter.submit_decision(**good).state, "approved")

        with ThreadPoolExecutor(max_workers=1) as pool:
            response = pool.submit(self.browser, browser)
            try:
                approved = self.presenter.present(**self.f.command)
            finally:
                response.result(timeout=10)
        self.assertEqual(approved.payload["state"], "approved")
        self.f.assert_no_tool_move()
        with self.assertRaises(FunctionToolPresenterUnavailable):
            FunctionToolOperationPresenter(approvals=self.f.owner)
        for copier in (copy.copy, copy.deepcopy, pickle.dumps):
            with self.assertRaises(TypeError):
                copier(self.presenter)

    def test_explicit_host_shutdown_wakes_owner_and_never_fabricates_denial(self):
        parked = Event()
        original_wait = self.presenter._wake.wait

        def wait(*args):
            parked.set()
            return original_wait(*args)

        def browser():
            snapshot = self.pending()
            self.assertTrue(parked.wait(timeout=5))
            self.presenter.close()
            return snapshot

        with (
            ThreadPoolExecutor(max_workers=1) as pool,
            patch.object(self.presenter._wake, "wait", side_effect=wait),
        ):
            response = pool.submit(self.browser, browser)
            try:
                with self.assertRaises(FunctionToolPresenterUnavailable):
                    self.presenter.present(**self.f.command)
            finally:
                snapshot = response.result(timeout=10)
        self.assertEqual(
            self.f.owner._read_approval(snapshot.approval_id).payload["state"], "prepared"
        )
        self.assertIsNone(
            self.f.registry.resolve_tool_operation_session(
                job_id=self.f.h.job.id,
                presenter_session_id=self.f.session.presenter_session_id,
            )
        )
        self.f.assert_no_tool_move()

    def test_lost_approval_acknowledgement_reaches_browser_without_retry_or_dispatch(self):
        original = self.f.owner._read_approval

        def read(identity, *, phase=None):
            value = original(identity, phase=phase)
            if (
                value is not None
                and not self.f.h.connection.in_transaction
                and value.payload["state"] == "approved"
            ):
                raise OSError("synthetic lost approval readback")
            return value

        def browser():
            snapshot = self.pending()
            command = self.command(snapshot)
            receipt = self.presenter.submit_decision(**command)
            self.assertEqual(receipt.state, "outcome_unknown")
            self.assertEqual(self.presenter.submit_decision(**command), receipt)
            current = self.presenter.wait_for_approval(
                **self.selectors, after_revision=0, wait_ms=0
            )
            self.assertEqual(current.state, "outcome_unknown")
            self.assertIsNone(current.review)
            return snapshot

        with (
            ThreadPoolExecutor(max_workers=1) as pool,
            patch.object(self.f.owner, "_read_approval", side_effect=read),
        ):
            response = pool.submit(self.browser, browser)
            try:
                with self.assertRaises(FunctionToolOperationApprovalOutcomeUnknown):
                    self.presenter.present(**self.f.command)
            finally:
                snapshot = response.result(timeout=10)
        self.assertEqual(original(snapshot.approval_id).payload["state"], "approved")
        self.f.assert_no_tool_move()
