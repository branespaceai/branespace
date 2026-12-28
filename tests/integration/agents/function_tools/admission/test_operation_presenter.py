from __future__ import annotations

import base64
import hmac
import threading
import unittest
from dataclasses import replace
from datetime import datetime
from unittest.mock import Mock, patch

from branespace.app.services.governance.local_access.web_shell_presenter import (
    InMemoryWebShellPresenterRegistry,
    WebShellPresenterBootstrap,
    WebShellPresenterProofRejectedError,
    WebShellPresenterUnavailableError,
    WebShellPresenterValidationError,
)
from branespace.app.services.governance.local_access.web_shell_presenter.tool_operation_proof import (
    ToolOperationPresenterProof,
)
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.tools.agent.authority.approvals import ToolOperationApproval
from tests.contract.tools.agent.test_run_approvals import DEADLINE, ISSUED, NOW, OTHER_IDENTITY
from tests.integration.agents.function_tools.admission import (
    test_invocation_journal as journal_fixture,
)
from tests.integration.agents.function_tools.admission import (
    test_operation_approval_store as store_fixture,
)

KEY = b"k" * 32
HANDOFF = base64.urlsafe_b64encode(b"h" * 32).rstrip(b"=").decode("ascii")
ORIGIN = "http://127.0.0.1:8766"


def resolve_presenter(registry, *, presenter_session_id):
    return registry.resolve_session(
        presenter_session_id=presenter_session_id,
        shell_origin=ORIGIN,
        actor_id="local.node.operator",
        authority_scope="app_home:/tmp/tool-fixture",
        host_generation_id=OTHER_IDENTITY,
    )


class ToolOperationPresenterTests(unittest.TestCase):
    def setUp(self, *, tool_session=False):
        store_fixture.ToolOperationApprovalStoreTests.setUp(self)
        self.now = datetime.fromisoformat(NOW)
        self.monotonic = 100.0
        entropy = iter((KEY, b"c" * 32, b"d" * 32, b"e" * 32, b"f" * 32))
        self.registry = InMemoryWebShellPresenterRegistry(
            host_generation_id=OTHER_IDENTITY,
            shell_origin=ORIGIN,
            actor_id="local.node.operator",
            authority_scope="app_home:/tmp/tool-fixture",
            handoff_code=HANDOFF,
            utc_now=lambda: self.now,
            monotonic_now=lambda: self.monotonic,
            random_bytes=lambda count: next(entropy)[:count],
        )
        self.addCleanup(self.registry.close)
        session = self.registry.redeem(
            bootstrap=WebShellPresenterBootstrap(handoff_code=HANDOFF),
            shell_origin=ORIGIN,
            actor_id="local.node.operator",
            authority_scope="app_home:/tmp/tool-fixture",
            host_generation_id=OTHER_IDENTITY,
        )
        self.parent = resolve_presenter(
            self.registry, presenter_session_id=session.presenter_session_id
        )
        self.job_id = self.prepared.payload["job_id"]
        if tool_session:
            session = self.registry.issue_tool_operation_session(
                parent=self.parent,
                job_id=self.job_id,
                expires_at=DEADLINE,
            )
        self.session = session
        self.key = base64.urlsafe_b64decode(session.presenter_session_key + "=")
        self.prepared = ToolOperationApproval(
            self.prepared.payload | {"presenter_session_id": session.presenter_session_id}
        )
        store_fixture.ToolOperationApprovalStoreTests.create(self)
        self.unsigned = journal_fixture.unsigned_proof(
            self.prepared,
            actor_id=session.actor_id,
            authority_scope=session.authority_scope,
            shell_origin=session.shell_origin,
        )

    def proof(self, **changes):
        return journal_fixture.sign_proof(self.key, self.unsigned | changes)

    def cas(self, expected, replacement, now):
        with self.transactions.transaction() as scope:
            return self.store.compare_and_set(
                scope=scope, expected=expected, replacement=replacement, transitioned_at=now
            )

    def apply(self, proof=None, *, approval=None, callback=None, generation=OTHER_IDENTITY):
        return self.registry.apply_verified_tool_operation_proof(
            proof=self.proof() if proof is None else proof,
            approval=self.prepared if approval is None else approval,
            host_generation_id=generation,
            approval_cas=self.cas if callback is None else callback,
        )

    def test_mac_domain_and_closed_schema_are_not_interchangeable(self):
        valid = self.proof()
        wrong_mac = hmac.digest(KEY, canonical_json_bytes(self.unsigned), "sha256").hex()
        with self.assertRaises(WebShellPresenterProofRejectedError):
            self.apply(
                ToolOperationPresenterProof(valid.payload | {"mac": "hmac-sha256:" + wrong_mac})
            )
        for changes in (
            {"schema_version": True},
            {"target_kind": "run_plan"},
            {"schema_id": "agent.run.web_shell_presenter_proof.v1"},
            {"arguments": {"private": "not permitted"}},
            {"fingerprint": "b" * 16},
        ):
            with self.subTest(changes=changes), self.assertRaises(WebShellPresenterValidationError):
                ToolOperationPresenterProof(valid.payload | changes)
        self.assertEqual(self.apply(valid).payload["state"], "approved")

    def test_uncertain_cas_does_not_allow_replay_even_after_clock_rollback(self):
        def commit_then_lose_response(expected, replacement, now):
            self.cas(expected, replacement, now)
            raise RuntimeError("synthetic lost response")

        with self.assertRaisesRegex(RuntimeError, "lost response"):
            self.apply(callback=commit_then_lose_response)
        self.assertEqual(
            self.store.get_by_id(self.prepared.payload["approval_id"]).payload["state"], "approved"
        )
        callback = Mock()
        self.now = datetime.fromisoformat(ISSUED)
        with self.assertRaises(WebShellPresenterProofRejectedError):
            self.apply(callback=callback)
        self.now = datetime.fromisoformat(NOW)
        with self.assertRaises(WebShellPresenterProofRejectedError):
            self.apply(callback=callback)
        callback.assert_not_called()

    def test_concurrent_same_nonce_calls_only_one_bounded_cas(self):
        callback = Mock(return_value="decided")
        barrier = threading.Barrier(3)
        results = []

        def attempt():
            barrier.wait(timeout=2)
            try:
                results.append(self.apply(callback=callback))
            except WebShellPresenterProofRejectedError:
                results.append("rejected")

        threads = [threading.Thread(target=attempt) for _ in range(2)]
        for thread in threads:
            thread.start()
        barrier.wait(timeout=2)
        for thread in threads:
            thread.join(timeout=2)
            self.assertFalse(thread.is_alive())
        self.assertCountEqual(results, ("decided", "rejected"))
        callback.assert_called_once()


