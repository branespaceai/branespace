"""Native persistence and actual HTTP consent for standard conversation filters."""

import os
import unittest
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient

from branespace.app.server.features.agents.agent_sessions import AppAgentSessionEndpoint
from branespace.app.services.agents.sessions.construction.review import (
    DECISION_EVENT_TYPE,
    ConversationConstructionReviewError,
)
from branespace.app.services.governance.local_access.web_shell_presenter import (
    InMemoryWebShellPresenterRegistry,
    WebShellPresenterBootstrap,
)
from branespace.kernel.domain.agents.sessions.response_construction import construction_display
from tests.integration.agents.session_workers.test_selected_sequential_intake import (
    SelectedSequentialIntakeContract,
)
from tests.integration.agents.sessions import test_response_construction_review as review_fixture
from tests.integration.agents.sessions.http_session_fixtures import (
    AUTHORIZATION,
    SHELL_ORIGIN,
    route_app,
)
from tests.integration.substrate.persistence import test_conversation_storage as native
from tests.integration.substrate.persistence import test_runtime_storage as runtime_fixture
from tests.support.agents.runs.session_service import AUTHORITY_SCOPE


class SelectedResponseReviewContract:
    cases = review_fixture.ConversationConstructionReviewTests
    arrange = SelectedSequentialIntakeContract.arrange
    bind = SelectedSequentialIntakeContract.bind
    submit = SelectedSequentialIntakeContract.submit
    new_owner = cases.new_owner
    pending_review = cases.pending_review
    proof = cases.proof
    test_signed_approval_is_bound_one_use_durable_and_not_replayable = (
        cases.test_signed_approval_is_bound_one_use_durable_and_not_replayable
    )
    test_denial_is_durable_and_never_releases_the_waiter = (
        cases.test_denial_is_durable_and_never_releases_the_waiter
    )
    test_review_binds_original_presenter_or_authenticated_rotation = (
        cases.test_review_binds_original_presenter_or_authenticated_rotation
    )
    test_cancellation_invalidates_review_before_decision = (
        cases.test_cancellation_invalidates_review_before_decision
    )
    test_revocation_stops_waiting_and_rejects_the_signed_decision = (
        cases.test_revocation_stops_waiting_and_rejects_the_signed_decision
    )
    test_review_expiry_stops_waiter_without_approval = (
        cases.test_review_expiry_stops_waiter_without_approval
    )
    test_http_requires_surface_proof_and_never_retries_decisions = (
        cases.test_http_requires_surface_proof_and_never_retries_decisions
    )

    def configure_review(self):
        self.arrange()
        self.generation = str(uuid4())
        self.registry = InMemoryWebShellPresenterRegistry(
            host_generation_id=self.generation,
            shell_origin=SHELL_ORIGIN,
            actor_id="local.node.operator",
            authority_scope=AUTHORITY_SCOPE,
        )
        self.addCleanup(self.registry.close)
        self.presenter = self.registry.redeem(
            bootstrap=WebShellPresenterBootstrap(handoff_code=self.registry.handoff_code),
            shell_origin=SHELL_ORIGIN,
            actor_id="local.node.operator",
            authority_scope=AUTHORITY_SCOPE,
            host_generation_id=self.generation,
        )
        self.headers["Branespace-Presenter-Session-Id"] = self.presenter.presenter_session_id
        accepted = self.submit(
            run_defaults={
                "computer_allowance": 1,
                "delegation_lifetime_seconds": 60,
                "response_operators": [],
            }
        )
        self.assertEqual(accepted.status_code, 202, accepted.text)
        self.claimed = self.service.claim_next_turn(generation_id=self.generation)
        self.assertIsNotNone(self.claimed)
        self.owner = self.new_owner()
        self.addCleanup(lambda: self.owner.finish(turn_id=self.claimed.turn_id))
        self.surface = {
            "session_id": self.session_id,
            "turn_id": self.claimed.turn_id,
            "authority_scope": AUTHORITY_SCOPE,
            "shell_origin": SHELL_ORIGIN,
            "presenter_session_id": self.presenter.presenter_session_id,
        }
        self.expiry = (datetime.now(UTC) + timedelta(minutes=2)).strftime("%Y-%m-%dT%H:%M:%SZ")
        self.prepared = SimpleNamespace(
            plan=SimpleNamespace(
                payload={
                    "presenter_session_id": self.presenter.presenter_session_id,
                    "challenge_expires_at": self.expiry,
                }
            ),
            plan_commitment="hmac-sha256:" + "7" * 64,
        )
        self.display = construction_display(
            selection={
                "schema_id": "agent.run.sequential.response_construction_selection.v1",
                "schema_version": 1,
                "operator_provider_ids": [],
            },
            stages=[],
        )
        self.client = TestClient(
            route_app(
                AppAgentSessionEndpoint(
                    service=self.service, worker=None, sequential_control=self.owner
                )
            )
        )
        self.addCleanup(self.client.close)
        self.url += f"/{self.claimed.turn_id}/response-construction"
        self.headers = {
            **AUTHORIZATION,
            "Origin": SHELL_ORIGIN,
            "Branespace-Presenter-Session-Id": self.presenter.presenter_session_id,
        }

    def events(self):
        with self.reopen().session(readonly=True) as session, session.read_snapshot():
            return session.events.list_events_by_type(event_types=(DECISION_EVENT_TYPE,))

    def test_uncertain_commit_consumes_custody_without_retry(self):
        with self.provider.session() as session:
            session_type = type(session)
        transaction = session_type.transaction

        @contextmanager
        def uncertain_transaction(storage):
            with transaction(storage) as scope:
                yield scope
            raise RuntimeError("injected lost commit acknowledgement")

        with self.pending_review() as (plan, future):
            proof = self.proof(plan)
            with (
                patch.object(session_type, "transaction", uncertain_transaction),
                self.assertRaises(RuntimeError),
            ):
                self.owner.decide_response_construction(**self.surface, proof=proof)
            with self.assertRaises(ConversationConstructionReviewError):
                future.result(timeout=2)
            with self.assertRaises(ConversationConstructionReviewError):
                self.owner.decide_response_construction(**self.surface, proof=proof)
        self.assertEqual(len(self.events()), 1)


class SQLiteSelectedResponseReviewTests(SelectedResponseReviewContract, unittest.TestCase):
    def setUp(self):
        runtime_fixture.SQLiteRuntimeStorageTests.setUp(self)
        self.configure_review()

    reopen = native.SQLiteConversationStorageTests.reopen


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV")
    and os.environ.get("BRANESPACE_TEST_POSTGRES_PORT"),
    "disposable PostgreSQL not supplied",
)
class PostgreSQLSelectedResponseReviewTests(SelectedResponseReviewContract, unittest.TestCase):
    def setUp(self):
        native.PostgreSQLConversationStorageTests.setUp(self)
        self.configure_review()

    reopen = native.PostgreSQLConversationStorageTests.reopen
