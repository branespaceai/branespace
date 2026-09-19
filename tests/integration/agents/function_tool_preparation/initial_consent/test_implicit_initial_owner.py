"""Accepted Web turns can initialize without delegating later tool effects."""

from __future__ import annotations

import unittest
from dataclasses import asdict, replace
from unittest.mock import patch
from uuid import uuid4

from branespace.app.services.agent_runs.function_tools.preparation import owner as owner_module
from branespace.app.services.agent_runs.function_tools.preparation.owner import (
    FunctionToolInitialOwnerUnavailable,
    prepare_function_tool_web_initial_run,
)
from branespace.app.services.agent_runs.sequential.preparation.initial import (
    persistence as initial_challenge_persistence,
)
from branespace.app.services.agent_sessions.context.function_tool_context import (
    prepare_function_tool_web_turn,
)
from branespace.app.services.sequential_agent_run_composition_presets.function_tool_authority import (
    FunctionToolProfileAuthority,
)
from branespace.data_layer.sqlite.agents.sequential_presets.store import (
    SQLiteSequentialAgentRunCompositionPresetStore,
)
from branespace.data_layer.sqlite.governance.permissions.scoped_store import (
    SQLiteScopedPermissionGrantStore,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_run_challenges import (
    SequentialRunSupervisedChallengeState,
)
from branespace.kernel.services.composition_presets.sequential_agent_run import (
    SequentialAgentRunCompositionPresetRevisionConflict,
)
from tests.integration.agents.function_tool_preparation.initial_consent import (
    test_owner as initial_fixture,
)
from tests.integration.agents.function_tool_preparation.profiles import (
    test_preparation as profile_fixture,
)
from tests.integration.agents.function_tool_preparation.submissions import (
    test_submission as submission_fixture,
)
from tests.unit.agents.run_contracts import test_function_tool_initial_challenges as consent_fixture

_IMPLICIT_CAS = "apply_implicit_per_operation_sequential_run_challenge_approval_with_receipt"
_INITIALIZE = "_consume_approved_challenge_and_initialize_sequential_agent_session"


class FunctionToolImplicitWebInitialOwnerTests(unittest.TestCase):
    def fixture(self, *, per_operation=True):
        # Compose the existing fixture's real submission and proof helpers;
        # unittest must not inherit and rerun its separate signed-API tests.
        fixture = initial_fixture.FunctionToolWebInitialOwnerTests()
        self.addCleanup(fixture.doCleanups)
        fixture.f = submission_fixture.FunctionToolSubmissionTests()
        fixture.addCleanup(fixture.f.doCleanups)
        fixture.f.setUp()
        fixture.h = fixture.f.f.harness
        fixture.roles, fixture.registry = fixture.f.web_roles()
        fixture.session = fixture.f.web_session
        fixture.grants = FunctionToolProfileAuthority(
            profile=fixture.roles.profile, computer=fixture.roles.computer
        )
        fixture.addCleanup(fixture.grants.close)
        review = fixture.grants.inspect()
        fixture.grants.authorize_all(
            grant_requirements_snapshot_id=review.grant_requirements_snapshot_id,
            expected_preset_revision=review.preset_revision,
            idempotency_key=str(uuid4()),
            command_origin="local.http",
        )
        _, fixture.turn = fixture.f.submit_web(fixture.roles)
        _, request, _ = consent_fixture.payloads(fixture.turn.execution_profile)
        if per_operation:
            for predicate in request["computer_predicates"]:
                predicate["approval_requirement"] = "per_operation"
        fixture.prepared = prepare_function_tool_web_turn(
            roles=fixture.roles,
            claimed=fixture.turn,
            computer_predicates=request["computer_predicates"],
        )
        fixture.owner = prepare_function_tool_web_initial_run(fixture.prepared)
        fixture.addCleanup(fixture.owner.close)
        fixture.initial = fixture.read()
        self.assertIs(fixture.initial.state, SequentialRunSupervisedChallengeState.PREPARED)
        return fixture

    def assert_no_effects(self, fixture):
        self.assertEqual(fixture.h.requests(), [])
        self.assertFalse(fixture.h.computer_calls.exists())

    def assert_refused_before_initialization(self, fixture, *, state="unavailable"):
        before_jobs, before_events = fixture.h.store.list_jobs(), fixture.h.events.list_events()
        with patch.object(owner_module, _INITIALIZE) as initialize:
            result = fixture.owner.consume_web_without_effect_delegation()
            initialize.assert_not_called()
        self.assertEqual(result.state.value, state)
        self.assertIsNone(result.custody)
        self.assertIsNone(fixture.owner._prepared)
        self.assertEqual(fixture.h.store.list_jobs(), before_jobs)
        self.assertEqual(fixture.h.events.list_events(), before_events)
        self.assert_no_effects(fixture)
        return result

    def test_exact_accepted_web_turn_initializes_once_without_approving_any_operation(self):
        fixture = self.fixture()
        before = fixture.h.events.list_events()
        self.assertTrue(fixture.owner.can_consume_web_without_effect_delegation())
        self.assertEqual(fixture.h.events.list_events(), before)
        with (
            patch(initial_fixture._PRESENTER) as terminal,
            patch.object(owner_module, "_apply_verified_web_initial_challenge_decision") as signed,
        ):
            result = fixture.owner.consume_web_without_effect_delegation()
            terminal.assert_not_called()
            signed.assert_not_called()
        self.assertEqual(result.state.value, "initialized")
        self.addCleanup(result.custody.close)
        self.assertEqual(fixture.read(), result.challenge)
        self.assertIs(result.challenge.state, SequentialRunSupervisedChallengeState.CONSUMED)
        self.assertIsNone(result.custody._initial_proof_digest)
        self.assertEqual(result.custody._turn.turn_id, fixture.turn.turn_id)
        self.assertEqual(
            result.custody._turn.web_presenter_session_id, fixture.session.presenter_session_id
        )
        web = fixture.prepared.computer._web_presenter_context_for_operation_approval()
        self.assertIs(web.registry, fixture.registry)
        self.assertEqual(web.session.presenter_session_id, fixture.session.presenter_session_id)
        prepared, _, claim, plan = result.custody._claim_for_worker_launch()
        self.assertIs(prepared, fixture.prepared)
        self.assertEqual(claim.job.payload["initiator"]["command_origin"], "local.http")
        self.assertTrue(
            all(
                predicate["approval_requirement"] == "per_operation"
                for predicate in plan.payload["approved_predicates"]
            )
        )
        self.assertEqual(fixture.h.store.list_moves_for_run(claim.run.id), ())
        before = fixture.h.events.list_events()
        with self.assertRaises(FunctionToolInitialOwnerUnavailable):
            fixture.owner.consume_web_without_effect_delegation()
        self.assertEqual(fixture.h.events.list_events(), before)
        self.assert_no_effects(fixture)

    def test_every_exact_grant_is_rechecked_after_eligibility_without_promotion(self):
        for role in ("agent_use", "leaf_effect", "model_tools", "conversation_context"):
            with self.subTest(role=role):
                fixture = self.fixture()
                try:
                    self.assertTrue(fixture.owner.can_consume_web_without_effect_delegation())
                    review = fixture.grants.inspect()
                    requirement = next(item for item in review.requirements if item.role == role)
                    fixture.grants.revoke(
                        requirement_id=requirement.requirement_id,
                        expected_preset_revision=review.preset_revision,
                        expected_grant_revision=requirement.grant_revision,
                        idempotency_key=str(uuid4()),
                        command_origin="local.http",
                    )
                    store = SQLiteScopedPermissionGrantStore(fixture.h.connection)
                    before = store.get_current_with_event_revision(**asdict(requirement.grant))
                    self.assertIsNotNone(before)
                    self.assertEqual(before[0].status.value, "revoked")
                    self.assert_refused_before_initialization(fixture)
                    self.assertEqual(fixture.read(), fixture.initial)
                    self.assertEqual(
                        store.get_current_with_event_revision(**asdict(requirement.grant)), before
                    )
                finally:
                    fixture.doCleanups()

    def test_profile_or_presenter_changes_after_eligibility_cannot_approve_the_challenge(self):
        for change in ("profile", "presenter"):
            with self.subTest(change=change):
                fixture = self.fixture()
                try:
                    self.assertTrue(fixture.owner.can_consume_web_without_effect_delegation())
                    if change == "profile":
                        before = fixture.h.events.list_events()
                        with self.assertRaises(SequentialAgentRunCompositionPresetRevisionConflict):
                            profile_fixture.FunctionToolProfilePreparationTests.replace_profile(
                                self, fixture.h, display_name="Changed before implicit approval"
                            )
                        self.assertEqual(fixture.h.events.list_events(), before)
                        # The public writer correctly fences an in-use revision.
                        # Inject read-side drift to test the consuming fence too,
                        # without bypassing that writer or changing durable data.
                        changed = replace(
                            fixture.roles.profile.record, revision="rev_" + uuid4().hex
                        )
                        with patch.object(
                            SQLiteSequentialAgentRunCompositionPresetStore,
                            "get",
                            return_value=changed,
                        ):
                            self.assert_refused_before_initialization(fixture)
                    else:
                        fixture.registry.close()
                        self.assert_refused_before_initialization(fixture)
                    self.assertEqual(fixture.read(), fixture.initial)
                finally:
                    fixture.doCleanups()

    def test_expiry_inside_the_implicit_transaction_creates_no_run(self):
        fixture = self.fixture()
        self.assertTrue(fixture.owner.can_consume_web_without_effect_delegation())
        with patch.object(
            initial_challenge_persistence,
            "_transaction_utc_timestamp",
            return_value=fixture.initial.payload["expires_at"],
        ):
            self.assert_refused_before_initialization(fixture, state="expired")
        self.assertIs(fixture.read().state, SequentialRunSupervisedChallengeState.EXPIRED)

    def test_lost_implicit_decision_acknowledgement_fences_consumption_and_retry(self):
        fixture = self.fixture()
        original = getattr(owner_module, _IMPLICIT_CAS)
        before_jobs = fixture.h.store.list_jobs()

        def lost(**kwargs):
            original(**kwargs)
            raise ValueError("fixture_lost_implicit_cas_acknowledgement")

        with (
            patch.object(owner_module, _IMPLICIT_CAS, side_effect=lost) as cas,
            patch.object(owner_module, _INITIALIZE) as initialize,
        ):
            result = fixture.owner.consume_web_without_effect_delegation()
            cas.assert_called_once()
            initialize.assert_not_called()
        self.assertEqual(result.state.value, "outcome_unknown")
        self.assertIsNone(result.custody)
        self.assertIsNone(fixture.owner._prepared)
        self.assertIs(fixture.read().state, SequentialRunSupervisedChallengeState.APPROVED)
        self.assertEqual(fixture.h.store.list_jobs(), before_jobs)
        before = fixture.h.events.list_events()
        with self.assertRaises(FunctionToolInitialOwnerUnavailable):
            fixture.owner.consume_web_without_effect_delegation()
        self.assertEqual(fixture.h.events.list_events(), before)
        self.assert_no_effects(fixture)

    def test_computer_delegation_still_requires_the_existing_signed_web_decision(self):
        fixture = self.fixture(per_operation=False)
        before = fixture.h.events.list_events()
        with (
            patch.object(owner_module, _IMPLICIT_CAS) as implicit,
            patch.object(owner_module, _INITIALIZE) as initialize,
        ):
            self.assertFalse(fixture.owner.can_consume_web_without_effect_delegation())
            with self.assertRaises(FunctionToolInitialOwnerUnavailable):
                fixture.owner.consume_web_without_effect_delegation()
            implicit.assert_not_called()
            initialize.assert_not_called()
        self.assertEqual(fixture.read(), fixture.initial)
        self.assertEqual(fixture.h.events.list_events(), before)
        result = fixture.owner.decide_web_and_consume(**fixture.inputs())
        self.assertEqual(result.state.value, "initialized")
        self.addCleanup(result.custody.close)
        self.assertIsNotNone(result.custody._initial_proof_digest)
        self.assertIs(result.challenge.state, SequentialRunSupervisedChallengeState.CONSUMED)
        self.assert_no_effects(fixture)
