"""Atomic initial consumption binds a real turn before any worker or Move."""

from __future__ import annotations

import json
import sys
import unittest
from contextlib import closing
from unittest.mock import patch
from uuid import uuid4

from branespace.app.runtime.agent_worker import session as worker_session
from branespace.app.runtime.agent_worker.session import launch_agent_run_sequential_worker
from branespace.app.services.agents.runs.function_tools.execution.coordinator import (
    execute_function_tool_cli_launch,
)
from branespace.app.services.agents.runs.function_tools.execution.currentness import (
    FunctionToolRunCurrentness,
    FunctionToolSessionUnavailable,
)
from branespace.app.services.agents.runs.function_tools.execution.persistence import RunStorage
from branespace.app.services.agents.runs.function_tools.inspection.runs import (
    inspect_function_tool_run,
)
from branespace.app.services.agents.runs.function_tools.preparation.authority import (
    capture_function_tool_initial_authority,
)
from branespace.app.services.agents.runs.function_tools.preparation.initial import (
    FunctionToolInitialConsentUnavailable,
    prepare_function_tool_initial_consent,
)
from branespace.app.services.agents.runs.function_tools.preparation.owner import (
    prepare_function_tool_cli_initial_run,
)
from branespace.app.services.agents.runs.sequential.execution.currentness.computer import (
    _mint_sequential_computer_currentness_from_prepared_resource,
)
from branespace.app.services.agents.runs.sequential.preparation.initial.persistence import (
    read_durable_sequential_run_challenge,
)
from branespace.app.services.agents.sessions.lifecycle.commands import AgentSessionService
from branespace.app.services.agents.sessions.runtime import function_tool_run_binding as binding
from branespace.app.services.agents.tools.preparation.storage import runtime_storage_provider
from branespace.data_layer.sqlite.agents.conversation_turns.store import SQLiteAgentSessionTurnStore
from branespace.data_layer.sqlite.database.manager import connect_existing_database, database_path
from branespace.kernel.domain.agents.sequential.admission.sequential_run_challenges import (
    SequentialRunSupervisedChallengeState,
)
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.tools.agent.authority.initial_consent import (
    FUNCTION_TOOL_TURN_RUN_BOUND_EVENT_TYPE,
)
from tests.integration.agents.function_tool_preparation.initial_consent import (
    test_initial_authority as fixture,
)
from tests.support.substrate.home import sqlite_storage_provider
from tools.repository.repository_paths import REPOSITORY_ROOT


