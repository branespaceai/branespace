"""Remote initial consent is a distinct variant of the existing Run state machine."""

import unittest
from copy import deepcopy
from uuid import uuid4

from branespace.kernel.domain.agents.sequential.admission.remote_channels import (
    REMOTE_RUN_APPROVAL_METHOD,
    REMOTE_RUN_CHALLENGE_SCHEMA_ID,
    REMOTE_RUN_PRESENTER_ID,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_run_challenge_states import (
    approve_remote_run_challenge_without_effect_delegation,
    approve_sequential_run_challenge_without_effect_delegation,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_run_challenges import (
    SequentialRunChallengeToken,
    SequentialRunChallengeValidationError,
    SequentialRunDisplayedPlan,
    SequentialRunPrepareRequest,
    build_sequential_run_prepare_result,
    new_prepared_sequential_run_challenge,
    new_sequential_run_challenge_packet,
)
from branespace.kernel.domain.governance.remote_channels import RemoteRouteBinding
from branespace.kernel.domain.tools.agent.authority.initial_consent import (
    FUNCTION_TOOL_REMOTE_CHALLENGE_SCHEMAS,
)
from tests.unit.agents.run_contracts import test_function_tool_initial_challenges as fixture


def remote_initial_values():
    descriptor, request, plan = fixture.payloads()
    turn = request["request"]["metadata"]["branespace.conversation_turn.v1"]
    route = RemoteRouteBinding(
        str(uuid4()),
        2,
        plan["host_generation_id"],
        "channel.fixture",
        "sha256:" + "a" * 64,
        "account",
        "chat",
        "participant",
        turn["conversation_id"],
        request["saved_profile_id"],
        request["saved_profile_revision"],
    )
    session = str(uuid4())
    for value, kind in ((request, "prepare_request"), (plan, "plan")):
        value["schema_id"] = FUNCTION_TOOL_REMOTE_CHALLENGE_SCHEMAS[kind]
        value["remote_channel"] = route.approval_context(turn["turn_id"])
        value["presenter_session_id"] = session
        for predicate in value["computer_predicates"]:
            predicate["approval_requirement"] = "per_operation"
    plan.update(
        command_origin="remote.channel",
        actor_id=route.actor_id,
        presenter_id=REMOTE_RUN_PRESENTER_ID,
        approval_method=REMOTE_RUN_APPROVAL_METHOD,
    )
    return descriptor, request, plan


class RemoteInitialConsentTests(unittest.TestCase):
    def test_remote_packet_and_durable_challenge_preserve_exact_route_context(self):
        descriptor, request, plan = remote_initial_values()
        packet = new_sequential_run_challenge_packet(
            challenge_id=plan["challenge_id"],
            safe_computer_resource_descriptor=descriptor,
            prepare_request=SequentialRunPrepareRequest(request),
            challenge_token=SequentialRunChallengeToken.generate(),
        )
        prepared = build_sequential_run_prepare_result(packet, SequentialRunDisplayedPlan(plan))
        challenge = new_prepared_sequential_run_challenge(
            prepared,
            physical_resource_lock_id="sha256:" + "b" * 64,
        )
        self.assertEqual(challenge.payload["schema_id"], REMOTE_RUN_CHALLENGE_SCHEMA_ID)
        self.assertEqual(challenge.payload["remote_channel"], plan["remote_channel"])
        self.assertEqual(challenge.payload["actor_id"], plan["actor_id"])
        with self.assertRaises(SequentialRunChallengeValidationError):
            approve_sequential_run_challenge_without_effect_delegation(
                challenge,
                prepare_result=prepared,
                transitioned_at=plan["issued_at"],
            )
        approved = approve_remote_run_challenge_without_effect_delegation(
            challenge,
            prepare_result=prepared,
            transitioned_at=plan["issued_at"],
        )
        self.assertEqual(approved.state.value, "approved")

    def test_remote_values_cannot_select_another_turn_local_presenter_or_delegated_effects(self):
        _, request, plan = remote_initial_values()
        for field, value in (
            ("actor_id", "local.node.operator"),
            ("command_origin", "local.cli"),
            ("presenter_id", "agent.run.presenter.local_web_shell.v1"),
            ("host_generation_id", str(uuid4())),
        ):
            with (
                self.subTest(field=field),
                self.assertRaises(SequentialRunChallengeValidationError),
            ):
                SequentialRunDisplayedPlan(plan | {field: value})
        for field, value in (
            ("turn_id", str(uuid4())),
            ("conversation_id", str(uuid4())),
        ):
            wrong = deepcopy(request)
            wrong["remote_channel"][field] = value
            with (
                self.subTest(field=field),
                self.assertRaises(SequentialRunChallengeValidationError),
            ):
                SequentialRunPrepareRequest(wrong)
        wrong = deepcopy(request)
        wrong["computer_predicates"][0]["approval_requirement"] = "run_delegated"
        with self.assertRaises(SequentialRunChallengeValidationError):
            SequentialRunPrepareRequest(wrong)
