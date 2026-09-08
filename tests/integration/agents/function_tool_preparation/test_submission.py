"""Public application acceptance and foreground claim use one canonical transaction."""

from __future__ import annotations

import unittest
from contextlib import closing
from unittest.mock import patch
from uuid import uuid4

from branespace.app.services.agent_runs.function_tools.initial_authority import (
    capture_function_tool_initial_authority,
)
from branespace.app.services.agent_runs.function_tools.turn_facts import require_function_tool_turn
from branespace.app.services.agent_sessions import submission
from branespace.app.services.agent_sessions.commands import (
    AgentSessionConflict,
    AgentSessionError,
    AgentSessionOutcomeUnknown,
    AgentSessionService,
    AgentSessionUnavailable,
)
from branespace.app.services.agent_sessions.function_tool_context import (
    FunctionToolTurnContextUnavailable,
    prepare_function_tool_cli_turn,
    prepare_function_tool_web_turn,
)
from branespace.app.services.agent_sessions.function_tool_execution import (
    execute_function_tool_cli_turn,
)
from branespace.app.services.agent_sessions.function_tool_preparation import (
    prepare_function_tool_cli_roles,
    prepare_function_tool_web_roles,
)
from branespace.app.services.agent_sessions.submission import (
    submit_function_tool_cli_turn,
    submit_function_tool_web_turn,
)
from branespace.app.services.local_access.web_shell_presenter import (
    InMemoryWebShellPresenterRegistry,
    WebShellPresenterBootstrap,
)
from branespace.app.services.sequential_agent_run_composition_presets.function_tool_authority import (
    FunctionToolProfileAuthority,
)
from branespace.data_layer.sqlite.agent_run_delegations.function_tool_turns import (
    function_tool_turn_by_id,
)
from branespace.data_layer.sqlite.conversation_agent_turns.store import SQLiteAgentSessionTurnStore
from branespace.data_layer.sqlite.database.manager import connect_existing_database, database_path
from branespace.data_layer.sqlite.transactions import unit_of_work as transactions
from branespace.kernel.domain.agents.session_turns import AgentSessionTurnValidationError
from tests.integration.agents.function_tool_preparation import test_coordinator as run_fixture
from tests.integration.agents.function_tool_preparation import (
    test_profile_preparation as profile_fixture,
)
from tests.integration.agents.function_tool_preparation import test_remote_authority as fixture
from tests.unit.kernel.domain.agents import test_function_tool_initial_challenges as consent_fixture
from tools.repository_paths import REPOSITORY_ROOT


