"""Selected personal tool review and consent through actual host owners."""

import os
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import replace
from datetime import datetime, timedelta
from threading import Event
from unittest.mock import patch
from uuid import uuid4

from branespace.app.services.agents.runs.function_tools.execution.cli_presenter import (
    FunctionToolCliOperationPresenter,
)
from branespace.app.services.agents.runs.function_tools.execution.persistence import RunStorage
from branespace.app.services.agents.tools.authority.admission import FunctionToolAdmissionError
from branespace.app.services.agents.tools.authority.operation_approval import (
    FunctionToolOperationApprovalOutcomeUnknown,
    FunctionToolOperationApprovals,
    FunctionToolOperationApprovalUnavailable,
)
from branespace.app.services.agents.tools.execution.operations import ToolInvocationJournalError
from branespace.app.services.governance.local_access.web_shell_presenter import (
    InMemoryWebShellPresenterRegistry,
    WebShellPresenterBootstrap,
    WebShellPresenterProofRejectedError,
)
from branespace.app.services.governance.local_access.web_shell_presenter.tool_operation_delivery import (
    FunctionToolOperationPresenter,
)
from branespace.kernel.ports.substrate.transactions import (
    TransactionCommitOutcomeUnknownError,
    TransactionCommittedCleanupError,
)
from tests.integration.agents.function_tool_approval.review import test_cli_review as cli_review
from tests.integration.agents.function_tool_approval.review import test_remote_review as web_review
from tests.integration.agents.function_tools.storage import test_typed as typed


class SelectedReviewFixture(typed.SelectedTypedFixture):
    proof = web_review.RemoteToolOperationReviewTests.proof
    terminal = cli_review.FunctionToolCliReviewTests.terminal

    def arrange(self, *, cli=False, create_owner=True):
        super().arrange()
        self.prepare_execution(with_fixture_approval=False)
        self.now = datetime.fromisoformat(typed.authority.NOW)
        self.journal._utc_now = lambda: self.now
        self.registry = InMemoryWebShellPresenterRegistry(
            host_generation_id=self.outer.payload["host_generation_id"],
            shell_origin="http://127.0.0.1:8766",
            actor_id="local.node.operator",
            authority_scope="app_home:" + str(self.home),
            utc_now=lambda: self.now,
        )
        self.addCleanup(self.registry.close)
        coordinates = {
            "shell_origin": "http://127.0.0.1:8766",
            "actor_id": "local.node.operator",
            "authority_scope": "app_home:" + str(self.home),
            "host_generation_id": self.outer.payload["host_generation_id"],
        }
        parent = self.registry.redeem(
            bootstrap=WebShellPresenterBootstrap(handoff_code=self.registry.handoff_code),
            **coordinates,
        )
        self.parent = self.registry.resolve_session(
            presenter_session_id=parent.presenter_session_id, **coordinates
        )
        self.session = self.registry.issue_tool_operation_session(
            parent=self.parent,
            job_id=self.parents["job_id"],
            expires_at=typed.authority.DEADLINE,
        )
        if create_owner:
            self.owner = self.new_owner(cli=cli)
            self.addCleanup(self.owner.close)
        if cli:
            self.presenter = FunctionToolCliOperationPresenter(approvals=self.owner)
            self.addCleanup(self.presenter.close)
            self.displays = []
        self.command = {
            "proposal": self.proposal.handle,
            "tool": self.proposal.tool,
            "arguments": self.proposal.arguments,
        }

    def new_owner(self, *, cli=False, **changes):
        arguments = dict(
            admission=self.gate,
            journal=self.journal,
            custody=self.custody,
            read_typed_review=self.typed_review,
        )
        if cli:
            return FunctionToolOperationApprovals.for_controlling_terminal(**(arguments | changes))
        return FunctionToolOperationApprovals(
            **(
                arguments
                | dict(
                    presenters=self.registry, presenter_session_id=self.session.presenter_session_id
                )
                | changes
            )
        )

    def typed_review(self, binding, arguments):
        self.assertEqual(binding, self.bindings.bindings[0])
        return "fixture.private-document-collection", arguments

    def assert_no_tool_move(self):
        self.assertEqual(len(self.move_rows()), 1)
        self.assertEqual(self.provider_calls, [])

    def retire_presenter(self):
        self.registry.retire_tool_operation_session(
            job_id=self.parents["job_id"], presenter_session_id=self.session.presenter_session_id
        )


