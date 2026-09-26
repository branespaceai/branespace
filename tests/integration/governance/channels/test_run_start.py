"""Actual channel turn through original consent consumption; transport alone is a fixture."""

import unittest
from unittest.mock import patch
from uuid import uuid4

from branespace.app.services.agents.runs.function_tools.preparation.owner import (
    prepare_function_tool_remote_initial_run,
)
from branespace.app.services.agents.sequential_presets.function_tool_authority import (
    FunctionToolProfileAuthority,
)
from branespace.app.services.agents.sessions.context.function_tool_context import (
    prepare_function_tool_remote_turn,
)
from branespace.app.services.agents.sessions.runtime.function_tool_execution import (
    execute_function_tool_remote_turn,
)
from branespace.app.services.agents.sessions.runtime.function_tool_preparation import (
    prepare_function_tool_remote_roles,
)
from branespace.app.services.governance.remote_channels.presenter import _ChannelRouteControls
from branespace.app.services.governance.remote_channels.run import _RemoteTurnAuthority
from tests.integration.agents.function_tool_approval.worker import (
    test_remote_worker as worker_fixture,
)
from tests.integration.agents.function_tools.execution import test_model_moves as model_fixture
from tests.integration.governance.channels import test_submission as fixture
from tests.unit.agents.run_contracts import test_function_tool_initial_challenges as values


class RemoteRunStartTests(unittest.TestCase):
    def fixture(self):
        f = fixture.RemoteSubmissionTests()
        self.addCleanup(f.doCleanups)
        with patch.object(model_fixture, "WORKER_SOURCE", worker_fixture.WORKER_SOURCE):
            f.setUp()
        _, turn = f.submit()
        controls = _ChannelRouteControls(f.transport)
        self.addCleanup(controls.close)
        remote = _RemoteTurnAuthority(f.admission, turn, controls, lifetime_seconds=900)
        self.addCleanup(remote.close)
        roles = self.enterContext(
            prepare_function_tool_remote_roles(
                **f.f.arguments(f.h),
                remote=remote,
                predicate_count=1,
                computer_allowance=1,
                delegation_lifetime_seconds=600,
            )
        )
        grants = FunctionToolProfileAuthority(profile=roles.profile, computer=roles.computer)
        self.addCleanup(grants.close)
        review = grants.inspect()
        grants.authorize_all(
            grant_requirements_snapshot_id=review.grant_requirements_snapshot_id,
            expected_preset_revision=review.preset_revision,
            idempotency_key=str(uuid4()),
            command_origin="local.cli",
        )
        _, request, _ = values.payloads(turn.execution_profile)
        for predicate in request["computer_predicates"]:
            predicate["approval_requirement"] = "per_operation"
        prepared = prepare_function_tool_remote_turn(
            roles=roles,
            claimed=turn,
            computer_predicates=request["computer_predicates"],
        )
        owner = prepare_function_tool_remote_initial_run(prepared)
        self.addCleanup(owner.close)
        return f, remote, prepared, owner

    def test_original_initial_owner_starts_remote_run_without_local_presenter(self):
        f, remote, prepared, owner = self.fixture()
        result = owner.consume_remote_without_effect_delegation()
        self.assertEqual(result.state.value, "initialized")
        self.addCleanup(result.custody.close)
        self.assertEqual(result.custody._turn.command_origin, "remote.channel")
        self.assertEqual(prepared.authority.payload["initiator"], remote.initiator.payload)
        self.assertEqual(result.custody._token.challenge.payload["remote_channel"], remote.context)
        presenter = remote.bind_run(result.custody)
        self.assertEqual(presenter.run_id, result.custody._turn.run_id)
        self.assertEqual(presenter.session, remote.session)
        self.assertEqual(f.h.requests(), [])
        self.assertFalse(f.h.computer_calls.exists())

    def test_real_remote_worker_publishes_canonical_reply(self):
        f, remote, prepared, owner = self.fixture()
        result = owner.consume_remote_without_effect_delegation()
        self.assertEqual(result.state.value, "initialized")
        self.addCleanup(result.custody.close)
        f.h.set_response(worker_fixture.FINAL)
        terminal = execute_function_tool_remote_turn(result.custody)
        self.assertEqual(terminal.state.value, "completed")
        self.assertEqual(
            f.sessions._turn_view(terminal).output_text_blocks,
            (worker_fixture.FINAL["assistant_text"],),
        )
        self.assertEqual(len(f.h.requests()), 1)
