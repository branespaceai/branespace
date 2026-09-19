"""Implicit initiation cannot grant finite reads or constructed response authority."""

import unittest
from copy import deepcopy
from datetime import datetime, timedelta

from branespace.kernel.domain.agents.construction.sequential_response_construction import (
    AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_SELECTION_SCHEMA_ID,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_run_challenges import (
    SequentialRunChallengeToken,
    SequentialRunDisplayedPlan,
    SequentialRunPrepareRequest,
    SequentialRunSupervisedChallengeState,
    approve_sequential_run_challenge_without_effect_delegation,
    build_sequential_run_prepare_result,
    new_prepared_sequential_run_challenge,
    new_sequential_run_challenge_packet,
)
from branespace.kernel.domain.agents.sequential.computer.sequential_computer_executions import (
    SEQUENTIAL_RUN_COMPUTER_WEB_APPROVAL_METHOD,
    SEQUENTIAL_RUN_COMPUTER_WEB_PRESENTER_ID,
)
from branespace.kernel.domain.substrate.json_values import to_json_compatible
from branespace.kernel.domain.tools.agent.authority.initial_consent import (
    function_tool_initial_schemas,
)
from branespace.kernel.domain.tools.agent.authority.response_construction import (
    construction_display,
)
from branespace.kernel.domain.tools.agent.authority.scopes import (
    CONTEXTUAL_FUNCTION_TOOLS_PROFILE,
    FUNCTION_TOOLS_PROFILE,
)
from branespace.kernel.domain.tools.agent.declarations.bindings import (
    SavedToolBinding,
    SavedToolBindingSet,
)
from tests.contract.tools.agent.test_binding_authority import typed_binding_payload
from tests.unit.agents.run_contracts import test_function_tool_initial_challenges as tools
from tests.unit.agents.run_contracts import test_sequential_run_challenges as ordinary


def _prepared(
    *,
    profile=FUNCTION_TOOLS_PROFILE,
    delegated=False,
    constructed=False,
    legacy=False,
    per_operation=True,
    web=True,
):
    if legacy:
        descriptor = ordinary._descriptor()
        request = to_json_compatible(ordinary._prepare_request().payload)
        plan = ordinary._plan_payload(descriptor_digest=descriptor.descriptor_digest)
    else:
        descriptor, request, plan = tools.payloads(profile)
        schemas = function_tool_initial_schemas(delegated=delegated, constructed=constructed)
        request["schema_id"], plan["schema_id"] = schemas["prepare_request"], schemas["plan"]
    if web:
        request["presenter_session_id"] = ordinary._id(31)
        plan.update(
            command_origin="local.http",
            presenter_id=SEQUENTIAL_RUN_COMPUTER_WEB_PRESENTER_ID,
            approval_method=SEQUENTIAL_RUN_COMPUTER_WEB_APPROVAL_METHOD,
            presenter_session_id=request["presenter_session_id"],
        )
    if per_operation:
        for predicate in request["computer_predicates"]:
            predicate["approval_requirement"] = "per_operation"
        plan["computer_predicates"] = deepcopy(request["computer_predicates"])
    if delegated:
        binding = typed_binding_payload()
        binding["effective_policy"]["operation_approval_class"] = "run_delegated"
        bindings = SavedToolBindingSet((SavedToolBinding(binding),))
        entries = [
            {
                "binding_id": binding["binding_id"],
                "maximum_call_count": 1,
                "requests": [{"schema_version": 1, "document_id": "approved-document"}],
            }
        ]
        request.update(
            function_tool_binding_set_digest=bindings.digest, function_tool_delegations=entries
        )
        plan.update(
            function_tool_binding_set_digest=bindings.digest,
            function_tool_bindings=[to_json_compatible(bindings.bindings[0].payload)],
            function_tool_delegations=[{**entries[0], "destination": "exact-local-reader"}],
            function_tool_delegation_deadline=(
                datetime.fromisoformat(plan["issued_at"])
                + timedelta(seconds=plan["delegation_lifetime_seconds"])
            ).strftime("%Y-%m-%dT%H:%M:%SZ"),
        )
    if constructed:
        selection = {
            "schema_id": AGENT_RUN_SEQUENTIAL_RESPONSE_CONSTRUCTION_SELECTION_SCHEMA_ID,
            "schema_version": 1,
            "operator_provider_ids": [],
        }
        request["response_construction"] = selection
        plan["response_construction"] = construction_display(selection=selection, stages=[])
    packet = new_sequential_run_challenge_packet(
        challenge_id=plan["challenge_id"],
        safe_computer_resource_descriptor=descriptor,
        prepare_request=SequentialRunPrepareRequest(request),
        challenge_token=SequentialRunChallengeToken.generate(),
    )
    result = build_sequential_run_prepare_result(packet, SequentialRunDisplayedPlan(plan))
    return result, new_prepared_sequential_run_challenge(
        result, physical_resource_lock_id=ordinary._DIGEST_2
    )


class FunctionToolImplicitInitialTests(unittest.TestCase):
    def test_original_and_ordinary_per_operation_plans_keep_exact_one_use_challenge(self):
        for options in ({}, {"profile": CONTEXTUAL_FUNCTION_TOOLS_PROFILE}, {"legacy": True}):
            with self.subTest(options=options):
                result, challenge = _prepared(**options)
                approved = approve_sequential_run_challenge_without_effect_delegation(
                    challenge,
                    prepare_result=result,
                    transitioned_at=result.plan.payload["issued_at"],
                )
                self.assertIs(approved.state, SequentialRunSupervisedChallengeState.APPROVED)
                self.assertIs(challenge.state, SequentialRunSupervisedChallengeState.PREPARED)
                self.assertEqual(approved.challenge_id, challenge.challenge_id)
                self.assertIsNone(approved.payload["job_id"])
                with self.assertRaises(ValueError):
                    approve_sequential_run_challenge_without_effect_delegation(
                        approved,
                        prepare_result=result,
                        transitioned_at=result.plan.payload["issued_at"],
                    )

    def test_delegated_and_constructed_variants_require_explicit_consent_even_empty_stack(self):
        for options in (
            {"delegated": True},
            {"constructed": True},
            {"delegated": True, "constructed": True},
        ):
            with self.subTest(options=options):
                result, challenge = _prepared(**options)
                with self.assertRaises(ValueError):
                    approve_sequential_run_challenge_without_effect_delegation(
                        challenge,
                        prepare_result=result,
                        transitioned_at=result.plan.payload["issued_at"],
                    )

    def test_cli_computer_delegation_and_expired_challenges_remain_ineligible(self):
        for options in (
            {"web": False},
            {"per_operation": False},
            {"legacy": True, "per_operation": False},
        ):
            with self.subTest(options=options):
                result, challenge = _prepared(**options)
                with self.assertRaises(ValueError):
                    approve_sequential_run_challenge_without_effect_delegation(
                        challenge,
                        prepare_result=result,
                        transitioned_at=result.plan.payload["issued_at"],
                    )
        result, challenge = _prepared()
        with self.assertRaises(ValueError):
            approve_sequential_run_challenge_without_effect_delegation(
                challenge,
                prepare_result=result,
                transitioned_at=result.plan.payload["challenge_expires_at"],
            )
