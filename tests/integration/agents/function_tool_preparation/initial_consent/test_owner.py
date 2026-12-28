"""Managed controlling-terminal consent retains one live launch on its owner thread."""

from __future__ import annotations

import copy
import pickle
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from unittest.mock import patch
from uuid import uuid4

from branespace.app.services.agents.runs.function_tools.preparation.owner import (
    FunctionToolInitialOwnerUnavailable,
    prepare_function_tool_cli_initial_run,
    prepare_function_tool_web_initial_run,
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
from tests.integration.agents.function_tool_preparation.submissions import (
    test_submission as submission_fixture,
)
from tests.integration.agents.runs.sequential.admission import test_http_preparation as web_fixture
from tests.unit.agents.run_contracts import test_function_tool_initial_challenges as consent_fixture

_PRESENTER = (
    "branespace.app.services.agents.runs.function_tools.preparation.owner."
    "LocalSequentialRunInitialChallengePresenter.present"
)


def _assert_initialized(case, result):
    if result.custody is not None:
        case.addCleanup(result.custody.close)
    case.assertEqual(result.state.value, "initialized")


class FunctionToolWebInitialOwnerTests(unittest.TestCase):
    def setUp(self):
        self._prepare_web_owner(per_operation=False)
        self.assertIs(self.initial.state, SequentialRunSupervisedChallengeState.PREPARED)

    def _prepare_web_owner(self, *, per_operation):
        self.f = submission_fixture.FunctionToolSubmissionTests()
        self.f.addCleanup = self.enterContext(ExitStack()).callback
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
        if per_operation:
            for predicate in request["computer_predicates"]:
                predicate["approval_requirement"] = "per_operation"
        self.prepared = prepare_function_tool_web_turn(
            roles=self.roles,
            claimed=self.turn,
            computer_predicates=request["computer_predicates"],
        )
        self.owner = prepare_function_tool_web_initial_run(self.prepared)
        self.addCleanup(self.owner.close)
        self.initial = self.read()
        return grants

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


class FunctionToolInitialOwnerTests(unittest.TestCase):
    def setUp(self):
        self.f = fixture.FunctionToolInitialAuthorityTests()
        self.f.set_up_authorized(self)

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
        _assert_initialized(self, result)
        presenter.assert_called_once_with(self.f.prepared.prepare_result)
        self.assertIs(result.challenge.state, SequentialRunSupervisedChallengeState.CONSUMED)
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

    def test_missing_exact_grant_prevents_preparation_without_regranting(self):
        self.f.revoke_agent_use()
        before = self.f.owner.harness.events.list_events()
        with self.assertRaisesRegex(
            FunctionToolInitialOwnerUnavailable, "^function_tool_initial_owner_unavailable$"
        ):
            self.prepare()
        self.assertIsNone(self.read(self.f.prepared.prepare_result.challenge_packet.challenge_id))
        self.assert_no_run(before)
