"""Real presenter proofs and durable claim fences for ordinary response consent."""

from __future__ import annotations

import base64
import hmac
import tempfile
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient

from branespace.app.server.features.agents.agent_sessions import AppAgentSessionEndpoint
from branespace.app.services.agents.sessions.construction.review import (
    DECISION_EVENT_TYPE,
    ConversationConstructionReviewError,
    ConversationConstructionReviews,
)
from branespace.app.services.governance.local_access.web_shell_presenter import (
    InMemoryWebShellPresenterRegistry,
    WebShellPresenterBootstrap,
    WebShellPresenterProofRejectedError,
)
from branespace.data_layer.sqlite.database.manager import connect_readonly_database, database_path
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.agents.sessions.response_construction import construction_display
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from tests.integration.agents.sessions.http_session_fixtures import (
    AUTHORIZATION,
    SHELL_ORIGIN,
    route_app,
)
from tests.support.agents.runs.session_service import (
    AUTHORITY_SCOPE,
    _create_qwen_sequential_preset,
    configured_service,
)

_MODULE = "branespace.app.services.agents.sessions.construction.review"


def configure_review_claimed_surface(testcase: unittest.TestCase, *, owner=None) -> None:
    testcase.claimed = testcase.service.claim_next_turn(generation_id=testcase.generation)
    testcase.assertIsNotNone(testcase.claimed)
    testcase.owner = testcase.new_owner() if owner is None else owner
    testcase.addCleanup(lambda: testcase.owner.finish(turn_id=testcase.claimed.turn_id))
    testcase.surface = {
        "session_id": testcase.session_id,
        "turn_id": testcase.claimed.turn_id,
        "authority_scope": AUTHORITY_SCOPE,
        "shell_origin": SHELL_ORIGIN,
        "presenter_session_id": testcase.presenter.presenter_session_id,
    }
    testcase.expiry = (datetime.now(UTC) + timedelta(minutes=2)).strftime("%Y-%m-%dT%H:%M:%SZ")
    testcase.prepared = SimpleNamespace(
        plan=SimpleNamespace(
            payload={
                "presenter_session_id": testcase.presenter.presenter_session_id,
                "challenge_expires_at": testcase.expiry,
            }
        ),
        plan_commitment="hmac-sha256:" + "7" * 64,
    )
    testcase.display = construction_display(
        selection={
            "schema_id": "agent.run.sequential.response_construction_selection.v1",
            "schema_version": 1,
            "operator_provider_ids": [],
        },
        stages=[],
    )
    testcase.client = TestClient(
        route_app(
            AppAgentSessionEndpoint(
                service=testcase.service, worker=None, sequential_control=testcase.owner
            )
        )
    )
    testcase.addCleanup(testcase.client.close)
    testcase.url = (
        f"/api/v1/agent-sessions/{testcase.session_id}/turns/"
        f"{testcase.claimed.turn_id}/response-construction"
    )
    testcase.headers = {
        **AUTHORIZATION,
        "Origin": SHELL_ORIGIN,
        "Branespace-Presenter-Session-Id": testcase.presenter.presenter_session_id,
    }


def open_presenter_session(testcase: unittest.TestCase) -> None:
    testcase.generation = str(uuid4())
    testcase.registry = InMemoryWebShellPresenterRegistry(
        host_generation_id=testcase.generation,
        shell_origin=SHELL_ORIGIN,
        actor_id="local.node.operator",
        authority_scope=AUTHORITY_SCOPE,
    )
    testcase.addCleanup(testcase.registry.close)
    testcase.presenter = testcase.registry.redeem(
        bootstrap=WebShellPresenterBootstrap(handoff_code=testcase.registry.handoff_code),
        shell_origin=SHELL_ORIGIN,
        actor_id="local.node.operator",
        authority_scope=AUTHORITY_SCOPE,
        host_generation_id=testcase.generation,
    )


class ConversationConstructionReviewTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.service, preset_id, revision = configured_service(Path(temporary.name))
        self.addCleanup(self.service.close)
        open_presenter_session(self)
        owner = self.new_owner()
        sequential = _create_qwen_sequential_preset(self.service)
        created = self.service.create_session(
            command_origin="local.http", authority_scope=AUTHORITY_SCOPE, idempotency_key="create"
        )
        self.session_id = created.session.session_id
        self.service.submit_turn(
            session_id=self.session_id,
            preset_id=preset_id,
            preset_revision=revision,
            sequential_preset_id=sequential.preset_id,
            sequential_preset_revision=sequential.revision,
            run_defaults={
                "computer_allowance": 1,
                "delegation_lifetime_seconds": 60,
                "response_operators": [],
            },
            web_presenter_session_id=self.presenter.presenter_session_id,
            web_presenter_preacceptance=lambda _limits: None,
            model_id=None,
            text_blocks=("A private submitted message never belongs in review metadata.",),
            command_origin="local.http",
            authority_scope=AUTHORITY_SCOPE,
            idempotency_key="submit",
        )
        configure_review_claimed_surface(self, owner=owner)

    def new_owner(self):
        provider = self.service._execution.provider
        with provider.session(readonly=True) as session, session.read_snapshot():
            history = session.history.current()
        return ConversationConstructionReviews(
            storage_provider=provider,
            expected_history=history,
            presenter_registry=self.registry,
            authority_scope=AUTHORITY_SCOPE,
            shell_origin=SHELL_ORIGIN,
            host_generation_id=self.generation,
        )

    @contextmanager
    def pending_review(self, *, require_current=lambda: None):
        with ThreadPoolExecutor(max_workers=1) as executor:
            future = executor.submit(
                self.owner.wait_for_approval,
                claimed=self.claimed,
                prepare_result=self.prepared,
                construction_display=self.display,
                require_current=require_current,
            )
            try:
                deadline = time.monotonic() + 3
                while time.monotonic() < deadline:
                    value = self.owner.response_construction_review(**self.surface)
                    if value["state"] == "prepared":
                        yield value["review"], future
                        return
                    if future.done():
                        future.result()
                    time.sleep(0.01)
                self.fail("construction review did not become available")
            finally:
                self.owner.finish(turn_id=self.claimed.turn_id)

    def proof(self, plan, decision="approve", **changed):
        value = {
            "schema_id": "agent.run.web_shell_presenter_proof.v1",
            "schema_version": 1,
            "presenter_session_id": plan["presenter_session_id"],
            "target_kind": "run_plan",
            "target_id": plan["challenge_id"],
            "decision": decision,
            "target_commitment": plan["plan_commitment"],
            "fingerprint": plan["fingerprint"],
            "actor_id": plan["actor_id"],
            "authority_scope": plan["authority_scope"],
            "shell_origin": plan["shell_origin"],
            "presenter_nonce": plan["presenter_nonce"],
            "issued_at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "expires_at": plan["expires_at"],
            **changed,
        }
        key = base64.urlsafe_b64decode(self.presenter.presenter_session_key + "=")
        value["mac"] = (
            "hmac-sha256:" + hmac.digest(key, canonical_json_bytes(value), "sha256").hex()
        )
        return value

    def events(self):
        with closing(connect_readonly_database(database_path(self.service.app_home))) as connection:
            return SQLiteEventStore(connection).list_events_by_type(
                event_types=(DECISION_EVENT_TYPE,)
            )

    def test_signed_approval_is_bound_one_use_durable_and_not_replayable(self):
        self.assertEqual(
            self.owner.response_construction_review(**self.surface)["state"], "waiting"
        )
        with self.pending_review() as (plan, future):
            self.assertEqual(plan["expires_at"], self.expiry)
            self.assertEqual(plan["run_plan_commitment"], self.prepared.plan_commitment)
            self.assertNotIn(b"private submitted", canonical_json_bytes(plan))
            with self.assertRaises(WebShellPresenterProofRejectedError):
                self.owner.decide_response_construction(
                    **self.surface, proof=self.proof(plan, target_id=str(uuid4()))
                )
            self.assertEqual(self.events(), ())
            proof = self.proof(plan)
            response = self.owner.decide_response_construction(**self.surface, proof=proof)
            self.assertEqual(response["state"], "finished")
            approved = future.result(timeout=2)
            self.owner.require_approved(approved, claimed=self.claimed)
            execution_owner = object()
            self.owner.claim_execution(approved, claimed=self.claimed, owner=execution_owner)
            self.owner.require_approved(
                approved, claimed=self.claimed, execution_owner=execution_owner
            )
            for competing_owner in (execution_owner, object()):
                with self.assertRaises(ConversationConstructionReviewError):
                    self.owner.claim_execution(
                        approved, claimed=self.claimed, owner=competing_owner
                    )
            with self.assertRaises(ConversationConstructionReviewError):
                self.owner.require_approved(
                    approved, claimed=self.claimed, execution_owner=object()
                )
            with self.assertRaises(ConversationConstructionReviewError):
                self.owner.decide_response_construction(**self.surface, proof=proof)
            with self.assertRaises(ConversationConstructionReviewError):
                self.new_owner().require_approved(approved, claimed=self.claimed)
            after_review_expiry = datetime.strptime(self.expiry, "%Y-%m-%dT%H:%M:%SZ").replace(
                tzinfo=UTC
            ) + timedelta(seconds=1)
            with patch(f"{_MODULE}._now", return_value=after_review_expiry):
                self.owner.require_approved(approved, claimed=self.claimed)
            self.assertEqual(len(self.events()), 1)
            self.assertEqual(self.events()[0].payload["decision"], "approve")

    def test_denial_is_durable_and_never_releases_the_waiter(self):
        with self.pending_review() as (plan, future):
            self.owner.decide_response_construction(**self.surface, proof=self.proof(plan, "deny"))
            with self.assertRaises(ConversationConstructionReviewError):
                future.result(timeout=2)
        self.assertEqual(self.events()[0].payload["decision"], "deny")

    def test_review_binds_original_presenter_or_authenticated_rotation(self):
        unrelated = self.registry.redeem(
            bootstrap=WebShellPresenterBootstrap(handoff_code=self.registry.issue_handoff()),
            shell_origin=SHELL_ORIGIN,
            actor_id="local.node.operator",
            authority_scope=AUTHORITY_SCOPE,
            host_generation_id=self.generation,
        )
        self.prepared.plan.payload["presenter_session_id"] = unrelated.presenter_session_id
        with self.assertRaises(ConversationConstructionReviewError):
            self.owner.wait_for_approval(
                claimed=self.claimed,
                prepare_result=self.prepared,
                construction_display=self.display,
                require_current=lambda: None,
            )
        self.presenter = self.registry.reissue_from_active_session(
            presenter_session_id=self.presenter.presenter_session_id,
            shell_origin=SHELL_ORIGIN,
            actor_id="local.node.operator",
            authority_scope=AUTHORITY_SCOPE,
            host_generation_id=self.generation,
        )
        self.prepared.plan.payload["presenter_session_id"] = self.presenter.presenter_session_id
        self.surface["presenter_session_id"] = self.presenter.presenter_session_id
        with self.pending_review() as (plan, future):
            self.owner.decide_response_construction(**self.surface, proof=self.proof(plan))
            self.owner.require_approved(future.result(timeout=2), claimed=self.claimed)

    def test_cancellation_invalidates_review_before_decision(self):
        with self.pending_review() as (plan, future):
            self.service.cancel_turn(
                session_id=self.session_id,
                turn_id=self.claimed.turn_id,
                command_origin="local.http",
                authority_scope=AUTHORITY_SCOPE,
                idempotency_key="cancel",
            )
            with self.assertRaises(RuntimeError):
                self.owner.decide_response_construction(**self.surface, proof=self.proof(plan))
            with self.assertRaises(RuntimeError):
                future.result(timeout=2)
        self.assertEqual(self.events(), ())

    def test_revocation_stops_waiting_and_rejects_the_signed_decision(self):
        with self.pending_review() as (plan, future):
            self.registry.close()
            with self.assertRaises(ConversationConstructionReviewError):
                self.owner.decide_response_construction(**self.surface, proof=self.proof(plan))
            with self.assertRaises(ConversationConstructionReviewError):
                future.result(timeout=2)
        self.assertEqual(self.events(), ())

    def test_review_expiry_stops_waiter_without_approval(self):
        with self.pending_review() as (_, future):
            expired = datetime.strptime(self.expiry, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)
            with (
                patch(f"{_MODULE}._now", return_value=expired),
                self.assertRaises(ConversationConstructionReviewError),
            ):
                future.result(timeout=2)
        self.assertEqual(self.events(), ())

    def test_uncertain_commit_does_not_release_execution_or_allow_retry(self):
        original = SQLiteUnitOfWork.transaction

        @contextmanager
        def uncertain_transaction(manager, *args, **kwargs):
            with original(manager, *args, **kwargs) as transaction:
                yield transaction
            raise RuntimeError("injected lost commit acknowledgement")

        with self.pending_review() as (plan, future):
            proof = self.proof(plan)
            with (
                patch.object(SQLiteUnitOfWork, "transaction", uncertain_transaction),
                self.assertRaises(RuntimeError),
            ):
                self.owner.decide_response_construction(**self.surface, proof=proof)
            with self.assertRaises(ConversationConstructionReviewError):
                future.result(timeout=2)
            with self.assertRaises(ConversationConstructionReviewError):
                self.owner.decide_response_construction(**self.surface, proof=proof)
        self.assertEqual(len(self.events()), 1)

    def test_http_requires_surface_proof_and_never_retries_decisions(self):
        gate = self.client.app.state.http_update_admission
        hold = gate.pause_for_update()
        self.addCleanup(gate.resume_after_update, hold)
        with self.pending_review() as (plan, future):
            self.assertEqual(self.client.get(self.url).status_code, 401)
            self.assertEqual(self.client.get(self.url, headers=AUTHORIZATION).status_code, 422)
            read = self.client.get(self.url, headers=self.headers)
            self.assertEqual(read.status_code, 200, read.text)
            self.assertEqual(read.headers["Cache-Control"], "no-store")
            self.assertEqual(read.json()["review"], plan)
            proof = self.proof(plan)
            decision_url = self.url + "/decisions"
            missing_origin = {key: value for key, value in self.headers.items() if key != "Origin"}
            self.assertEqual(
                self.client.post(
                    decision_url, headers=missing_origin, json={"presenter_proof": proof}
                ).status_code,
                401,
            )
            wrong_proof = self.proof(plan, target_id=str(uuid4()))
            rejected = self.client.post(
                decision_url, headers=self.headers, json={"presenter_proof": wrong_proof}
            )
            self.assertEqual(rejected.status_code, 409, rejected.text)
            accepted = self.client.post(
                decision_url, headers=self.headers, json={"presenter_proof": proof}
            )
            self.assertEqual(accepted.status_code, 200, accepted.text)
            future.result(timeout=2)
            repeated = self.client.post(
                decision_url, headers=self.headers, json={"presenter_proof": proof}
            )
            self.assertEqual(repeated.status_code, 409, repeated.text)
