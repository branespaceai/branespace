from __future__ import annotations

import base64
import hmac
import threading
import unittest
from datetime import datetime
from unittest.mock import Mock, patch

from branespace.app.services.local_access.web_shell_presenter import (
    InMemoryWebShellPresenterRegistry,
    WebShellPresenterBootstrap,
    WebShellPresenterProofRejectedError,
    WebShellPresenterValidationError,
)
from branespace.app.services.local_access.web_shell_presenter.tool_operation_proof import (
    TOOL_OPERATION_PRESENTER_PROOF_SCHEMA_ID,
    ToolOperationPresenterProof,
)
from branespace.kernel.domain.agent_tools.approvals import ToolOperationApproval
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from tests.contract.tools.test_run_approvals import DEADLINE, ISSUED, NOW, OTHER_IDENTITY
from tests.integration.agents.function_tools import test_operation_approval_store as store_fixture

KEY = b"k" * 32
HANDOFF = base64.urlsafe_b64encode(b"h" * 32).rstrip(b"=").decode("ascii")
ORIGIN = "http://127.0.0.1:8766"


class ToolOperationPresenterTests(unittest.TestCase):
    def setUp(self):
        store_fixture.ToolOperationApprovalStoreTests.setUp(self)
        self.now = datetime.fromisoformat(NOW)
        self.registry = InMemoryWebShellPresenterRegistry(
            host_generation_id=OTHER_IDENTITY,
            shell_origin=ORIGIN,
            actor_id="local.node.operator",
            authority_scope="app_home:/tmp/tool-fixture",
            handoff_code=HANDOFF,
            utc_now=lambda: self.now,
            random_bytes=lambda count: KEY[:count],
        )
        self.addCleanup(self.registry.close)
        session = self.registry.redeem(
            bootstrap=WebShellPresenterBootstrap(handoff_code=HANDOFF),
            shell_origin=ORIGIN,
            actor_id="local.node.operator",
            authority_scope="app_home:/tmp/tool-fixture",
            host_generation_id=OTHER_IDENTITY,
        )
        self.prepared = ToolOperationApproval(
            self.prepared.payload | {"presenter_session_id": session.presenter_session_id}
        )
        store_fixture.ToolOperationApprovalStoreTests.create(self)
        self.unsigned = {
            "schema_id": TOOL_OPERATION_PRESENTER_PROOF_SCHEMA_ID,
            "schema_version": 1,
            "target_kind": "tool_operation",
            "decision": "approve",
            **{
                key: self.prepared.payload[key]
                for key in (
                    "presenter_session_id",
                    "approval_id",
                    "challenge_id",
                    "canonical_request_digest",
                    "trusted_rendering_digest",
                )
            },
            "fingerprint": self.prepared.payload["trusted_rendering_digest"].removeprefix(
                "sha256:"
            )[:16],
            "actor_id": session.actor_id,
            "authority_scope": session.authority_scope,
            "shell_origin": session.shell_origin,
            "issued_at": NOW,
            "expires_at": DEADLINE,
            "presenter_nonce": self.prepared.payload["nonce"],
        }

    def proof(self, **changes):
        unsigned = self.unsigned | changes
        preimage = (TOOL_OPERATION_PRESENTER_PROOF_SCHEMA_ID + "\0").encode(
            "ascii"
        ) + canonical_json_bytes(unsigned)
        return ToolOperationPresenterProof(
            unsigned | {"mac": "hmac-sha256:" + hmac.digest(KEY, preimage, "sha256").hex()}
        )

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

    def test_authenticated_exact_decision_persists_once_without_creating_move(self):
        proof = self.proof()
        approved = self.apply(proof)
        self.assertEqual(approved.payload["state"], "approved")
        self.assertEqual(approved.payload["presenter_decision_proof_digest"], proof.digest)
        self.assertEqual(self.store.get_by_id(approved.payload["approval_id"]), approved)
        callback = Mock()
        with self.assertRaises(WebShellPresenterProofRejectedError):
            self.apply(proof, callback=callback)
        callback.assert_not_called()
        self.assertEqual(len(self.runtime_store.list_moves_for_run(approved.payload["run_id"])), 1)
        self.assertNotIn(
            "private-request-marker",
            " ".join(row[0] for row in self.connection.execute("SELECT payload_json FROM events")),
        )

    def test_denial_is_authenticated_and_cannot_be_reinterpreted_as_approval(self):
        denied = self.apply(self.proof(decision="deny"))
        self.assertEqual(denied.payload["state"], "denied")
        with self.assertRaises(WebShellPresenterProofRejectedError):
            self.apply()

    def test_every_destination_and_consent_commitment_is_checked_before_cas(self):
        callback = Mock()
        for changes in (
            {"approval_id": OTHER_IDENTITY},
            {"challenge_id": OTHER_IDENTITY},
            {"presenter_nonce": OTHER_IDENTITY},
            {"canonical_request_digest": "sha256:" + "b" * 64},
            {"trusted_rendering_digest": "sha256:" + "b" * 64, "fingerprint": "b" * 16},
            {"actor_id": "different.actor"},
            {"authority_scope": "app_home:/tmp/other"},
            {"shell_origin": "http://127.0.0.1:9999"},
            {"issued_at": ISSUED},
            {"expires_at": "2026-09-06T10:02:01Z"},
        ):
            with (
                self.subTest(changes=changes),
                self.assertRaises(WebShellPresenterProofRejectedError),
            ):
                self.apply(self.proof(**changes), callback=callback)
        callback.assert_not_called()
        self.assertEqual(self.apply().payload["state"], "approved")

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

    def test_expiry_generation_loss_and_cli_target_never_reach_cas(self):
        callback = Mock()
        cli = ToolOperationApproval(self.prepared.payload | {"presenter_origin": "local.cli"})
        with self.assertRaises(WebShellPresenterProofRejectedError):
            self.apply(approval=cli, callback=callback)
        with self.assertRaises(WebShellPresenterProofRejectedError):
            self.apply(generation=self.prepared.payload["approval_id"], callback=callback)
        self.now = datetime.fromisoformat(DEADLINE)
        with self.assertRaises(WebShellPresenterProofRejectedError):
            self.apply(callback=callback)
        self.now = datetime.fromisoformat(NOW)
        self.registry.close()
        with self.assertRaises(WebShellPresenterProofRejectedError):
            self.apply(callback=callback)
        callback.assert_not_called()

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

    def test_session_nonce_budget_fails_closed_without_evicting_history(self):
        with patch(
            "branespace.app.services.local_access.web_shell_presenter.registry.MAX_TOOL_OPERATION_PRESENTER_DECISIONS",
            0,
        ):
            callback = Mock()
            with self.assertRaises(WebShellPresenterProofRejectedError):
                self.apply(callback=callback)
            callback.assert_not_called()
        self.assertEqual(self.apply().payload["state"], "approved")
