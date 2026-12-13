"""Native persistence and actual HTTP consent for standard conversation filters."""

import os
import unittest
from contextlib import contextmanager
from unittest.mock import patch

from branespace.app.services.agents.sessions.construction.review import (
    DECISION_EVENT_TYPE,
    ConversationConstructionReviewError,
)
from tests.integration.agents.session_workers.test_selected_sequential_intake import (
    SelectedSequentialIntakeContract,
)
from tests.integration.agents.sessions import test_response_construction_review as review_fixture
from tests.integration.substrate.persistence import test_conversation_storage as native
from tests.integration.substrate.persistence import test_runtime_storage as runtime_fixture


class _SelectedResponseReviewUniqueContract:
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
    test_http_requires_surface_proof_and_never_retries_decisions = (
        cases.test_http_requires_surface_proof_and_never_retries_decisions
    )

    def configure_review(self):
        self.arrange()
        review_fixture.open_presenter_session(self)
        self.headers["Branespace-Presenter-Session-Id"] = self.presenter.presenter_session_id
        accepted = self.submit(
            run_defaults={
                "computer_allowance": 1,
                "delegation_lifetime_seconds": 60,
                "response_operators": [],
            }
        )
        self.assertEqual(accepted.status_code, 202, accepted.text)
        review_fixture.configure_review_claimed_surface(self)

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


class SelectedResponseReviewContract(_SelectedResponseReviewUniqueContract):
    cases = review_fixture.ConversationConstructionReviewTests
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


class SQLiteSelectedResponseReviewTests(_SelectedResponseReviewUniqueContract, unittest.TestCase):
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
