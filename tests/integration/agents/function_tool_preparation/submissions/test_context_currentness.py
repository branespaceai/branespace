"""One complete role check fences Web context publication in its writer slot."""

from __future__ import annotations

import unittest
from contextlib import contextmanager, nullcontext
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from branespace.app.services.agents.runs.function_tools.preparation import owner as initial_owner
from branespace.app.services.agents.sessions.context import function_tool_context as context
from branespace.app.services.agents.sessions.runtime import function_tool_execution as execution
from branespace.app.services.agents.sessions.runtime import function_tool_web as web
from branespace.app.services.agents.sessions.runtime.function_tool_execution import (
    fail_unpublished_function_tool_turn,
)
from branespace.kernel.ports.substrate.transactions import (
    TransactionAdmissionBusy,
    TransactionError,
    TransactionOutcomeUnknownError,
)
from tests.integration.agents.function_tool_preparation.submissions import (
    test_submission as fixture,
)
from tests.unit.agents.run_contracts import test_function_tool_initial_challenges as consent_fixture


class FunctionToolContextCurrentnessTests(unittest.TestCase):
    def setUp(self):
        self.f = fixture.FunctionToolSubmissionTests()
        self.f.addCleanup = self.addCleanup
        self.f.setUp()
        self.h = self.f.f.harness
        self.roles, self.registry = self.f.web_roles()
        self.authority = fixture.authorize_web_roles(self, self.roles)
        _, self.turn = self.f.submit_web(self.roles)
        self.before_jobs = self.h.store.list_jobs()
        _, request, _ = consent_fixture.payloads(self.turn.execution_profile)
        self.predicates = request["computer_predicates"]

    def prepare(self):
        return context.prepare_function_tool_web_turn(
            roles=self.roles, claimed=self.turn, computer_predicates=self.predicates
        )

    def test_supplied_selection_transaction_keeps_unknown_commit_behavior(self):
        transaction, entered = context.runtime_currentness_transaction, []

        @contextmanager
        def supplied(storage):
            entered.append(True)
            with transaction(storage) as scope:
                yield scope
            raise TransactionOutcomeUnknownError("synthetic acknowledgement loss")

        with (
            patch.object(context, "runtime_currentness_transaction", supplied),
            self.assertRaises(context.FunctionToolTurnContextOutcomeUnknown),
        ):
            self.prepare()
        self.assertEqual(entered, [True])
        self.assertEqual(
            sum(
                event.event_type == context.AGENT_SESSION_TURN_CONTEXT_SELECTED_EVENT_TYPE
                for event in self.h.events.list_events()
            ),
            1,
        )
        self.assertFalse((self.h.home / "agent-session-workspaces").exists())
        self.assertEqual(self.h.store.list_jobs(), self.before_jobs)
        self.assertEqual(self.h.requests(), [])

    def test_permission_detail_never_overrides_unknown_outcome(self):
        terminal = fail_unpublished_function_tool_turn(
            self.f.sessions, self.turn, unknown=True, context_permission_required=True
        )
        self.assertEqual(terminal.reason_code, "function_tool_turn_outcome_unknown")
        self.assertEqual(terminal.state.value, "outcome_unknown")
        self.assertNotIn("did not start", terminal.reason)

    def test_initial_storage_busy_never_overrides_unknown_or_existing_run(self):
        self.assert_guarded_storage_detail(
            ("No Agent Run", "Send it again"), initial_storage_busy=True
        )
        for failure in (
            "function_tool_initial_catalog_expired",
            "function_tool_initial_authority_unconfirmed",
        ):
            self.assert_guarded_storage_detail(
                ("tool list was up to date", "Agent did not start"), initial_tool_failure=failure
            )

    def assert_guarded_storage_detail(self, forbidden, **detail):
        for unknown, bound_run in ((True, False), (False, True)):
            retained = (
                replace(
                    self.turn,
                    agent_run_invocation_id=str(uuid4()),
                    job_id=str(uuid4()),
                    run_id=str(uuid4()),
                )
                if bound_run
                else self.turn
            )
            with (
                self.subTest(unknown=unknown, bound_run=bound_run),
                patch.object(execution, "require_function_tool_turn", return_value=retained),
                patch.object(execution, "_inspect_bound_run", return_value=None),
                patch.object(self.f.sessions, "fail_turn") as fail,
            ):
                fail_unpublished_function_tool_turn(
                    self.f.sessions, self.turn, unknown=unknown, **detail
                )
            self.assertTrue(fail.call_args.kwargs["outcome_unknown"])
            self.assertEqual(
                fail.call_args.kwargs["reason_code"], "function_tool_turn_outcome_unknown"
            )
            for phrase in forbidden:
                self.assertNotIn(phrase, fail.call_args.kwargs["reason"])


