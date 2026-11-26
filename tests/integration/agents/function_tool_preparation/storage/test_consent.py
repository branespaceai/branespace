"""Real selected Profile consent and consumption; no worker or external effect.

The canonical accepted-turn fixture supplies the input boundary. Profile, grant
review, consent preparation, authority capture and lifecycle consumption are real.
Public turn submission and complete worker launch remain separate consumers.
"""

import os
import unittest
from dataclasses import asdict, replace
from datetime import UTC, datetime
from unittest.mock import patch
from uuid import uuid4

from branespace.app.services.agents.runs.core.context import AgentRunConversationHistorySource
from branespace.app.services.agents.runs.function_tools.preparation.authority import (
    capture_function_tool_initial_authority,
)
from branespace.app.services.agents.runs.function_tools.preparation.initial import (
    FunctionToolInitialConsentUnavailable,
    prepare_function_tool_initial_consent,
)
from branespace.app.services.agents.runs.sequential.preparation.initial import persistence
from branespace.app.services.agents.runs.sequential.preparation.session import (
    challenge_initialization as consumption,
)
from branespace.app.services.agents.runs.sequential.preparation.session import (
    initialization,
)
from branespace.app.services.agents.runs.sequential.preparation.session.contracts import (
    _delegation_scope_seed_for_consumed_challenge,
)
from branespace.app.services.agents.sessions.context import function_tool_context as context
from branespace.app.services.agents.sessions.context.operation_workspace import (
    AgentSessionOperationWorkspace,
)
from branespace.app.services.agents.sessions.context.turn_context import (
    conversation_context,
    operation_workspace,
    turn_binding,
)
from branespace.app.services.agents.sessions.personal.storage import PersonalTurnAccess
from branespace.app.services.agents.sessions.personal.turn_state import (
    cancel_turn_in_current_transaction,
)
from branespace.app.services.agents.sessions.runtime.function_tool_run_binding import (
    read_bound_function_tool_turn,
)
from branespace.bootstrap.adapters.object_store.local.store import LocalObjectStore
from branespace.kernel.domain.agents.runs.agent_run_contracts import AgentRunInitiator
from branespace.kernel.domain.agents.sequential.admission.sequential_run_challenges import (
    new_prepared_sequential_run_challenge,
    sequential_run_cli_approval_phrase,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_session_metadata import (
    sequential_agent_run_authority_scope,
)
from branespace.kernel.domain.agents.sessions.session_turns import (
    AGENT_SESSION_CONVERSATION_HISTORY_EXECUTION_PROFILE,
    AGENT_SESSION_TURN_CONTEXT_SELECTED_EVENT_TYPE,
    AGENT_SESSION_TURN_EVENT_SOURCE,
    AgentSessionTurnSelection,
    AgentSessionTurnValidationError,
)
from branespace.kernel.services.permissions.scoped_grants import ScopedPermissionGrantService
from tests.integration.agents.function_tool_preparation.storage import (
    fixture,
    test_authority,
    test_profile,
)
from tests.integration.agents.runs.sequential.storage.turn_binding_fixture import create_turn
from tests.unit.agents.run_contracts import test_function_tool_initial_challenges as values


class ConsentContract(fixture.ProfileFixture):
    authority = test_authority.AuthorityContract.authority
    command = test_authority.AuthorityContract.command

    def arrange_input(self, *, grant=True, prior_blocks=()):
        self.grant_owner = self.authority()
        self.profile, self.computer = self.grant_owner._profile, self.grant_owner._computer
        if grant:
            self.grant_owner.authorize_all(**self.command(self.grant_owner.inspect()))
        binding = self.profile.bind_memory_disabled(computer=self.computer)
        selection = AgentSessionTurnSelection(
            preset_id=self.preset.preset_id,
            preset_revision=self.preset.revision,
            preset_display_name=self.document.display_name,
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
        blocks = ("Inspect the selected consent boundary.",)
        conversation_id = None
        if prior_blocks:
            earlier = create_turn(
                self,
                selection,
                AGENT_SESSION_CONVERSATION_HISTORY_EXECUTION_PROFILE,
                prior_blocks,
                claim=False,
            )
            conversation_id = earlier.conversation_id
            with self.provider.session() as session, session.transaction() as scope:
                cancel_turn_in_current_transaction(
                    events=session.events,
                    turns=PersonalTurnAccess(
                        session.personal_turns, self.principal, (earlier.execution_profile,), scope
                    ),
                    idempotency=session.idempotency,
                    clock=lambda: datetime.now(UTC),
                    session_id=conversation_id,
                    turn_id=earlier.turn_id,
                    authority_scope="selected-context-prior-cancel",
                    idempotency_key=str(uuid4()),
                    actor_id="local.node.operator",
                    origin="local.cli",
                )
        self.turn = create_turn(
            self,
            selection,
            self.document.execution_profile,
            blocks,
            conversation_id=conversation_id,
        )
        return blocks

    def arrange_consent(self, *, grant=True):
        blocks = self.arrange_input(grant=grant)
        workspace = AgentSessionOperationWorkspace.prepare(
            home=self.home, turn_id=self.turn.turn_id, attachments=()
        )
        source = AgentRunConversationHistorySource((), False)
        with self.provider.session() as session, session.transaction():
            session.events.append(
                event_type=AGENT_SESSION_TURN_CONTEXT_SELECTED_EVENT_TYPE,
                source=AGENT_SESSION_TURN_EVENT_SOURCE,
                actor_id="local.node.operator",
                payload=context._selection_payload(self.turn, source, []),
            )
        _, inputs, _ = values.payloads(self.document.execution_profile)
        self.consent = prepare_function_tool_initial_consent(
            profile=self.profile,
            computer=self.computer,
            request={
                "schema_version": 1,
                "goal": [{"type": "text", "text": block} for block in blocks],
                "metadata": {
                    "branespace.conversation_turn.v1": turn_binding(self.turn),
                    "branespace.conversation_context.v2": conversation_context(source),
                    "branespace.operation_workspace.v1": operation_workspace(workspace),
                },
            },
            computer_cwd=str(workspace.work),
            computer_predicates=inputs["computer_predicates"],
            operation_workspace=workspace,
        )

    def approve(self):
        prepared = self.consent.prepare_result
        challenge = new_prepared_sequential_run_challenge(
            prepared, physical_resource_lock_id=self.computer.physical_resource_lock_id
        )
        persistence.prepare_durable_sequential_run_challenge(
            app_home=self.home,
            storage_provider=self.provider,
            challenge=challenge,
            now=prepared.plan.payload["issued_at"],
        )
        self.approved = persistence.apply_cli_sequential_run_challenge_decision_with_receipt(
            app_home=self.home,
            storage_provider=self.provider,
            expected=challenge,
            prepare_result=prepared,
            approval_phrase=sequential_run_cli_approval_phrase(prepared.plan_commitment),
            transitioned_at=prepared.plan.payload["issued_at"],
        ).challenge

    def consume(self, captured):
        prepared = self.consent
        initiator = AgentRunInitiator.for_local_operator(command_origin="local.cli")
        seed = _delegation_scope_seed_for_consumed_challenge(
            challenge=self.approved,
            binding=prepared.binding,
            consumed_at=datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
            lifetime_seconds=prepared.computer.policy.payload["delegation_lifetime_seconds"],
        )
        with prepared.profile.mounted_runtime.open_operation_scope() as operation:
            return operation._run_while_active(
                lambda: (
                    consumption._consume_approved_challenge_and_initialize_sequential_agent_session(
                        app_home=self.home,
                        initiator=initiator,
                        binding=prepared.binding,
                        authority_scope=sequential_agent_run_authority_scope(
                            initiator=initiator,
                            binding=prepared.binding,
                            plan_commitment=prepared.prepare_result.plan_commitment,
                        ),
                        delegation_scope_seed=seed,
                        computer_policy=self.computer.policy,
                        computer_limits=self.computer.limits,
                        approved_challenge=self.approved,
                        prepare_result=prepared.prepare_result,
                        sealed_worker_settings=self.profile.worker_settings,
                        sealed_authority=captured,
                    )
                )
            )

    def test_real_preparation_and_capture_consume_once_without_worker_dispatch(self):
        self.arrange_consent()
        before = self.events()
        with patch(
            "branespace.app.runtime.storage.selection.select_core_storage",
            side_effect=AssertionError("reselected"),
        ):
            captured = capture_function_tool_initial_authority(self.consent)
        self.assertEqual(self.events(), before)
        self.assertEqual(len(captured.grants), 4)
        self.assertIs(captured.storage_provider, self.provider)
        self.approve()
        result = self.consume(captured)
        self.assertEqual(result.state, "initialized", result.reason)
        claim = result.custody.claim_for_worker_launch()
        with self.assertRaises(RuntimeError):
            result.custody.claim_for_worker_launch()
        bound = read_bound_function_tool_turn(
            consent=self.consent,
            challenge=result.consumed_challenge,
            storage_provider=self.reopen(),
            expected_history=captured.history,
        )
        self.assertEqual((bound.job_id, bound.run_id), (claim.job.id, claim.run.id))
        with self.reopen().session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(session.runtime.get_job(claim.job.id), claim.job)
            self.assertEqual(session.runtime.get_run(claim.run.id), claim.run)
            self.assertEqual(session.runtime.list_moves_for_run(claim.run.id), ())
            self.assertEqual(session.turns.get(self.turn.turn_id), bound)
        before = self.events()
        self.assertEqual(self.consume(captured).state, "unavailable")
        self.assertEqual(self.events(), before)
        self.assertEqual(self.source.requests(), [])
        self.assertFalse(self.source.computer_calls.exists())

    def assert_no_run(self, *, state="approved"):
        with self.reopen().session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(session.runtime.list_jobs(), ())
            self.assertEqual(
                session.sequential_challenges.get(self.approved.challenge_id).state.value, state
            )
        self.assertEqual(self.source.requests(), [])
        self.assertFalse(self.source.computer_calls.exists())

    def test_capture_requires_existing_grants_and_never_creates_them(self):
        self.arrange_consent(grant=False)
        before = self.events()
        with self.assertRaises(FunctionToolInitialConsentUnavailable):
            capture_function_tool_initial_authority(self.consent)
        self.assertEqual(self.events(), before)
        self.assertTrue(
            all(item.grant_status == "missing" for item in self.grant_owner.inspect().requirements)
        )
        with self.reopen().session(readonly=True) as session:
            self.assertEqual(session.runtime.list_jobs(), ())

    def test_revocation_after_capture_invalidates_without_run_or_regrant(self):
        self.arrange_consent()
        captured = capture_function_tool_initial_authority(self.consent)
        self.approve()
        grant = next(
            item for item in self.grant_owner.inspect().requirements if item.role == "agent_use"
        )
        with self.reopen().session() as session:
            ScopedPermissionGrantService(
                grants=session.scoped_permissions, events=session.events, transactions=session
            ).revoke(**asdict(grant.grant), actor_id="fixture-operator")
        before = self.events()
        result = self.consume(captured)
        self.assertEqual(result.state, "invalidated", result.reason)
        self.assertIsNone(result.custody)
        self.assertEqual(self.events(), before)
        self.assert_no_run(state="invalidated")

    def test_settings_change_after_capture_invalidates_the_approval(self):
        self.arrange_consent()
        captured = capture_function_tool_initial_authority(self.consent)
        self.approve()
        fixture.replace_settings(self, self.profile.agent.caller_activation)
        before = self.events()
        result = self.consume(captured)
        self.assertEqual(result.state, "invalidated", result.reason)
        self.assertIsNone(result.custody)
        self.assertEqual(self.events(), before)
        self.assert_no_run(state="invalidated")

    def test_cancelled_turn_cannot_consume_retained_approval(self):
        self.arrange_consent()
        captured = capture_function_tool_initial_authority(self.consent)
        self.approve()
        with self.provider.session() as session, session.transaction() as scope:
            cancel_turn_in_current_transaction(
                events=session.events,
                turns=PersonalTurnAccess(
                    session.personal_turns, self.principal, (self.turn.execution_profile,), scope
                ),
                idempotency=session.idempotency,
                clock=lambda: datetime.now(UTC),
                session_id=self.turn.conversation_id,
                turn_id=self.turn.turn_id,
                authority_scope="selected-consent-cancel",
                idempotency_key=str(uuid4()),
                actor_id="local.node.operator",
                origin="local.cli",
            )
        before = self.events()
        result = self.consume(captured)
        self.assertEqual(result.state, "invalidated", result.reason)
        self.assertIsNone(result.custody)
        self.assertEqual(self.events(), before)
        self.assert_no_run(state="invalidated")

    def test_turn_binding_failure_rolls_back_approval_and_lifecycle(self):
        self.arrange_consent()
        captured = capture_function_tool_initial_authority(self.consent)
        self.approve()
        before = self.events()
        with self.provider.session() as session:
            store = type(session.function_tool_turns)
        with patch.object(
            store, "mark_run_bound", side_effect=AgentSessionTurnValidationError("injected")
        ):
            result = self.consume(captured)
        self.assertEqual(result.state, "unavailable", result.reason)
        self.assertIsNone(result.custody)
        self.assertEqual(self.events(), before)
        self.assert_no_run()
        # A confirmed rolled-back attempt grants no custody; this explicit
        # caller retry still requires the same live consent and all fences.
        self.assertEqual(self.consume(captured).state, "initialized")

    def test_lost_readback_retains_committed_run_without_custody_or_replay(self):
        self.arrange_consent()
        captured = capture_function_tool_initial_authority(self.consent)
        self.approve()
        with (
            self.assertLogs(initialization.report_run_failure.__module__, level="WARNING") as log,
            patch.object(
                initialization,
                "_require_initialization_turn_readback",
                side_effect=OSError("injected"),
            ),
        ):
            result = self.consume(captured)
        self.assertEqual(result.state, "outcome_unknown", result.reason)
        self.assertIsNone(result.custody)
        before = self.events()
        self.assertEqual(self.consume(captured).state, "unavailable")
        self.assertEqual(self.events(), before)
        with self.reopen().session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(len(session.runtime.list_jobs()), 1)
            challenge = session.sequential_challenges.get(self.approved.challenge_id)
            self.assertEqual(challenge.state.value, "consumed")
        self.assertIn(f"run={challenge.payload['run_id']}", log.output[0])
        self.assertIn(f"challenge={challenge.challenge_id}", log.output[0])
        self.assertNotIn("injected", log.output[0])
        read_bound_function_tool_turn(
            consent=self.consent,
            challenge=challenge,
            storage_provider=self.reopen(),
            expected_history=captured.history,
        )
        self.assertEqual(self.source.requests(), [])

    def test_altered_history_seal_fails_before_private_object_read(self):
        self.arrange_consent()
        captured = capture_function_tool_initial_authority(self.consent)
        self.approve()
        foreign_history = str(uuid4())
        object.__setattr__(
            captured,
            "history",
            replace(
                captured.history,
                history_id=foreign_history,
                identity=replace(captured.history.identity, history_id=foreign_history),
            ),
        )
        before = self.events()
        with patch.object(
            LocalObjectStore, "get_bounded", side_effect=AssertionError("private bytes")
        ) as read:
            result = self.consume(captured)
            read.assert_not_called()
        self.assertEqual(result.state, "unavailable", result.reason)
        self.assertIsNone(result.custody)
        self.assertEqual(self.events(), before)
        self.assert_no_run()


class SQLiteConsentTests(ConsentContract, unittest.TestCase):
    setUp = test_profile.SQLiteProfileTests.setUp
    reopen = test_profile.SQLiteProfileTests.reopen


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"), "disposable PostgreSQL required"
)
class PostgreSQLConsentTests(ConsentContract, unittest.TestCase):
    setUp = test_profile.PostgreSQLProfileTests.setUp
    reopen = test_profile.PostgreSQLProfileTests.reopen

    def test_native_path_does_not_attempt_to_open_sqlite(self):
        with patch("sqlite3.connect", side_effect=AssertionError("unselected SQLite")) as opening:
            self.test_real_preparation_and_capture_consume_once_without_worker_dispatch()
            opening.assert_not_called()
