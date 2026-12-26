"""Real catalog/Profile/grants/model proposal -> rendering -> Web consent -> MCP.

Only outer Run consent, the model response, and the loopback remote are fixtures.
No live model account, credentials, production home or outside server is used.
"""

from __future__ import annotations

import base64
import copy
import hashlib
import hmac
import json
import pickle
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from unittest.mock import patch
from uuid import uuid4

from branespace.app.services.agents.runs.function_tools.execution.cli_presenter import (
    FunctionToolCliOperationPresenter,
)
from branespace.app.services.agents.tools.authority.admission import FunctionToolAdmissionError
from branespace.app.services.agents.tools.authority.operation_approval import (
    FunctionToolOperationApprovalOutcomeUnknown,
    FunctionToolOperationApprovals,
    FunctionToolOperationApprovalUnavailable,
    FunctionToolOperationReview,
)
from branespace.app.services.governance.connections.execution.tools import (
    RemoteToolExecutionUnavailable,
    RemoteToolSettlementUnavailable,
)
from branespace.app.services.governance.local_access.web_shell_presenter import (
    InMemoryWebShellPresenterRegistry,
    WebShellPresenterBootstrap,
    WebShellPresenterProofRejectedError,
)
from branespace.app.services.governance.local_access.web_shell_presenter.tool_operation_proof import (
    TOOL_OPERATION_PRESENTER_PROOF_SCHEMA_ID,
    ToolOperationPresenterProof,
)
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.extensions.runtime import MoveState
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.domain.substrate.json_values import to_json_compatible
from branespace.kernel.domain.tools.agent.authority.approvals import TOOL_APPROVAL_EVENT_TYPE
from branespace.kernel.domain.tools.agent.execution.worker_values import ToolInvocationResult
from branespace.kernel.services.permissions.scoped_grants import ScopedPermissionGrantService
from tests.integration.agents.function_tools.execution import (
    test_remote as remote_fixture,
)
from tests.support.extensions.mcp_gateway import fault_server, reply


class OAuthWaitingReviewTests(unittest.TestCase):
    def test_expiry_while_waiting_only_refreshes_after_a_fresh_click(self):
        self._check_expired_token(already_waiting=True)

    def test_expiry_before_next_review_only_refreshes_after_a_fresh_click(self):
        self._check_expired_token(already_waiting=False)

    def _check_expired_token(self, *, already_waiting):
        from tests.integration.agents.function_tools.execution import test_oauth_remote_execution

        oauth = test_oauth_remote_execution.OAuthRemoteToolExecutionTests()
        self.addCleanup(oauth.doCleanups)
        oauth.prepare(refresh_on_tool=True, prepare_execution=False)
        web = RemoteToolOperationReviewTests()
        self.addCleanup(web.doCleanups)
        web.setUp(base=oauth.base)
        review = web.owner.prepare(**web.command) if already_waiting else None
        journal = web.base.journal
        seconds = 12 * 60
        web.h.now += timedelta(seconds=seconds)
        journal._monotonic_now = web.registry._monotonic_now = lambda: time.monotonic() + seconds
        real_ns = time.time_ns

        def now_ns():
            return real_ns() + seconds * 1_000_000_000

        def respond(body, headers):
            self.assertEqual(headers["Authorization"], "Bearer tool.rotated.access.fixture")
            return reply(body, {"content": [{"type": "text", "text": "ok"}]})

        with (
            patch.object(time, "time_ns", now_ns),
            patch.object(time, "time", lambda: now_ns() / 1e9),
            oauth.base.network(
                (
                    {
                        "access_token": "tool.rotated.access.fixture",
                        "token_type": "Bearer",
                        "expires_in": 3600,
                    },
                )
            ),
            fault_server(oauth.base.http, respond) as requests,
        ):
            if review is None:
                review = web.owner.prepare(**web.command)
                self.assertIsInstance(review, FunctionToolOperationReview)
            self.assertEqual(web.owner.refresh(), review)
            approval = web.owner.decide(web.proof(review, issued_at=journal._now()))
            self.assertFalse(oauth.base.sockets or requests)
            result = web.base.executor.invoke(**web.command, approval=approval)
        self.assertEqual(result.observation.payload["settlement"], "succeeded")
        self.assertEqual((len(oauth.base.sockets), len(requests)), (1, 1))