def _unverified_parent():
    return patch.object(
        InMemoryWebShellPresenterRegistry, "_presenter_authority_is_active", return_value=False
    )


class JobToolOperationPresenterTests(unittest.TestCase):
    proof = ToolOperationPresenterTests.proof
    cas = ToolOperationPresenterTests.cas
    apply = ToolOperationPresenterTests.apply

    def setUp(self):
        ToolOperationPresenterTests.setUp(self, tool_session=True)

    def _describe_child(self):
        return self.registry.describe_tool_operation_session(
            job_id=self.job_id, presenter_session_id=self.session.presenter_session_id
        )

    def _issue_child(self, job_id, **rotation):
        return self.registry.issue_tool_operation_session(
            parent=self.parent, job_id=job_id, expires_at=DEADLINE, **rotation
        )

    def resolve(self, *, job_id=None, session=None):
        return self.registry.resolve_tool_operation_session(
            job_id=self.job_id if job_id is None else job_id,
            presenter_session_id=(
                self.session if session is None else session
            ).presenter_session_id,
        )

    def test_expiry_during_unverified_parent_cannot_be_reversed_after_recovery(self):
        with _unverified_parent():
            self.now = datetime.fromisoformat(DEADLINE)
            self.assertIsNone(self.resolve())
        self.now = datetime.fromisoformat(NOW)
        self.assertIsNone(self.resolve())
        with self.assertRaises(WebShellPresenterProofRejectedError):
            self.apply()

    def test_forged_parent_and_expired_request_leave_existing_child_usable(self):
        for parent, expiry in (
            (replace(self.parent, actor_id="other.actor"), DEADLINE),
            (self.parent, NOW),
        ):
            with self.assertRaises(WebShellPresenterUnavailableError):
                self.registry.issue_tool_operation_session(
                    parent=parent,
                    job_id=self.job_id,
                    expires_at=expiry,
                    expected_presenter_session_id=self.session.presenter_session_id,
                )
        self.assertEqual(self.apply().payload["state"], "approved")

    def test_uncertain_child_cas_preserves_nonce_consumption(self):
        ToolOperationPresenterTests.test_uncertain_cas_does_not_allow_replay_even_after_clock_rollback(
            self
        )
