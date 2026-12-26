"""Actual saved MCP scopes supply read-only pre-consumption authority facts."""

from __future__ import annotations

import sys
import unittest
from contextlib import ExitStack
from dataclasses import asdict
from datetime import UTC, datetime
from unittest.mock import patch
from uuid import uuid4

from pydantic import ValidationError

from branespace.app.services.agents.runs.core.context import AgentRunConversationHistorySource
from branespace.app.services.agents.runs.function_tools.inspection.runs import (
    inspect_function_tool_run,
)
from branespace.app.services.agents.runs.function_tools.preparation import (
    authority as initial_authority,
)
from branespace.app.services.agents.runs.function_tools.preparation.authority import (
    capture_function_tool_initial_authority,
)
from branespace.app.services.agents.runs.function_tools.preparation.initial import (
    FunctionToolInitialConsentUnavailable,
    prepare_function_tool_initial_consent,
)
from branespace.app.services.agents.runs.function_tools.preparation.owner import (
    prepare_function_tool_cli_initial_run,
)
from branespace.app.services.agents.runs.sequential.preparation.initial.persistence import (
    apply_cli_sequential_run_challenge_decision_with_receipt,
    prepare_durable_sequential_run_challenge,
)
from branespace.app.services.agents.runs.sequential.preparation.session.challenge_initialization import (
    _consume_approved_challenge_and_initialize_sequential_agent_session,
)
from branespace.app.services.agents.runs.sequential.preparation.session.contracts import (
    _delegation_scope_seed_for_consumed_challenge,
)
from branespace.app.services.agents.sessions.context.function_tool_context import (
    _selection_payload,
    prepare_function_tool_cli_turn,
)
from branespace.app.services.agents.sessions.context.operation_workspace import (
    AgentSessionOperationWorkspace,
)
from branespace.app.services.agents.sessions.context.selection import record_context_selection
from branespace.app.services.agents.sessions.context.turn_context import (
    conversation_context,
    operation_workspace,
)
from branespace.app.services.agents.sessions.lifecycle.commands import AgentSessionService
from branespace.app.services.agents.sessions.lifecycle.submission import (
    submit_function_tool_cli_turn,
)
from branespace.kernel.domain.agents.runs.agent_run_contracts import AgentRunInitiator
from branespace.kernel.domain.agents.sequential.admission.sequential_run_challenges import (
    SequentialRunSupervisedChallengeState,
    new_prepared_sequential_run_challenge,
    sequential_run_cli_approval_phrase,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_session_metadata import (
    sequential_agent_run_authority_scope,
)
from branespace.kernel.domain.agents.sessions.session_turns import (
    AgentSessionTurnSelection,
)
from branespace.kernel.services.composition_presets.sequential_agent_run import (
    SequentialAgentRunCompositionPresetRevisionConflict,
)
from branespace.surfaces.http.features.agents.sequential_presets.function_tool_grant_schemas import (
    FunctionToolGrantRequirementResponse,
)
from tests.integration.agents.function_tool_approval.inspection import (
    test_turn_inspection as turn_fixture,
)
from tests.integration.agents.function_tool_preparation.profiles import (
    test_preparation as profile_fixture,
)
from tests.integration.agents.function_tool_preparation.profiles import (
    test_remote_authority as fixture,
)
from tests.support.substrate.home import sqlite_storage_provider
from tests.unit.agents.run_contracts import test_function_tool_initial_challenges as consent_fixture
from tools.repository.repository_paths import REPOSITORY_ROOT


class FunctionToolInitialAuthorityTests(unittest.TestCase):
    def setUp(self, *, with_context=True, public_submission=False):
        self.owner = fixture.RemoteFunctionToolAuthorityTests()
        self.owner.addCleanup = self.enterContext(ExitStack()).callback
        self.owner.setUp()
        profile, computer = self.owner.profile, self.owner.computer
        binding = profile.bind_memory_disabled(computer=computer)
        selection = AgentSessionTurnSelection(
            preset_id=profile.record.preset_id,
            preset_revision=profile.record.revision,
            preset_display_name=profile.record.document.display_name,
            **{
                key: binding.payload[key]
                for key in (
                    "agent_provider_id",
                    "agent_provider_plugin_id",
                    "model_provider_id",
                    "model_provider_plugin_id",
                    "model_id",
                )
            },
        )
        _, request, _ = consent_fixture.payloads(profile.record.document.execution_profile)
        text_blocks = tuple(block["text"] for block in request["request"]["goal"])
        if public_submission:
            sessions = AgentSessionService(
                app_home=profile.home,
                plugin_source_roots=(REPOSITORY_ROOT / "plugins",),
            )
            self.addCleanup(sessions.close)
            created = sessions.create_session(
                command_origin="local.cli",
                authority_scope=f"app_home:{profile.home}",
                idempotency_key=str(uuid4()),
            )
            _, self.turn = submit_function_tool_cli_turn(
                service=sessions,
                profile=profile,
                session_id=created.session.session_id,
                text_blocks=text_blocks,
                generation_id=str(uuid4()),
                idempotency_key=str(uuid4()),
            )
        else:
            self.turn = turn_fixture.queued_and_running_turn(
                profile.home,
                binding.payload,
                selection=selection,
                text_blocks=text_blocks,
            )
        request["request"]["metadata"]["branespace.conversation_turn.v1"].update(
            turn_id=self.turn.turn_id,
            conversation_id=self.turn.conversation_id,
            accepted_event_id=self.turn.accepted_event_id,
            claimed_generation_id=self.turn.claimed_generation_id,
            preset_id=profile.record.preset_id,
            preset_revision=profile.record.revision,
            conversation_authority_agent_provider_id=profile.record.document.agent_provider_id,
            conversation_authority_agent_provider_plugin_id=profile.record.document.agent_provider_plugin_id,
        )
        workspace = None
        if with_context and not public_submission:
            # Seed only the empty-history fixture through the canonical writer.
            # The production materializer and its grants are tested separately.
            source = AgentRunConversationHistorySource((), False)
            with self.owner.harness.transactions.transaction():
                record_context_selection(
                    self.owner.harness.events,
                    actor_id="local.node.operator",
                    payload=_selection_payload(self.turn, source, []),
                )
            workspace = AgentSessionOperationWorkspace.prepare(
                home=profile.home, turn_id=self.turn.turn_id, attachments=()
            )
            request["request"]["metadata"].update(
                {
                    "branespace.conversation_context.v2": conversation_context(source),
                    "branespace.operation_workspace.v1": operation_workspace(workspace),
                }
            )
            request["computer_cwd"] = str(workspace.work)
        if public_submission:
            self.owner.authorize(self.owner.grants.inspect())
            self.prepared = prepare_function_tool_cli_turn(
                profile=profile,
                computer=computer,
                claimed=self.turn,
                computer_predicates=request["computer_predicates"],
            )
        else:
            self.prepared = prepare_function_tool_initial_consent(
                profile=profile,
                computer=computer,
                request=request["request"],
                computer_cwd=request["computer_cwd"],
                computer_predicates=request["computer_predicates"],
                operation_workspace=workspace,
            )

    def set_up_authorized(self, case):
        self.addCleanup = case.enterContext(ExitStack()).callback
        self.setUp()
        self.owner.authorize(self.owner.grants.inspect())

    def revoke_agent_use(self):
        inspection = self.owner.grants.inspect()
        selected = next(item for item in inspection.requirements if item.role == "agent_use")
        self.owner.revoke(inspection, selected)

    def initialize_cli(self, case):
        owner = prepare_function_tool_cli_initial_run(self.prepared)
        case.addCleanup(owner.close)
        with patch(
            "branespace.app.services.agents.runs.function_tools.preparation.owner.LocalSequentialRunInitialChallengePresenter.present",
            return_value=True,
        ):
            initialized = owner.present_and_consume()
        if initialized.custody is not None:
            case.addCleanup(initialized.custody.close)
        case.assertEqual(initialized.state.value, "initialized")
        return initialized

    def approve(self):
        result = self.prepared.prepare_result
        challenge = new_prepared_sequential_run_challenge(
            result,
            physical_resource_lock_id=self.owner.computer.physical_resource_lock_id,
        )
        prepare_durable_sequential_run_challenge(
            app_home=self.owner.harness.home,
            challenge=challenge,
            now=result.plan.payload["issued_at"],
        )
        return apply_cli_sequential_run_challenge_decision_with_receipt(
            app_home=self.owner.harness.home,
            expected=challenge,
            prepare_result=result,
            approval_phrase=sequential_run_cli_approval_phrase(result.plan_commitment),
            transitioned_at=result.plan.payload["issued_at"],
        ).challenge

    def consume(self, challenge, authority):
        prepared = self.prepared
        initiator = AgentRunInitiator.for_local_operator(command_origin="local.cli")
        seed = _delegation_scope_seed_for_consumed_challenge(
            challenge=challenge,
            binding=prepared.binding,
            consumed_at=datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
            lifetime_seconds=prepared.computer.policy.payload["delegation_lifetime_seconds"],
        )
        with prepared.profile.mounted_runtime.open_operation_scope() as operation:
            return operation._run_while_active(
                lambda: _consume_approved_challenge_and_initialize_sequential_agent_session(
                    app_home=prepared.profile.home,
                    initiator=initiator,
                    binding=prepared.binding,
                    authority_scope=sequential_agent_run_authority_scope(
                        initiator=initiator,
                        binding=prepared.binding,
                        plan_commitment=prepared.prepare_result.plan_commitment,
                    ),
                    delegation_scope_seed=seed,
                    computer_policy=prepared.computer.policy,
                    computer_limits=prepared.computer.limits,
                    approved_challenge=challenge,
                    prepare_result=prepared.prepare_result,
                    sealed_worker_settings=prepared.profile.worker_settings,
                    sealed_authority=authority,
                )
            )

    def test_capture_reuses_binding_and_shared_source_only_within_each_checkpoint(self):
        self.owner.authorize(self.owner.grants.inspect())
        before = self.owner.harness.events.list_events()
        profile = self.prepared.profile
        with (
            patch.object(type(profile), "bind", side_effect=AssertionError("binding rebuilt")),
            patch.object(
                self.owner.catalog,
                "_saved_binding_observation_at",
                wraps=self.owner.catalog._saved_binding_observation_at,
            ) as observations,
        ):
            for count in (2, 4):
                result = capture_function_tool_initial_authority(self.prepared)
                self.assertEqual(result.binding_digest, self.prepared.binding.digest)
                # Each capture renews the leaf requirements and participant
                # source; prepared binding checks use their joined current read.
                self.assertEqual(observations.call_count, count)
        self.assertEqual(self.owner.harness.events.list_events(), before)
        self.assertEqual(self.owner.harness.requests(), [])

    def test_shared_participant_witness_still_checks_each_tools_lifetime(self):
        tools = self.prepared.profile.remote_tools
        self.assertGreater(len(tools), 1)
        initial_authority._participants(self.prepared)
        original = tools[1]._cutoff_ns
        try:
            object.__setattr__(tools[1], "_cutoff_ns", 0)
            with self.assertRaises(ValueError):
                initial_authority._participants(self.prepared)
        finally:
            object.__setattr__(tools[1], "_cutoff_ns", original)
        initial_authority._participants(self.prepared)

    def test_participant_locator_must_match_the_live_catalog_source_owner(self):
        from branespace.app.services.governance.connections.catalog.saved_observations import (
            saved_binding_observation,
        )

        self.owner.authorize(self.owner.grants.inspect())
        tool = self.prepared.profile.remote_tools[0]
        owner = tool._source_owner_plugin_id
        replacement = self.prepared.binding.payload["model_provider_plugin_id"]
        self.assertNotEqual(owner, replacement)
        try:
            object.__setattr__(tool, "_source_owner_plugin_id", replacement)
            with self.assertRaises(FunctionToolInitialConsentUnavailable):
                capture_function_tool_initial_authority(self.prepared)
        finally:
            object.__setattr__(tool, "_source_owner_plugin_id", owner)
        maintenance = []
        previous = sys.getprofile()

        def capture_mode(frame, event, _arg):
            if event == "call" and frame.f_code is saved_binding_observation.__code__:
                maintenance.append(frame.f_locals["maintenance"])

        try:
            sys.setprofile(capture_mode)
            captured = capture_function_tool_initial_authority(self.prepared)
        finally:
            sys.setprofile(previous)
        self.assertEqual(captured.binding_digest, self.prepared.binding.digest)
        self.assertEqual(maintenance, [False])
        self.assertEqual(self.owner.harness.requests(), [])

    def test_exact_current_grants_and_participants_are_required_without_granting_or_running(self):
        before = self.owner.harness.events.list_events()
        with self.assertRaisesRegex(
            FunctionToolInitialConsentUnavailable, "^function_tool_initial_authority_unavailable$"
        ):
            capture_function_tool_initial_authority(self.prepared)
        self.assertEqual(self.owner.harness.events.list_events(), before)
        review = self.owner.grants.inspect()
        context = next(item for item in review.requirements if item.role == "conversation_context")
        public_context = asdict(context)
        FunctionToolGrantRequirementResponse.model_validate(public_context)
        public_context["grant"]["authority_scope_schema_id"] = (
            "agent.run.conversation_context_egress_authority_scope.v3"
        )
        with self.assertRaises(ValidationError):
            FunctionToolGrantRequirementResponse.model_validate(public_context)
        self.owner.authorize(review)
        before = self.owner.harness.events.list_events()
        captured = capture_function_tool_initial_authority(self.prepared)
        self.assertEqual(len(captured.grants), 6)
        self.assertEqual(
            {item.record.authority_scope_schema_id for item in captured.grants},
            {
                "model.infer.tools.authority_scope.v1",
                "agent.run.conversation_context_egress_authority_scope.v5",
                "agent.run.tool_use.authority_scope.v1",
                "mcp.tool.invoke.authority_scope.v1",
            },
        )
        self.assertEqual(captured.binding_digest, self.prepared.binding.digest)
        self.assertEqual(
            captured.physical_resource_lock_id, self.owner.computer.physical_resource_lock_id
        )
        self.assertEqual(self.owner.harness.events.list_events(), before)
        self.assertEqual(self.owner.harness.requests(), [])
        self.assertFalse(self.owner.harness.computer_calls.exists())

    def test_revoked_exact_use_grant_cannot_be_sealed_or_renewed_by_capture(self):
        self.owner.authorize(self.owner.grants.inspect())
        captured = capture_function_tool_initial_authority(self.prepared)
        self.revoke_agent_use()
        before = self.owner.harness.events.list_events()
        with self.assertRaises(FunctionToolInitialConsentUnavailable):
            capture_function_tool_initial_authority(self.prepared)
        self.assertEqual(self.owner.harness.events.list_events(), before)
        self.assertEqual(len(captured.grants), 6)
        latest = self.owner.grants.inspect()
        self.assertEqual(sum(item.grant_status == "revoked" for item in latest.requirements), 1)
        self.assertEqual(self.owner.harness.requests(), [])

    def test_production_consumption_requires_the_live_fence_and_creates_one_zero_move_run(self):
        self.owner.authorize(self.owner.grants.inspect())
        approved = self.approve()
        authority = capture_function_tool_initial_authority(self.prepared)
        # Even genuine grant facts are insufficient without the current Profile fence.
        object.__setattr__(authority, "function_tool_consent", None)
        before = self.owner.harness.events.list_events()
        refused = self.consume(approved, authority)
        self.assertEqual(refused.state, "unavailable")
        self.assertIsNone(refused.custody)
        self.assertEqual(self.owner.harness.events.list_events(), before)
        authority = capture_function_tool_initial_authority(self.prepared)
        initialized = self.consume(approved, authority)
        self.assertEqual(initialized.state, "initialized", initialized.reason)
        self.assertIsNotNone(initialized.custody)
        self.assertIs(
            initialized.consumed_challenge.state, SequentialRunSupervisedChallengeState.CONSUMED
        )
        inspection = inspect_function_tool_run(
            storage_provider=sqlite_storage_provider(self.prepared.profile.home),
            home=self.prepared.profile.home,
            job_id=initialized.consumed_challenge.payload["job_id"],
        )
        self.assertEqual(inspection["classification"], "running")
        self.assertEqual(inspection["record"]["move_count"], 0)
        self.assertEqual(inspection["record"]["known_attempt_count"], 0)
        self.assertEqual(inspection["record"]["turn_id"], self.turn.turn_id)
        self.assertEqual(inspection["record"]["turn_state"], "running")
        before_retry = self.owner.harness.events.list_events()
        retry = self.consume(approved, authority)
        self.assertEqual(retry.state, "unavailable")
        self.assertIsNone(retry.custody)
        self.assertEqual(self.owner.harness.events.list_events(), before_retry)
        self.assertEqual(self.owner.harness.requests(), [])
        self.assertFalse(self.owner.harness.computer_calls.exists())

    def test_nonterminal_turn_blocks_profile_change_without_invalidating_captured_consent(self):
        self.owner.authorize(self.owner.grants.inspect())
        approved = self.approve()
        authority = capture_function_tool_initial_authority(self.prepared)
        before = self.owner.harness.events.list_events()
        with self.assertRaisesRegex(
            SequentialAgentRunCompositionPresetRevisionConflict,
            "composition preset revision is in use by a nonterminal turn",
        ):
            profile_fixture.FunctionToolProfilePreparationTests.replace_profile(
                self.owner,
                self.owner.harness,
                display_name="Changed after consent",
            )
        self.assertEqual(self.owner.harness.events.list_events(), before)
        self.assertEqual(self.owner.harness.preset, self.prepared.profile.record)
        result = self.consume(approved, authority)
        self.assertEqual(result.state, "initialized", result.reason)
        self.assertIsNotNone(result.custody)
        self.assertEqual(self.owner.harness.requests(), [])
        self.assertFalse(self.owner.harness.computer_calls.exists())

    def test_grant_revocation_after_capture_invalidates_approval_before_run_creation(self):
        self.owner.authorize(self.owner.grants.inspect())
        approved = self.approve()
        authority = capture_function_tool_initial_authority(self.prepared)
        self.revoke_agent_use()
        before = self.owner.harness.events.list_events()
        before_jobs = self.owner.harness.store.list_jobs()
        result = self.consume(approved, authority)
        self.assertEqual(result.state, "invalidated")
        self.assertIsNone(result.custody)
        self.assertIsNotNone(result.invalidated_challenge)
        self.assertIs(
            result.invalidated_challenge.state, SequentialRunSupervisedChallengeState.INVALIDATED
        )
        self.assertEqual(self.owner.harness.events.list_events(), before)
        self.assertEqual(self.owner.harness.store.list_jobs(), before_jobs)
        self.assertEqual(self.owner.harness.requests(), [])
        self.assertFalse(self.owner.harness.computer_calls.exists())