class SelectedReviewContract(SelectedReviewFixture):
    def test_unknown_transaction_outcome_during_observation_still_closes_the_owner(self):
        self.arrange()
        review = self.owner.prepare(**self.command)
        with (
            patch.object(
                self.owner, "_read_approval", side_effect=TransactionCommitOutcomeUnknownError()
            ),
            self.assertRaises(FunctionToolOperationApprovalOutcomeUnknown),
        ):
            self.owner.refresh()
        self.assertTrue(self.owner._closed.is_set())
        with self.assertRaises(FunctionToolOperationApprovalUnavailable):
            self.owner.decide(self.proof(review))
        self.assert_no_tool_move()

    def test_unavailable_submission_needs_a_new_explicit_command_after_recovery(self):
        self.assert_presenter_recovers(submit_while_unavailable=True)

    def assert_presenter_recovers(self, *, submit_while_unavailable):
        self.arrange()
        presenter = FunctionToolOperationPresenter(approvals=self.owner)
        self.addCleanup(presenter.close)
        interrupted, observed, recovered = Event(), Event(), Event()
        read = self.owner._read_approval
        selectors = dict(
            command_origin="local.http",
            job_id=self.parents["job_id"],
            presenter_session_id=self.session.presenter_session_id,
            shell_origin=self.session.shell_origin,
        )

        def observe(identity, *, phase=None):
            if interrupted.is_set() and not recovered.is_set():
                observed.set()
                raise OSError("read unavailable")
            return read(identity, phase=phase)

        def browser():
            try:
                snapshot = presenter.wait_for_approval(**selectors, after_revision=0, wait_ms=5000)
                self.assertEqual(snapshot.state, "pending")
                interrupted.set()
                presenter._wake.signal("reconciliation")
                self.assertTrue(observed.wait(5))
                self.assertFalse(self.owner._closed.is_set())
                command = dict(
                    **selectors,
                    approval_revision=snapshot.approval_revision,
                    approval_id=snapshot.approval_id,
                    run_id=self.parents["run_id"],
                    worker_generation=self.parents["worker_generation"],
                    idempotency_key=str(uuid4()),
                    proof=self.proof(snapshot.review),
                    wait_ms=5000,
                )
                if submit_while_unavailable:
                    unavailable = presenter.submit_decision(**command)
                    self.assertEqual(unavailable.state, "unavailable")
                    self.assertEqual(presenter.submit_decision(**command), unavailable)
                    self.assertEqual(self.provider_calls, [])
                    self.assertFalse(self.owner._closed.is_set())
                    command["idempotency_key"] = str(uuid4())
                recovered.set()
                receipt = presenter.submit_decision(**command)
                self.assertEqual(receipt.state, "approved")
                return snapshot
            except BaseException:
                recovered.set()
                presenter.close()
                raise

        with (
            patch.object(self.owner, "_read_approval", side_effect=observe),
            ThreadPoolExecutor(max_workers=1) as pool,
        ):
            waiting = pool.submit(browser)
            try:
                self.approved = presenter.present(**self.command)
            finally:
                snapshot = waiting.result(timeout=8)
        self.assertEqual(self.approved.payload["approval_id"], snapshot.approval_id)
        self.assertEqual(
            self.approved.payload["deadline"], snapshot.review.approval.payload["deadline"]
        )
        self.assert_no_tool_move()
        self.invoke()
        self.assertEqual(len(self.provider_calls), 1)
        self.assertEqual(self.release()[-1]["kind"], "success")

    def assert_cli_reentry_refusal(self, change, state, diagnostic):
        self.arrange(cli=True)

        def approve():
            change()
            return True

        with self.terminal(approve):
            result = self.presenter.present(**self.command)
        self.assertEqual(result.observation.payload["diagnostic_code"], diagnostic)
        self.assertEqual(self.owner._last_acknowledged.payload["state"], state)
        self.assertIsNone(self.run_storage._phase)
        self.assert_no_tool_move()

    def test_cli_decision_observes_expiry_after_human_reentry(self):
        def expire():
            self.now += timedelta(minutes=3)

        self.assert_cli_reentry_refusal(expire, "expired", "approval_expired")

    def assert_cli_decision_completion_failure(self, error):
        self.arrange(cli=True)
        write, reentered, failed = RunStorage.write, [], []

        def approve():
            reentered.append(True)
            return True

        @contextmanager
        def lose_completion(owner, operation):
            with write(owner, operation) as phase:
                yield phase
            if reentered:
                failed.append(True)
                raise error("synthetic decision completion unavailable")

        with (
            self.terminal(approve),
            patch.object(RunStorage, "write", lose_completion),
            self.assertRaises(FunctionToolOperationApprovalOutcomeUnknown),
        ):
            self.presenter.present(**self.command)
        self.assertEqual(failed, [True])
        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            (record,) = reader.tool_approvals.list_for_run(self.parents["run_id"])
        self.assertEqual(record.payload["state"], "approved")
        self.assertIsNone(self.owner._approved)
        self.assertIsNone(self.run_storage._phase)
        self.assertTrue(self.owner._closed.is_set())
        with self.assertRaises(FunctionToolOperationApprovalUnavailable):
            self.owner.decide_from_controlling_terminal()
        self.assert_no_tool_move()

    def test_cli_decision_lost_commit_ack_never_replays_or_grants_dispatch(self):
        self.assert_cli_decision_completion_failure(TransactionCommitOutcomeUnknownError)

    def test_cli_decision_failed_cleanup_never_replays_or_grants_dispatch(self):
        self.assert_cli_decision_completion_failure(TransactionCommittedCleanupError)

    def test_wrong_proof_and_replay_cannot_change_approved_content(self):
        self.arrange()
        web_review.RemoteToolOperationReviewTests.test_wrong_proof_keeps_challenge_pending_and_next_exact_proof_works(
            self
        )

    def test_remembered_scope_cannot_be_injected_into_selected_once_only_review(self):
        self.arrange()
        review = self.owner.prepare(**self.command)
        self.assertEqual(review.remember_scopes, ())
        proof = self.proof(
            review,
            schema_id="agent.run.web_shell_tool_operation_presenter_proof.v2",
            remember_scope="conversation",
        )
        with self.assertRaises(WebShellPresenterProofRejectedError):
            self.owner.decide(proof)
        self.assertEqual(self.owner.refresh(), review)
        self.assert_no_tool_move()

    def test_missing_presenter_cannot_create_approval_or_move(self):
        self.arrange()
        before = self.event_rows()
        self.retire_presenter()
        result = self.owner.prepare(**self.command)
        self.assertEqual(result.observation.payload["diagnostic_code"], "presenter_unavailable")
        self.assertEqual(self.event_rows(), before)
        self.assert_no_tool_move()

    def test_presenter_loss_after_approval_blocks_reservation(self):
        self.arrange()
        review = self.owner.prepare(**self.command)
        self.approved = self.owner.decide(self.proof(review))
        self.retire_presenter()
        with self.assertRaises(FunctionToolAdmissionError):
            self.journal.reserve(approval=self.approved, arguments=self.command["arguments"])
        self.assertEqual(self.approval_row(self.approved.payload["approval_id"]), self.approved)
        self.assert_no_tool_move()

    def test_uncertain_approval_commit_is_durable_but_never_replayed(self):
        self.arrange()
        review = self.owner.prepare(**self.command)
        write = RunStorage.write

        @contextmanager
        def lost_commit_ack(owner, operation):
            with write(owner, operation) as phase:
                yield phase
            raise TransactionCommitOutcomeUnknownError("synthetic lost acknowledgement")

        with (
            patch.object(self.owner, "_refresh", return_value=review),
            patch.object(RunStorage, "write", lost_commit_ack),
            self.assertRaises(FunctionToolOperationApprovalOutcomeUnknown),
        ):
            self.owner.decide(self.proof(review))
        with self.reopen().session(readonly=True) as reader, reader.read_snapshot():
            record = reader.tool_approvals.get_by_id(review.approval.payload["approval_id"])
            self.assertEqual(record.payload["state"], "approved")
        with self.assertRaises(FunctionToolOperationApprovalUnavailable):
            self.owner.decide(self.proof(review))
        self.assert_no_tool_move()

    def test_foreign_history_cannot_invalidate_pending_approval(self):
        self.arrange()
        review = self.owner.prepare(**self.command)
        before = self.event_rows()
        self.journal._history = replace(
            self.history, identity=replace(self.history.identity, store_id=str(uuid4()))
        )
        with self.assertRaises(ToolInvocationJournalError):
            self.owner._terminate("invalidated", "presenter_unavailable")
        self.assertEqual(self.approval_row(review.approval.payload["approval_id"]), review.approval)
        self.assertEqual(self.event_rows(), before)
        self.assert_no_tool_move()


