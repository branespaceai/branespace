"""Canonical terminal requests and workspace preparation for function-tool turns."""

from __future__ import annotations

import unittest
from contextlib import closing, contextmanager
from copy import deepcopy
from hashlib import sha256
from unittest.mock import patch
from uuid import uuid4

from branespace.app.services.agents.runs.function_tools.preparation.authority import (
    capture_function_tool_initial_authority,
)
from branespace.app.services.agents.runs.function_tools.preparation.initial import (
    FunctionToolInitialConsentUnavailable,
    prepare_function_tool_initial_consent,
)
from branespace.app.services.agents.sequential_presets.function_tool_authority import (
    FunctionToolProfileAuthority,
)
from branespace.app.services.agents.sessions.context.function_tool_context import (
    FunctionToolTurnContextOutcomeUnknown,
    FunctionToolTurnContextPermissionRequired,
    FunctionToolTurnContextUnavailable,
    prepare_function_tool_cli_turn,
    require_function_tool_context_authority,
)
from branespace.app.services.agents.sessions.context.selection import read_context_selection
from branespace.app.services.agents.sessions.context.turn_context import conversation_context
from branespace.app.services.agents.sessions.lifecycle.commands import AgentSessionService
from branespace.app.services.agents.sessions.runtime.function_tool_execution import (
    execute_function_tool_cli_turn,
)
from branespace.app.services.agents.sessions.runtime.function_tool_run_binding import (
    claimed_consent_facts,
)
from branespace.data_layer.sqlite.agents.delegations.function_tool_turns import (
    function_tool_turn_context_events,
)
from branespace.data_layer.sqlite.database.manager import connect_existing_database, database_path
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.agents.sessions.session_turns import (
    AGENT_SESSION_TURN_CONTEXT_SELECTED_EVENT_TYPE,
)
from branespace.kernel.domain.substrate.json_values import to_json_compatible
from branespace.kernel.ports.substrate.transactions import TransactionCommitOutcomeUnknownError
from tests.integration.agents.function_tool_approval.inspection import (
    test_turn_inspection as turn_fixture,
)
from tests.integration.agents.function_tool_preparation.coordinators import (
    test_coordinator as run_fixture,
)
from tests.integration.agents.function_tool_preparation.initial_consent import (
    test_initial_authority as fixture,
)
from tests.integration.agents.function_tool_preparation.profiles import (
    test_preparation as profile_fixture,
)
from tests.support.substrate.home import sqlite_storage_provider


def selection(home, event):
    with closing(connect_existing_database(database_path(home))) as connection:
        return read_context_selection(SQLiteEventStore(connection), event)


def require_source(test, prepared, roles, blocks=None):
    source = prepared.conversation_source
    test.assertFalse(source.truncated)
    test.assertEqual([message.role for message in source.messages], roles)
    test.assertEqual(
        prepared.prepare_result.plan.payload["request"]["metadata"][
            "branespace.conversation_context.v2"
        ],
        conversation_context(source),
    )
    if blocks is not None:
        text = "\n\n".join(block["text"] for block in blocks)
        raw = text.encode()
        test.assertEqual(
            source.messages[0].text_metadata, (len(text), len(raw), sha256(raw).hexdigest())
        )


