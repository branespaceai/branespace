"""Selected per-operation Web admission never delegates later effect approval."""

import os
import unittest
from contextlib import ExitStack, contextmanager
from dataclasses import asdict, replace
from unittest.mock import patch
from uuid import uuid4

from branespace.app.services.agents.runs.function_tools.preparation import owner as owners
from branespace.app.services.agents.runs.sequential.preparation.initial import persistence
from branespace.kernel.ports.substrate.transactions import (
    TransactionCommittedCleanupError,
    TransactionRollbackOutcomeUnknownError,
    TransactionScopeError,
)
from branespace.kernel.services.composition_presets.sequential_agent_run import (
    SequentialAgentRunCompositionPresetRevisionConflict,
)
from tests.integration.agents.function_tool_preparation.storage import (
    fixture,
    test_live_owner,
    test_profile,
)
from tests.integration.agents.function_tools.profiles.test_saved_presets import ORIGIN, TIME


class ImplicitOwnerContract(fixture.ProfileFixture):
    authority = test_live_owner.LiveOwnerContract.authority
    command = test_live_owner.LiveOwnerContract.command
    arrange_intake = test_live_owner.LiveOwnerContract.arrange_intake
    web_roles = test_live_owner.LiveOwnerContract.web_roles
    submit_web = test_live_owner.LiveOwnerContract.submit_web
    prepare_web_context = test_live_owner.LiveOwnerContract.prepare_web_context
    prepare_web_owner = test_live_owner.LiveOwnerContract.prepare_web_owner
    read = test_live_owner.LiveOwnerContract.read
    no_run = test_live_owner.LiveOwnerContract.no_run

    def phase_check_failure(self, error):
        owner = self.prepare_web_owner(per_operation=True)
        apply = owners.apply_implicit_per_operation_sequential_run_challenge_approval_with_receipt
        initial = self.read()

        def fail_check(**arguments):
            validate = arguments["storage_authority_revalidator"]
            with ExitStack() as stack:

                def revalidate(storage, scope):
                    validate(storage, scope)
                    stack.enter_context(
                        patch.object(
                            type(storage.transactions), "require_phase_unchanged", side_effect=error
                        )
                    )

                return apply(**(arguments | {"storage_authority_revalidator": revalidate}))

        with patch.object(
            owners,
            "apply_implicit_per_operation_sequential_run_challenge_approval_with_receipt",
            fail_check,
        ):
            result = owner.consume_web_without_effect_delegation()
        self.assertEqual(self.read(), initial)
        self.no_run()
        self.assertIsNone(result.custody)
        with self.assertRaises(owners.FunctionToolInitialOwnerUnavailable):
            owner.consume_web_without_effect_delegation()
        return result

    def test_implicit_phase_check_failure_preserves_known_precommit_diagnostic(self):
        result = self.phase_check_failure(TransactionScopeError("synthetic private detail"))
        self.assertEqual(result.state.value, "unavailable")
        self.assertEqual(result.failure_code, "initial_storage_check_failed")
        self.assertNotIn("private detail", repr(result))

    def test_arbitrary_phase_check_error_does_not_claim_a_storage_cause(self):
        result = self.phase_check_failure(ValueError("synthetic unrelated error"))
        self.assertEqual(result.state.value, "unavailable")
        self.assertIsNone(result.failure_code)

    def test_lost_rollback_overrides_the_provisional_storage_check_diagnostic(self):
        writer = persistence._challenge_writer

        @contextmanager
        def lost_rollback(*args):
            try:
                with writer(*args) as value:
                    yield value
            except persistence.SequentialRunInitialChallengeStorageCheckFailed:
                raise TransactionRollbackOutcomeUnknownError(
                    "synthetic rollback acknowledgement loss"
                ) from None

        with patch.object(persistence, "_challenge_writer", lost_rollback):
            result = self.phase_check_failure(TransactionScopeError("synthetic check failure"))
        self.assertEqual(result.state.value, "outcome_unknown")
        self.assertIsNone(result.failure_code)

    def test_committed_approval_cleanup_loss_never_becomes_storage_refusal(self):
        owner = self.prepare_web_owner(per_operation=True)
        writer = persistence._challenge_writer

        @contextmanager
        def lost_cleanup(*args):
            with writer(*args) as value:
                yield value
            raise TransactionCommittedCleanupError("synthetic committed cleanup loss")

        with patch.object(persistence, "_challenge_writer", lost_cleanup):
            result = owner.consume_web_without_effect_delegation()
        self.assertEqual(self.read().state.value, "approved")
        self.assertEqual(result.state.value, "outcome_unknown")
        self.assertIsNone(result.failure_code)
        self.assertIsNone(result.custody)
        self.no_run()

    def test_start_failure_diagnostic_is_closed_and_unavailable_only(self):
        state = owners.SequentialRunInitialChallengeState
        for selected, code in (
            (state.OUTCOME_UNKNOWN, "initial_storage_check_failed"),
            (state.INITIALIZED, "initial_storage_check_failed"),
            (state.DENIED, "initial_storage_check_failed"),
            (state.UNAVAILABLE, "private/internal/detail"),
            (state.UNAVAILABLE, 1),
        ):
            with self.subTest(state=selected, code=code), self.assertRaises(TypeError):
                owners.FunctionToolInitialStartResult(selected, failure_code=code)

    def revoke(self, role="conversation_context"):
        review = self.web_grants.inspect()
        requirement = next(item for item in review.requirements if item.role == role)
        self.web_grants.revoke(
            requirement_id=requirement.requirement_id,
            expected_preset_revision=review.preset_revision,
            expected_grant_revision=requirement.grant_revision,
            idempotency_key=str(uuid4()),
            command_origin="local.http",
        )
        return requirement

    def assert_no_start(self, owner, *, state="unavailable"):
        with patch.object(
            owners, "_consume_approved_challenge_and_initialize_sequential_agent_session"
        ) as initialize:
            result = owner.consume_web_without_effect_delegation()
            initialize.assert_not_called()
        self.assertEqual(result.state.value, state)
        self.assertIsNone(result.custody)
        self.no_run()

    def test_actual_web_send_retains_per_operation_approval_and_one_use_custody(self):
        owner = self.prepare_web_owner(per_operation=True)
        self.assertTrue(owner.can_consume_web_without_effect_delegation())
        expected = owner._prepared_authority
        with (
            patch(test_live_owner._PRESENTER, side_effect=AssertionError("CLI prompt")),
            patch.object(owners, "_apply_verified_web_initial_challenge_decision") as signed,
            patch.object(owners, "capture_function_tool_initial_authority") as capture,
            patch.object(
                owners,
                "_consume_approved_challenge_and_initialize_sequential_agent_session",
                wraps=owners._consume_approved_challenge_and_initialize_sequential_agent_session,
            ) as initialize,
        ):
            result = owner.consume_web_without_effect_delegation()
        self.assertEqual(result.state.value, "initialized")
        self.addCleanup(result.custody.close)
        signed.assert_not_called()
        capture.assert_not_called()
        initialize.assert_called_once()
        self.assertIs(initialize.call_args.kwargs["sealed_authority"], expected)
        self.assertEqual(self.read(), result.challenge)
        self.assertIsNone(result.custody._initial_proof_digest)
        prepared, _, claim, plan = result.custody._claim_for_worker_launch()
        self.assertIs(prepared, self.prepared)
        self.assertEqual(claim.job.payload["initiator"]["command_origin"], "local.http")
        self.assertTrue(
            all(
                item["approval_requirement"] == "per_operation"
                for item in plan.payload["approved_predicates"]
            )
        )
        with self.reopen().session(readonly=True) as session:
            self.assertEqual(session.runtime.list_moves_for_run(claim.run.id), ())
        with self.assertRaises(owners.FunctionToolInitialOwnerUnavailable):
            owner.consume_web_without_effect_delegation()
        self.assertEqual(self.source.requests(), [])
        self.assertFalse(self.source.computer_calls.exists())

    def test_every_exact_grant_is_rechecked_before_implicit_approval(self):
        for role in ("agent_use", "leaf_effect", "model_tools", "conversation_context"):
            with self.subTest(role=role):
                owner = self.prepare_web_owner(per_operation=True)
                initial = self.read()
                self.assertTrue(owner.can_consume_web_without_effect_delegation())
                requirement = self.revoke(role)
                self.assert_no_start(owner)
                self.assertEqual(self.read(), initial)
                with (
                    self.reopen().phase_session(readonly=True) as read_owner,
                    read_owner.admitted_read() as (session, _),
                ):
                    grant, _ = session.scoped_permissions.get_current_with_event_revision(
                        **asdict(requirement.grant)
                    )
                    self.assertEqual(grant.status.value, "revoked")

    def test_implicit_approval_revalidates_without_borrowing_another_connection(self):
        from branespace.data_layer.common.transactions.connections import ConnectionOwner

        owner = self.prepare_web_owner(per_operation=True)
        apply = owners.apply_implicit_per_operation_sequential_run_challenge_approval_with_receipt
        reached = []

        def apply_with_occupied_read_capacity(**arguments):
            validate = arguments["storage_authority_revalidator"]

            def revalidate(storage, scope):
                reached.append(scope)
                with patch.object(
                    ConnectionOwner,
                    "lease",
                    side_effect=AssertionError(
                        "Implicit approval borrowed storage while holding its writer"
                    ),
                ):
                    validate(storage, scope)

            return apply(**(arguments | {"storage_authority_revalidator": revalidate}))

        with patch.object(
            owners,
            "apply_implicit_per_operation_sequential_run_challenge_approval_with_receipt",
            apply_with_occupied_read_capacity,
        ):
            result = owner.consume_web_without_effect_delegation()
        self.assertTrue(reached)
        self.assertEqual(result.state.value, "initialized")
        self.addCleanup(result.custody.close)
        self.assertEqual(self.source.requests(), [])
        self.assertFalse(self.source.computer_calls.exists())

    def test_revocation_between_approval_and_consumption_prevents_run_creation(self):
        owner = self.prepare_web_owner(per_operation=True)
        apply = owners.apply_implicit_per_operation_sequential_run_challenge_approval_with_receipt

        def revoke_after_decision(**arguments):
            receipt = apply(**arguments)
            self.assertTrue(receipt.applied)
            self.revoke()
            return receipt

        with patch.object(
            owners,
            "apply_implicit_per_operation_sequential_run_challenge_approval_with_receipt",
            revoke_after_decision,
        ):
            result = owner.consume_web_without_effect_delegation()
        self.assertEqual(result.state.value, "denied")
        self.assertIsNone(result.custody)
        self.assertEqual(self.read().state.value, "invalidated")
        self.no_run()

    def test_lost_implicit_acknowledgement_never_consumes_or_retries(self):
        owner = self.prepare_web_owner(per_operation=True)
        apply = owners.apply_implicit_per_operation_sequential_run_challenge_approval_with_receipt

        def lose_acknowledgement(**arguments):
            apply(**arguments)
            raise persistence.SequentialRunInitialChallengePersistenceOutcomeUnknownError

        with patch.object(
            owners,
            "apply_implicit_per_operation_sequential_run_challenge_approval_with_receipt",
            lose_acknowledgement,
        ):
            self.assert_no_start(owner, state="outcome_unknown")
        self.assertEqual(self.read().state.value, "approved")
        with self.assertRaises(owners.FunctionToolInitialOwnerUnavailable):
            owner.consume_web_without_effect_delegation()

    def test_active_turn_pins_profile_revision_after_eligibility(self):
        owner = self.prepare_web_owner(per_operation=True)
        initial = self.read()
        self.assertTrue(owner.can_consume_web_without_effect_delegation())
        with (
            self.assertRaises(SequentialAgentRunCompositionPresetRevisionConflict),
            self.reopen().session() as session,
        ):
            fixture.preset_service(session).replace(
                preset_id=self.preset.preset_id,
                expected_revision=self.preset.revision,
                document=replace(self.document, display_name="Changed after eligibility"),
                timestamp=TIME,
                **ORIGIN,
            )
        self.assertEqual(self.read(), initial)
        self.no_run()
        result = owner.consume_web_without_effect_delegation()
        self.assertEqual(result.state.value, "initialized")
        self.addCleanup(result.custody.close)

    def test_lost_presenter_after_eligibility_prevents_approval(self):
        owner = self.prepare_web_owner(per_operation=True)
        initial = self.read()
        self.assertTrue(owner.can_consume_web_without_effect_delegation())
        self.registry.close()
        self.assert_no_start(owner)
        self.assertEqual(self.read(), initial)

    def test_delegated_computer_predicate_still_requires_explicit_signed_approval(self):
        owner = self.prepare_web_owner()
        initial = self.read()
        self.assertFalse(owner.can_consume_web_without_effect_delegation())
        with self.assertRaises(owners.FunctionToolInitialOwnerUnavailable):
            owner.consume_web_without_effect_delegation()
        self.assertEqual(self.read(), initial)
        self.no_run()

    def test_expiry_at_approval_writer_prevents_initialization(self):
        owner = self.prepare_web_owner(per_operation=True)
        expiry = self.read().payload["expires_at"]
        apply = owners.apply_implicit_per_operation_sequential_run_challenge_approval_with_receipt

        def expire_at_writer(**arguments):
            with patch.object(persistence, "_transaction_utc_timestamp", return_value=expiry):
                return apply(**arguments)

        with patch.object(
            owners,
            "apply_implicit_per_operation_sequential_run_challenge_approval_with_receipt",
            expire_at_writer,
        ):
            self.assert_no_start(owner, state="expired")
        self.assertEqual(self.read().state.value, "expired")


class SQLiteImplicitOwnerTests(ImplicitOwnerContract, unittest.TestCase):
    setUp = test_profile.SQLiteProfileTests.setUp
    reopen = test_profile.SQLiteProfileTests.reopen


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"), "disposable PostgreSQL required"
)
class PostgreSQLImplicitOwnerTests(ImplicitOwnerContract, unittest.TestCase):
    setUp = test_profile.PostgreSQLProfileTests.setUp
    reopen = test_profile.PostgreSQLProfileTests.reopen

    def test_selected_implicit_owner_never_opens_sqlite(self):
        with patch("sqlite3.connect", side_effect=AssertionError("unselected SQLite")) as opened:
            self.test_actual_web_send_retains_per_operation_approval_and_one_use_custody()
            opened.assert_not_called()
