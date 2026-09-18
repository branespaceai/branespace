"""One complete role check fences Web context publication in its writer slot."""

from __future__ import annotations

import unittest
from unittest.mock import patch
from uuid import uuid4

from branespace.app.services.agent_sessions.context import function_tool_context as context
from branespace.app.services.agent_sessions.runtime.function_tool_preparation import (
    PreparedFunctionToolRunRoles,
)
from branespace.app.services.agent_tools.function_tool_profile_preparation import (
    PreparedFunctionToolProfile,
)
from branespace.app.services.sequential_agent_run_composition_presets.function_tool_authority import (
    FunctionToolProfileAuthority,
)
from tests.integration.agents.function_tool_preparation.submissions import (
    test_submission as fixture,
)
from tests.unit.kernel.domain.agents import test_function_tool_initial_challenges as consent_fixture


class FunctionToolContextCurrentnessTests(unittest.TestCase):
    def setUp(self):
        self.f = fixture.FunctionToolSubmissionTests()
        self.addCleanup(self.f.doCleanups)
        self.f.setUp()
        self.h = self.f.f.harness
        self.roles, self.registry = self.f.web_roles()
        authority = FunctionToolProfileAuthority(
            profile=self.roles.profile, computer=self.roles.computer
        )
        self.addCleanup(authority.close)
        review = authority.inspect()
        authority.authorize_all(
            grant_requirements_snapshot_id=review.grant_requirements_snapshot_id,
            expected_preset_revision=review.preset_revision,
            idempotency_key=str(uuid4()),
            command_origin="local.http",
        )
        _, self.turn = self.f.submit_web(self.roles)
        self.before_jobs = self.h.store.list_jobs()
        _, request, _ = consent_fixture.payloads(self.turn.execution_profile)
        self.predicates = request["computer_predicates"]

    def prepare(self):
        return context.prepare_function_tool_web_turn(
            roles=self.roles, claimed=self.turn, computer_predicates=self.predicates
        )

    def test_context_writer_checks_the_full_profile_once_through_its_web_roles(self):
        append = context.SQLiteEventStore.append
        check_profile = PreparedFunctionToolProfile.require_current
        check_roles = PreparedFunctionToolRunRoles.require_current
        pending, count, observed = False, 0, []

        def record(store, **values):
            nonlocal pending
            result = append(store, **values)
            if values["event_type"] == context.AGENT_SESSION_TURN_CONTEXT_SELECTED_EVENT_TYPE:
                pending = True
            return result

        def profile_current(profile):
            nonlocal count
            if pending:
                count += 1
            return check_profile(profile)

        def roles_current(roles):
            nonlocal pending
            result = check_roles(roles)
            if pending:
                observed.append(count)
                pending = False
            return result

        with (
            patch.object(context.SQLiteEventStore, "append", record),
            patch.object(PreparedFunctionToolProfile, "require_current", profile_current),
            patch.object(PreparedFunctionToolRunRoles, "require_current", roles_current),
        ):
            prepared = self.prepare()
        self.assertEqual(observed, [1])
        self.assertEqual(prepared.binding, self.roles.binding)
        self.assertEqual(
            prepared.prepare_result.plan.payload["presenter_session_id"],
            self.turn.web_presenter_session_id,
        )
        self.assertEqual(self.h.store.list_jobs(), self.before_jobs)
        self.assertEqual(self.h.requests(), [])
        self.assertFalse(self.h.computer_calls.exists())

    def test_presenter_loss_after_context_selection_rolls_back_publication(self):
        append = context.SQLiteEventStore.append
        before = self.h.events.list_events()
        reached = []

        def retire_presenter(store, **values):
            result = append(store, **values)
            if values["event_type"] == context.AGENT_SESSION_TURN_CONTEXT_SELECTED_EVENT_TYPE:
                reached.append(True)
                self.registry.close()
            return result

        with (
            patch.object(context.SQLiteEventStore, "append", retire_presenter),
            self.assertRaises(context.FunctionToolTurnContextUnavailable),
        ):
            self.prepare()
        self.assertEqual(reached, [True])
        self.assertEqual(self.h.events.list_events(), before)
        self.assertEqual(self.h.store.list_jobs(), self.before_jobs)
        self.assertEqual(self.h.requests(), [])
        self.assertFalse(self.h.computer_calls.exists())
        self.assertFalse((self.h.home / "agent-session-workspaces").exists())
