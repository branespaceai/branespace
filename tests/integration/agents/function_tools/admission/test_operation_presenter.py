from __future__ import annotations

import base64
import hmac
import threading
import unittest
from dataclasses import replace
from datetime import datetime, timedelta
from unittest.mock import Mock, patch
from uuid import uuid4

from branespace.app.services.governance.local_access.web_shell_presenter import (
    InMemoryWebShellPresenterRegistry,
    WebShellPresenterBootstrap,
    WebShellPresenterProofRejectedError,
    WebShellPresenterUnavailableError,
    WebShellPresenterValidationError,
)
from branespace.app.services.governance.local_access.web_shell_presenter.tool_operation_proof import (
    TOOL_OPERATION_PRESENTER_PROOF_SCHEMA_ID,
    ToolOperationPresenterProof,
)
from branespace.app.services.governance.local_access.web_shell_presenter.tool_operation_sessions import (
    WebShellPresenterVerificationUnavailableError,
)
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.tools.agent.authority.approvals import ToolOperationApproval
from tests.contract.tools.agent.test_run_approvals import DEADLINE, ISSUED, NOW, OTHER_IDENTITY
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
            unsigned | {"mac": "hmac-sha256:" + hmac.digest(self.key, preimage, "sha256").hex()}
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
            "branespace.app.services.governance.local_access.web_shell_presenter.registry.MAX_TOOL_OPERATION_PRESENTER_DECISIONS",
            0,
        ):
            callback = Mock()
            with self.assertRaises(WebShellPresenterProofRejectedError):
                self.apply(callback=callback)
            callback.assert_not_called()
        self.assertEqual(self.apply().payload["state"], "approved")


