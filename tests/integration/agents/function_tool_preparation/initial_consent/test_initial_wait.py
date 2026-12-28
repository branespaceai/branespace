"""Idle initial approval waits check lifetime; signed decisions still join full authority."""

from __future__ import annotations

import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack
from dataclasses import replace
from datetime import datetime, timedelta
from unittest.mock import patch
from uuid import uuid4

from branespace.app.services.agents.runs.function_tools.preparation import (
    initial as initial_preparation,
)
from branespace.app.services.agents.runs.sequential.http.owner import (
    initial_challenge as web_decision,
)
from branespace.app.services.agents.sequential_presets.function_tool_authority import (
    FunctionToolProfileAuthority,
)
from branespace.app.services.agents.sessions.runtime import function_tool_execution as execution
from branespace.app.services.agents.sessions.runtime import function_tool_web as web
from branespace.app.services.agents.tools.preparation import profile as profiles
from branespace.app.services.computer_executions.custody.gates import (
    ComputerExecutionProcessGates,
)
from branespace.app.services.governance.connections.catalog import bindings as remote
from branespace.kernel.domain.agents.sequential.admission.sequential_run_challenges import (
    SequentialRunSupervisedChallengeState,
)
from tests.integration.agents.function_tool_preparation.initial_consent import test_owner as fixture
from tests.support.extensions.mcp_gateway import fault_server, reply, tool


