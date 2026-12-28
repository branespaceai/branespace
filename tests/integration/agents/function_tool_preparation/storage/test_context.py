"""Selected canonical turn context through real consent and zero-Move consumption."""

import os
import unittest
from contextlib import contextmanager
from unittest.mock import patch

from branespace.app.services.agents.sessions.context import function_tool_context as context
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

    def assert_one_context_without_jobs(self):
        with self.reopen().session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(len(session.function_tool_turns.context_events(self.turn.turn_id)), 1)
            self.assertEqual(session.runtime.list_jobs(), ())

    def assert_denied_before_private_read(self, expected):
        before = self.events()
        with patch.object(
            LocalObjectStore, "get_bounded", side_effect=AssertionError("private bytes")
        ) as read:
            with self.assertRaises(expected):
                self.prepare_context()
            read.assert_not_called()
        self.assertEqual(self.events(), before)

    def test_cancellation_denies_before_private_object_reads(self):
        self.arrange_input()
        test_consent.cancel_selected_turn(self, authority_scope="selected-context-cancel")
        self.assert_denied_before_private_read(context.FunctionToolTurnContextUnavailable)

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
        self.assert_one_context_without_jobs()
        self.assert_denied_before_private_read(context.FunctionToolTurnContextUnavailable)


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