class JobToolOperationPresenterTests(unittest.TestCase):
    proof = ToolOperationPresenterTests.proof
    cas = ToolOperationPresenterTests.cas
    apply = ToolOperationPresenterTests.apply

    def setUp(self):
        ToolOperationPresenterTests.setUp(self, tool_session=True)

    def test_public_descriptor_derives_only_the_exact_live_child_key(self):
        descriptor = self.registry.describe_tool_operation_session(
            job_id=self.job_id, presenter_session_id=self.session.presenter_session_id
        )
        self.assertNotIn("presenter_session_key", descriptor)
        self.assertEqual(descriptor["job_id"], self.job_id)
        self.assertEqual(
            descriptor["parent_presenter_session_id"], self.parent.presenter_session_id
        )
        self.assertEqual(descriptor["host_generation_id"], self.parent.host_generation_id)

        def derive(value):
            return hmac.digest(
                KEY,
                b"agent.run.web_shell_tool_operation_session_key.v1\0"
                + canonical_json_bytes(value)
                + b"\x01",
                "sha256",
            )

        self.assertEqual(derive(descriptor), self.key)
        self.assertNotEqual(self.key, KEY)
        valid = self.proof()
        callback = Mock()
        for name, value in descriptor.items():
            with self.subTest(field=name):
                changed = descriptor | {name: 2 if type(value) is int else value + "x"}
                altered_key = derive(changed)
                self.assertNotEqual(altered_key, self.key)
                wrong = ToolOperationPresenterProof(
                    valid.payload
                    | {
                        "mac": "hmac-sha256:"
                        + hmac.digest(altered_key, valid.mac_preimage(), "sha256").hex()
                    }
                )
                with self.assertRaises(WebShellPresenterProofRejectedError):
                    self.apply(wrong, callback=callback)
        callback.assert_not_called()
        self.assertEqual(self.apply(valid).payload["state"], "approved")
        self.registry.retire_tool_operation_session(
            job_id=self.job_id, presenter_session_id=self.session.presenter_session_id
        )
        self.assertIsNone(
            self.registry.describe_tool_operation_session(
                job_id=self.job_id, presenter_session_id=self.session.presenter_session_id
            )
        )
        with self.assertRaises(WebShellPresenterProofRejectedError):
            self.apply(valid, callback=callback)
        callback.assert_not_called()

    def resolve(self, *, job_id=None, session=None):
        return self.registry.resolve_tool_operation_session(
            job_id=self.job_id if job_id is None else job_id,
            presenter_session_id=(
                self.session if session is None else session
            ).presenter_session_id,
        )

    def test_child_key_approves_only_its_job_and_leaves_parent_live(self):
        self.assertIsNotNone(self.resolve())
        self.assertIsNone(self.resolve(job_id=str(uuid4())))
        self.assertIsNone(
            resolve_presenter(
                self.registry,
                presenter_session_id=self.session.presenter_session_id,
            )
        )
        self.assertEqual(
            resolve_presenter(
                self.registry,
                presenter_session_id=self.parent.presenter_session_id,
            ),
            self.parent,
        )
        callback = Mock()
        with self.assertRaises(WebShellPresenterProofRejectedError):
            self.apply(
                approval=ToolOperationApproval(
                    self.prepared.payload | {"job_id": str(uuid4())},
                ),
                callback=callback,
            )
        callback.assert_not_called()
        ToolOperationPresenterTests.test_authenticated_exact_decision_persists_once_without_creating_move(
            self
        )

    def test_unverified_parent_denies_proof_without_destroying_child_or_consuming_nonce(self):
        binding, proof, callback = self.resolve(), self.proof(), Mock()
        with patch.object(
            InMemoryWebShellPresenterRegistry, "_presenter_authority_is_active", return_value=False
        ):
            self.assertIsNone(self.resolve())
            with self.assertRaises(WebShellPresenterProofRejectedError):
                self.apply(proof, callback=callback)
            callback.assert_not_called()
            self.assertIsNone(
                self.registry.describe_tool_operation_session(
                    job_id=self.job_id, presenter_session_id=self.session.presenter_session_id
                )
            )
        self.assertEqual(self.resolve(), binding)
        self.assertEqual(self.apply(proof).payload["state"], "approved")
        with self.assertRaises(WebShellPresenterProofRejectedError):
            self.apply(proof, callback=callback)
        callback.assert_not_called()

    def test_expiry_during_unverified_parent_cannot_be_reversed_after_recovery(self):
        with patch.object(
            InMemoryWebShellPresenterRegistry, "_presenter_authority_is_active", return_value=False
        ):
            self.now = datetime.fromisoformat(DEADLINE)
            self.assertIsNone(self.resolve())
        self.now = datetime.fromisoformat(NOW)
        self.assertIsNone(self.resolve())
        with self.assertRaises(WebShellPresenterProofRejectedError):
            self.apply()

    def test_review_distinguishes_unverified_authority_from_retired_session(self):
        selector = dict(job_id=self.job_id, presenter_session_id=self.session.presenter_session_id)
        with patch.object(
            InMemoryWebShellPresenterRegistry, "_presenter_authority_is_active", return_value=False
        ):
            self.assertIsNone(self.registry.resolve_tool_operation_session(**selector))
            with self.assertRaises(WebShellPresenterVerificationUnavailableError):
                self.registry.resolve_tool_operation_session(**selector, for_review=True)
        self.assertEqual(
            self.registry.resolve_tool_operation_session(**selector, for_review=True),
            self.resolve(),
        )
        self.registry.retire_tool_operation_session(**selector)
        self.assertIsNone(self.registry.resolve_tool_operation_session(**selector, for_review=True))

    def test_unverified_read_still_detects_later_monotonic_clock_rollback(self):
        with patch.object(
            InMemoryWebShellPresenterRegistry, "_presenter_authority_is_active", return_value=False
        ):
            self.monotonic += 30
            self.assertIsNone(self.resolve())
        self.monotonic -= 10
        self.assertIsNone(self.resolve())
        self.monotonic += 20
        self.assertIsNone(self.resolve())
        with self.assertRaises(WebShellPresenterProofRejectedError):
            self.apply()

    def test_child_key_rejects_launch_registration_and_parent_key_mac(self):
        callback = Mock()
        signing_input = b"synthetic launch registration"
        with self.assertRaises(WebShellPresenterProofRejectedError):
            self.registry.apply_launch_registration_proof(
                presenter_session_id=self.session.presenter_session_id,
                signing_input=signing_input,
                launch_presenter_mac="hmac-sha256:"
                + hmac.digest(self.key, signing_input, "sha256").hex(),
                durable_commit=callback,
            )
        valid = self.proof()
        wrong = ToolOperationPresenterProof(
            valid.payload
            | {
                "mac": "hmac-sha256:" + hmac.digest(KEY, valid.mac_preimage(), "sha256").hex(),
            }
        )
        with self.assertRaises(WebShellPresenterProofRejectedError):
            self.apply(wrong, callback=callback)
        callback.assert_not_called()
        self.assertEqual(self.apply().payload["state"], "approved")

    def test_explicit_rotation_retires_only_exact_child_without_reviving_approval(self):
        retained_key = self.registry._tool_presenters._records[
            self.session.presenter_session_id
        ].key
        sibling_job = str(uuid4())
        sibling = self.registry.issue_tool_operation_session(
            parent=self.parent,
            job_id=sibling_job,
            expires_at=DEADLINE,
        )
        for expected in (None, str(uuid4())):
            with self.assertRaises(WebShellPresenterUnavailableError):
                self.registry.issue_tool_operation_session(
                    parent=self.parent,
                    job_id=self.job_id,
                    expires_at=DEADLINE,
                    expected_presenter_session_id=expected,
                )
        self.assertIsNotNone(self.resolve())
        replacement = self.registry.issue_tool_operation_session(
            parent=self.parent,
            job_id=self.job_id,
            expires_at=DEADLINE,
            expected_presenter_session_id=self.session.presenter_session_id,
        )
        self.assertEqual(retained_key, bytearray())
        self.assertIsNone(self.resolve())
        self.assertIsNotNone(self.resolve(session=replacement))
        self.assertIsNotNone(self.resolve(job_id=sibling_job, session=sibling))
        with self.assertRaises(WebShellPresenterProofRejectedError):
            self.apply()
        self.assertEqual(self.store.get_by_id(self.prepared.payload["approval_id"]), self.prepared)

    def test_parent_rotation_invalidates_child_without_following_successor(self):
        self.registry.reissue_from_active_session(
            presenter_session_id=self.parent.presenter_session_id,
            shell_origin=self.parent.shell_origin,
            actor_id=self.parent.actor_id,
            authority_scope=self.parent.authority_scope,
            host_generation_id=OTHER_IDENTITY,
        )
        self.assertIsNone(self.resolve())
        with self.assertRaises(WebShellPresenterUnavailableError):
            self.registry.issue_tool_operation_session(
                parent=self.parent,
                job_id=self.job_id,
                expires_at=DEADLINE,
            )
        with self.assertRaises(WebShellPresenterProofRejectedError):
            self.apply()

    def test_monotonic_deadline_survives_wall_clock_rollback(self):
        self.now += timedelta(seconds=30)
        self.monotonic += 30
        self.assertIsNotNone(self.resolve())
        self.now = datetime.fromisoformat(NOW)
        self.monotonic += 120
        self.assertIsNone(self.resolve())
        self.monotonic = 100.0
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

    def test_child_session_and_nonce_bounds_do_not_evict_live_material(self):
        prefix = "branespace.app.services.governance.local_access.web_shell_presenter.tool_operation_sessions."
        for constant in (
            "MAX_TOOL_OPERATION_PRESENTER_SESSIONS",
            "MAX_ISSUED_TOOL_OPERATION_PRESENTER_SESSIONS",
        ):
            with patch(prefix + constant, 1), self.assertRaises(WebShellPresenterUnavailableError):
                self.registry.issue_tool_operation_session(
                    parent=self.parent,
                    job_id=str(uuid4()),
                    expires_at=DEADLINE,
                )
        with patch(prefix + "MAX_TOOL_OPERATION_PRESENTER_DECISIONS", 0):
            callback = Mock()
            with self.assertRaises(WebShellPresenterProofRejectedError):
                self.apply(callback=callback)
            callback.assert_not_called()
        self.assertEqual(self.apply().payload["state"], "approved")

    def test_close_wipes_all_child_keys_and_retires_parent(self):
        retained_key = self.registry._tool_presenters._records[
            self.session.presenter_session_id
        ].key
        self.registry.close()
        self.assertEqual(retained_key, bytearray())
        self.assertIsNone(self.resolve())
        self.assertIsNone(
            resolve_presenter(self.registry, presenter_session_id=self.parent.presenter_session_id)
        )