class FunctionToolSubmissionTests(unittest.TestCase):
    def setUp(self):
        self.f = fixture.RemoteFunctionToolAuthorityTests()
        self.addCleanup(self.f.doCleanups)
        self.f.setUp()
        self.sessions = AgentSessionService(
            app_home=self.f.profile.home,
            plugin_source_roots=(REPOSITORY_ROOT / "plugins",),
        )
        created = self.sessions.create_session(
            command_origin="local.cli",
            authority_scope=f"app_home:{self.sessions.app_home}",
            idempotency_key=str(uuid4()),
        )
        self.session_id = created.session.session_id
        self.generation, self.key = str(uuid4()), str(uuid4())

    def submit(self, **changes):
        return submit_function_tool_cli_turn(
            **(
                {
                    "service": self.sessions,
                    "profile": self.f.profile,
                    "session_id": self.session_id,
                    "text_blocks": ("  Inspect this.\n", " "),
                    "generation_id": self.generation,
                    "idempotency_key": self.key,
                }
                | changes
            )
        )

    def web_roles(self):
        origin, scope = "http://127.0.0.1:18873", f"app_home:{self.sessions.app_home}"
        generation = self.f.profile.mounted_runtime.computer_resources.host_generation_id
        registry = InMemoryWebShellPresenterRegistry(
            host_generation_id=generation,
            shell_origin=origin,
            actor_id="local.node.operator",
            authority_scope=scope,
        )
        self.addCleanup(registry.close)
        session = registry.redeem(
            bootstrap=WebShellPresenterBootstrap(handoff_code=registry.handoff_code),
            shell_origin=origin,
            actor_id="local.node.operator",
            authority_scope=scope,
            host_generation_id=generation,
        )
        self.web_session = session
        roles = self.enterContext(
            prepare_function_tool_web_roles(
                **self.f.role_selectors(),
                verified_authority_scope=scope,
                shell_origin=origin,
                presenter_registry=registry,
                presenter_session_id=session.presenter_session_id,
            )
        )
        return roles, registry

    def submit_web(self, roles, **changes):
        return submit_function_tool_web_turn(
            **(
                dict(
                    service=self.sessions,
                    roles=roles,
                    session_id=self.session_id,
                    text_blocks=("  Inspect the Web submission.\n", " "),
                    generation_id=self.generation,
                    idempotency_key=self.key,
                )
                | changes
            )
        )

    def test_web_turn_acceptance_and_canonical_context_keep_the_actual_presenter(self):
        roles, _ = self.web_roles()
        grants = FunctionToolProfileAuthority(profile=roles.profile, computer=roles.computer)
        self.addCleanup(grants.close)
        review = grants.inspect()
        grants.authorize_all(
            grant_requirements_snapshot_id=review.grant_requirements_snapshot_id,
            expected_preset_revision=review.preset_revision,
            idempotency_key=str(uuid4()),
            command_origin="local.http",
        )
        result, claimed = self.submit_web(roles)
        self.assertFalse(result.duplicate)
        self.assertEqual(claimed.revision, 2)
        self.assertEqual(claimed.command_origin, "local.http")
        self.assertEqual(claimed.web_presenter_session_id, roles._surface.presenter_session_id)
        self.assertIsNone(self.sessions.claim_next_turn(generation_id=str(uuid4())))
        _, request, _ = consent_fixture.payloads(claimed.execution_profile)
        prepared = prepare_function_tool_web_turn(
            roles=roles, claimed=claimed, computer_predicates=request["computer_predicates"]
        )
        self.assertIsNotNone(capture_function_tool_initial_authority(prepared))
        plan = prepared.prepare_result.plan.payload
        self.assertEqual(plan["command_origin"], claimed.command_origin)
        self.assertEqual(plan["presenter_session_id"], claimed.web_presenter_session_id)
        self.assertEqual(
            [block["text"] for block in plan["request"]["goal"]],
            ["  Inspect the Web submission.\n", " "],
        )
        self.assertEqual(plan["computer_cwd"], str(prepared.operation_workspace.work))
        before = self.f.harness.events.list_events()
        duplicate, another_claim = self.submit_web(roles, generation_id=str(uuid4()))
        self.assertTrue(duplicate.duplicate)
        self.assertEqual(duplicate.turn.turn_id, claimed.turn_id)
        self.assertIsNone(another_claim)
        self.assertEqual(self.f.harness.events.list_events(), before)
        self.assertEqual(self.f.harness.requests(), [])
        self.assertFalse(self.f.harness.computer_calls.exists())

    def test_web_presenter_loss_before_acceptance_or_after_claim_rolls_back_the_turn(self):
        original_store = submission.store_text_blocks_content
        original_claim = SQLiteAgentSessionTurnStore.mark_running
        for stage in ("input", "claim"):
            with self.subTest(stage=stage):
                roles, registry = self.web_roles()

                def store(*args, fault_stage=stage, presenter_registry=registry, **kwargs):
                    stored = original_store(*args, **kwargs)
                    if fault_stage == "input":
                        presenter_registry.close()
                    return stored

                def claim(store, *, fault_stage=stage, presenter_registry=registry, **kwargs):
                    claimed = original_claim(store, **kwargs)
                    if fault_stage == "claim":
                        presenter_registry.close()
                    return claimed

                before = self.f.harness.events.list_events()
                with (
                    patch.object(submission, "store_text_blocks_content", store),
                    patch.object(SQLiteAgentSessionTurnStore, "mark_running", claim),
                    self.assertRaises(AgentSessionError),
                ):
                    self.submit_web(roles)
                self.assertEqual(self.f.harness.events.list_events(), before)
                self.assertIsNone(self.sessions.claim_next_turn(generation_id=str(uuid4())))
        # Proven rollback releases the exact idempotency reservation.
        roles, _ = self.web_roles()
        result, claimed = self.submit_web(roles)
        self.assertFalse(result.duplicate)
        self.assertEqual(claimed.revision, 2)
        self.assertEqual(self.f.harness.requests(), [])

    def test_foreign_or_cli_presenter_cannot_materialize_web_turn_context(self):
        cli = self.enterContext(prepare_function_tool_cli_roles(**self.f.role_selectors()))
        before = self.f.harness.events.list_events()
        with self.assertRaises(AgentSessionConflict):
            self.submit_web(cli)
        self.assertEqual(self.f.harness.events.list_events(), before)
        roles, registry = self.web_roles()
        _, claimed = self.submit_web(roles)
        foreign, _ = self.web_roles()
        _, request, _ = consent_fixture.payloads(claimed.execution_profile)
        predicates = request["computer_predicates"]
        before = self.f.harness.events.list_events()
        with patch.object(AgentSessionService, "read_submitted_text_blocks") as read:
            for selected in (cli, foreign):
                with (
                    self.subTest(selected=selected),
                    self.assertRaises(FunctionToolTurnContextUnavailable),
                ):
                    prepare_function_tool_web_turn(
                        roles=selected, claimed=claimed, computer_predicates=predicates
                    )
            with self.assertRaises(FunctionToolTurnContextUnavailable):
                prepare_function_tool_cli_turn(
                    profile=roles.profile,
                    computer=roles.computer,
                    claimed=claimed,
                    computer_predicates=predicates,
                )
            registry.close()
            with self.assertRaises(FunctionToolTurnContextUnavailable):
                prepare_function_tool_web_turn(
                    roles=roles, claimed=claimed, computer_predicates=predicates
                )
            read.assert_not_called()
        self.assertEqual(self.f.harness.events.list_events(), before)
        self.assertFalse((self.sessions.app_home / "agent-session-workspaces").exists())
        self.assertEqual(self.f.harness.requests(), [])

    def test_saved_profile_is_atomically_accepted_claimed_and_prepared_without_queue_race(self):
        with self.assertRaises(AgentSessionConflict):
            self.sessions.submit_turn(
                session_id=self.session_id,
                preset_id=self.f.profile.record.preset_id,
                preset_revision=self.f.profile.record.revision,
                model_id=None,
                text_blocks=("No implicit profile switch",),
                command_origin="local.cli",
                authority_scope=f"app_home:{self.sessions.app_home}",
                idempotency_key=str(uuid4()),
            )
        result, claimed = self.submit()
        self.assertFalse(result.duplicate)
        self.assertEqual(result.turn.state, "running")
        self.assertEqual(claimed.revision, 2)
        self.assertEqual(claimed.claimed_generation_id, self.generation)
        self.assertEqual(claimed.selection.preset_id, self.f.profile.record.preset_id)
        self.assertEqual(
            claimed.execution_profile, self.f.profile.record.document.execution_profile
        )
        self.assertEqual(
            claimed.conversation_authority_agent_provider_id, claimed.selection.agent_provider_id
        )
        with closing(
            connect_existing_database(database_path(self.sessions.app_home))
        ) as connection:
            rows = function_tool_turn_by_id(connection, turn_id=claimed.turn_id)
        self.assertEqual(require_function_tool_turn(rows), claimed)
        self.assertEqual(len(rows.lifecycle), 2)
        self.assertIsNone(self.sessions.claim_next_turn(generation_id=str(uuid4())))
        self.f.authorize(self.f.grants.inspect())
        _, request, _ = consent_fixture.payloads(claimed.execution_profile)
        prepared = prepare_function_tool_cli_turn(
            profile=self.f.profile,
            computer=self.f.computer,
            claimed=claimed,
            computer_predicates=request["computer_predicates"],
        )
        self.assertIsNotNone(capture_function_tool_initial_authority(prepared))
        self.assertEqual(
            [block["text"] for block in prepared.prepare_result.plan.payload["request"]["goal"]],
            ["  Inspect this.\n", " "],
        )
        before = self.f.harness.events.list_events()
        duplicate, another_claim = self.submit(generation_id=str(uuid4()))
        self.assertTrue(duplicate.duplicate)
        self.assertEqual(duplicate.turn.turn_id, result.turn.turn_id)
        self.assertIsNone(another_claim)
        self.assertEqual(self.f.harness.events.list_events(), before)
        self.assertEqual(self.f.harness.requests(), [])

    def test_failed_foreground_claim_rolls_back_acceptance_and_idempotency_together(self):
        before = self.f.harness.events.list_events()
        with (
            patch.object(
                SQLiteAgentSessionTurnStore,
                "mark_running",
                side_effect=AgentSessionTurnValidationError("fixture_claim_failure"),
            ),
            self.assertRaises(AgentSessionUnavailable),
        ):
            self.submit()
        self.assertEqual(self.f.harness.events.list_events(), before)
        self.assertIsNone(self.sessions.claim_next_turn(generation_id=str(uuid4())))
        result, claimed = self.submit()
        self.assertFalse(result.duplicate)
        self.assertEqual(claimed.revision, 2)
        self.assertEqual(self.f.harness.requests(), [])

    def test_lost_rollback_acknowledgement_is_unknown_without_a_replayed_claim(self):
        original = transactions.rollback_active_transaction
        attempts = []

        def lost(connection):
            original(connection)
            attempts.append(True)
            raise RuntimeError("fixture_rollback_ack_lost")

        before = self.f.harness.events.list_events()
        with (
            patch.object(
                SQLiteAgentSessionTurnStore,
                "mark_running",
                side_effect=AgentSessionTurnValidationError("fixture_claim_failure"),
            ) as claim,
            patch.object(transactions, "rollback_active_transaction", lost),
            self.assertRaises(AgentSessionOutcomeUnknown),
        ):
            self.submit()
        claim.assert_called_once()
        self.assertEqual(attempts, [True])
        self.assertEqual(self.f.harness.events.list_events(), before)
        self.assertEqual(self.f.harness.requests(), [])

    def test_profile_changed_during_submission_cannot_accept_or_claim_the_turn(self):
        original = submission.store_text_blocks_content

        def changed(*args, **kwargs):
            stored = original(*args, **kwargs)
            profile_fixture.FunctionToolProfilePreparationTests.replace_profile(
                self.f,
                self.f.harness,
                display_name="Changed during submission",
            )
            return stored

        with (
            patch.object(submission, "store_text_blocks_content", changed),
            self.assertRaises(AgentSessionConflict),
        ):
            self.submit()
        with closing(
            connect_existing_database(database_path(self.sessions.app_home))
        ) as connection:
            self.assertIsNone(
                SQLiteAgentSessionTurnStore(connection).active_for_conversation(self.session_id)
            )
        self.assertEqual(self.f.harness.requests(), [])


class FunctionToolPublicRunTests(unittest.TestCase):
    def test_public_session_submission_completes_a_real_model_tool_model_turn(self):
        run = run_fixture.FunctionToolCoordinatorTests()
        self.addCleanup(run.doCleanups)
        run.setUp(public_submission=True)
        terminal, requests = run.execute(runner=execute_function_tool_cli_turn)
        self.assertEqual(terminal.state, "completed")
        self.assertEqual(terminal.revision, 4)
        self.assertEqual(terminal.turn_id, run.f.turn.turn_id)
        self.assertEqual(len(requests), 1)
        self.assertEqual(len(run.f.owner.harness.requests()), 2)
        service = AgentSessionService(
            app_home=run.f.prepared.profile.home,
            plugin_source_roots=(REPOSITORY_ROOT / "plugins",),
        )
        self.assertEqual(
            service._turn_view(terminal).output_text_blocks,
            (run_fixture.worker_fixture.FINAL["assistant_text"],),
        )
        with closing(connect_existing_database(database_path(service.app_home))) as connection:
            rows = function_tool_turn_by_id(connection, turn_id=terminal.turn_id)
        self.assertEqual(require_function_tool_turn(rows), terminal)