class FunctionToolTurnContextTests(unittest.TestCase):
    def setUp(self):
        self.f = fixture.FunctionToolInitialAuthorityTests()
        self.f.addCleanup = self.addCleanup
        self.f.setUp(with_context=False)
        self.f.owner.authorize(self.f.owner.grants.inspect())
        self.sessions = AgentSessionService(
            app_home=self.f.prepared.profile.home,
            plugin_source_roots=self.f.prepared.profile.source_roots,
        )
        self.addCleanup(self.sessions.close)

    def test_current_function_profile_can_attest_bounded_empty_history(self):
        captured = self.f.owner.states(self.f.owner.grants.inspect())

        def require_actual_grants(session, scope):
            session.require_participants(scope)
            grants = session.scoped_permissions
            for expected, _ in captured:
                if expected.capability_name == "model.infer":
                    current = grants.get(
                        **{
                            key: getattr(expected, key)
                            for key in (
                                "caller_plugin_id",
                                "capability_name",
                                "risk_class",
                                "authority_scope_schema_id",
                                "authority_scope_digest",
                            )
                        }
                    )
                    self.assertEqual(current, expected)

        before = self.f.owner.harness.events.list_events()
        source = self.sessions.read_bounded_conversation_history(
            claimed=self.f.turn,
            generation_id=self.f.turn.claimed_generation_id,
            authority_revalidator=require_actual_grants,
        )
        self.assertEqual(source.messages, ())
        self.assertFalse(source.truncated)
        after = self.f.owner.harness.events.list_events()
        self.assertEqual(len(after), len(before) + 1)
        self.assertEqual(after[-1].event_type, AGENT_SESSION_TURN_CONTEXT_SELECTED_EVENT_TYPE)
        self.assertEqual(after[-1].payload["execution_profile"], self.f.turn.execution_profile)
        self.assertEqual(selection(self.f.prepared.profile.home, after[-1])["selected_turns"], [])
        self.assertEqual(self.f.owner.harness.requests(), [])

    def build(self):
        return prepare_function_tool_cli_turn(
            profile=self.f.prepared.profile,
            computer=self.f.prepared.computer,
            claimed=self.f.turn,
            computer_predicates=self.f.prepared.prepare_result.plan.payload["computer_predicates"],
        )

    def test_failed_request_is_retained_in_function_tool_context(self):
        failed = self.f.turn
        original_goal = self.f.prepared.prepare_result.plan.payload["request"]["goal"]
        settled = self.sessions.fail_turn(
            claimed=failed,
            generation_id=failed.claimed_generation_id,
            reason_code="fixture_pre_dispatch_failed",
            reason="Synthetic failure before provider dispatch.",
            outcome_unknown=False,
        )
        self.assertEqual(settled.state.value, "failed")
        binding = self.f.prepared.profile.bind_memory_disabled(computer=self.f.prepared.computer)
        self.f.turn = turn_fixture.queued_and_running_turn(
            self.f.prepared.profile.home,
            binding.payload,
            selection=failed.selection,
            text_blocks=("Please try again.",),
            conversation_id=failed.conversation_id,
        )
        prepared = self.build()
        request = prepared.prepare_result.plan.payload["request"]
        require_source(self, prepared, ["user"], original_goal)
        self.assertEqual([block["text"] for block in request["goal"]], ["Please try again."])
        self.assertIsNotNone(capture_function_tool_initial_authority(prepared))
        event = self.f.owner.harness.events.list_events()[-1]
        selected = selection(self.f.prepared.profile.home, event)["selected_turns"]
        self.assertEqual(
            [(turn["turn_id"], turn["state"]) for turn in selected], [(failed.turn_id, "failed")]
        )
        self.assertIsNone(selected[0]["output_message_id"])
        self.assertEqual(self.f.owner.harness.requests(), [])

    def test_builder_uses_stored_goal_and_real_workspace_without_starting_a_run(self):
        before = self.f.owner.harness.events.list_events()
        prepared = self.build()
        plan = prepared.prepare_result.plan.payload
        self.assertEqual(
            plan["request"]["goal"], self.f.prepared.prepare_result.plan.payload["request"]["goal"]
        )
        require_source(self, prepared, [])
        self.assertEqual(plan["computer_cwd"], str(prepared.operation_workspace.work))
        self.assertEqual(
            prepared.operation_workspace.root,
            prepared.profile.home / "agent-session-workspaces" / self.f.turn.turn_id,
        )
        self.assertIsNotNone(capture_function_tool_initial_authority(prepared))
        after = self.f.owner.harness.events.list_events()
        self.assertEqual(after[:-1], before)
        self.assertEqual(after[-1].event_type, AGENT_SESSION_TURN_CONTEXT_SELECTED_EVENT_TYPE)
        with self.assertRaises(FunctionToolTurnContextUnavailable):
            self.build()
        self.assertEqual(self.f.owner.harness.events.list_events(), after)
        self.assertEqual(self.f.owner.harness.requests(), [])

    def test_prefetched_grant_keys_cannot_authorize_a_revoked_context(self):
        prepared = self.build()
        selected = next(
            item
            for item in self.f.owner.grants.inspect().requirements
            if item.role == "conversation_context"
        )
        facts = prepared.execution_facts
        foreign = facts._replace(caller_plugin_id="ai.fixture.different")
        self.f.owner.kernel_revoke(selected)
        provider = sqlite_storage_provider(
            prepared.profile.home,
            expected_history=prepared.computer._storage_history,
        )
        for hint in (facts, foreign):
            with (
                self.subTest(caller=hint.caller_plugin_id),
                provider.phase_session(readonly=True) as owner,
                owner.admitted_read() as (storage, _),
            ):
                with patch(
                    "branespace.app.services.agents.sessions.context.function_tool_context.context_grant_selectors",
                    side_effect=AssertionError("Prefetch rebuilt the disclosure scope"),
                ):
                    current = claimed_consent_facts(
                        storage,
                        self.f.turn.turn_id,
                        self.f.turn,
                        prepared.profile,
                        prepared.binding,
                        prepared.memory,
                        execution_facts=hint,
                    )
                self.assertEqual(current.private_turns, (self.f.turn,))
                with self.assertRaises(FunctionToolTurnContextPermissionRequired):
                    require_function_tool_context_authority(
                        None,
                        storage=storage,
                        profile=prepared.profile,
                        binding=prepared.binding,
                        memory=prepared.memory,
                    )
        self.assertEqual(self.f.owner.harness.requests(), [])

    def test_missing_either_exact_egress_grant_refuses_before_content_materialization(self):
        for role in ("model_tools", "conversation_context"):
            with self.subTest(role=role):
                selected = next(
                    item for item in self.f.owner.grants.inspect().requirements if item.role == role
                )
                self.f.owner.kernel_revoke(selected)
                before = self.f.owner.harness.events.list_events()
                with patch.object(AgentSessionService, "read_submitted_text_blocks") as read:
                    with self.assertRaises(FunctionToolTurnContextUnavailable):
                        self.build()
                    read.assert_not_called()
                self.assertEqual(self.f.owner.harness.events.list_events(), before)
                self.assertFalse(
                    (self.f.prepared.profile.home / "agent-session-workspaces").exists()
                )
                self.f.owner.authorize(self.f.owner.grants.inspect())
        self.assertEqual(self.f.owner.harness.requests(), [])

    def test_supplied_history_or_workspace_cannot_replace_the_canonical_selection(self):
        prepared = self.build()
        original = prepared.prepare_result.plan.payload
        before = self.f.owner.harness.events.list_events()
        for field in ("branespace.conversation_context.v2", "branespace.operation_workspace.v1"):
            with self.subTest(field=field):
                request = deepcopy(to_json_compatible(original["request"]))
                metadata = request["metadata"][field]
                if field == "branespace.conversation_context.v2":
                    metadata["coverage_digest"] = "sha256:" + "0" * 64
                else:
                    metadata["working_directory"] += "-substituted"
                with self.assertRaises(FunctionToolInitialConsentUnavailable):
                    altered = prepare_function_tool_initial_consent(
                        profile=prepared.profile,
                        computer=prepared.computer,
                        request=request,
                        computer_cwd=original["computer_cwd"],
                        computer_predicates=original["computer_predicates"],
                        operation_workspace=prepared.operation_workspace,
                    )
                    capture_function_tool_initial_authority(altered)
                self.assertEqual(self.f.owner.harness.events.list_events(), before)
        self.assertEqual(self.f.owner.harness.requests(), [])

    def test_duplicate_context_selection_refuses_consumption_without_a_root(self):
        self.f.prepared = prepared = self.build()
        approved = self.f.approve()
        authority = capture_function_tool_initial_authority(prepared)
        event = next(
            event
            for event in self.f.owner.harness.events.list_events()
            if event.event_type == AGENT_SESSION_TURN_CONTEXT_SELECTED_EVENT_TYPE
            and event.payload["turn_id"] == self.f.turn.turn_id
        )
        with self.f.owner.harness.transactions.transaction():
            self.f.owner.harness.events.append(
                event_type=event.event_type,
                source=event.source,
                actor_id=event.actor_id,
                payload=event.payload,
            )
        before = self.f.owner.harness.events.list_events()
        result = self.f.consume(approved, authority)
        self.assertEqual(result.state, "invalidated")
        self.assertIsNone(result.custody)
        self.assertEqual(self.f.owner.harness.events.list_events(), before)
        self.assertEqual(self.f.owner.harness.requests(), [])

    def test_replaced_workspace_after_capture_refuses_consumption_without_a_root(self):
        self.f.prepared = prepared = self.build()
        approved = self.f.approve()
        authority = capture_function_tool_initial_authority(prepared)
        workspace = prepared.operation_workspace
        workspace.outputs.rename(workspace.root / "replaced-outputs")
        workspace.outputs.mkdir(mode=0o700)
        before = self.f.owner.harness.events.list_events()
        result = self.f.consume(approved, authority)
        self.assertEqual(result.state, "invalidated")
        self.assertIsNone(result.custody)
        self.assertEqual(self.f.owner.harness.events.list_events(), before)
        self.assertEqual(self.f.owner.harness.requests(), [])

    def test_lost_selection_acknowledgement_preserves_the_event_without_replaying_it(self):
        original, faults = SQLiteUnitOfWork.transaction, []
        turn_id = self.f.turn.turn_id

        @contextmanager
        def lost(unit, **options):
            with original(unit, **options) as scope:
                before = function_tool_turn_context_events(unit._connection, turn_id=turn_id)
                yield scope
                after = function_tool_turn_context_events(unit._connection, turn_id=turn_id)
            if not before and after and not faults:
                faults.append(True)
                raise TransactionCommitOutcomeUnknownError("fixture_context_commit_ack_lost")

        before = self.f.owner.harness.events.list_events()
        with (
            patch.object(SQLiteUnitOfWork, "transaction", lost),
            self.assertRaises(FunctionToolTurnContextOutcomeUnknown),
        ):
            self.build()
        self.assertEqual(faults, [True])
        after = self.f.owner.harness.events.list_events()
        self.assertEqual(after[:-1], before)
        self.assertEqual(after[-1].event_type, AGENT_SESSION_TURN_CONTEXT_SELECTED_EVENT_TYPE)
        self.assertFalse((self.f.prepared.profile.home / "agent-session-workspaces").exists())
        with self.assertRaises(FunctionToolTurnContextUnavailable):
            self.build()
        self.assertEqual(self.f.owner.harness.events.list_events(), after)
        self.assertEqual(self.f.owner.harness.requests(), [])


