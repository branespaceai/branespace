"""Accepted Web turns can initialize without delegating later tool effects."""

from __future__ import annotations

import unittest
from contextlib import ExitStack
from threading import Event, get_ident
from unittest.mock import patch
from uuid import uuid4

from branespace.app.services.agents.runs.function_tools.preparation import owner as owner_module
from branespace.app.services.agents.sessions.runtime import function_tool_web as web_module
from branespace.app.services.computer_executions.custody import live_challenge_owners
from tests.integration.agents.function_tool_preparation.submissions import (
    test_web_controls as http_fixture,
)


class FunctionToolConcurrentInitialAdmissionTests(unittest.TestCase):
    def test_initial_window_releases_on_cancellation_error_and_before_human_wait(self):
        fixture = http_fixture.FunctionToolWebHttpWorkerTests()
        fixture.addCleanup = self.enterContext(ExitStack()).callback
        fixture.setUp()
        for mode in ("cancellation", "error", "human_wait"):
            with self.subTest(mode=mode):
                self._exercise_initial_exit(fixture, mode)
        self.assertEqual(fixture.h.requests(), [])
        self.assertFalse(fixture.h.computer_calls.exists())

    def _exercise_initial_exit(self, fixture, mode):
        session_id = fixture.f.f.sessions.create_session(
            command_origin="local.cli",
            authority_scope=fixture.surface["authority_scope"],
            idempotency_key=str(uuid4()),
        ).session.session_id
        owners, gates, waits, observations = [], [], [], []
        closed = Event()
        close_owner = owner_module.FunctionToolInitialRunOwner.close

        def close(owner):
            close_owner(owner)
            closed.set()

        def eligibility(owner):
            owners.append(owner)
            observed = owner._prepared.conversation_source.context_owner.prompt_observations
            observations.append(observed)
            key = owner._key
            gate = live_challenge_owners._transition_gate(
                (key["app_home"], key["authority_scope"], key["physical_resource_lock_id"])
            )
            gates.append(gate)
            self.assertTrue(gate.is_owned_by_current_thread())
            if mode == "error":
                raise RuntimeError("fixture_initial_preparation_failed")
            if mode == "human_wait":
                with (
                    observed.provider.phase_session(
                        readonly=True, expected_history=observed.history
                    ) as current,
                    current.admitted_read() as (session, _),
                ):
                    observed.read_in_session(
                        session,
                        "fixture-first-initial-wait",
                        session.connections.list_records,
                        dependency="catalog",
                    )
                self.assertIn("fixture-first-initial-wait", observed._prompt_answers)
                return False
            turn = owner.prepare_result.plan.payload["request"]["metadata"][
                "branespace.conversation_turn.v1"
            ]
            fixture.f.f.sessions.cancel_turn(
                session_id=turn["conversation_id"],
                turn_id=turn["turn_id"],
                command_origin="local.http",
                authority_scope=fixture.surface["authority_scope"],
                idempotency_key=str(uuid4()),
            )
            return True

        def await_initial(host, owner, service, claimed):
            self.assertFalse(gates[0].is_owned_by_current_thread())
            observed = owner._prepared.conversation_source.context_owner.prompt_observations
            self.assertIs(observed, observations[0])
            self.assertEqual(observed._prompt_answers, {})
            observed.require_open()
            waits.append(True)
            raise RuntimeError("fixture_stop_before_human_wait")

        with (
            patch.object(
                owner_module.FunctionToolInitialRunOwner,
                "can_consume_web_without_effect_delegation",
                eligibility,
            ),
            patch.object(web_module.FunctionToolWebTurn, "_await_initial", await_initial),
            patch.object(web_module, "execute_function_tool_web_turn") as execute,
            patch.object(owner_module.FunctionToolInitialRunOwner, "close", close),
        ):
            turn = fixture.submit(session_id=session_id, idempotency_key=str(uuid4())).turn
            current = fixture.initial(turn)
            while current["state"] in {"preparing", "prepared", "running"}:
                current = fixture.initial(turn, current["revision"])
            self.assertTrue(closed.wait(5))
            execute.assert_not_called()
        self.assertEqual(len(owners), 1)
        self.assertIsNone(owners[0]._prepared)
        self.assertTrue(observations[0]._closed)
        self.assertEqual(waits, [True] if mode == "human_wait" else [])
        self.assertTrue(gates[0]._lock.acquire(blocking=False))
        gates[0]._lock.release()
        durable = fixture.f.f.sessions.get_turn(session_id=turn.session_id, turn_id=turn.turn_id)
        self.assertIsNone(durable.run_id)
        if mode == "cancellation":
            self.assertEqual(durable.state, "cancelled")

    def test_simultaneous_sends_consume_each_initial_challenge_before_releasing_its_tuple(self):
        fixture = http_fixture.FunctionToolWebHttpWorkerTests()
        fixture.addCleanup = self.enterContext(ExitStack()).callback
        fixture.setUp()
        second = fixture.f.f.sessions.create_session(
            command_origin="local.cli",
            authority_scope=fixture.surface["authority_scope"],
            idempotency_key=str(uuid4()),
        ).session.session_id
        approved, continue_first = Event(), Event()
        second_thread, blocked, started = [], [], []
        consume = owner_module.FunctionToolInitialRunOwner._consume_decision
        prepare_turn = web_module.prepare_function_tool_web_turn
        prepare_owner = web_module.prepare_function_tool_web_initial_run
        gate_type = live_challenge_owners._LiveComputerChallengeTransitionGate
        enter_gate = gate_type.__enter__

        def observe_preparation(**values):
            result = prepare_turn(**values)
            if values["claimed"].conversation_id == second:
                second_thread.append(get_ident())
            return result

        def pause_first_approved(owner, receipt, **values):
            if not approved.is_set():
                approved.set()
                if not continue_first.wait(15):
                    raise AssertionError("second Send did not reach initial preparation")
            return consume(owner, receipt, **values)

        def observe_gate(gate):
            if second_thread == [get_ident()] and not blocked:
                # Force the collision while the first challenge is APPROVED.
                # A free gate admits the old, refusing second preparation; a
                # retained gate lets the first consume before the second enters.
                acquired = gate._lock.acquire(blocking=False)
                blocked.append(not acquired)
                if acquired:
                    return None
                continue_first.set()
            return enter_gate(gate)

        def observe_owner(prepared):
            try:
                return prepare_owner(prepared)
            finally:
                if second_thread == [get_ident()] and blocked == [False]:
                    continue_first.set()

        def stop_before_effects(custody, **values):
            prepared = custody._prepared
            gate = live_challenge_owners._transition_gate(
                (
                    prepared.profile.home,
                    prepared.prepare_result.plan.payload["authority_scope"],
                    prepared.computer.physical_resource_lock_id,
                )
            )
            self.assertFalse(gate.is_owned_by_current_thread())
            started.append(custody._turn.turn_id)
            raise RuntimeError("fixture_stop_after_initialization")

        with (
            patch.object(web_module, "prepare_function_tool_web_turn", observe_preparation),
            patch.object(web_module, "prepare_function_tool_web_initial_run", observe_owner),
            patch.object(web_module, "execute_function_tool_web_turn", stop_before_effects),
            patch.object(
                owner_module.FunctionToolInitialRunOwner, "_consume_decision", pause_first_approved
            ),
            patch.object(gate_type, "__enter__", observe_gate),
        ):
            first_turn = fixture.submit().turn
            self.assertTrue(approved.wait(15))
            try:
                second_turn = fixture.submit(session_id=second, idempotency_key=str(uuid4())).turn
                for turn in (second_turn, first_turn):
                    current = fixture.initial(turn)
                    while current["state"] in {"preparing", "running"}:
                        current = fixture.initial(turn, current["revision"])
            finally:
                continue_first.set()
        self.assertEqual(blocked, [True])
        self.assertCountEqual(started, [first_turn.turn_id, second_turn.turn_id])
        for turn in (first_turn, second_turn):
            durable = fixture.f.f.sessions.get_turn(
                session_id=turn.session_id, turn_id=turn.turn_id
            )
            self.assertIsNotNone(durable.run_id)
        self.assertEqual(fixture.h.requests(), [])
        self.assertFalse(fixture.h.computer_calls.exists())
