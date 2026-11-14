"""File-approval observation must finish quietly on proved normal owner closure."""

import unittest
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from unittest.mock import patch

from branespace.app.services.agents.tools.artifact_approvals.owner import (
    ComputerArtifactApprovalUnavailable,
)
from branespace.app.services.agents.tools.artifact_approvals.presenter import (
    ComputerArtifactApprovalPresenter,
)
from tests.integration.agents.artifact_approvals import test_approvals as fixture


class ArtifactApprovalTerminalWaitTests(unittest.TestCase):
    setUpClass = classmethod(fixture.ArtifactApprovalTests.setUpClass.__func__)
    initialize_disposable = fixture.ArtifactApprovalTests.initialize_disposable
    initialize_runtime = fixture.ArtifactApprovalTests.initialize_runtime
    storage_arguments = fixture.ArtifactApprovalTests.storage_arguments
    require_current = fixture.ArtifactApprovalTests.require_current
    make_owner = fixture.ArtifactApprovalTests.make_owner

    def setUp(self):
        fixture.ArtifactApprovalTests.setUp(self)
        self.presenter = ComputerArtifactApprovalPresenter(owner=self.owner)
        self.addCleanup(self.presenter.close)
        self.selectors = dict(
            job_id=self.job_id,
            presenter_session_id=self.session.presenter_session_id,
            shell_origin=fixture.ORIGIN,
            command_origin="local.http",
        )

    def retire(self):
        self.registry.retire_tool_operation_session(
            job_id=self.job_id,
            presenter_session_id=self.session.presenter_session_id,
        )

    def test_idle_poll_uses_preliminary_binding_but_new_file_review_reads_fresh(self):
        original = self.registry.run_while_tool_operation_session_active
        checks = []

        def active(_registry, **values):
            checks.append((values.get("preliminary", False), values.get("for_review", False)))
            return original(**values)

        with patch.object(type(self.registry), "run_while_tool_operation_session_active", active):
            idle = self.presenter.wait_for_approval(**self.selectors, after_revision=0, wait_ms=0)
            self.assertEqual(idle.state, "idle")
            self.assertEqual(checks, [(True, False)])
            review = fixture.ArtifactApprovalTests.prepare(self)
            self.presenter._publish("pending", review.approval.payload["approval_id"], review)
            checks.clear()
            result = self.presenter.wait_for_approval(**self.selectors, after_revision=0, wait_ms=0)
            self.assertIs(result.review, review)
            self.assertEqual(checks, [(True, False), (False, True)])

    def test_fresh_binding_denial_withholds_file_review_after_preliminary_success(self):
        from branespace.app.services.governance.local_access.web_shell_presenter import (
            WebShellPresenterUnavailableError,
        )

        review = fixture.ArtifactApprovalTests.prepare(self)
        self.presenter._publish("pending", review.approval.payload["approval_id"], review)
        original = self.registry.run_while_tool_operation_session_active

        def denied_at_delivery(_registry, **values):
            if values.get("for_review"):
                raise WebShellPresenterUnavailableError("fixture_binding_revoked")
            return original(**values)

        with (patch.object(type(self.registry), "run_while_tool_operation_session_active", denied_at_delivery),
              self.assertRaises(ComputerArtifactApprovalUnavailable)):
            self.presenter.wait_for_approval(**self.selectors, after_revision=0, wait_ms=0)

    def during_wait(self, close):
        admitted = Event()
        original = self.presenter._condition.wait

        def wait(*args, **kwargs):
            admitted.set()
            return original(*args, **kwargs)

        with (
            ThreadPoolExecutor(max_workers=1) as pool,
            patch.object(self.presenter._condition, "wait", wait),
        ):
            future = pool.submit(
                self.presenter.wait_for_approval,
                **self.selectors,
                after_revision=0,
                wait_ms=5000,
            )
            self.assertTrue(admitted.wait(5))
            close()
            return future.result(timeout=5)

    def test_admitted_wait_can_read_only_content_free_closed_receipt_after_retirement(self):
        def close():
            self.presenter.close()
            self.retire()

        result = self.during_wait(close)
        self.assertEqual(result.state, "closed")
        self.assertIsNone(result.review)
        self.assertIsNone(result.approval_id)
        self.assertEqual(self.presenter._waiters, 0)
        with self.assertRaises(ComputerArtifactApprovalUnavailable):
            self.presenter.wait_for_approval(**self.selectors, after_revision=0, wait_ms=0)

    def test_new_read_after_close_is_rejected_even_before_session_retirement(self):
        self.presenter.close()
        with self.assertRaises(ComputerArtifactApprovalUnavailable):
            self.presenter.wait_for_approval(**self.selectors, after_revision=0, wait_ms=0)

    def test_revoked_authority_does_not_mint_a_close_receipt(self):
        def close():
            self.retire()
            self.presenter.close()

        with self.assertRaises(ComputerArtifactApprovalUnavailable):
            self.during_wait(close)

    def test_closed_receipt_redacts_pending_identity_and_private_review(self):
        review = fixture.ArtifactApprovalTests.prepare(self)
        self.presenter._publish("pending", review.approval.payload["approval_id"], review)
        self.presenter.close()
        self.assertIsNone(self.presenter._snapshot.approval_id)
        self.assertIsNone(self.presenter._snapshot.review)
