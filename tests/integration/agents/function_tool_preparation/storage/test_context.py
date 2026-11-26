"""Selected canonical turn context through real consent and zero-Move consumption."""

import os
import unittest
from contextlib import contextmanager
from datetime import UTC, datetime
from unittest.mock import patch
from uuid import uuid4

from branespace.app.services.agents.conversations.messages.content import MessageContentReader
from branespace.app.services.agents.runs.function_tools.preparation.authority import (
    capture_function_tool_initial_authority,
)
from branespace.app.services.agents.sessions.context import function_tool_context as context
from branespace.app.services.agents.sessions.personal.storage import PersonalTurnAccess
from branespace.app.services.agents.sessions.personal.turn_state import (
    cancel_turn_in_current_transaction,
)
from branespace.bootstrap.adapters.object_store.local.store import LocalObjectStore
from branespace.kernel.ports.substrate.transactions import TransactionOutcomeUnknownError
from tests.integration.agents.function_tool_preparation.storage import (
    fixture,
    test_consent,
    test_profile,
)
from tests.unit.agents.run_contracts import test_function_tool_initial_challenges as values


def _context_computer_predicates(execution_profile, descriptor):
    predicates = values.payloads(execution_profile)[1]["computer_predicates"]
    if descriptor["platform_family"] == "windows":
        executable = next(
            shell["executable"]
            for shell in descriptor["shell_profiles"]
            if shell["shell_profile_id"] == "shell.windows.cmd.v1"
        )
        return [dict(predicate, executable=executable) for predicate in predicates]
    return predicates