class RemoteToolOperationReviewTests(unittest.TestCase):
    def setUp(self, *, base=None):
        self.base = remote_fixture.RemoteFunctionToolExecutionTests()
        self.addCleanup(self.base.doCleanups)
        self.base.setUp(remote_only=True, run_minutes=30, base=base)
        self.h = self.base.harness
        self.arguments = {"message": 'private argument <script>\n\x1b[31m\u202e\\quoted "value"'}
        self.command = self.base.proposal(index=0, prepare_approval=False, arguments=self.arguments)
        self.registry = InMemoryWebShellPresenterRegistry(
            host_generation_id=self.h.binding.payload["host_generation_id"],
            shell_origin="http://127.0.0.1:8766",
            actor_id="local.node.operator",
            authority_scope="app_home:" + str(self.h.home),
            utc_now=lambda: self.h.now,
        )
        self.addCleanup(self.registry.close)
        coordinates = {
            "shell_origin": "http://127.0.0.1:8766",
            "actor_id": "local.node.operator",
            "authority_scope": "app_home:" + str(self.h.home),
            "host_generation_id": self.h.binding.payload["host_generation_id"],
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
            job_id=self.h.job.id,
            expires_at=self.h.deadline,
        )
        self.owner = FunctionToolOperationApprovals(
            admission=self.h.admission,
            journal=self.base.journal,
            custody=self.h.custody,
            presenters=self.registry,
            presenter_session_id=self.session.presenter_session_id,
        )
        self.addCleanup(self.owner.close)

    def proof(self, review, *, decision="approve", **changes):
        approval = review.approval.payload
        issued = changes.get("issued_at", approval["issued_at"])
        expires = datetime.fromisoformat(issued) + timedelta(seconds=120)
        value = {
            "schema_id": TOOL_OPERATION_PRESENTER_PROOF_SCHEMA_ID,
            "schema_version": 1,
            "target_kind": "tool_operation",
            "decision": decision,
            **{
                key: approval[key]
                for key in (
                    "approval_id",
                    "challenge_id",
                    "presenter_session_id",
                    "canonical_request_digest",
                    "trusted_rendering_digest",
                )
            },
            "fingerprint": approval["trusted_rendering_digest"].removeprefix("sha256:")[:16],
            "actor_id": self.session.actor_id,
            "authority_scope": self.session.authority_scope,
            "shell_origin": self.session.shell_origin,
            "issued_at": approval["issued_at"],
            "expires_at": min(approval["deadline"], expires.strftime("%Y-%m-%dT%H:%M:%SZ")),
            "presenter_nonce": approval["nonce"],
            **changes,
        }
        key = base64.urlsafe_b64decode(self.session.presenter_session_key + "=")
        preimage = (value["schema_id"] + "\0").encode("ascii") + canonical_json_bytes(value)
        return ToolOperationPresenterProof(
            value | {"mac": "hmac-sha256:" + hmac.digest(key, preimage, "sha256").hex()}
        )

    def assert_no_tool_move(self):
        moves = self.h.store.list_moves_for_run(self.h.run.id)
        self.assertEqual(len(moves), 1)
        self.assertEqual(moves[0].move_type, "agent.run.model_inference.v1")

    def test_remembered_scope_cannot_be_changed_after_signing(self):
        review = self.owner.prepare(**self.command)
        proof = self.proof(
            review,
            schema_id="agent.run.web_shell_tool_operation_presenter_proof.v2",
            remember_scope="profile",
        )
        for scope in ("conversation", "conversation_connection"):
            changed = ToolOperationPresenterProof({**proof.payload, "remember_scope": scope})
            with self.subTest(scope=scope), self.assertRaises(WebShellPresenterProofRejectedError):
                self.owner.decide(changed)
        self.assertEqual(self.owner.refresh(), review)
        self.assert_no_tool_move()
        self.assertEqual(self.owner.decide(self.proof(review)).payload["state"], "approved")

    def test_exact_rendering_and_real_web_decision_drive_three_completed_moves(self):
        review = self.owner.prepare(**self.command)
        self.assertIs(type(review), FunctionToolOperationReview)
        self.assertEqual(review, self.owner.refresh())
        with self.assertRaises(FunctionToolOperationApprovalUnavailable):
            self.owner.decide_from_controlling_terminal()
        with self.assertRaises(FunctionToolOperationApprovalUnavailable):
            FunctionToolCliOperationPresenter(approvals=self.owner)
        rendered_arguments = review.rendering.split("Arguments (complete JSON):\n")[1]
        self.assertEqual(json.loads(rendered_arguments), self.arguments)
        self.assertNotIn("\x1b", review.rendering)
        self.assertNotIn("\u202e", review.rendering)
        self.assertNotIn("<script>", review.rendering)
        self.assertIn("Destination: ", review.rendering)
        self.assertIn("unclassified external effects", review.rendering)
        self.assertEqual(
            review.approval.payload["trusted_rendering_digest"],
            "sha256:" + hashlib.sha256(review.rendering.encode()).hexdigest(),
        )
        self.assertEqual(
            self.owner._read_approval(review.approval.payload["approval_id"]), review.approval
        )
        self.assert_no_tool_move()
        stale = self.proof(review)
        self.h.now += timedelta(minutes=12)
        self.assertEqual(self.owner.refresh(), review)
        with self.assertRaises(WebShellPresenterProofRejectedError):
            self.owner.decide(stale)
        self.assert_no_tool_move()
        approved = self.owner.decide(
            self.proof(review, issued_at=self.h.now.strftime("%Y-%m-%dT%H:%M:%SZ"))
        )
        self.assertEqual(approved.payload["state"], "approved")
        self.assertEqual(
            datetime.fromisoformat(approved.payload["deadline"]),
            self.h.now + timedelta(seconds=120),
        )

        def behavior(body, _):
            self.assertEqual(body["params"]["arguments"], self.arguments)
            self.assertTrue(self.registry._lock.acquire(blocking=False))
            self.registry._lock.release()
            return reply(body, {"content": [{"type": "text", "text": "private response"}]})

        with fault_server(self.base.base.http, behavior) as seen:
            result = self.base.executor.invoke(**self.command, approval=approved)
        self.assertEqual(len(seen), 1)
        self.assertEqual(result.observation.payload["settlement"], "succeeded")
        self.h.set_response(
            {
                "schema_version": 1,
                "response_kind": "assistant",
                "assistant_text": "Finished",
                "stop_reason": "complete",
            }
        )
        self.h.invoke()
        self.assertEqual(len(self.h.store.list_moves_for_run(self.h.run.id)), 3)
        facts = json.dumps(
            [to_json_compatible(event.payload) for event in self.h.events.list_events()]
        ).encode()
        for private in (
            b"private argument",
            b"private response",
            self.session.presenter_session_key.encode(),
        ):
            self.assertNotIn(private, facts)

    def test_denial_is_durable_before_model_receives_no_move_failure(self):
        review = self.owner.prepare(**self.command)
        result = self.owner.decide(self.proof(review, decision="deny"))
        self.assertIs(type(result), ToolInvocationResult)
        self.assertEqual(result.observation.payload["diagnostic_code"], "approval_denied")
        self.assertIsNone(result.result)
        self.assertEqual(
            self.owner._read_approval(review.approval.payload["approval_id"]).payload["state"],
            "denied",
        )
        self.assert_no_tool_move()
        self.h.set_response(
            {
                "schema_version": 1,
                "response_kind": "assistant",
                "assistant_text": "I did not use that tool.",
                "stop_reason": "complete",
            }
        )
        self.h.invoke()
        self.assertEqual(len(self.h.store.list_moves_for_run(self.h.run.id)), 2)

    def test_wrong_proof_keeps_challenge_pending_and_next_exact_proof_works(self):
        review = self.owner.prepare(**self.command)
        for changes in ({"challenge_id": str(uuid4())}, {"shell_origin": "http://127.0.0.1:9876"}):
            with self.assertRaises(WebShellPresenterProofRejectedError):
                self.owner.decide(self.proof(review, **changes))
        self.assertEqual(self.owner.refresh(), review)
        self.assertEqual(self.owner.decide(self.proof(review)).payload["state"], "approved")
        with self.assertRaises(FunctionToolOperationApprovalUnavailable):
            self.owner.decide(self.proof(review))
        self.assert_no_tool_move()

    def test_presenter_rotation_invalidates_pending_request_without_silent_reattachment(self):
        review = self.owner.prepare(**self.command)
        self.registry.issue_tool_operation_session(
            parent=self.parent,
            job_id=self.h.job.id,
            expires_at=self.h.deadline,
            expected_presenter_session_id=self.session.presenter_session_id,
        )
        result = self.owner.refresh()
        self.assertEqual(result.observation.payload["diagnostic_code"], "presenter_unavailable")
        self.assertEqual(
            self.owner._read_approval(review.approval.payload["approval_id"]).payload["state"],
            "invalidated",
        )
        self.assert_no_tool_move()

    def test_expiry_acknowledges_terminal_record_before_failure_publication(self):
        with patch(
            "branespace.app.services.agents.tools.authority.operation_approval.MAX_WEB_TOOL_REVIEW_SECONDS",
            20,
        ):
            review = self.owner.prepare(**self.command)
        self.h.now += timedelta(seconds=20)
        result = self.owner.refresh()
        self.assertEqual(result.observation.payload["effect_certainty"], "no_effect")
        self.assertEqual(
            self.owner._read_approval(review.approval.payload["approval_id"]).payload["state"],
            "expired",
        )
        self.assert_no_tool_move()

    def test_missing_presenter_produces_no_approval_record_or_move(self):
        self.registry.retire_tool_operation_session(
            job_id=self.h.job.id, presenter_session_id=self.session.presenter_session_id
        )
        before = tuple(self.h.events.list_events_by_type(event_types=(TOOL_APPROVAL_EVENT_TYPE,)))
        result = self.owner.prepare(**self.command)
        self.assertEqual(result.observation.payload["diagnostic_code"], "presenter_unavailable")
        self.assertEqual(
            tuple(self.h.events.list_events_by_type(event_types=(TOOL_APPROVAL_EVENT_TYPE,))),
            before,
        )
        self.assert_no_tool_move()

    def test_lost_approved_readback_cannot_publish_consent_or_retry(self):
        review = self.owner.prepare(**self.command)
        original = self.owner._read_approval

        def read(identity, *, phase=None):
            value = original(identity, phase=phase)
            if (
                phase is None
                and not self.h.connection.in_transaction
                and value.payload["state"] == "approved"
            ):
                raise OSError("synthetic lost acknowledgement")
            return value

        with (
            patch.object(self.owner, "_read_approval", side_effect=read),
            self.assertRaises(FunctionToolOperationApprovalOutcomeUnknown),
        ):
            self.owner.decide(self.proof(review))
        self.assertEqual(
            original(review.approval.payload["approval_id"]).payload["state"], "approved"
        )
        with self.assertRaises(FunctionToolOperationApprovalUnavailable):
            self.owner.decide(self.proof(review))
        self.assert_no_tool_move()

    def test_approved_record_loses_reservation_authority_when_presenter_retires(self):
        review = self.owner.prepare(**self.command)
        approved = self.owner.decide(self.proof(review))
        self.registry.retire_tool_operation_session(
            job_id=self.h.job.id, presenter_session_id=self.session.presenter_session_id
        )
        with self.assertRaises(FunctionToolAdmissionError):
            self.base.journal.reserve(approval=approved, arguments=self.command["arguments"])
        self.assertEqual(self.owner._read_approval(approved.payload["approval_id"]), approved)
        refused = self.owner.refresh()
        self.assertEqual(refused.observation.payload["diagnostic_code"], "presenter_unavailable")
        self.assertEqual(
            self.owner._read_approval(approved.payload["approval_id"]).payload["state"],
            "invalidated",
        )
        self.assert_no_tool_move()

    def test_prepared_and_approved_requests_cannot_be_prepared_twice(self):
        review = self.owner.prepare(**self.command)
        with self.assertRaises(FunctionToolOperationApprovalUnavailable):
            self.owner.prepare(**self.command)
        self.owner.decide(self.proof(review))
        with self.assertRaises(FunctionToolOperationApprovalUnavailable):
            self.owner.prepare(**self.command)
        self.assertIsNone(self.owner.refresh())
        self.assert_no_tool_move()

    def test_retirement_at_dispatch_boundary_records_no_effect_without_network_bytes(self):
        review = self.owner.prepare(**self.command)
        approved = self.owner.decide(self.proof(review))
        original = self.base.executor._mark

        def retire(context):
            self.registry.retire_tool_operation_session(
                job_id=self.h.job.id, presenter_session_id=self.session.presenter_session_id
            )
            return original(context)

        with (
            fault_server(self.base.base.http, lambda body, _: reply(body, {})) as seen,
            patch.object(self.base.executor, "_mark", side_effect=retire),
        ):
            result = self.base.executor.invoke(**self.command, approval=approved)
        self.assertEqual(seen, [])
        self.assertEqual(result.observation.payload["effect_certainty"], "no_effect")
        self.assertIs(self.h.store.list_moves_for_run(self.h.run.id)[-1].state, MoveState.COMPLETED)

    def test_retirement_after_remote_response_preserves_uncertain_effect(self):
        review = self.owner.prepare(**self.command)
        approved = self.owner.decide(self.proof(review))

        def behavior(body, _):
            self.registry.retire_tool_operation_session(
                job_id=self.h.job.id, presenter_session_id=self.session.presenter_session_id
            )
            return reply(body, {"content": [{"type": "text", "text": "unpublishable response"}]})

        with (
            fault_server(self.base.base.http, behavior) as seen,
            self.assertRaises(RemoteToolSettlementUnavailable),
        ):
            self.base.executor.invoke(**self.command, approval=approved)
        self.assertEqual(len(seen), 1)
        self.assertIs(self.h.store.list_moves_for_run(self.h.run.id)[-1].state, MoveState.RUNNING)
        self.assertEqual(
            self.owner._read_approval(approved.payload["approval_id"]).payload["state"],
            "consumed",
        )
        with self.assertRaises(RemoteToolExecutionUnavailable):
            self.base.executor.invoke(**self.command, approval=approved)
        self.assertEqual(len(seen), 1)

    def test_identity_affinity_and_closed_owner_cannot_be_bypassed(self):
        for copier in (copy.copy, copy.deepcopy, pickle.dumps):
            with self.assertRaises(TypeError):
                copier(self.owner)
        with (
            ThreadPoolExecutor(max_workers=1) as executor,
            self.assertRaises(FunctionToolOperationApprovalUnavailable),
        ):
            executor.submit(self.owner.prepare, **self.command).result(timeout=5)
        self.owner.close()
        with self.assertRaises(FunctionToolOperationApprovalUnavailable):
            self.owner.prepare(**self.command)
        self.assert_no_tool_move()

    def test_leaf_revocation_invalidates_pending_review_but_preserves_model_continuation(self):
        review = self.owner.prepare(**self.command)
        self.revoke_leaf()
        result = self.owner.refresh()
        self.assertEqual(result.observation.payload["diagnostic_code"], "binding_drifted")
        self.assertEqual(
            self.owner._read_approval(review.approval.payload["approval_id"]).payload["state"],
            "invalidated",
        )
        self.assert_no_tool_move()
        self.h.set_response(
            {
                "schema_version": 1,
                "response_kind": "assistant",
                "assistant_text": "Access changed.",
                "stop_reason": "complete",
            }
        )
        self.h.invoke()
        self.assertEqual(len(self.h.store.list_moves_for_run(self.h.run.id)), 2)

    def revoke_leaf(self):
        leaf = self.base.leaves[0]
        ScopedPermissionGrantService(
            grants=self.h.grants,
            events=self.h.events,
            transactions=self.h.transactions,
        ).revoke(
            caller_plugin_id=self.h.binding.payload["agent_provider_plugin_id"],
            capability_name="mcp.tool.invoke",
            risk_class=RiskClass.CRITICAL,
            authority_scope_schema_id=leaf.schema_id,
            authority_scope_digest=leaf.digest,
            actor_id="local.node.operator",
        )

    def test_grant_loss_before_preparation_does_not_create_approval_or_move(self):
        self.revoke_leaf()
        result = self.owner.prepare(**self.command)
        self.assertEqual(result.observation.payload["diagnostic_code"], "binding_drifted")
        self.assertEqual(
            self.h.events.list_events_by_type(event_types=(TOOL_APPROVAL_EVENT_TYPE,)),
            (),
        )
        self.assert_no_tool_move()

    def test_catalog_loss_before_preparation_is_a_no_move_failure_without_approval(self):
        self.owner._admission._remote_tools[self.h.bindings.bindings[0].digest]._catalog.close()
        result = self.owner.prepare(**self.command)
        self.assertEqual(result.observation.payload["diagnostic_code"], "catalog_stale")
        self.assert_no_tool_move()
        self.assertEqual(
            self.h.events.list_events_by_type(event_types=(TOOL_APPROVAL_EVENT_TYPE,)), ()
        )
