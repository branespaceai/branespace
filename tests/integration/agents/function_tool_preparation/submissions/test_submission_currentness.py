"""Web acceptance retains all three currentness fences without adjacent duplicate rebinds."""

from __future__ import annotations

import unittest
from contextlib import ExitStack, closing, contextmanager
from dataclasses import replace
from unittest.mock import Mock, patch
from uuid import uuid4

from branespace.app.services.agents.runs.function_tools.inspection.turn_facts import (
    require_function_tool_turn,
)
from branespace.app.services.agents.sessions.contracts.errors import AgentSessionConflict
from branespace.app.services.agents.sessions.lifecycle import submission
from branespace.app.services.agents.sessions.lifecycle.command_support import (
    AGENT_SESSION_TURN_PROFILE_NAMESPACE,
    AGENT_SESSION_TURN_SUBMIT_COMMAND,
)
from branespace.app.services.agents.sessions.personal import function_tools as selected_submission
from branespace.app.services.agents.sessions.runtime import (
    function_tool_preparation as roles_module,
)
from branespace.app.services.agents.tools.preparation import profile as profile_module
from branespace.data_layer.sqlite.agents.conversation_turns.store import SQLiteAgentSessionTurnStore
from branespace.data_layer.sqlite.agents.delegations.function_tool_turns import (
    function_tool_turn_by_id,
)
from branespace.data_layer.sqlite.database.manager import connect_readonly_database, database_path
from branespace.data_layer.sqlite.governance.command_idempotency.store import (
    SQLiteCommandIdempotencyRegistry,
)
from branespace.kernel.domain.governance.command_idempotency import (
    CommandIdempotencyRecordState,
    CommandIdempotencyScope,
)
from tests.integration.agents.function_tool_preparation.profiles import (
    test_preparation as profile_fixture,
)
from tests.integration.agents.function_tool_preparation.submissions import (
    test_submission as fixture,
)


