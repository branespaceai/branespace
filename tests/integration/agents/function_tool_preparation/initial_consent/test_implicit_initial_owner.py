"""Accepted Web turns can initialize without delegating later tool effects."""

from __future__ import annotations

import unittest
from dataclasses import asdict
from threading import Event, get_ident
from unittest.mock import patch
from uuid import uuid4

from branespace.app.services.agents.runs.function_tools.preparation import owner as owner_module
from branespace.app.services.agents.runs.function_tools.preparation.owner import (
    FunctionToolInitialOwnerUnavailable,
    prepare_function_tool_web_initial_run,
)
from branespace.app.services.agents.runs.sequential.preparation.initial import (
    persistence as initial_challenge_persistence,
)
from branespace.app.services.agents.sequential_presets.function_tool_authority import (
    FunctionToolProfileAuthority,
)
from branespace.app.services.agents.sessions.context.function_tool_context import (
    prepare_function_tool_web_turn,
)
from branespace.app.services.agents.sessions.runtime import function_tool_web as web_module
from branespace.app.services.computer_executions.custody import live_challenge_owners
from branespace.data_layer.sqlite.governance.permissions.scoped_store import (
    SQLiteScopedPermissionGrantStore,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_run_challenges import (
    SequentialRunSupervisedChallengeState,
)
from branespace.kernel.services.composition_presets.sequential_agent_run import (
    SequentialAgentRunCompositionPresetRevisionConflict,
)
from tests.integration.agents.function_tool_preparation.initial_consent import (
    test_owner as initial_fixture,
)
from tests.integration.agents.function_tool_preparation.profiles import (
    test_preparation as profile_fixture,
)
from tests.integration.agents.function_tool_preparation.submissions import (
    test_submission as submission_fixture,
)
from tests.integration.agents.function_tool_preparation.submissions import (
    test_web_controls as http_fixture,
)
from tests.unit.agents.run_contracts import test_function_tool_initial_challenges as consent_fixture

_IMPLICIT_CAS = "apply_implicit_per_operation_sequential_run_challenge_approval_with_receipt"
_INITIALIZE = "_consume_approved_challenge_and_initialize_sequential_agent_session"


class FunctionToolImplicitWebInitialOwnerTests(unittest.TestCase):
    def fixture(self, *, per_operation=True):
        # Compose the existing fixture's real submission and proof helpers;
        # unittest must not inherit and rerun its separate signed-API tests.
        fixture = initial_fixture.FunctionToolWebInitialOwnerTests()
        self.addCleanup(fixture.doCleanups)
        fixture.f = submission_fixture.FunctionToolSubmissionTests()
        fixture.addCleanup(fixture.f.doCleanups)
        fixture.f.setUp()
        fixture.h = fixture.f.f.harness
        fixture.roles, fixture.registry = fixture.f.web_roles()
        fixture.session = fixture.f.web_session
        fixture.grants = FunctionToolProfileAuthority(
            profile=fixture.roles.profile, computer=fixture.roles.computer
        )
        fixture.addCleanup(fixture.grants.close)
        review = fixture.grants.inspect()
        fixture.grants.authorize_all(
            grant_requirements_snapshot_id=review.grant_requirements_snapshot_id,
            expected_preset_revision=review.preset_revision,
            idempotency_key=str(uuid4()),
            command_origin="local.http",
        )
        _, fixture.turn = fixture.f.submit_web(fixture.roles)
        _, request, _ = consent_fixture.payloads(fixture.turn.execution_profile)
        if per_operation:
            for predicate in request["computer_predicates"]:
                predicate["approval_requirement"] = "per_operation"
        fixture.prepared = prepare_function_tool_web_turn(
            roles=fixture.roles,
            claimed=fixture.turn,
            computer_predicates=request["computer_predicates"],
        )
        fixture.owner = prepare_function_tool_web_initial_run(fixture.prepared)
        fixture.addCleanup(fixture.owner.close)
        fixture.initial = fixture.read()
        self.assertIs(fixture.initial.state, SequentialRunSupervisedChallengeState.PREPARED)
        return fixture

    def assert_no_effects(self, fixture):
        self.assertEqual(fixture.h.requests(), [])
        self.assertFalse(fixture.h.computer_calls.exists())

    def assert_refused_before_initialization(self, fixture, *, state="unavailable"):
        before_jobs, before_events = fixture.h.store.list_jobs(), fixture.h.events.list_events()
        with patch.object(owner_module, _INITIALIZE) as initialize:
            result = fixture.owner.consume_web_without_effect_delegation()
            initialize.assert_not_called()
        self.assertEqual(result.state.value, state)
        self.assertIsNone(result.custody)
        self.assertIsNone(fixture.owner._prepared)
        self.assertEqual(fixture.h.store.list_jobs(), before_jobs)
        self.assertEqual(fixture.h.events.list_events(), before_events)
        self.assert_no_effects(fixture)

        return result

    def test_exact_accepted_web_turn_initializes_once_without_approving_any_operation(self):
        fixture = self.fixture()
        before = fixture.h.events.list_events()
        self.assertTrue(fixture.owner.can_consume_web_without_effect_delegation())
        self.assertEqual(fixture.h.events.list_events(), before)
        with (
            patch(initial_fixture._PRESENTER) as terminal,
            patch.object(owner_module, "_apply_verified_web_initial_challenge_decision") as signed,
            patch.object(
                fixture.owner,
                "_read_current",
                side_effect=AssertionError("challenge access must join its writer"),
            ),
        ):
            result = fixture.owner.consume_web_without_effect_delegation()
            terminal.assert_not_called()
            signed.assert_not_called()
        self.assertEqual(result.state.value, "initialized")
        self.addCleanup(result.custody.close)
        self.assertEqual(fixture.read(), result.challenge)
        self.assertIs(result.challenge.state, SequentialRunSupervisedChallengeState.CONSUMED)
        self.assertIsNone(result.custody._initial_proof_digest)
        self.assertEqual(result.custody._turn.turn_id, fixture.turn.turn_id)
        self.assertEqual(
            result.custody._turn.web_presenter_session_id, fixture.session.presenter_session_id
        )
        web = fixture.prepared.computer._web_presenter_context_for_operation_approval()
        self.assertIs(web.registry, fixture.registry)
        self.assertEqual(web.session.presenter_session_id, fixture.session.presenter_session_id)
        prepared, _, claim, plan = result.custody._claim_for_worker_launch()
        self.assertIs(prepared, fixture.prepared)
        self.assertEqual(claim.job.payload["initiator"]["command_origin"], "local.http")
        self.assertTrue(
            all(
                predicate["approval_requirement"] == "per_operation"
                for predicate in plan.payload["approved_predicates"]
            )
        )
        self.assertEqual(fixture.h.store.list_moves_for_run(claim.run.id), ())
        before = fixture.h.events.list_events()
        with self.assertRaises(FunctionToolInitialOwnerUnavailable):
            fixture.owner.consume_web_without_effect_delegation()
        self.assertEqual(fixture.h.events.list_events(), before)
        self.assert_no_effects(fixture)

    def test_owner_construction_defers_binding_read_to_authority_capture(self):
        from branespace.data_layer.common.transactions.connections import StorageVisitCounter

        constructor = owner_module.FunctionToolInitialRunOwner.__init__
        visits = []

        def construct(owner, **kwargs):
            counter = StorageVisitCounter()
            with counter.capture():
                constructor(owner, **kwargs)
            visits.append(counter.snapshot()["visits"])

        with patch.object(owner_module.FunctionToolInitialRunOwner, "__init__", construct):
            fixture = self.fixture()
        self.assertEqual(visits, [0])
        self.assert_no_effects(fixture)

    def test_presenter_revoked_after_construction_refuses_challenge_write(self):
        prepare = owner_module.FunctionToolInitialRunOwner._prepare

        def revoke_then_prepare(owner):
            context = owner._prepared.computer._web_presenter_context_for_operation_approval()
            context.registry.close()
            return prepare(owner)

        with (
            patch.object(owner_module.FunctionToolInitialRunOwner, "_prepare", revoke_then_prepare),
            patch.object(owner_module, "prepare_durable_sequential_run_challenge") as write,
            self.assertRaises(FunctionToolInitialOwnerUnavailable),
        ):
            self.fixture()
        write.assert_not_called()

    def test_every_exact_grant_is_rechecked_after_eligibility_without_promotion(self):
        for role in ("agent_use", "leaf_effect", "model_tools", "conversation_context"):
            with self.subTest(role=role):
                fixture = self.fixture()
                try:
                    self.assertTrue(fixture.owner.can_consume_web_without_effect_delegation())
                    review = fixture.grants.inspect()
                    requirement = next(item for item in review.requirements if item.role == role)
                    fixture.grants.revoke(
                        requirement_id=requirement.requirement_id,
                        expected_preset_revision=review.preset_revision,
                        expected_grant_revision=requirement.grant_revision,
                        idempotency_key=str(uuid4()),
                        command_origin="local.http",
                    )
                    store = SQLiteScopedPermissionGrantStore(fixture.h.connection)
                    before = store.get_current_with_event_revision(**asdict(requirement.grant))
                    self.assertIsNotNone(before)
                    self.assertEqual(before[0].status.value, "revoked")
                    self.assert_refused_before_initialization(fixture)
                    self.assertEqual(fixture.read(), fixture.initial)
                    self.assertEqual(
                        store.get_current_with_event_revision(**asdict(requirement.grant)), before
                    )
                finally:
                    fixture.doCleanups()

    def test_profile_or_presenter_changes_after_eligibility_cannot_approve_the_challenge(self):
        for change in ("profile", "presenter"):
            with self.subTest(change=change):
                fixture = self.fixture()
                try:
                    self.assertTrue(fixture.owner.can_consume_web_without_effect_delegation())
                    if change == "profile":
                        before = fixture.h.events.list_events()
                        with self.assertRaises(SequentialAgentRunCompositionPresetRevisionConflict):
                            profile_fixture.FunctionToolProfilePreparationTests.replace_profile(
                                self, fixture.h, display_name="Changed before implicit approval"
                            )
                        self.assertEqual(fixture.h.events.list_events(), before)
                        # The public writer fences an in-use revision. Invalidate
                        # its actual retained configuration lease to exercise the
                        # consuming fence without bypassing the durable writer.
                        fixture.roles.profile._configuration.lease.invalidate()
                        self.assert_refused_before_initialization(fixture)
                    else:
                        fixture.registry.close()
                        self.assert_refused_before_initialization(fixture)
                    self.assertEqual(fixture.read(), fixture.initial)
                finally:
                    fixture.doCleanups()

    def test_expiry_inside_the_implicit_transaction_creates_no_run(self):
        fixture = self.fixture()
        self.assertTrue(fixture.owner.can_consume_web_without_effect_delegation())
        with patch.object(
            initial_challenge_persistence,
            "_transaction_utc_timestamp",
            return_value=fixture.initial.payload["expires_at"],
        ):
            self.assert_refused_before_initialization(fixture, state="expired")
        self.assertIs(fixture.read().state, SequentialRunSupervisedChallengeState.EXPIRED)

    def test_lost_implicit_decision_acknowledgement_fences_consumption_and_retry(self):
        fixture = self.fixture()
        original = getattr(owner_module, _IMPLICIT_CAS)
        before_jobs = fixture.h.store.list_jobs()

        def lost(**kwargs):
            original(**kwargs)
            raise ValueError("fixture_lost_implicit_cas_acknowledgement")

        with (
            patch.object(owner_module, _IMPLICIT_CAS, side_effect=lost) as cas,
            patch.object(owner_module, _INITIALIZE) as initialize,
        ):
            result = fixture.owner.consume_web_without_effect_delegation()
            cas.assert_called_once()
            initialize.assert_not_called()
        self.assertEqual(result.state.value, "outcome_unknown")
        self.assertIsNone(result.custody)
        self.assertIsNone(fixture.owner._prepared)
        self.assertIs(fixture.read().state, SequentialRunSupervisedChallengeState.APPROVED)
        self.assertEqual(fixture.h.store.list_jobs(), before_jobs)
        before = fixture.h.events.list_events()
        with self.assertRaises(FunctionToolInitialOwnerUnavailable):
            fixture.owner.consume_web_without_effect_delegation()
        self.assertEqual(fixture.h.events.list_events(), before)
        self.assert_no_effects(fixture)

    def test_computer_delegation_still_requires_the_existing_signed_web_decision(self):
        fixture = self.fixture(per_operation=False)
        before = fixture.h.events.list_events()
        with (
            patch.object(owner_module, _IMPLICIT_CAS) as implicit,
            patch.object(owner_module, _INITIALIZE) as initialize,
        ):
            self.assertFalse(fixture.owner.can_consume_web_without_effect_delegation())
            with self.assertRaises(FunctionToolInitialOwnerUnavailable):
                fixture.owner.consume_web_without_effect_delegation()
            implicit.assert_not_called()
            initialize.assert_not_called()
        self.assertEqual(fixture.read(), fixture.initial)
        self.assertEqual(fixture.h.events.list_events(), before)
        result = fixture.owner.decide_web_and_consume(**fixture.inputs())
        self.assertEqual(result.state.value, "initialized")
        self.addCleanup(result.custody.close)
        self.assertIsNotNone(result.custody._initial_proof_digest)
        self.assertIs(result.challenge.state, SequentialRunSupervisedChallengeState.CONSUMED)
        self.assert_no_effects(fixture)


class FunctionToolConcurrentInitialAdmissionTests(unittest.TestCase):
    def test_rejected_initial_decision_clears_reacquired_facts_before_waiting_again(self):
        from concurrent.futures import Future
        from dataclasses import replace
        from threading import Condition
        from types import SimpleNamespace

        from branespace.app.services.agents.sessions.runtime import function_tool_wait

        fixture = initial_fixture.FunctionToolWebInitialOwnerTests()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        observed = fixture.roles._observations
        self.assertIs(
            fixture.prepared.conversation_source.context_owner.prompt_observations, observed
        )
        supplied = fixture.inputs()
        command = SimpleNamespace(
            packet=replace(supplied["challenge_packet"], challenge_id=str(uuid4())),
            decision=supplied["decision"],
            proof=supplied["presenter_proof"],
            reply=Future(),
        )
        host = SimpleNamespace(
            _stop=Event(),
            _condition=Condition(),
            _pending=command,
            _deciding=False,
            _require_initial_wait_current=lambda owner: owner._require_ready(),
        )
        decide, rejected, waits = fixture.owner.decide_web_and_consume, [], []

        def reject_and_read(**kwargs):
            try:
                return decide(**kwargs)
            except owner_module.FunctionToolInitialWebDecisionRejected:
                with (
                    observed.provider.phase_session(
                        readonly=True, expected_history=observed.history
                    ) as owner,
                    owner.admitted_read() as (session, _),
                ):
                    observed.read_in_session(
                        session,
                        "fixture-rejected-initial",
                        session.connections.list_records,
                        dependency="catalog",
                    )
                self.assertIn("fixture-rejected-initial", observed._prompt_answers)
                rejected.append(True)
                raise

        def wait(*args):
            self.assertEqual(rejected, [True])
            self.assertEqual(command.reply.result().state, "rejected")
            self.assertEqual(observed._prompt_answers, {})
            observed.require_open()
            waits.append(True)
            raise RuntimeError("fixture stopped at the next human wait")

        wake = SimpleNamespace(checkpoint=lambda: 0, wait=wait)
        with (
            patch.object(fixture.owner, "decide_web_and_consume", reject_and_read),
            patch.object(function_tool_wait, "_settle_cancellation", return_value=None),
            self.assertRaisesRegex(RuntimeError, "fixture stopped"),
        ):
            function_tool_wait._await(host, fixture.owner, fixture.f.sessions, fixture.turn, wake)
        self.assertEqual(waits, [True])
        self.assertEqual(fixture.read(), fixture.initial)
        self.assertFalse(observed._closed)

    def test_initial_window_releases_on_cancellation_error_and_before_human_wait(self):
        fixture = http_fixture.FunctionToolWebHttpWorkerTests()
        self.addCleanup(fixture.doCleanups)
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
        self.addCleanup(fixture.doCleanups)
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