class SQLiteReviewTests(SelectedReviewContract, unittest.TestCase):
    setUp = typed.SQLiteTypedTests.setUp
    reopen = typed.SQLiteTypedTests.reopen

    def test_slow_web_revalidation_requires_a_fresh_click_on_the_same_review(self):
        from branespace.app.services.agents.tools.authority import operation_decisions

        with patch.object(typed.authority, "DEADLINE", "2026-09-06T10:30:00Z"):
            self.arrange()
            review = self.owner.prepare(**self.command)
        original = web_review.ToolOperationPresenterProof.decision_record

        def delayed(*args, **kwargs):
            result = original(*args, **kwargs)
            self.now += timedelta(seconds=121)
            return result

        for native in (True, False):
            proof = self.proof(review, issued_at=self.journal._now())
            with (
                self.subTest(native=native),
                patch.object(operation_decisions, "has_web_decision_writer", return_value=native),
                patch.object(type(proof), "decision_record", delayed),
                patch.object(operation_decisions, "_write_decision") as write,
                self.assertRaises(WebShellPresenterProofRejectedError),
            ):
                self.owner.decide(proof)
            write.assert_not_called()
            self.assertEqual(self.owner.refresh(), review)
            self.assert_no_tool_move()
        approved = self.owner.decide(self.proof(review, issued_at=self.journal._now()))
        self.assertEqual(approved.payload["state"], "approved")


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"), "disposable PostgreSQL required"
)
class PostgreSQLReviewTests(SelectedReviewContract, unittest.TestCase):
    setUp = typed.PostgreSQLTypedTests.setUp
    reopen = typed.PostgreSQLTypedTests.reopen