class FunctionToolWebPermissionFailureTests(unittest.TestCase):
    def _host(self, **options):
        host = fixture.FunctionToolHostedWebTurnTests()
        host.addCleanup = self.addCleanup
        host.setUp(**options)
        return host

    def _submit_and_wait(self, host):
        submitted = host.hosted.submit(**host.surface)
        current = host.hosted.wait_for_initial(wait_ms=30_000, **host.surface)
        while current.state == "preparing":
            current = host.hosted.wait_for_initial(
                after_revision=current.revision, wait_ms=30_000, **host.surface
            )
        return submitted, current

    def assert_failed_turn(self, host, submitted, reason_code):
        turn = host.f.sessions.get_session(session_id=host.f.session_id).turns[-1]
        self.assertEqual(turn.turn_id, submitted.turn.turn_id)
        self.assertEqual(turn.reason_code, reason_code)
        self.assertEqual(turn.state, "failed")
        self.assertIsNone(turn.run_id)
        return turn

    def assert_no_effects(self, host):
        self.assertEqual(host.h.requests(), [])
        self.assertEqual(host.h.store.list_jobs(), host.before_jobs)
        self.assertFalse(host.h.computer_calls.exists())

    def test_hosted_initial_writer_busy_after_acceptance_leaves_no_run_or_effect(self):
        host = self._host()
        with patch.object(
            initial_owner,
            "prepare_durable_sequential_run_challenge",
            side_effect=initial_owner.SequentialRunInitialChallengeStorageBusy,
        ) as persist:
            submitted, current = self._submit_and_wait(host)
        persist.assert_called_once()
        self.assertEqual(current.state, "unavailable")
        turn = host.f.sessions.get_session(session_id=host.f.session_id).turns[-1]
        self.assertEqual(turn.turn_id, submitted.turn.turn_id)
        self.assertEqual(turn.state, "failed")
        self.assertEqual(turn.reason_code, "function_tool_initial_storage_busy")
        self.assertIsNone(turn.run_id)
        self.assertIsNone(turn.job_id)
        self.assertIsNone(turn.agent_run_invocation_id)
        self.assertEqual(host.h.store.list_jobs(), host.before_jobs)
        self.assertEqual(host.h.requests(), [])
        self.assertFalse(host.h.computer_calls.exists())

    def test_hosted_owner_retains_storage_contention_after_acceptance(self):
        host = self._host()
        with patch.object(
            web,
            "prepare_function_tool_web_turn",
            side_effect=context.FunctionToolTurnContextStorageBusy(),
        ):
            submitted, _ = self._submit_and_wait(host)
        turn = self.assert_failed_turn(host, submitted, "function_tool_context_storage_busy")
        self.assertIn("local storage was busy", turn.reason)
        self.assertNotIn("permission", turn.reason)
        self.assert_no_effects(host)


class FunctionToolContextFailureClassificationTests(unittest.TestCase):
    def classify(self, error):
        operation = SimpleNamespace(_run_while_active=lambda work: work())
        profile = SimpleNamespace(
            mounted_runtime=SimpleNamespace(open_operation_scope=lambda: nullcontext(operation))
        )
        with patch.object(context, "_prepare", side_effect=error):
            try:
                context.prepare_function_tool_cli_turn(
                    profile=profile, computer=None, claimed=None, computer_predicates=()
                )
            except RuntimeError as classified:
                return classified
        self.fail("preparation unexpectedly succeeded")

    def test_unknown_transaction_wins_over_writer_timeout_inside_wrapper(self):
        unknown = TransactionOutcomeUnknownError("private rollback")
        unknown.__cause__ = TransactionAdmissionBusy("private queue")
        wrapper = RuntimeError("private context")
        wrapper.__context__ = unknown
        self.assertIs(type(self.classify(wrapper)), context.FunctionToolTurnContextOutcomeUnknown)

        rejected = TransactionError("writer could not prove a refusal")
        rejected.__cause__ = unknown
        self.assertIs(type(self.classify(rejected)), context.FunctionToolTurnContextOutcomeUnknown)

    def test_lookalike_subclass_generic_and_cyclic_errors_are_not_known_contention(self):
        class ForeignTimeout(TransactionAdmissionBusy):
            pass

        lookalike = type("SQLiteWriterAdmissionTimeout", (RuntimeError,), {})
        cyclic = RuntimeError("private context")
        cyclic.__context__ = cyclic
        rejected = TransactionError("borrower already did work")
        rejected.__cause__ = TransactionAdmissionBusy("private queue")
        wrapped = RuntimeError("private context")
        wrapped.__cause__ = rejected
        for error in (
            lookalike("private provider"),
            ForeignTimeout("private provider"),
            RuntimeError("SQLite writer admission timed out."),
            rejected,
            wrapped,
            cyclic,
        ):
            with self.subTest(error_type=type(error)):
                self.assertIs(
                    type(self.classify(error)), context.FunctionToolTurnContextUnavailable
                )
