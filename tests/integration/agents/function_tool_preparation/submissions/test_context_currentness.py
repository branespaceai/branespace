"""One complete role check fences Web context publication in its writer slot."""

from __future__ import annotations

import unittest
from contextlib import contextmanager, nullcontext
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from branespace.app.services.agents.runs.function_tools.preparation import initial_observation
from branespace.app.services.agents.runs.function_tools.preparation import owner as initial_owner
from branespace.app.services.agents.sequential_presets.function_tool_authority import (
    FunctionToolProfileAuthority,
)
from branespace.app.services.agents.sessions.context import function_tool_context as context
from branespace.app.services.agents.sessions.runtime import function_tool_execution as execution
from branespace.app.services.agents.sessions.runtime import function_tool_web as web
from branespace.app.services.agents.sessions.runtime.function_tool_execution import (
    fail_unpublished_function_tool_turn,
)
from branespace.app.services.agents.sessions.runtime.function_tool_preparation import (
    PreparedFunctionToolRunRoles,
)
from branespace.app.services.agents.tools.preparation.profile import (
    PreparedFunctionToolProfile,
)
from branespace.data_layer.common.transactions.phase import DeferredStorageSession
from branespace.data_layer.sqlite.runtime.history import SQLiteHistoryStore
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.kernel.ports.substrate.transactions import (
    TransactionAdmissionBusy,
    TransactionCommittedCleanupError,
    TransactionError,
    TransactionOutcomeUnknownError,
)
from tests.integration.agents.function_tool_preparation.submissions import (
    test_submission as fixture,
)
from tests.support.agents.performance.timer import StageTimer
from tests.unit.agents.run_contracts import test_function_tool_initial_challenges as consent_fixture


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
        self.authority = authority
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

    def test_selection_and_separate_consent_writer_retain_the_admitted_history(self):
        timer = StageTimer()
        timer.watch(context._select_personal_context, kind="stage", label="context_selection")
        timer.watch(
            initial_observation.require_consent_for_turn, kind="stage", label="turn_consent"
        )
        timer.watch(
            DeferredStorageSession.admitted_transaction.__wrapped__,
            kind="count",
            label="admitted_writer",
        )
        timer.watch(SQLiteHistoryStore._heads, kind="count", label="history_heads")
        # Memory and other non-inert input use this existing separate writer.
        # Decline only the optional join, keeping the actual participants and
        # consent/turn/permission validators on their original implementations.
        with (
            patch.object(initial_observation, "_selected_web_turn_provider", return_value=None),
            timer,
        ):
            prepared = self.prepare()
        calls = timer.snapshot()["calls"]
        for stage in ("context_selection", "turn_consent"):
            with self.subTest(stage=stage):
                self.assertGreaterEqual(
                    sum(
                        row["calls"]
                        for row in calls
                        if row["stage"] == stage and row["boundary"] == "admitted_writer"
                    ),
                    1,
                )
                self.assertEqual(
                    sum(
                        row["calls"]
                        for row in calls
                        if row["stage"] == stage and row["boundary"] == "history_heads"
                    ),
                    0,
                )
        self.assertEqual(prepared.binding, self.roles.binding)
        self.assertEqual(self.h.store.list_jobs(), self.before_jobs)
        self.assertEqual(self.h.requests(), [])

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

    def test_changed_computer_history_refuses_context_publication(self):
        history = self.roles.computer._storage_history
        foreign = str(uuid4())
        changed = replace(
            history, history_id=foreign, identity=replace(history.identity, history_id=foreign)
        )
        before = self.h.events.list_events()
        with (
            patch.object(self.roles.computer, "_storage_history", changed),
            self.assertRaises(context.FunctionToolTurnContextUnavailable),
        ):
            self.prepare()
        self.assertEqual(self.h.events.list_events(), before)
        self.assertEqual(self.h.requests(), [])
        self.assertFalse((self.h.home / "agent-session-workspaces").exists())

    def test_missing_context_grant_retains_known_pre_run_failure_without_effects(self):
        requirement = next(
            item
            for item in self.authority.inspect().requirements
            if item.role == "conversation_context"
        )
        self.authority.revoke(
            requirement_id=requirement.requirement_id,
            expected_preset_revision=self.roles.profile.record.revision,
            expected_grant_revision=requirement.grant_revision,
            idempotency_key=str(uuid4()),
            command_origin="local.http",
        )
        before_events = self.h.events.list_events()
        with self.assertRaises(context.FunctionToolTurnContextPermissionRequired):
            self.prepare()
        self.assertEqual(self.h.events.list_events(), before_events)
        terminal = fail_unpublished_function_tool_turn(
            self.f.sessions, self.turn, unknown=False, context_permission_required=True
        )
        self.assertEqual(terminal.reason_code, "function_tool_context_permission_required")
        self.assertEqual(terminal.state.value, "failed")
        self.assertIsNone(terminal.run_id)
        self.assertEqual(self.h.store.list_jobs(), self.before_jobs)
        self.assertEqual(self.h.requests(), [])
        self.assertFalse(self.h.computer_calls.exists())

    def test_permission_detail_never_overrides_unknown_outcome(self):
        terminal = fail_unpublished_function_tool_turn(
            self.f.sessions, self.turn, unknown=True, context_permission_required=True
        )
        self.assertEqual(terminal.reason_code, "function_tool_turn_outcome_unknown")
        self.assertEqual(terminal.state.value, "outcome_unknown")
        self.assertNotIn("did not start", terminal.reason)

    def test_storage_detail_never_overrides_unknown_or_existing_run(self):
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
                    self.f.sessions, self.turn, unknown=unknown, context_storage_busy=True
                )
            self.assertTrue(fail.call_args.kwargs["outcome_unknown"])
            self.assertEqual(
                fail.call_args.kwargs["reason_code"], "function_tool_turn_outcome_unknown"
            )
            self.assertNotIn("storage was busy", fail.call_args.kwargs["reason"])

    def test_initial_storage_check_detail_never_overrides_unknown_or_existing_run(self):
        self.assert_guarded_initial_storage_detail(initial_storage_check_failed=True)

    def test_initial_storage_busy_never_overrides_unknown_or_existing_run(self):
        self.assert_guarded_initial_storage_detail(initial_storage_busy=True)

    def assert_guarded_initial_storage_detail(self, **detail):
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
            self.assertNotIn("No Agent Run", fail.call_args.kwargs["reason"])
            self.assertNotIn("Send it again", fail.call_args.kwargs["reason"])

    def test_context_writer_checks_the_full_profile_once_through_its_web_roles(self):
        append = SQLiteEventStore.append
        check_profile = PreparedFunctionToolProfile._current_in_storage
        check_roles = PreparedFunctionToolRunRoles.require_current
        pending, count, observed = False, 0, []

        def record(store, **values):
            nonlocal pending
            result = append(store, **values)
            if values["event_type"] == context.AGENT_SESSION_TURN_CONTEXT_SELECTED_EVENT_TYPE:
                pending = True
            return result

        @contextmanager
        def profile_current(profile, session, **kwargs):
            nonlocal count
            if pending:
                self.assertIsNotNone(kwargs.get("scope"))
                session.require_participants(kwargs["scope"])
                count += 1
            with check_profile(profile, session, **kwargs):
                yield

        def roles_current(roles, **kwargs):
            nonlocal pending
            result = check_roles(roles, **kwargs)
            if pending:
                observed.append(count)
                pending = False
            return result

        with (
            patch.object(SQLiteEventStore, "append", record),
            patch.object(PreparedFunctionToolProfile, "_current_in_storage", profile_current),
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
        append = SQLiteEventStore.append
        before = self.h.events.list_events()
        reached = []

        def retire_presenter(store, **values):
            result = append(store, **values)
            if values["event_type"] == context.AGENT_SESSION_TURN_CONTEXT_SELECTED_EVENT_TYPE:
                reached.append(True)
                self.registry.close()
            return result

        with (
            patch.object(SQLiteEventStore, "append", retire_presenter),
            self.assertRaises(context.FunctionToolTurnContextUnavailable),
        ):
            self.prepare()
        self.assertEqual(reached, [True])
        self.assertEqual(self.h.events.list_events(), before)
        self.assertEqual(self.h.store.list_jobs(), self.before_jobs)
        self.assertEqual(self.h.requests(), [])
        self.assertFalse(self.h.computer_calls.exists())
        self.assertFalse((self.h.home / "agent-session-workspaces").exists())


class FunctionToolWebPermissionFailureTests(unittest.TestCase):
    def test_hosted_initial_writer_busy_after_acceptance_leaves_no_run_or_effect(self):
        host = fixture.FunctionToolHostedWebTurnTests()
        self.addCleanup(host.doCleanups)
        host.setUp()
        with patch.object(
            initial_owner,
            "prepare_durable_sequential_run_challenge",
            side_effect=initial_owner.SequentialRunInitialChallengeStorageBusy,
        ) as persist:
            submitted = host.hosted.submit(**host.surface)
            current = host.hosted.wait_for_initial(wait_ms=30_000, **host.surface)
            while current.state == "preparing":
                current = host.hosted.wait_for_initial(
                    after_revision=current.revision, wait_ms=30_000, **host.surface
                )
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

    def test_hosted_owner_retains_initial_storage_check_failure_in_canonical_turn(self):
        host = fixture.FunctionToolHostedWebTurnTests()
        self.addCleanup(host.doCleanups)
        host.setUp(explicit_initial=False)
        result = initial_owner.FunctionToolInitialStartResult(
            initial_owner.SequentialRunInitialChallengeState.UNAVAILABLE,
            failure_code="initial_storage_check_failed",
        )
        with patch.object(
            initial_owner.FunctionToolInitialRunOwner,
            "consume_web_without_effect_delegation",
            return_value=result,
        ) as consume:
            submitted = host.hosted.submit(**host.surface)
            current = host.hosted.wait_for_initial(wait_ms=30_000, **host.surface)
            while current.state == "preparing":
                current = host.hosted.wait_for_initial(
                    after_revision=current.revision, wait_ms=30_000, **host.surface
                )
        consume.assert_called_once()
        turn = host.f.sessions.get_session(session_id=host.f.session_id).turns[-1]
        self.assertEqual(turn.turn_id, submitted.turn.turn_id)
        self.assertEqual(turn.reason_code, "function_tool_initial_storage_check_failed")
        self.assertEqual(turn.state, "failed")
        self.assertIsNone(turn.run_id)
        self.assertIn("internal startup storage check failed", turn.reason)
        self.assertNotIn("permission", turn.reason)
        self.assertEqual(host.h.requests(), [])
        self.assertEqual(host.h.store.list_jobs(), host.before_jobs)
        self.assertFalse(host.h.computer_calls.exists())

    def test_hosted_owner_retains_storage_contention_after_acceptance(self):
        host = fixture.FunctionToolHostedWebTurnTests()
        self.addCleanup(host.doCleanups)
        host.setUp()
        with patch.object(
            web,
            "prepare_function_tool_web_turn",
            side_effect=context.FunctionToolTurnContextStorageBusy(),
        ):
            submitted = host.hosted.submit(**host.surface)
            current = host.hosted.wait_for_initial(wait_ms=30_000, **host.surface)
            while current.state == "preparing":
                current = host.hosted.wait_for_initial(
                    after_revision=current.revision, wait_ms=30_000, **host.surface
                )
        turn = host.f.sessions.get_session(session_id=host.f.session_id).turns[-1]
        self.assertEqual(turn.turn_id, submitted.turn.turn_id)
        self.assertEqual(turn.reason_code, "function_tool_context_storage_busy")
        self.assertEqual(turn.state, "failed")
        self.assertIsNone(turn.run_id)
        self.assertIn("local storage was busy", turn.reason)
        self.assertNotIn("permission", turn.reason)
        self.assertEqual(host.h.requests(), [])
        self.assertEqual(host.h.store.list_jobs(), host.before_jobs)
        self.assertFalse(host.h.computer_calls.exists())

    def test_hosted_owner_retains_permission_failure_after_acceptance(self):
        host = fixture.FunctionToolHostedWebTurnTests()
        self.addCleanup(host.doCleanups)
        host.setUp()
        with patch.object(
            web,
            "prepare_function_tool_web_turn",
            side_effect=context.FunctionToolTurnContextPermissionRequired(),
        ):
            submitted = host.hosted.submit(**host.surface)
            current = host.hosted.wait_for_initial(wait_ms=30_000, **host.surface)
            while current.state == "preparing":
                current = host.hosted.wait_for_initial(
                    after_revision=current.revision, wait_ms=30_000, **host.surface
                )
        self.assertEqual(current.state, "unavailable")
        turn = host.f.sessions.get_session(session_id=host.f.session_id).turns[-1]
        self.assertEqual(turn.turn_id, submitted.turn.turn_id)
        self.assertEqual(turn.reason_code, "function_tool_context_permission_required")
        self.assertEqual(turn.state, "failed")
        self.assertIsNone(turn.run_id)
        self.assertEqual(host.h.requests(), [])
        self.assertEqual(host.h.store.list_jobs(), host.before_jobs)
        self.assertFalse(host.h.computer_calls.exists())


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

    def test_exact_host_writer_timeout_survives_wrapper_without_exception_prose(self):
        timeout = TransactionAdmissionBusy("private database path")
        timeout.__context__ = TransactionError("native lock refusal")
        wrapper = RuntimeError("private context")
        wrapper.__context__ = timeout
        for error in (timeout, wrapper):
            with self.subTest(wrapped=error is wrapper):
                classified = self.classify(error)
                self.assertIs(type(classified), context.FunctionToolTurnContextStorageBusy)
                self.assertNotIn("private", str(classified))

    def test_unknown_transaction_wins_over_writer_timeout_inside_wrapper(self):
        unknown = TransactionOutcomeUnknownError("private rollback")
        unknown.__cause__ = TransactionAdmissionBusy("private queue")
        wrapper = RuntimeError("private context")
        wrapper.__context__ = unknown
        self.assertIs(type(self.classify(wrapper)), context.FunctionToolTurnContextOutcomeUnknown)

        rejected = TransactionError("writer could not prove a refusal")
        rejected.__cause__ = unknown
        self.assertIs(type(self.classify(rejected)), context.FunctionToolTurnContextOutcomeUnknown)

    def test_committed_cleanup_failure_cannot_be_reported_as_safe_to_retry(self):
        cleanup = TransactionCommittedCleanupError("private cleanup detail")
        wrapper = RuntimeError("private context")
        wrapper.__context__ = cleanup
        for error in (cleanup, wrapper):
            with self.subTest(wrapped=error is wrapper):
                classified = self.classify(error)
                self.assertIs(type(classified), context.FunctionToolTurnContextOutcomeUnknown)
                self.assertNotIn("private", str(classified))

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