class ContextContract(fixture.ProfileFixture):
    authority = test_consent.ConsentContract.authority
    command = test_consent.ConsentContract.command
    arrange_input = test_consent.ConsentContract.arrange_input
    approve = test_consent.ConsentContract.approve
    consume = test_consent.ConsentContract.consume

    def prepare_context(self):
        return context.prepare_function_tool_cli_turn(
            profile=self.profile,
            computer=self.computer,
            claimed=self.turn,
            computer_predicates=_context_computer_predicates(
                self.document.execution_profile,
                self.computer.safe_resource_descriptor,
            ),
        )

    def test_canonical_input_and_history_reach_real_consent_and_one_run(self):
        blocks = self.arrange_input()
        self.consent = self.prepare_context()
        plan = self.consent.prepare_result.plan.payload
        self.assertEqual(tuple(block["text"] for block in plan["request"]["goal"]), blocks)
        with self.reopen().session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(len(session.function_tool_turns.context_events(self.turn.turn_id)), 1)
            self.assertEqual(session.runtime.list_jobs(), ())
        captured = capture_function_tool_initial_authority(self.consent)
        self.approve()
        result = self.consume(captured)
        self.assertEqual(result.state, "initialized", result.reason)
        self.assertIsNotNone(result.custody)
        self.assertEqual(self.source.requests(), [])
        self.assertFalse(self.source.computer_calls.exists())

    def test_missing_grants_prevent_context_selection_and_private_object_reads(self):
        self.arrange_input(grant=False)
        before = self.events()
        with patch.object(
            LocalObjectStore, "get_bounded", side_effect=AssertionError("private bytes")
        ) as read:
            with self.assertRaises(context.FunctionToolTurnContextPermissionRequired):
                self.prepare_context()
            read.assert_not_called()
        self.assertEqual(self.events(), before)

    def test_earlier_plain_turn_history_is_retained_by_the_function_tool_profile(self):
        earlier = ("Earlier cancelled request.",)
        self.arrange_input(prior_blocks=earlier)
        self.consent = self.prepare_context()
        metadata = self.consent.prepare_result.plan.payload["request"]["metadata"]
        from hashlib import sha256

        from branespace.app.services.agents.sessions.context.turn_context import (
            conversation_context,
        )

        source = self.consent.conversation_source
        self.assertEqual(
            metadata["branespace.conversation_context.v2"], conversation_context(source)
        )
        self.assertEqual([message.role for message in source.messages], ["user"])
        self.assertEqual(
            source.messages[0].text_metadata,
            (len(earlier[0]), len(earlier[0].encode()), sha256(earlier[0].encode()).hexdigest()),
        )
        captured = capture_function_tool_initial_authority(self.consent)
        self.approve()
        self.assertEqual(self.consume(captured).state, "initialized")

    def test_missing_ownership_denies_before_private_object_reads(self):
        self.arrange_input()
        with self.provider.session() as session, session.transaction():
            marker = "?" if self.engine == "sqlite" else "%s"
            session._connection.execute(
                "DELETE FROM resource_ownerships WHERE resource_id = " + marker,
                (self.turn.conversation_id,),
            )
        before = self.events()
        with patch.object(
            LocalObjectStore, "get_bounded", side_effect=AssertionError("private bytes")
        ) as read:
            with self.assertRaises(context.FunctionToolTurnContextUnavailable):
                self.prepare_context()
            read.assert_not_called()
        self.assertEqual(self.events(), before)

    def test_cancellation_denies_before_private_object_reads(self):
        self.arrange_input()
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
                authority_scope="selected-context-cancel",
                idempotency_key=str(uuid4()),
                actor_id="local.node.operator",
                origin="local.cli",
            )
        before = self.events()
        with patch.object(
            LocalObjectStore, "get_bounded", side_effect=AssertionError("private bytes")
        ) as read:
            with self.assertRaises(context.FunctionToolTurnContextUnavailable):
                self.prepare_context()
            read.assert_not_called()
        self.assertEqual(self.events(), before)

    def test_unavailable_object_cannot_publish_context(self):
        self.arrange_input()
        before = self.events()
        with (
            patch.object(MessageContentReader, "get_bounded", return_value=None),
            self.assertRaises(context.FunctionToolTurnContextUnavailable),
        ):
            self.prepare_context()
        self.assertEqual(self.events(), before)
        self.assertFalse((self.home / "agent-session-workspaces").exists())

    def test_failure_after_append_rolls_back_context_and_creates_no_workspace(self):
        self.arrange_input()
        before = self.events()
        with self.provider.session(readonly=True) as session:
            store_type = type(session.events)
        append = store_type.append
        reached = []

        def fail_after_append(store, **arguments):
            result = append(store, **arguments)
            if arguments["event_type"] == context.AGENT_SESSION_TURN_CONTEXT_SELECTED_EVENT_TYPE:
                reached.append(True)
                raise OSError("injected failure after context append")
            return result

        with (
            patch.object(store_type, "append", fail_after_append),
            self.assertRaises(context.FunctionToolTurnContextUnavailable),
        ):
            self.prepare_context()
        self.assertEqual(reached, [True])
        self.assertEqual(self.events(), before)
        self.assertFalse((self.home / "agent-session-workspaces").exists())

    def test_lost_commit_acknowledgement_retains_context_and_refuses_replay(self):
        self.arrange_input()
        transaction = context.runtime_currentness_transaction

        @contextmanager
        def lose_acknowledgement(storage):
            with transaction(storage) as scope:
                yield scope
            raise TransactionOutcomeUnknownError("injected commit acknowledgement loss")

        with (
            patch.object(context, "runtime_currentness_transaction", lose_acknowledgement),
            self.assertRaises(context.FunctionToolTurnContextOutcomeUnknown),
        ):
            self.prepare_context()
        self.assertFalse((self.home / "agent-session-workspaces").exists())
        with self.reopen().session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(len(session.function_tool_turns.context_events(self.turn.turn_id)), 1)
            self.assertEqual(session.runtime.list_jobs(), ())
        before = self.events()
        with patch.object(
            LocalObjectStore, "get_bounded", side_effect=AssertionError("private bytes")
        ) as read:
            with self.assertRaises(context.FunctionToolTurnContextUnavailable):
                self.prepare_context()
            read.assert_not_called()
        self.assertEqual(self.events(), before)


class SQLiteContextTests(ContextContract, unittest.TestCase):
    engine = "sqlite"
    setUp = test_profile.SQLiteProfileTests.setUp
    reopen = test_profile.SQLiteProfileTests.reopen


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"), "disposable PostgreSQL required"
)
class PostgreSQLContextTests(ContextContract, unittest.TestCase):
    engine = "postgresql"
    setUp = test_profile.PostgreSQLProfileTests.setUp
    reopen = test_profile.PostgreSQLProfileTests.reopen
