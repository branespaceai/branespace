"""Implicit approval retains expectations while both writers recheck authority."""

from __future__ import annotations

import unittest
from contextlib import ExitStack
from dataclasses import asdict
from unittest.mock import patch
from uuid import uuid4

from branespace.app.services.agents.runs.function_tools.preparation import owner as owner_module
from branespace.app.services.agents.runs.function_tools.preparation.owner import (
    FunctionToolInitialOwnerUnavailable,
)
from branespace.app.services.agents.tools.preparation import profile as profile_module
from branespace.data_layer.sqlite.governance.permissions.scoped_store import (
    SQLiteScopedPermissionGrantStore,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_run_challenges import (
    SequentialRunSupervisedChallengeState,
)
from branespace.kernel.services.permissions.scoped_grants import ScopedPermissionGrantService
from tests.integration.agents.function_tool_preparation.initial_consent import (
    test_implicit_initial_owner as implicit_fixture,
)

_CAPTURE = "capture_function_tool_initial_authority"
_IMPLICIT_CAS = "apply_implicit_per_operation_sequential_run_challenge_approval_with_receipt"
_INITIALIZE = "_consume_approved_challenge_and_initialize_sequential_agent_session"


class FunctionToolImplicitInitialSnapshotTests(unittest.TestCase):
    def setUp(self):
        # Compose helpers without inheriting and rerunning the fixture's tests.
        self.factory = implicit_fixture.FunctionToolImplicitWebInitialOwnerTests()
        self.factory.addCleanup = self.enterContext(ExitStack()).callback

    def assert_no_effects(self, fixture):
        self.assertEqual(fixture.h.requests(), [])
        self.assertFalse(fixture.h.computer_calls.exists())

    def assert_initialized(self, fixture, result, before_jobs):
        if result.custody is not None:
            self.addCleanup(result.custody.close)
        self.assertEqual(result.state.value, "initialized")
        self.assertIs(result.challenge.state, SequentialRunSupervisedChallengeState.CONSUMED)
        self.assertEqual(fixture.read(), result.challenge)
        current = fixture.f.sessions.get_turn(
            session_id=fixture.f.session_id, turn_id=fixture.turn.turn_id
        )
        self.assertEqual(current.job_id, result.challenge.payload["job_id"])
        self.assertEqual(current.run_id, result.challenge.payload["run_id"])
        self.assertEqual(result.custody._turn.run_id, current.run_id)
        self.assertEqual(len(fixture.h.store.list_jobs()), len(before_jobs) + 1)
        self.assertEqual(fixture.h.store.list_moves_for_run(current.run_id), ())
        self.assert_no_effects(fixture)

    def test_implicit_consumption_passes_original_expectations_without_recapturing(self):
        fixture = self.factory.fixture()
        expected = fixture.owner._prepared_authority
        self.assertIsNotNone(expected)
        before_jobs = fixture.h.store.list_jobs()
        with (
            patch.object(owner_module, _CAPTURE, wraps=getattr(owner_module, _CAPTURE)) as capture,
            patch.object(
                owner_module, _INITIALIZE, wraps=getattr(owner_module, _INITIALIZE)
            ) as initialize,
            patch.object(
                profile_module,
                "prepare_function_tool_profile",
                side_effect=AssertionError("Consumption recompiled retained Profile configuration"),
            ) as full_prepare,
            patch("socket.getaddrinfo", side_effect=AssertionError("Consumption used networking")),
        ):
            result = fixture.owner.consume_web_without_effect_delegation()
        self.assert_initialized(fixture, result, before_jobs)
        capture.assert_not_called()
        full_prepare.assert_not_called()
        initialize.assert_called_once()
        self.assertIs(initialize.call_args.kwargs["sealed_authority"], expected)
        self.assertIsNone(result.custody._initial_proof_digest)

    def test_revocation_after_implicit_approval_is_rejected_by_consumption_writer(self):
        for regrant in (False, True):
            with self.subTest(regrant=regrant):
                self.assert_changed_grant_rejected(regrant=regrant)

    def assert_changed_grant_rejected(self, *, regrant):
        fixture = self.factory.fixture()
        expected = fixture.owner._prepared_authority
        review = fixture.grants.inspect()
        requirement = next(item for item in review.requirements if item.role == "leaf_effect")
        before_jobs = fixture.h.store.list_jobs()
        original_approve = getattr(owner_module, _IMPLICIT_CAS)
        receipts, changed = [], []
        store = SQLiteScopedPermissionGrantStore(fixture.h.connection)
        before_grant = store.get_current_with_event_revision(**asdict(requirement.grant))

        def approve_then_revoke(**kwargs):
            receipt = original_approve(**kwargs)
            receipts.append(receipt)
            # The approval transaction has returned and released its write lock.
            # Revoke canonically before the independent consumption transaction.
            fixture.grants.revoke(
                requirement_id=requirement.requirement_id,
                expected_preset_revision=review.preset_revision,
                expected_grant_revision=requirement.grant_revision,
                idempotency_key=str(uuid4()),
                command_origin="local.http",
            )
            if regrant:
                # Exercise changed active record equality without depending on
                # clock resolution or claiming detection of identical-value ABA.
                ScopedPermissionGrantService(
                    grants=store,
                    events=fixture.h.events,
                    transactions=fixture.h.transactions,
                ).grant(
                    **asdict(requirement.grant),
                    authority_scope=before_grant[0].authority_scope,
                    actor_id="snapshot.test.changed.operator",
                )
            changed.append(store.get_current_with_event_revision(**asdict(requirement.grant)))
            return receipt

        with (
            patch.object(owner_module, _IMPLICIT_CAS, side_effect=approve_then_revoke),
            patch.object(owner_module, _CAPTURE, wraps=getattr(owner_module, _CAPTURE)) as capture,
            patch.object(
                owner_module, _INITIALIZE, wraps=getattr(owner_module, _INITIALIZE)
            ) as initialize,
        ):
            result = fixture.owner.consume_web_without_effect_delegation()
        self.assertEqual(len(receipts), 1)
        self.assertTrue(receipts[0].applied)
        self.assertIs(receipts[0].challenge.state, SequentialRunSupervisedChallengeState.APPROVED)
        self.assertEqual(len(changed), 1)
        self.assertIsNotNone(changed[0][0])
        self.assertEqual(changed[0][0].status.value, "active" if regrant else "revoked")
        self.assertNotEqual(changed[0][0], before_grant[0])
        self.assertNotEqual(changed[0][1], requirement.grant_revision)
        if regrant:
            self.assertEqual(changed[0][0].granted_by, "snapshot.test.changed.operator")
        capture.assert_not_called()
        initialize.assert_called_once()
        self.assertIs(initialize.call_args.kwargs["sealed_authority"], expected)
        self.assertEqual(result.state.value, "denied")
        self.assertIsNone(result.custody)
        self.assertIs(fixture.read().state, SequentialRunSupervisedChallengeState.INVALIDATED)
        self.assertEqual(fixture.h.store.list_jobs(), before_jobs)
        self.assertEqual(
            store.get_current_with_event_revision(**asdict(requirement.grant)), changed[0]
        )
        self.assert_no_effects(fixture)

    def test_lost_implicit_acknowledgement_never_consumes_or_retries_snapshot(self):
        fixture = self.factory.fixture()
        before_jobs = fixture.h.store.list_jobs()
        original_approve = getattr(owner_module, _IMPLICIT_CAS)

        def lose_receipt(**kwargs):
            original_approve(**kwargs)
            raise ValueError("fixture_lost_implicit_approval_acknowledgement")

        with (
            patch.object(owner_module, _IMPLICIT_CAS, side_effect=lose_receipt) as approve,
            patch.object(owner_module, _CAPTURE, wraps=getattr(owner_module, _CAPTURE)) as capture,
            patch.object(owner_module, _INITIALIZE) as initialize,
        ):
            result = fixture.owner.consume_web_without_effect_delegation()
            before_retry = fixture.h.events.list_events()
            with self.assertRaises(FunctionToolInitialOwnerUnavailable):
                fixture.owner.consume_web_without_effect_delegation()
            self.assertEqual(fixture.h.events.list_events(), before_retry)
        approve.assert_called_once()
        capture.assert_not_called()
        initialize.assert_not_called()
        self.assertEqual(result.state.value, "outcome_unknown")
        self.assertIsNone(result.custody)
        self.assertIs(fixture.read().state, SequentialRunSupervisedChallengeState.APPROVED)
        self.assertEqual(fixture.h.store.list_jobs(), before_jobs)
        self.assertIsNone(fixture.owner._prepared_authority)
        self.assert_no_effects(fixture)

    def test_explicit_signed_consumption_still_captures_fresh_expectations(self):
        fixture = self.factory.fixture(per_operation=False)
        original_expected = fixture.owner._prepared_authority
        original_capture = getattr(owner_module, _CAPTURE)
        before_jobs = fixture.h.store.list_jobs()
        captured = []

        def capture_current(prepared):
            current = original_capture(prepared)
            captured.append(current)
            return current

        with (
            patch.object(owner_module, _CAPTURE, side_effect=capture_current) as capture,
            patch.object(
                owner_module, _INITIALIZE, wraps=getattr(owner_module, _INITIALIZE)
            ) as initialize,
        ):
            result = fixture.owner.decide_web_and_consume(**fixture.inputs())
        self.assert_initialized(fixture, result, before_jobs)
        capture.assert_called_once()
        initialize.assert_called_once()
        self.assertIs(initialize.call_args.kwargs["sealed_authority"], captured[0])
        self.assertIsNot(captured[0], original_expected)
        self.assertIsNotNone(result.custody._initial_proof_digest)