class FunctionToolInitialWaitTests(unittest.TestCase):
    def prepared(self):
        current = fixture.FunctionToolWebInitialOwnerTests()
        current.addCleanup = self.enterContext(ExitStack()).callback
        current.setUp()
        gates = ComputerExecutionProcessGates()
        self.addCleanup(gates.finish_shutdown, timeout_seconds=1)
        self.addCleanup(gates.begin_shutdown)
        selectors = current.f.f.role_selectors()
        selectors.pop("predicate_count")
        hosted = web.FunctionToolWebTurn(
            **selectors,
            computer_process_gates=gates,
            presenter_registry=current.registry,
            authority_scope=current.session.authority_scope,
            shell_origin=current.session.shell_origin,
            presenter_session_id=current.session.presenter_session_id,
            session_id=current.f.session_id,
            text_blocks=("Disposable idle approval test",),
            idempotency_key=str(uuid4()),
        )
        self.addCleanup(hosted.close)
        return current, hosted

    def assert_no_run_or_effect(self, current, jobs):
        self.assertEqual(current.h.store.list_jobs(), jobs)
        self.assertEqual(current.h.requests(), [])
        self.assertFalse(current.h.computer_calls.exists())

    def test_failed_observation_cannot_spin_after_the_initial_deadline(self):
        from branespace.app.services.agents.sessions.runtime import function_tool_wait
        from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable

        current, hosted = self.prepared()
        expires = datetime.fromisoformat(
            current.prepared.prepare_result.plan.payload["challenge_expires_at"]
        )
        with (
            patch.object(
                function_tool_wait,
                "_settle_cancellation",
                side_effect=CoreStorageUnavailable("fixture unavailable"),
            ),
            patch.object(web, "datetime", wraps=datetime) as clock,
            patch.object(hosted._condition, "wait") as wait,
        ):
            clock.now.return_value = expires
            with self.assertRaises(web._FunctionToolInitialApprovalExpired):
                hosted._await_initial(current.owner, current.f.sessions, current.turn)
        wait.assert_not_called()

    def test_idle_wakeups_skip_full_rebind_and_each_fixed_clock_stops_the_wait(self):
        current, hosted = self.prepared()
        owner, prepared = current.owner, current.prepared
        jobs, events = current.h.store.list_jobs(), current.h.events.list_events()
        plan = prepared.prepare_result.plan.payload
        issued = datetime.fromisoformat(plan["issued_at"])
        expires = datetime.fromisoformat(plan["challenge_expires_at"])
        retained = prepared.profile.remote_tools[0]
        observation = retained._binding_observation()
        deadlines = (retained._cutoff_ns, retained._expires_at_epoch_ms)
        with (
            patch("socket.getaddrinfo", side_effect=AssertionError("Idle wait performed DNS")),
            patch.object(
                initial_preparation.PreparedFunctionToolInitialConsent,
                "require_current",
                side_effect=AssertionError("Idle wait performed full consent revalidation"),
            ) as full,
            patch.object(
                profiles, "_prepare", side_effect=AssertionError("Idle wait rebound Profile")
            ) as bind,
            patch.object(
                retained._catalog,
                "_saved_binding_observation_at",
                side_effect=AssertionError("Idle wait reread catalog authority"),
            ) as catalog_read,
        ):
            for instant in (issued - timedelta(microseconds=1), expires):
                with (
                    self.subTest(clock="challenge", instant=instant),
                    patch.object(web, "datetime", wraps=datetime) as clock,
                    patch.object(hosted._condition, "wait") as wait,
                ):
                    clock.now.return_value = instant
                    with self.assertRaises(web.FunctionToolWebTurnUnavailable) as raised:
                        hosted._await_initial(owner, current.f.sessions, current.turn)
                    self.assertEqual(
                        isinstance(raised.exception, web._FunctionToolInitialApprovalExpired),
                        instant == expires,
                    )
                    wait.assert_not_called()
            for clock, cutoff in (
                ("monotonic_ns", retained._cutoff_ns),
                ("time_ns", retained._expires_at_epoch_ms * 1_000_000),
            ):
                with (
                    self.subTest(clock=clock),
                    patch.object(remote.time, clock, return_value=cutoff),
                    patch.object(hosted._condition, "wait") as wait,
                ):
                    with self.assertRaises(web._FunctionToolInitialApprovalExpired):
                        hosted._await_initial(owner, current.f.sessions, current.turn)
                    with self.assertRaises(remote.RemoteFunctionToolPreparationExpired):
                        retained._require_binding_observation_current(observation)
                    wait.assert_not_called()
            with ThreadPoolExecutor(max_workers=1) as executor, self.assertRaises(RuntimeError):
                executor.submit(hosted._require_initial_wait_current, owner).result(timeout=5)
            wakeups = []

            def wake(*, timeout):
                wakeups.append(timeout)
                if len(wakeups) == 3:
                    hosted._stop.set()
                hosted._wake.signal("cancellation" if len(wakeups) == 3 else "publication")

            with (
                patch.object(hosted._condition, "wait", side_effect=wake),
                self.assertRaises(web.FunctionToolWebTurnUnavailable),
            ):
                hosted._await_initial(owner, current.f.sessions, current.turn)
            self.assertEqual(len(wakeups), 3)
            self.assertTrue(all(1 < deadline <= 300 for deadline in wakeups))
            full.assert_not_called()
            bind.assert_not_called()
            catalog_read.assert_not_called()
        self.assertEqual((retained._cutoff_ns, retained._expires_at_epoch_ms), deadlines)
        self.assertEqual(current.read(), current.initial)
        self.assertEqual(current.h.events.list_events(), events)
        self.assert_no_run_or_effect(current, jobs)

    def test_expiry_reason_requires_no_decision_and_preserves_unknown_or_existing_runs(self):
        current, hosted = self.prepared()
        jobs = current.h.store.list_jobs()
        hosted._publish("prepared", prepare_result=current.prepared.prepare_result)
        for attribute, value in (
            ("_decisions", {"received": object()}),
            ("_deciding", True),
            ("_custody", object()),
        ):
            with (
                self.subTest(attribute=attribute),
                patch.object(hosted, attribute, value),
                patch.object(web, "fail_unpublished_function_tool_turn") as fail,
            ):
                hosted._fail_unpublished_turn(
                    current.f.sessions,
                    current.turn,
                    unknown=False,
                    initial_approval_expired=True,
                    catalog_deadline=True,
                )
                self.assertFalse(fail.call_args.kwargs["initial_approval_expired"])
                self.assertIsNone(fail.call_args.kwargs["initial_tool_failure"])

        for unknown, bound_run in ((True, False), (False, True)):
            retained = (
                replace(
                    current.turn,
                    agent_run_invocation_id=str(uuid4()),
                    job_id=str(uuid4()),
                    run_id=str(uuid4()),
                )
                if bound_run
                else current.turn
            )
            with (
                self.subTest(unknown=unknown, bound_run=bound_run),
                patch.object(execution, "require_function_tool_turn", return_value=retained),
                patch.object(execution, "_inspect_bound_run", return_value=None),
                patch.object(current.f.sessions, "fail_turn") as fail,
            ):
                hosted._fail_unpublished_turn(
                    current.f.sessions,
                    current.turn,
                    unknown=unknown,
                    initial_approval_expired=True,
                )
                self.assertTrue(fail.call_args.kwargs["outcome_unknown"])
                self.assertEqual(
                    fail.call_args.kwargs["reason_code"], "function_tool_turn_outcome_unknown"
                )
                self.assertNotIn("Send your message again", fail.call_args.kwargs["reason"])

        # A late HTTP decision must already be refused when the canonical
        # failure begins, rather than enqueueing behind the finished owner.
        hosted._publish("prepared", prepare_result=current.prepared.prepare_result)
        inputs = current.inputs()

        def fail_after_late_decision(*args, **kwargs):
            with self.assertRaises(web.FunctionToolWebTurnUnavailable):
                hosted.decide_initial(
                    **inputs,
                    **hosted._surface,
                    idempotency_key=str(uuid4()),
                    wait_ms=0,
                )
            self.assertEqual(hosted._decisions, {})
            self.assertIsNone(hosted._pending)
            return execution.fail_unpublished_function_tool_turn(*args, **kwargs)

        with patch.object(web, "fail_unpublished_function_tool_turn", fail_after_late_decision):
            terminal = hosted._fail_unpublished_turn(
                current.f.sessions,
                current.turn,
                unknown=False,
                initial_approval_expired=True,
            )
        self.assertEqual(terminal.state.value, "failed")
        self.assertEqual(terminal.reason_code, "function_tool_initial_approval_expired")
        self.assertIn("before the Run started", terminal.reason)
        self.assertIsNone(terminal.run_id)
        self.assertEqual(
            current.f.sessions.get_session(session_id=current.f.session_id).turns[-1].reason_code,
            "function_tool_initial_approval_expired",
        )
        self.assert_no_run_or_effect(current, jobs)

    def test_closed_catalog_authority_presenter_and_runtime_stop_without_a_run(self):
        for close_authority in (False, True):
            with self.subTest(close_authority=close_authority):
                current, hosted = self.prepared()
                jobs = current.h.store.list_jobs()
                retained = current.prepared.profile.remote_tools[0]
                hosted._require_initial_wait_current(current.owner)
                if close_authority:
                    retained._catalog._authority.close()
                else:
                    retained._catalog.close()
                with self.assertRaises(remote.RemoteFunctionToolUnavailable) as raised:
                    hosted._require_initial_wait_current(current.owner)
                self.assertNotIsInstance(
                    raised.exception, remote.RemoteFunctionToolPreparationExpired
                )
                current.registry.close()
                with self.assertRaises(web.FunctionToolWebTurnUnavailable):
                    hosted._require_initial_wait_current(current.owner)
                current.owner._runtime_scope.revoke()
                with patch.object(hosted, "_require_surface") as surface:
                    with self.assertRaises(RuntimeError):
                        hosted._require_initial_wait_current(current.owner)
                    surface.assert_not_called()
                self.assertEqual(current.read(), current.initial)
                self.assert_no_run_or_effect(current, jobs)

    def test_definition_or_leaf_grant_drift_after_idle_is_rejected_before_run_creation(self):
        for drift in ("definition", "grant"):
            with self.subTest(drift=drift):
                current, hosted = self.prepared()
                hosted._require_initial_wait_current(current.owner)
                inputs = current.inputs()
                if drift == "definition":
                    source = current.f.f
                    with fault_server(
                        source.http,
                        lambda body, _: reply(body, {"tools": [tool("changed")]}),
                    ) as calls:
                        result = source.catalog.discover(**source.command)
                    self.assertEqual(result.status, "observed")
                    self.assertEqual(len(calls), 1)
                else:
                    grants = FunctionToolProfileAuthority(
                        profile=current.roles.profile, computer=current.roles.computer
                    )
                    self.addCleanup(grants.close)
                    inspection = grants.inspect()
                    leaf = next(
                        item for item in inspection.requirements if item.role == "leaf_effect"
                    )
                    grants.revoke(
                        requirement_id=leaf.requirement_id,
                        expected_preset_revision=inspection.preset_revision,
                        expected_grant_revision=leaf.grant_revision,
                        idempotency_key=str(uuid4()),
                        command_origin="local.http",
                    )
                jobs = current.h.store.list_jobs()
                # Idle liveness grants no approval; the real decision still checks drift.
                hosted._require_initial_wait_current(current.owner)
                with (
                    patch(
                        "socket.getaddrinfo", side_effect=AssertionError("Approval performed DNS")
                    ),
                    patch.object(
                        web_decision,
                        "apply_verified_web_sequential_run_challenge_decision_with_receipt",
                        wraps=web_decision.apply_verified_web_sequential_run_challenge_decision_with_receipt,
                    ) as decision,
                ):
                    result = current.owner.decide_web_and_consume(**inputs)
                self.assertEqual(result.state.value, "unavailable")
                self.assertIsNone(result.custody)
                self.assertIsNone(current.owner._prepared)
                if drift == "definition":
                    decision.assert_not_called()
                    self.assertIs(
                        current.read().state, SequentialRunSupervisedChallengeState.PREPARED
                    )
                else:
                    decision.assert_called_once()
                    self.assertIs(
                        current.read().state, SequentialRunSupervisedChallengeState.APPROVED
                    )
                self.assert_no_run_or_effect(current, jobs)
