"""Managed controlling-terminal consent retains one live launch on its owner thread."""

from __future__ import annotations

import copy
import pickle
import unittest
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import UTC, datetime
from unittest.mock import patch
from uuid import uuid4

from branespace.app.services.agents.runs.function_tools.execution.coordinator import (
    execute_function_tool_cli_launch,
)
from branespace.app.services.agents.runs.function_tools.inspection.runs import (
    inspect_function_tool_run,
)
from branespace.app.services.agents.runs.function_tools.preparation import owner as owner_module
from branespace.app.services.agents.runs.function_tools.preparation.initial import (
    prepare_function_tool_initial_consent,
)
from branespace.app.services.agents.runs.function_tools.preparation.owner import (
    FunctionToolInitialOwnerOutcomeUnknown,
    FunctionToolInitialOwnerUnavailable,
    FunctionToolInitialWebDecisionRejected,
    prepare_function_tool_cli_initial_run,
    prepare_function_tool_web_initial_run,
)
from branespace.app.services.agents.runs.sequential.http.owner import (
    initial_challenge as web_decision,
)
from branespace.app.services.agents.runs.sequential.preparation.initial.persistence import (
    read_durable_sequential_run_challenge,
)
from branespace.app.services.agents.sequential_presets.function_tool_authority import (
    FunctionToolProfileAuthority,
)
from branespace.app.services.agents.sessions.context.function_tool_context import (
    prepare_function_tool_web_turn,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_run_challenges import (
    SequentialRunApprovalDecisionValue,
    SequentialRunSupervisedChallengeState,
)
from tests.integration.agents.function_tool_preparation.initial_consent import (
    test_initial_authority as fixture,
)
from tests.integration.agents.function_tool_preparation.profiles import (
    test_preparation as profile_fixture,
)
from tests.integration.agents.function_tool_preparation.submissions import (
    test_submission as submission_fixture,
)
from tests.integration.agents.runs.sequential.admission import test_http_preparation as web_fixture
from tests.support.substrate.home import sqlite_storage_provider
from tests.unit.agents.run_contracts import test_function_tool_initial_challenges as consent_fixture

_PRESENTER = (
    "branespace.app.services.agents.runs.function_tools.preparation.owner."
    "LocalSequentialRunInitialChallengePresenter.present"
)


class FunctionToolWebInitialOwnerTests(unittest.TestCase):
    def setUp(self):
        self.f = submission_fixture.FunctionToolSubmissionTests()
        self.addCleanup(self.f.doCleanups)
        self.f.setUp()
        self.h = self.f.f.harness
        self.roles, self.registry = self.f.web_roles()
        self.session = self.f.web_session
        grants = FunctionToolProfileAuthority(
            profile=self.roles.profile, computer=self.roles.computer
        )
        self.addCleanup(grants.close)
        review = grants.inspect()
        grants.authorize_all(
            grant_requirements_snapshot_id=review.grant_requirements_snapshot_id,
            expected_preset_revision=review.preset_revision,
            idempotency_key=str(uuid4()),
            command_origin="local.http",
        )
        _, self.turn = self.f.submit_web(self.roles)
        _, request, _ = consent_fixture.payloads(self.turn.execution_profile)
        self.prepared = prepare_function_tool_web_turn(
            roles=self.roles,
            claimed=self.turn,
            computer_predicates=request["computer_predicates"],
        )
        self.owner = prepare_function_tool_web_initial_run(self.prepared)
        self.addCleanup(self.owner.close)
        self.initial = self.read()
        self.assertIs(self.initial.state, SequentialRunSupervisedChallengeState.PREPARED)

    def read(self):
        return read_durable_sequential_run_challenge(
            app_home=self.h.home,
            challenge_id=self.prepared.prepare_result.challenge_packet.challenge_id,
        )

    def inputs(self, *, decision=SequentialRunApprovalDecisionValue.APPROVE):
        return dict(
            challenge_packet=self.prepared.prepare_result.challenge_packet,
            decision=decision,
            presenter_proof=web_fixture._proof(
                challenge=self.initial, session=self.session, decision=decision
            ),
        )

    def test_exact_signed_web_decision_consumes_once_and_never_enters_the_cli_worker(self):
        inputs = self.inputs()
        invalid_inputs = (
            {"challenge_packet": replace(inputs["challenge_packet"], challenge_id=str(uuid4()))},
            {"decision": True},
            {"decision": SequentialRunApprovalDecisionValue.DENY},
            {"presenter_proof": replace(inputs["presenter_proof"], mac="hmac-sha256:" + "0" * 64)},
        )
        before = self.h.events.list_events()
        with patch.object(
            web_decision, "apply_verified_web_sequential_run_challenge_decision_with_receipt"
        ) as cas:
            for changed in invalid_inputs:
                with (
                    self.subTest(changed=tuple(changed)),
                    self.assertRaises(FunctionToolInitialWebDecisionRejected),
                ):
                    self.owner.decide_web_and_consume(**(inputs | changed))
            cas.assert_not_called()
        self.assertEqual(self.read(), self.initial)
        self.assertEqual(self.h.events.list_events(), before)
        with patch(_PRESENTER) as terminal:
            with self.assertRaises(FunctionToolInitialOwnerUnavailable):
                self.owner.present_and_consume()
            terminal.assert_not_called()
        result = self.owner.decide_web_and_consume(**inputs)
        self.assertEqual(result.state.value, "initialized")
        self.addCleanup(result.custody.close)
        self.assertEqual(self.read(), result.challenge)
        self.assertIs(result.challenge.state, SequentialRunSupervisedChallengeState.CONSUMED)
        with self.assertRaises(FunctionToolInitialOwnerUnavailable):
            self.owner.decide_web_and_consume(**inputs)
        with patch(
            "branespace.app.services.agents.runs.function_tools.execution.coordinator.launch_agent_run_sequential_worker"
        ) as worker:
            with self.assertRaises(RuntimeError):
                execute_function_tool_cli_launch(result.custody)
            worker.assert_not_called()
        self.assertFalse(result.custody._claimed)
        prepared, _, claim, _ = result.custody._claim_for_worker_launch()
        self.assertIs(prepared, self.prepared)
        self.assertEqual(claim.job.payload["initiator"]["command_origin"], "local.http")
        self.assertEqual(result.custody._turn.turn_id, self.turn.turn_id)
        self.assertEqual(
            result.custody._turn.web_presenter_session_id, self.session.presenter_session_id
        )
        self.assertEqual(self.h.store.list_moves_for_run(claim.run.id), ())
        self.assertEqual(self.h.requests(), [])
        self.assertFalse(self.h.computer_calls.exists())

    def test_signed_web_denial_releases_custody_without_creating_a_run(self):
        before = self.h.store.list_jobs()
        result = self.owner.decide_web_and_consume(
            **self.inputs(decision=SequentialRunApprovalDecisionValue.DENY)
        )
        self.assertEqual(result.state.value, "denied")
        self.assertEqual(result.challenge, self.read())
        self.assertIsNone(result.custody)
        self.assertIsNone(self.owner._prepared)
        self.assertEqual(self.h.store.list_jobs(), before)
        self.assertEqual(self.h.requests(), [])
        self.assertFalse(self.h.computer_calls.exists())

    def test_retired_web_presenter_refuses_consumption_before_the_decision_cas(self):
        inputs = self.inputs()
        before = self.h.store.list_jobs()
        self.registry.close()
        with patch.object(
            web_decision, "apply_verified_web_sequential_run_challenge_decision_with_receipt"
        ) as cas:
            result = self.owner.decide_web_and_consume(**inputs)
            cas.assert_not_called()
        self.assertEqual(result.state.value, "unavailable")
        self.assertIsNone(result.custody)
        self.assertIsNone(self.owner._prepared)
        self.assertEqual(self.read(), self.initial)
        self.assertEqual(self.h.store.list_jobs(), before)
        self.assertEqual(self.h.requests(), [])

    def test_lost_web_decision_acknowledgement_fences_consumption_and_retry(self):
        original = web_decision.apply_verified_web_sequential_run_challenge_decision_with_receipt
        inputs, before = self.inputs(), self.h.store.list_jobs()

        def lost(**kwargs):
            original(**kwargs)
            raise ValueError("fixture_lost_web_cas_acknowledgement")

        with patch.object(
            web_decision, "apply_verified_web_sequential_run_challenge_decision_with_receipt", lost
        ):
            result = self.owner.decide_web_and_consume(**inputs)
        self.assertEqual(result.state.value, "outcome_unknown")
        self.assertIsNone(result.custody)
        self.assertIsNone(self.owner._prepared)
        self.assertIs(self.read().state, SequentialRunSupervisedChallengeState.APPROVED)
        self.assertEqual(self.h.store.list_jobs(), before)
        with self.assertRaises(FunctionToolInitialOwnerUnavailable):
            self.owner.decide_web_and_consume(**inputs)
        self.assertEqual(self.h.requests(), [])


class FunctionToolInitialOwnerTests(unittest.TestCase):
    def setUp(self):
        self.f = fixture.FunctionToolInitialAuthorityTests()
        self.addCleanup(self.f.doCleanups)
        self.f.setUp()
        self.f.owner.authorize(self.f.owner.grants.inspect())

    def prepare(self):
        owner = prepare_function_tool_cli_initial_run(self.f.prepared)
        self.addCleanup(owner.close)
        return owner

    def test_terminal_consent_transfers_exact_custody_once_with_consumed_expiry(self):
        owner = self.prepare()
        self.assertIs(owner.prepare_result, self.f.prepared.prepare_result)
        self.assert_opaque(owner)
        with (
            ThreadPoolExecutor(max_workers=1) as pool,
            self.assertRaises(FunctionToolInitialOwnerUnavailable),
        ):
            pool.submit(owner.present_and_consume).result()
        with patch(_PRESENTER, return_value=True) as presenter:
            result = owner.present_and_consume()
        self.assertEqual(result.state.value, "initialized")
        presenter.assert_called_once_with(self.f.prepared.prepare_result)
        self.assertIs(result.challenge.state, SequentialRunSupervisedChallengeState.CONSUMED)
        self.addCleanup(result.custody.close)
        self.assert_opaque(result.custody)
        with ThreadPoolExecutor(max_workers=1) as pool, self.assertRaises(RuntimeError):
            pool.submit(result.custody._claim_for_worker_launch).result()
        prepared, token, claim, computer_plan = result.custody._claim_for_worker_launch()
        self.assertIs(prepared, self.f.prepared)
        self.assertIs(token.prepare_result, prepared.prepare_result)
        self.assertEqual(claim.binding, prepared.binding)
        self.assertEqual(
            computer_plan.payload["delegation_expires_at"], claim.delegation.scope.expires_at
        )
        with self.assertRaises(RuntimeError):
            result.custody._claim_for_worker_launch()
        with self.assertRaises(RuntimeError):
            owner.present_and_consume()
        self.assertEqual(self.f.owner.harness.requests(), [])
        self.assertFalse(self.f.owner.harness.computer_calls.exists())
        self.assertIsNone(owner._prepared)
        self.assertIsNone(owner._token)
        with ThreadPoolExecutor(max_workers=2) as pool:
            first = pool.submit(result.custody.close)
            second = pool.submit(result.custody.close)
            first.result()
            second.result()
        self.assertIsNone(result.custody._prepared)
        self.assertIsNone(result.custody._token)

    def assert_opaque(self, owner):
        token = self.f.prepared.prepare_result.challenge_packet.challenge_token.to_transport_value()
        self.assertNotIn(token, repr(owner))
        for copier in (copy.copy, copy.deepcopy, pickle.dumps):
            with self.assertRaises(TypeError):
                copier(owner)

    def assert_no_run(self, before):
        self.assertEqual(self.f.owner.harness.events.list_events(), before)
        self.assertEqual(self.f.owner.harness.requests(), [])
        self.assertFalse(self.f.owner.harness.computer_calls.exists())

    def read(self, challenge_id):
        return read_durable_sequential_run_challenge(
            app_home=self.f.owner.harness.home, challenge_id=challenge_id
        )

    def test_terminal_denial_creates_no_run_and_releases_custody(self):
        owner = self.prepare()
        before = self.f.owner.harness.events.list_events()
        with patch(_PRESENTER, return_value=False):
            result = owner.present_and_consume()
        self.assertEqual(result.state.value, "denied")
        self.assertEqual(result.challenge, self.read(result.challenge.challenge_id))
        self.assertIsNone(result.custody)
        self.assertIsNone(owner._prepared)
        self.assertTrue(self.f.owner.computer._used)
        self.assert_no_run(before)

    def test_expiry_while_terminal_is_open_creates_no_run(self):
        owner = self.prepare()
        clock = [datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")]
        expires = self.f.prepared.prepare_result.plan.payload["challenge_expires_at"]
        before = self.f.owner.harness.events.list_events()

        def approve_after_expiry(_prepared):
            clock[0] = expires
            return True

        with (
            patch(_PRESENTER, side_effect=approve_after_expiry),
            patch(
                "branespace.app.services.agents.runs.sequential.preparation.initial.persistence._transaction_utc_timestamp",
                side_effect=lambda _session, _scope: clock[0],
            ),
        ):
            result = owner.present_and_consume()
        self.assertEqual(result.state.value, "expired")
        self.assertIsNone(result.custody)
        self.assertTrue(self.f.owner.computer._used)
        self.assert_no_run(before)

    def test_missing_exact_grant_prevents_preparation_without_regranting(self):
        inspection = self.f.owner.grants.inspect()
        item = next(value for value in inspection.requirements if value.role == "agent_use")
        self.f.owner.grants.revoke(
            requirement_id=item.requirement_id,
            expected_preset_revision=inspection.preset_revision,
            expected_grant_revision=item.grant_revision,
            idempotency_key=str(uuid4()),
            command_origin="local.cli",
        )
        before = self.f.owner.harness.events.list_events()
        with self.assertRaisesRegex(
            FunctionToolInitialOwnerUnavailable, "^function_tool_initial_owner_unavailable$"
        ):
            self.prepare()
        self.assertIsNone(self.read(self.f.prepared.prepare_result.challenge_packet.challenge_id))
        self.assert_no_run(before)

    def test_profile_changed_in_terminal_cannot_create_a_run(self):
        owner = self.prepare()
        before = self.f.owner.harness.store.list_jobs()

        def change_profile(_prepared):
            profile_fixture.FunctionToolProfilePreparationTests.replace_profile(
                self, self.f.owner.harness, display_name="Changed during consent"
            )
            return True

        with patch(_PRESENTER, side_effect=change_profile):
            result = owner.present_and_consume()
        self.assertEqual(result.state.value, "unavailable")
        self.assertIsNone(result.custody)
        self.assertEqual(self.f.owner.harness.store.list_jobs(), before)
        self.assertTrue(self.f.owner.computer._used)
        self.assertEqual(self.f.owner.harness.requests(), [])

    def test_new_challenge_replaces_and_revokes_owner_during_terminal_consent(self):
        owner = self.prepare()
        original_id = self.f.prepared.prepare_result.challenge_packet.challenge_id
        replacement = []
        before = self.f.owner.harness.events.list_events()

        def replace_owner(_prepared):
            plan = self.f.prepared.prepare_result.plan.payload
            computer = profile_fixture.FunctionToolProfilePreparationTests.computer(
                self, self.f.owner.harness
            )
            prepared = prepare_function_tool_initial_consent(
                profile=self.f.owner.profile,
                computer=computer,
                request=plan["request"],
                computer_cwd=plan["computer_cwd"],
                computer_predicates=plan["computer_predicates"],
                operation_workspace=self.f.prepared.operation_workspace,
            )
            current = prepare_function_tool_cli_initial_run(prepared)
            self.addCleanup(current.close)
            replacement.append(current)
            return True

        with patch(_PRESENTER, side_effect=replace_owner):
            result = owner.present_and_consume()
        self.assertEqual(len(replacement), 1)
        self.assertEqual(result.state.value, "unavailable")
        self.assertEqual(
            self.read(original_id).state, SequentialRunSupervisedChallengeState.INVALIDATED
        )
        self.assertIsNotNone(replacement[0].prepare_result)
        self.assertTrue(self.f.owner.computer._used)
        self.assert_no_run(before)

    def test_consumed_readback_loss_preserves_one_running_zero_move_run_without_retry(self):
        owner = self.prepare()
        challenge_id = self.f.prepared.prepare_result.challenge_packet.challenge_id
        with (
            patch(_PRESENTER, return_value=True),
            patch(
                "branespace.app.services.agents.runs.sequential.preparation.session.initialization."
                "_strict_sequential_run_challenge_readback",
                side_effect=RuntimeError("fixture confirmation unavailable"),
            ),
        ):
            result = owner.present_and_consume()
        self.assertEqual(result.state.value, "outcome_unknown")
        self.assertIsNone(result.custody)
        consumed = self.read(challenge_id)
        self.assertIs(consumed.state, SequentialRunSupervisedChallengeState.CONSUMED)
        inspection = inspect_function_tool_run(
            storage_provider=sqlite_storage_provider(self.f.owner.harness.home),
            home=self.f.owner.harness.home,
            job_id=consumed.payload["job_id"],
        )
        self.assertEqual(inspection["classification"], "running")
        self.assertEqual(inspection["record"]["move_count"], 0)
        before = self.f.owner.harness.events.list_events()
        with self.assertRaises(FunctionToolInitialOwnerUnavailable):
            owner.present_and_consume()
        self.assert_no_run(before)

    def test_registration_loss_after_prepared_write_is_reported_as_unknown(self):
        before = self.f.owner.harness.events.list_events()
        with (
            patch.object(
                owner_module,
                "reconcile_live_computer_challenge_owner",
                side_effect=RuntimeError("private registration fault"),
            ),
            self.assertRaisesRegex(
                FunctionToolInitialOwnerOutcomeUnknown,
                "^function_tool_initial_owner_outcome_unknown$",
            ),
        ):
            self.prepare()
        self.assertIsNotNone(
            self.read(self.f.prepared.prepare_result.challenge_packet.challenge_id)
        )
        self.assertTrue(self.f.owner.computer._used)
        self.assert_no_run(before)
