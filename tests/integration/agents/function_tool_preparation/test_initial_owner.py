"""Managed controlling-terminal consent retains one live launch on its owner thread."""

from __future__ import annotations

import copy
import pickle
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from unittest.mock import patch
from uuid import uuid4

from branespace.app.services.agent_runs.function_tools import initial_owner as owner_module
from branespace.app.services.agent_runs.function_tools.initial_owner import (
    FunctionToolInitialOwnerOutcomeUnknown,
    FunctionToolInitialOwnerUnavailable,
    prepare_function_tool_cli_initial_run,
)
from branespace.app.services.agent_runs.function_tools.initial_preparation import (
    prepare_function_tool_initial_consent,
)
from branespace.app.services.agent_runs.function_tools.inspection import inspect_function_tool_run
from branespace.app.services.agent_runs.sequential.initial_challenge_persistence import (
    read_durable_sequential_run_challenge,
)
from branespace.kernel.domain.agents.sequential_run_challenges import (
    SequentialRunSupervisedChallengeState,
)
from tests.integration.agents.function_tool_preparation import test_initial_authority as fixture
from tests.integration.agents.function_tool_preparation import (
    test_profile_preparation as profile_fixture,
)

_PRESENTER = (
    "branespace.app.services.agent_runs.function_tools.initial_owner."
    "LocalSequentialRunInitialChallengePresenter.present"
)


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
                "branespace.app.services.agent_runs.sequential.initial_challenge_persistence."
                "_transaction_utc_timestamp",
                side_effect=lambda _connection: clock[0],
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
            patch.object(owner_module, "read_durable_sequential_run_challenge", return_value=None),
        ):
            result = owner.present_and_consume()
        self.assertEqual(result.state.value, "outcome_unknown")
        self.assertIsNone(result.custody)
        consumed = self.read(challenge_id)
        self.assertIs(consumed.state, SequentialRunSupervisedChallengeState.CONSUMED)
        inspection = inspect_function_tool_run(
            home=self.f.owner.harness.home, job_id=consumed.payload["job_id"]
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