class FunctionToolTurnHistoryTests(unittest.TestCase):
    def test_completed_pair_is_context_and_current_text_remains_the_exact_goal(self):
        run = run_fixture.FunctionToolCoordinatorTests()
        run.addCleanup = self.addCleanup
        from tests.integration.models.context.agent_fixture import setup_context_worker

        setup_context_worker(
            run,
            lambda owner: owner.setUp(public_submission=True),
            expand_tool_result=False,
            context_limit=65536,
        )
        completed, seen = run.execute(runner=execute_function_tool_cli_turn)
        self.assertEqual(completed.state, "completed")
        self.assertEqual(len(seen), 1)
        profile, harness = run.f.prepared.profile, run.f.owner.harness
        computer = profile_fixture.FunctionToolProfilePreparationTests.computer(self, harness)
        binding = profile.bind_memory_disabled(computer=computer)
        grants = FunctionToolProfileAuthority(profile=profile, computer=computer)
        self.addCleanup(grants.close)
        review = grants.inspect()
        grants.authorize_all(
            grant_requirements_snapshot_id=review.grant_requirements_snapshot_id,
            expected_preset_revision=review.preset_revision,
            idempotency_key=str(uuid4()),
            command_origin="local.cli",
        )
        blocks = ("  Thanks.\n", " ")
        current = turn_fixture.queued_and_running_turn(
            profile.home,
            binding.payload,
            selection=run.f.turn.selection,
            text_blocks=blocks,
            conversation_id=run.f.turn.conversation_id,
        )
        before = harness.events.list_events()
        prepared = prepare_function_tool_cli_turn(
            profile=profile,
            computer=computer,
            claimed=current,
            computer_predicates=run.f.prepared.prepare_result.plan.payload["computer_predicates"],
        )
        request = prepared.prepare_result.plan.payload["request"]
        self.assertEqual([block["text"] for block in request["goal"]], list(blocks))
        require_source(
            self,
            prepared,
            ["user", "assistant"],
            run.f.prepared.prepare_result.plan.payload["request"]["goal"],
        )
        self.assertEqual(len(harness.events.list_events()), len(before) + 1)
        self.assertIsNotNone(capture_function_tool_initial_authority(prepared))
        event = harness.events.list_events()[-1]
        selected = selection(profile.home, event)["selected_turns"]
        self.assertEqual(selected[0]["turn_id"], run.f.turn.turn_id)
        self.assertNotIn("Thanks", repr(event.payload))
        self.assertEqual(len(harness.requests()), 2)
        # Loss of an actually selected prior object must invalidate the packet,
        # rather than silently dropping history or substituting the current goal.
        digest = selected[0]["output_content_object_id"]
        with closing(connect_existing_database(database_path(profile.home))) as connection:
            connection.execute("PRAGMA foreign_keys=OFF")
            connection.execute(
                "DELETE FROM structured_content_objects WHERE object_id=?", (digest,)
            )
            connection.commit()
        before = harness.events.list_events()
        with self.assertRaises(FunctionToolInitialConsentUnavailable):
            capture_function_tool_initial_authority(prepared)
        self.assertEqual(harness.events.list_events(), before)
        with closing(connect_existing_database(database_path(profile.home))) as connection:
            events = SQLiteEventStore(connection).list_events_by_type(
                event_types=(AGENT_SESSION_TURN_CONTEXT_SELECTED_EVENT_TYPE,)
            )
        self.assertEqual(len(events), 2)