class FunctionToolTurnBindingTests(unittest.TestCase):
    def setUp(self):
        self.f = fixture.FunctionToolInitialAuthorityTests()
        self.addCleanup(self.f.doCleanups)
        self.f.setUp()
        self.f.owner.authorize(self.f.owner.grants.inspect())
        self.home = self.f.prepared.profile.home
        self.sessions = AgentSessionService(
            app_home=self.home,
            plugin_source_roots=(REPOSITORY_ROOT / "plugins",),
        )
        self.addCleanup(self.sessions.close)

    def events(self):
        return self.f.owner.harness.events.list_events()

    def inspect(self, challenge):
        return inspect_function_tool_run(
            storage_provider=sqlite_storage_provider(self.home),
            home=self.home,
            job_id=challenge.payload["job_id"],
        )

    def cancel(self):
        return self.sessions.cancel_turn(
            session_id=self.f.turn.conversation_id,
            turn_id=self.f.turn.turn_id,
            command_origin="local.cli",
            authority_scope=f"app_home:{self.home}",
            idempotency_key=str(uuid4()),
        )

    def consume(self):
        approved = self.f.approve()
        authority = capture_function_tool_initial_authority(self.f.prepared)
        return self.f.consume(approved, authority)

    def test_absent_or_foreign_turn_claims_refuse_read_only_authority_capture(self):
        before = self.events()
        original = self.f.prepared.prepare_result.plan.payload
        for key in ("turn_id", "conversation_id", "accepted_event_id", "claimed_generation_id"):
            with self.subTest(selector=key):
                request = json.loads(canonical_json_bytes(original["request"]))
                request["metadata"]["branespace.conversation_turn.v1"][key] = str(uuid4())
                prepared = prepare_function_tool_initial_consent(
                    profile=self.f.prepared.profile,
                    computer=self.f.prepared.computer,
                    request=request,
                    computer_cwd=original["computer_cwd"],
                    computer_predicates=original["computer_predicates"],
                )
                with self.assertRaises(FunctionToolInitialConsentUnavailable):
                    capture_function_tool_initial_authority(prepared)
                self.assertEqual(self.events(), before)

    def test_cancellation_after_capture_invalidates_approval_without_a_run(self):
        approved = self.f.approve()
        authority = capture_function_tool_initial_authority(self.f.prepared)
        self.assertEqual(self.cancel().turn.state, "cancellation_requested")
        before = self.events()
        result = self.f.consume(approved, authority)
        self.assertEqual(result.state, "invalidated")
        self.assertIsNone(result.custody)
        self.assertIs(
            result.invalidated_challenge.state, SequentialRunSupervisedChallengeState.INVALIDATED
        )
        self.assertEqual(self.events(), before)
        self.assertEqual(self.f.owner.harness.requests(), [])

    def test_binding_projection_failure_rolls_back_root_approval_and_event_together(self):
        approved = self.f.approve()
        authority = capture_function_tool_initial_authority(self.f.prepared)
        before = self.events()
        with patch.object(
            SQLiteAgentSessionTurnStore,
            "mark_function_tool_run_bound",
            side_effect=RuntimeError("fixture_write_failure"),
        ) as write:
            result = self.f.consume(approved, authority)
        write.assert_called_once()
        self.assertEqual(result.state, "unavailable")
        self.assertIsNone(result.custody)
        self.assertEqual(self.events(), before)
        self.assertEqual(
            read_durable_sequential_run_challenge(
                app_home=self.home, challenge_id=approved.challenge_id
            ),
            approved,
        )
        with closing(connect_existing_database(database_path(self.home))) as connection:
            self.assertEqual(
                SQLiteAgentSessionTurnStore(connection).get(self.f.turn.turn_id), self.f.turn
            )
        self.assertEqual(self.f.owner.harness.requests(), [])

    def test_lost_binding_readback_retains_zero_move_run_and_restart_provenance(self):
        approved = self.f.approve()
        authority = capture_function_tool_initial_authority(self.f.prepared)
        with patch.object(
            binding,
            "read_bound_function_tool_turn_in_session",
            side_effect=binding.FunctionToolTurnBindingUnavailable(),
        ) as readback:
            result = self.f.consume(approved, authority)
        readback.assert_called_once()
        self.assertEqual(result.state, "outcome_unknown")
        self.assertIsNone(result.custody)
        consumed = read_durable_sequential_run_challenge(
            app_home=self.home, challenge_id=approved.challenge_id
        )
        self.assertIs(consumed.state, SequentialRunSupervisedChallengeState.CONSUMED)
        inspection = self.inspect(consumed)
        self.assertEqual(inspection["classification"], "running")
        self.assertEqual(inspection["record"]["turn_id"], self.f.turn.turn_id)
        self.assertEqual(inspection["record"]["move_count"], 0)
        event = next(
            event
            for event in self.events()
            if event.event_type == FUNCTION_TOOL_TURN_RUN_BOUND_EVENT_TYPE
        )
        self.assertNotEqual(event.payload["generation_id"], event.payload["host_generation_id"])
        self.assertEqual(event.payload["generation_id"], self.f.turn.claimed_generation_id)
        recovered = self.sessions.reconcile_interrupted_turns()
        self.assertEqual(recovered.outcome_unknown_turn_ids, (self.f.turn.turn_id,))
        after = self.inspect(consumed)
        self.assertEqual(after["classification"], "outcome_unknown")
        self.assertEqual(after["reason_code"], "turn_execution_outcome_unknown")
        self.assertEqual(after["record"]["turn_id"], self.f.turn.turn_id)
        self.assertEqual(after["record"]["job_state"], "running")
        self.assertEqual(after["record"]["run_state"], "running")
        self.assertEqual(after["record"]["move_count"], 0)
        self.assertIsNone(after["record"]["quarantined_resource"])
        before_retry = self.events()
        self.assertEqual(self.f.consume(approved, authority).state, "unavailable")
        self.assertEqual(self.events(), before_retry)
        self.assertEqual(self.f.owner.harness.requests(), [])

    def test_cancellation_after_consumption_refuses_initial_disclosure(self):
        owner = prepare_function_tool_cli_initial_run(self.f.prepared)
        self.addCleanup(owner.close)
        with patch(
            "branespace.app.services.agents.runs.function_tools.preparation.owner.LocalSequentialRunInitialChallengePresenter.present",
            return_value=True,
        ):
            initialized = owner.present_and_consume()
        self.assertEqual(initialized.state.value, "initialized")
        custody = initialized.custody
        self.addCleanup(custody.close)
        self.assertEqual(custody._turn.revision, 3)
        self.cancel()
        before = self.inspect(initialized.challenge)
        self.assertEqual(before["record"]["turn_state"], "cancellation_requested")
        refused = []
        original = FunctionToolRunCurrentness._require_turn_claim_rows

        def observe(live, rows, *, allow_cancellation=False):
            try:
                return original(live, rows, allow_cancellation=allow_cancellation)
            except FunctionToolSessionUnavailable as error:
                refused.append((allow_cancellation, str(error)))
                raise

        with (
            patch.object(FunctionToolRunCurrentness, "_require_turn_claim_rows", observe),
            patch.object(
                worker_session,
                "_send_semantic_start",
                wraps=worker_session._send_semantic_start,
            ) as semantic,
        ):
            result = execute_function_tool_cli_launch(custody)
        self.assertEqual(refused, [(False, "function_tool_session_turn_changed")])
        semantic.assert_not_called()
        self.assertEqual(result.state, "outcome_unknown")
        self.assertEqual(result.reason_code, "function_tool_coordinator_unavailable")
        self.assertIsNone(result.terminalization)
        self.assertEqual(result.run_id, before["record"]["run_id"])
        self.assertTrue(custody._closed)
        inspection = self.inspect(initialized.challenge)
        self.assertEqual(inspection["classification"], "running")
        self.assertEqual(inspection["record"]["turn_state"], "cancellation_requested")
        self.assertEqual(inspection["record"]["job_state"], "running")
        self.assertEqual(inspection["record"]["run_state"], "running")
        self.assertEqual(inspection["record"]["move_count"], 0)
        self.assertEqual(self.f.owner.harness.requests(), [])

    def test_erased_projection_link_cannot_hide_canonical_turn_run_ownership(self):
        initialized = self.consume()
        self.assertEqual(initialized.state, "initialized")
        challenge = initialized.consumed_challenge
        before = self.events()
        with closing(connect_existing_database(database_path(self.home))) as connection:
            connection.execute(
                "UPDATE conversation_agent_turns SET run_id = NULL, job_id = NULL, "
                "agent_run_invocation_id = NULL WHERE turn_id = ?",
                (self.f.turn.turn_id,),
            )
            connection.commit()
        self.assertEqual(self.events(), before)
        self.assertEqual(self.inspect(challenge)["classification"], "structural_invalid")
        with self.assertRaises(binding.FunctionToolTurnBindingUnavailable):
            binding.read_bound_function_tool_turn(consent=self.f.prepared, challenge=challenge)
        self.assertEqual(self.f.owner.harness.requests(), [])

    def test_bound_turn_cancellation_revokes_live_model_and_tool_admission(self):
        owner = prepare_function_tool_cli_initial_run(self.f.prepared)
        self.addCleanup(owner.close)
        with patch(
            "branespace.app.services.agents.runs.function_tools.preparation.owner.LocalSequentialRunInitialChallengePresenter.present",
            return_value=True,
        ):
            initialized = owner.present_and_consume()
        self.assertEqual(initialized.state.value, "initialized")
        self.addCleanup(initialized.custody.close)
        prepared, _, claim, _ = initialized.custody._claim_for_worker_launch()
        profile, computer = prepared.profile, prepared.computer
        worker = launch_agent_run_sequential_worker(
            app_home=self.home, recipe=profile.agent.worker_recipe
        )
        self.addCleanup(worker.terminate)
        proof = _mint_sequential_computer_currentness_from_prepared_resource(
            app_home=self.home,
            plugin_source_roots=profile.source_roots,
            mounted_runtime=profile.mounted_runtime,
            prepared_resource=computer._prepared_resource_for_currentness(),
            run_resource=computer,
            binding=claim.binding,
            authority_scope=claim.authority_scope,
        )
        provider = runtime_storage_provider(profile.home, profile.agent.generation)
        storage = RunStorage(provider, computer._storage_history)
        self.addCleanup(storage.close)
        with storage.read("test.run.initialize") as phase:
            live = FunctionToolRunCurrentness(
                phase=phase,
                profile=profile,
                claim=claim,
                computer_proof=proof,
                worker=worker,
                session_id=str(uuid4()),
                storage=storage,
                expected_history=computer._storage_history,
            )
        self.addCleanup(live.close)
        self.assertEqual(live._turn, initialized.custody._turn)
        with storage.write("fixture_turn_boundary") as phase:
            live.read_current_boundary(phase.scope, (), phase=phase)
        self.cancel()
        for selected in ((), tuple(tool.binding.digest for tool in profile.remote_tools)):
            with (
                storage.write("fixture_cancelled_boundary") as phase,
                self.assertRaises(FunctionToolSessionUnavailable),
            ):
                live.read_current_boundary(phase.scope, selected, phase=phase)
        inspection = self.inspect(initialized.challenge)
        self.assertEqual(inspection["record"]["move_count"], 0)
        self.assertEqual(inspection["record"]["turn_state"], "cancellation_requested")
        self.assertEqual(self.f.owner.harness.requests(), [])

    def test_turn_facts_reacquire_current_checkpoint_after_initialization_writes(self):
        approved = self.f.approve()
        authority = capture_function_tool_initial_authority(self.f.prepared)
        acquisitions = []
        previous = sys.getprofile()

        def observe(frame, event, result):
            if (
                event == "call"
                and frame.f_code.co_name == "_acquire"
                and frame.f_code.co_filename.endswith("/turns/consent_reads.py")
            ):
                transactions = frame.f_locals["session"].transactions
                scope, phase = transactions._scope, transactions._storage_phase
                acquisitions.append((scope, phase, phase.read_checkpoint(scope)))

        try:
            sys.setprofile(observe)
            result = self.f.consume(approved, authority)
        finally:
            sys.setprofile(previous)
        self.assertEqual(result.state, "initialized")
        writers = [item for item in acquisitions if item[0] is not None]
        readers = [item for item in acquisitions if item[0] is None]
        self.assertEqual(len(writers), 2)
        self.assertIs(writers[0][0], writers[1][0])
        self.assertIs(writers[0][1], writers[1][1])
        self.assertNotEqual(writers[0][2], writers[1][2])
        self.assertEqual(len(readers), 1)
        self.assertIsNot(readers[0][1], writers[0][1])
        self.assertEqual(self.inspect(result.consumed_challenge)["record"]["move_count"], 0)
        self.assertEqual(self.f.owner.harness.requests(), [])

    def test_rolled_back_mutation_inside_turn_facts_refuses_initialization(self):
        approved = self.f.approve()
        authority = capture_function_tool_initial_authority(self.f.prepared)
        before = self.events()
        completed = []
        previous = sys.getprofile()

        def mutate(frame, event, result):
            if (
                event != "call"
                or frame.f_code.co_name != "_acquire"
                or completed
                or not frame.f_code.co_filename.endswith("/turns/consent_reads.py")
            ):
                return
            session = frame.f_locals["session"]
            self.assertIsNotNone(session.transactions._scope)
            connection = session._connection
            connection.execute("SAVEPOINT turn_consent_mutation_control")
            session.events.append(
                event_type="fixture.turn_consent_callback",
                source="fixture",
                actor_id=None,
                payload={},
            )
            connection.execute("ROLLBACK TO turn_consent_mutation_control")
            connection.execute("RELEASE turn_consent_mutation_control")
            completed.append(True)

        try:
            sys.setprofile(mutate)
            result = self.f.consume(approved, authority)
        finally:
            sys.setprofile(previous)
        self.assertEqual(completed, [True])
        self.assertEqual(result.state, "unavailable")
        self.assertIsNone(result.custody)
        self.assertEqual(self.events(), before)
        self.assertEqual(self.f.owner.harness.requests(), [])