class FunctionToolSubmissionCurrentnessTests(unittest.TestCase):
    def setUp(self):
        self.f = fixture.FunctionToolSubmissionTests()
        # Keep later Web role cleanups grouped after the DNS patch exits.
        self.f.addCleanup = self.enterContext(ExitStack()).callback
        self.f.setUp()
        self.h = self.f.f.harness
        self.before_jobs = self.h.store.list_jobs()
        self.scope = CommandIdempotencyScope(
            command_name=AGENT_SESSION_TURN_SUBMIT_COMMAND,
            command_origin="local.http",
            authority_scope=f"app_home:{self.f.sessions.app_home}",
            profile_namespace=AGENT_SESSION_TURN_PROFILE_NAMESPACE,
            requested_provider_id=self.f.f.profile.record.document.agent_provider_id,
        )
        self.enterContext(
            patch("socket.getaddrinfo", side_effect=AssertionError("Acceptance performed DNS"))
        )

    def assert_no_effects(self):
        self.assertEqual(self.h.store.list_jobs(), self.before_jobs)
        self.assertEqual(self.h.requests(), [])
        self.assertFalse(self.h.computer_calls.exists())

    def assert_acceptance_absent(self, expected_events):
        self.assertEqual(self.h.events.list_events(), expected_events)
        with closing(connect_readonly_database(database_path(self.h.home))) as database:
            self.assertIsNone(
                SQLiteAgentSessionTurnStore(database).active_for_conversation(self.f.session_id)
            )
            self.assertIsNone(
                SQLiteCommandIdempotencyRegistry(database).get(
                    scope=self.scope, idempotency_key=self.f.key
                )
            )
        self.assert_no_effects()

    def test_web_roles_and_acceptance_prepare_once_and_validate_both_writer_boundaries(self):
        prepare = Mock(wraps=profile_module.prepare_function_tool_profile)
        boundaries = []
        prepared_roles = roles_module.PreparedFunctionToolRunRoles
        check_context = prepared_roles._require_context_current
        check_current = prepared_roles.require_current

        def observe_context(roles, *, storage_session=None, preliminary=False):
            check_context(roles, storage_session=storage_session, preliminary=preliminary)
            if preliminary:
                self.assertIsNone(
                    storage_session.idempotency.get(scope=self.scope, idempotency_key=self.f.key)
                )
                self.assertIsNone(storage_session.turns.active_for_conversation(self.f.session_id))
                boundaries.append(("before_reservation", storage_session))

        def validate(roles, **values):
            check_current(roles, **values)
            session = values["_storage_session"]
            session.require_participants(values["_transaction_scope"])
            receipt = session.idempotency.get(scope=self.scope, idempotency_key=self.f.key)
            self.assertIs(receipt.state, CommandIdempotencyRecordState.COMPLETED)
            turn = session.turns.active_for_conversation(self.f.session_id)
            self.assertEqual(turn.turn_id, receipt.invocation_id)
            self.assertEqual(turn.state.value, "running")
            boundaries.append(("before_commit", session))

        with (
            patch.object(roles_module, "prepare_function_tool_profile", prepare),
            patch.object(profile_module, "prepare_function_tool_profile", prepare),
        ):
            roles, _ = self.f.web_roles()
            with (
                patch.object(prepared_roles, "_require_context_current", observe_context),
                patch.object(prepared_roles, "require_current", validate),
            ):
                result, claimed = self.f.submit_web(roles)
        self.assertEqual(prepare.call_count, 1)
        self.assertEqual([name for name, _ in boundaries], ["before_reservation", "before_commit"])
        self.assertIs(boundaries[0][1], boundaries[1][1])
        self.assertFalse(result.duplicate)
        self.assertEqual(claimed.state.value, "running")
        self.assertEqual(claimed.revision, 2)
        self.assertEqual(claimed.claimed_generation_id, self.f.generation)
        self.assertEqual(claimed.web_presenter_session_id, roles._surface.presenter_session_id)
        with closing(connect_readonly_database(database_path(self.h.home))) as database:
            rows = function_tool_turn_by_id(database, turn_id=claimed.turn_id)
            self.assertEqual(require_function_tool_turn(rows), claimed)
            command = SQLiteCommandIdempotencyRegistry(database).get(
                scope=self.scope, idempotency_key=self.f.key
            )
        self.assertIs(command.state, CommandIdempotencyRecordState.COMPLETED)
        self.assertEqual(command.invocation_id, claimed.turn_id)
        self.assertEqual(command.trace_event_id, claimed.accepted_event_id)
        self.assertEqual(command.trace_event_sequence, claimed.accepted_event_sequence)
        events = self.h.events.list_events()
        duplicate, new_claim = self.f.submit_web(roles)
        self.assertTrue(duplicate.duplicate)
        self.assertEqual(duplicate.turn.turn_id, claimed.turn_id)
        self.assertIsNone(new_claim)
        self.assertEqual(self.h.events.list_events(), events)
        self.assert_no_effects()

    def test_private_web_custody_mismatches_fail_before_content_storage(self):
        roles, _ = self.f.web_roles()
        arguments = dict(
            session_id=self.f.session_id,
            preset_id=roles.profile.record.preset_id,
            preset_revision=roles.profile.record.revision,
            model_id=None,
            text_blocks=("Private boundary fixture",),
            command_origin="local.http",
            authority_scope=roles._surface.authority_scope,
            idempotency_key=self.f.key,
            web_presenter_session_id=roles._surface.presenter_session_id,
            _function_tool_profile=roles.profile,
            _function_tool_web_roles=roles,
            _function_tool_generation_id=self.f.generation,
        )
        equal_profile = replace(roles.profile)
        self.assertEqual(equal_profile, roles.profile)
        self.assertIsNot(equal_profile, roles.profile)
        changes = (
            {"_function_tool_web_roles": object()},
            {"_function_tool_profile": None},
            {"_function_tool_profile": equal_profile},
            {"command_origin": "local.cli"},
            {
                "_function_tool_web_roles": replace(
                    roles, _surface=replace(roles._surface, command_origin="local.cli")
                )
            },
            {"web_presenter_session_id": None},
            {"web_presenter_session_id": str(uuid4())},
            {"authority_scope": "app_home:/different-disposable-home"},
            {"web_presenter_preacceptance": roles.require_current},
            {"_function_tool_web_roles": None},
            {
                "_function_tool_web_roles": None,
                "web_presenter_preacceptance": roles.require_current,
            },
        )
        before = self.h.events.list_events()
        with patch.object(
            submission,
            "prepare_text_blocks_content",
            side_effect=AssertionError("Invalid custody reached content storage"),
        ) as store:
            for index, change in enumerate(changes):
                with self.subTest(case=index), self.assertRaises(AgentSessionConflict):
                    submission._submit_turn(self.f.sessions, **(arguments | change))
            store.assert_not_called()
        self.assert_acceptance_absent(before)

    def test_profile_change_between_initial_and_prewrite_check_rejects_acceptance(self):
        roles, _ = self.f.web_roles()
        original = selected_submission.personal_turn_session
        after_change = []

        @contextmanager
        def changed(*args, **values):
            # A competing commit lands before the actual accepting writer.
            profile_fixture.FunctionToolProfilePreparationTests.replace_profile(
                self.f.f, self.h, display_name="Changed before acceptance write"
            )
            after_change.extend(self.h.events.list_events())
            with original(*args, **values) as session:
                yield session

        with (
            patch.object(
                selected_submission, "personal_turn_session", side_effect=changed
            ) as store,
            self.assertRaises(AgentSessionConflict),
        ):
            self.f.submit_web(roles)
        store.assert_called_once()
        self.assertTrue(after_change)
        self.assert_acceptance_absent(tuple(after_change))

    def test_profile_drift_after_claim_rolls_back_final_acceptance_and_command(self):
        roles, _ = self.f.web_roles()
        original_record = roles.profile.record
        before = self.h.events.list_events()
        original = SQLiteAgentSessionTurnStore.mark_running

        def changed(store, **values):
            claimed = original(store, **values)
            object.__setattr__(
                roles.profile,
                "record",
                replace(
                    original_record,
                    document=replace(
                        original_record.document, display_name="Changed before final check"
                    ),
                ),
            )
            return claimed

        try:
            with (
                patch.object(
                    SQLiteAgentSessionTurnStore, "mark_running", side_effect=changed, autospec=True
                ) as claim,
                self.assertRaises(AgentSessionConflict),
            ):
                self.f.submit_web(roles)
            claim.assert_called_once()
            self.assert_acceptance_absent(before)
        finally:
            object.__setattr__(roles.profile, "record", original_record)
        # Proven rollback leaves the original command available; no duplicate
        # turn is silently retained when an explicit later attempt is admitted.
        result, claimed = self.f.submit_web(roles)
        self.assertFalse(result.duplicate)
        self.assertEqual(claimed.revision, 2)
        self.assert_no_effects()
