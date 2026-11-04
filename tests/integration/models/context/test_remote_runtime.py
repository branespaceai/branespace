"""Remote channel Runs consume the same private context preparation owner."""

import unittest
from dataclasses import replace
from unittest.mock import patch
from uuid import uuid4

from branespace.app.services.agents.sessions.lifecycle import completion
from branespace.app.services.agents.sessions.runtime.function_tool_execution import (
    execute_function_tool_remote_turn,
)
from branespace.kernel.domain.model_context.persistence import (
    CONTEXT_GENERATION_PUBLISHED,
    CONTEXT_GENERATION_USED,
)
from tests.integration.agents.function_tool_preparation.profiles import test_preparation
from tests.integration.agents.function_tools.profiles import test_tool_options as options
from tests.integration.governance.channels import test_run_start

from .agent_fixture import with_context_install, with_context_profile


class RemoteContextRuntimeTests(unittest.TestCase):
    def arrange(self):
        fixture = test_run_start.RemoteRunStartTests()
        self.addCleanup(fixture.doCleanups)
        case = test_preparation.FunctionToolProfilePreparationTests
        worker = test_run_start.worker_fixture.WORKER_SOURCE.replace(
            "layout=base,", "layout=(*context.conversation_history_handles, *base),"
        )
        with (
            patch.object(options, "_install", with_context_install(options._install)),
            patch.object(case, "harness", with_context_profile(case.harness)),
            patch.object(test_run_start.worker_fixture, "WORKER_SOURCE", worker),
        ):
            f, remote, _, owner = fixture.fixture()
        result = owner.consume_remote_without_effect_delegation()
        self.assertEqual(result.state.value, "initialized")
        self.addCleanup(result.custody.close)
        return f, remote, result.custody

    def next_turn(self, f):
        f.message = replace(f.message, external_id=str(uuid4()))
        f.admission = f.transport.turn_admission(f.message)
        _, turn = f.submit()
        controls = test_run_start._ChannelRouteControls(f.transport)
        self.addCleanup(controls.close)
        remote = test_run_start._RemoteTurnAuthority(
            f.admission, turn, controls, lifetime_seconds=900
        )
        self.addCleanup(remote.close)
        roles = self.enterContext(
            test_run_start.prepare_function_tool_remote_roles(
                **f.f.arguments(f.h),
                remote=remote,
                predicate_count=1,
                computer_allowance=1,
                delegation_lifetime_seconds=600,
            )
        )
        _, request, _ = test_run_start.values.payloads(turn.execution_profile)
        for predicate in request["computer_predicates"]:
            predicate["approval_requirement"] = "per_operation"
        prepared = test_run_start.prepare_function_tool_remote_turn(
            roles=roles, claimed=turn, computer_predicates=request["computer_predicates"]
        )
        owner = test_run_start.prepare_function_tool_remote_initial_run(prepared)
        self.addCleanup(owner.close)
        result = owner.consume_remote_without_effect_delegation()
        self.assertEqual(result.state.value, "initialized")
        self.addCleanup(result.custody.close)
        return result.custody

    def test_admitted_remote_turn_publishes_and_uses_private_generation(self):
        f, remote, custody = self.arrange()
        f.h.set_response(test_run_start.worker_fixture.FINAL)
        turn = execute_function_tool_remote_turn(custody)
        self.assertEqual(turn.state.value, "completed")
        with remote._storage_provider.session(readonly=True) as session, session.read_snapshot():
            published = session.events.list_events_by_type(
                event_types=(CONTEXT_GENERATION_PUBLISHED,)
            )
            used = session.events.list_events_by_type(event_types=(CONTEXT_GENERATION_USED,))
        self.assertEqual(len(published), 1)
        self.assertEqual(len(used), 1)
        self.assertEqual(used[0].payload["generation_id"], published[0].payload["generation_id"])
        restored = f.sessions.get_turn(session_id=turn.conversation_id, turn_id=turn.turn_id)
        self.assertEqual(restored.context_compaction["progress"]["phase"], "completed")

    def test_remote_next_turn_summarizes_with_separate_bound_model_authority(self):
        f, remote, custody = self.arrange()
        answer = "Prior remote answer. " * 160
        f.h.set_response({**test_run_start.worker_fixture.FINAL, "assistant_text": answer})
        first = execute_function_tool_remote_turn(custody)
        self.assertEqual(first.state.value, "completed")
        f.h.set_response(test_run_start.worker_fixture.FINAL)
        second = execute_function_tool_remote_turn(self.next_turn(f))
        self.assertEqual(second.state.value, "completed")
        with remote._storage_provider.session(readonly=True) as session, session.read_snapshot():
            published = session.events.list_events_by_type(
                event_types=(CONTEXT_GENERATION_PUBLISHED,)
            )
        self.assertEqual([event.payload["summary_count"] for event in published], [0, 1])
        original = f.sessions.get_turn(session_id=first.conversation_id, turn_id=first.turn_id)
        self.assertEqual(original.output_text_blocks, (answer,))

    def test_remote_late_owner_cancellation_settles_in_the_admitted_writer(self):
        f, remote, custody = self.arrange()
        f.h.set_response(test_run_start.worker_fixture.FINAL)
        complete = completion.complete_sequential_turn

        def cancel_before_publication(**values):
            claimed = values["claimed"]
            result = f.sessions.cancel_turn(
                session_id=claimed.conversation_id, turn_id=claimed.turn_id,
                command_origin="local.cli", authority_scope=f"app_home:{f.h.home}",
                idempotency_key=str(uuid4()),
            )
            self.assertEqual(result.turn.state, "cancellation_requested")
            return complete(**values)

        with patch.object(completion, "complete_sequential_turn", cancel_before_publication):
            turn = execute_function_tool_remote_turn(custody)
        self.assertEqual(turn.state.value, "cancelled")
        with remote._storage_provider.session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(session.turns.get(turn.turn_id), turn)
            self.assertIsNone(turn.output_message_id)
