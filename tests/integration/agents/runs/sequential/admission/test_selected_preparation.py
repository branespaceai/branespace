"""Standard-Agent preparation, execution and settlement on selected Core storage.

This explicit R&D composition does not admit general PostgreSQL startup. Model
metadata is supplied by a loopback fixture; no external model service is used.
"""

import os
import unittest
from contextlib import ExitStack
from dataclasses import replace
from unittest.mock import patch
from uuid import uuid4

from branespace.app.services.agents.runs.sequential.callbacks.computer.approval.web_presenter import (
    SequentialWebComputerOperationApprovalPresenter,
)
from branespace.app.services.agents.runs.sequential.http.owner.initial_challenge import (
    apply_verified_web_local_http_sequential_run_decision,
    classify_local_http_sequential_run_initial_approval,
    consume_approved_local_http_sequential_run,
    preflight_local_http_sequential_run_start,
)
from branespace.app.services.agents.runs.sequential.inspection.inspection import (
    SequentialAgentRunInspector,
)
from branespace.app.services.agents.runs.sequential.inspection.selected import (
    SelectedSequentialInspectionReader,
)
from branespace.app.services.agents.runs.sequential.preparation.initial import currentness
from branespace.app.services.agents.runs.sequential.preparation.initial.challenge import (
    SequentialRunInitialChallengeState,
)
from branespace.app.services.agents.sessions import AgentSessionService
from branespace.app.services.agents.sessions.personal.storage import PersonalExecutionStorage
from branespace.kernel.domain.agents.runs.agent_run_primitives import (
    AGENT_RUN_MODEL_INFERENCE_INTENT_EVENT_TYPE,
)
from branespace.kernel.domain.agents.sequential.admission.sequential_run_challenges import (
    SequentialRunApprovalDecisionResultState,
    SequentialRunApprovalDecisionValue,
    SequentialRunSupervisedChallengeInvalidationCode,
    SequentialRunSupervisedChallengeState,
)
from branespace.kernel.domain.agents.sessions.session_turns import (
    AGENT_SESSION_TURN_COMPLETED_EVENT_TYPE,
)
from branespace.kernel.domain.substrate.native_stats import (
    INPUT_TOKENS,
    NATIVE_STATS_EVENT_TYPE,
    OUTPUT_TOKENS,
    AgentRunTokenUsage,
)
from tests.integration.substrate.persistence import test_conversation_storage as native
from tests.integration.substrate.persistence import test_runtime_storage as runtime_fixture
from tests.support.agents.sequential.selected_runtime import SelectedStandardAgentFixture


class SelectedPreparationContract(SelectedStandardAgentFixture):
    def test_consumption_inspection_and_authority_sealing_share_one_snapshot(self):
        prepared = self.prepare_standard()
        self.approve(prepared)
        initial = prepared._approval_inputs()[1].live_currentness
        challenge = self.durable(prepared)
        provider = initial._mounted_loading_result._publication_metadata.storage_provider
        observed = []

        def borrowed(original):
            def inspect(*arguments, **keywords):
                phase = keywords.get("storage_phase")
                session = keywords.get("storage_session") if phase is None else phase.session
                self.assertIsNotNone(session, "Preparation helper opened its own observation")
                session.require_coherent_read()
                observed.append(session)
                with (
                    patch.object(
                        type(provider), "session", side_effect=AssertionError("nested session")
                    ),
                    patch.object(
                        type(provider), "phase_session", side_effect=AssertionError("nested phase")
                    ),
                ):
                    return original(*arguments, **keywords)

            return inspect

        with ExitStack() as patches:
            for owner, name in (
                (currentness, "_inspect_sequential_agent_runtime_currentness"),
                (currentness, "_inspect_sequential_model_runtime_currentness"),
                (currentness, "_seal_sequential_run_consumption_authority"),
                (currentness._SequentialAgentSettingsCurrentnessCustody, "inspect"),
            ):
                patches.enter_context(patch.object(owner, name, borrowed(getattr(owner, name))))
            result, authority = initial.inspect_and_seal_before_consumption(
                challenge=challenge,
                prepare_result=prepared.prepare_result,
                binding=initial.binding,
            )
        self.assertEqual(result.state, "current")
        self.assertIsNotNone(authority)
        self.assertEqual(len(observed), 4)
        self.assertTrue(all(value is observed[0] for value in observed))

    def test_standard_computer_approval_executes_and_records_one_effect(self):
        result, _model, _capture = self.execute_standard(
            computer_decision=SequentialRunApprovalDecisionValue.APPROVE
        )
        self.assertEqual(result.state, "succeeded", result)
        self.assertEqual((self.workspace.work / "approval-effect.txt").read_text(), "executed")
        self.assertEqual(self.computer_approval.state.value, "consumed")
        with self.reopen().session(readonly=True) as storage, storage.read_snapshot():
            operations = storage.sequential_computer_operations.read_operations_for_run(
                run_id=result.run_id, limit=10
            )
            self.assertEqual(len(operations), 1)
        completed = self.service.complete_sequential_turn(
            claimed=self.claimed,
            generation_id=self.generation,
            response_payload=result.response_payload,
            agent_run_invocation_id=result.agent_run_invocation_id,
        )
        with self.reopen().session(readonly=True) as storage, storage.read_snapshot():
            self.assertEqual(storage.turns.get(self.claimed.turn_id), completed)
            self.assertEqual(completed.state.value, "completed")
        self.assertEqual(
            self.service.get_turn(
                session_id=self.claimed.conversation_id, turn_id=self.claimed.turn_id
            ).output_text_blocks,
            ("Hello from the selected store.",),
        )

    def test_standard_computer_denial_has_no_effect_or_operation(self):
        result, _, _ = self.execute_standard(
            computer_decision=SequentialRunApprovalDecisionValue.DENY
        )
        self.assertEqual(result.state, "failed", result)
        self.assertFalse(result.outcome_unknown)
        self.assertEqual(self.computer_approval.invalidation_code.value, "presenter_denied")
        self.assert_no_computer_effect(result)
        self.record_failed_turn(result)

    def test_committed_approval_acknowledgement_loss_never_executes_or_retries(self):
        self.lose_approval_ack = True
        committed = []
        original = SequentialWebComputerOperationApprovalPresenter._decide_pending

        def lose_ack(owner, *arguments, **keywords):
            decision = original(owner, *arguments, **keywords)
            committed.append(decision.approval)
            raise RuntimeError("synthetic approval acknowledgement loss")

        with patch.object(
            SequentialWebComputerOperationApprovalPresenter, "_decide_pending", lose_ack
        ):
            result, _, _ = self.execute_standard(
                computer_decision=SequentialRunApprovalDecisionValue.APPROVE
            )
        self.assertEqual(len(committed), 1)
        self.assertEqual(committed[0].state.value, "approved")
        self.assertEqual(self.computer_approval, committed[0])
        self.assertEqual(result.state, "outcome_unknown", result)
        self.assertTrue(result.outcome_unknown)
        self.assert_no_computer_effect(result)
        self.record_failed_turn(result)

    def test_standard_computer_cancellation_wakes_pending_presenter(self):
        result, _, _ = self.execute_standard(computer_decision="cancel")
        self.assertEqual(result.state, "cancelled", result)
        self.assert_no_computer_effect(result)
        cancelled = self.service.settle_requested_cancellation(
            claimed=self.claimed, generation_id=self.generation
        )
        self.assertEqual(cancelled.state.value, "cancelled")

    def test_standard_agent_executes_through_real_command_owner(self):
        result, model, capture = self.execute_standard()
        self.assertEqual(result.state, "succeeded", result)
        self.assertIn("/api/generate", model.server.calls)
        self.assertEqual(model.server.retention_calls, 1)
        reader = SelectedSequentialInspectionReader(storage_provider=self.reopen())
        inspection = SequentialAgentRunInspector(reader).inspect(job_id=result.job_id)
        self.assertEqual(inspection.classification, "completed", inspection.to_payload())
        self.assertEqual(inspection.record["observation_lane_state"], "succeeded")
        self.assertEqual(len(capture.snapshots(self.standard.preset_id)), 1)
        provider, opened = self.provider, []

        class SuppliedProvider:
            def __bool__(self):
                return False

            def __getattr__(self, name):
                return getattr(provider, name)

            def session(self, *, readonly=False):
                opened.append(readonly)
                return provider.session(readonly=readonly)

            def phase_session(self, *, readonly=False, **values):
                opened.append(readonly)
                return provider.phase_session(readonly=readonly, **values)

        supplied = SuppliedProvider()
        self.service = AgentSessionService(
            app_home=self.home,
            plugin_source_roots=self.roots,
            storage_provider=supplied,
            execution_storage=PersonalExecutionStorage(
                supplied, _legacy_allowed=True, statistics=self.statistics
            ),
        )
        completed = self.service.complete_sequential_turn(
            claimed=self.claimed,
            generation_id=self.generation,
            response_payload=result.response_payload,
            agent_run_invocation_id=result.agent_run_invocation_id,
        )
        self.assertEqual(completed.state.value, "completed")
        self.assertIn(False, opened)
        with self.reopen().session(readonly=True) as session, session.read_snapshot():
            persisted = session.turns.get(self.claimed.turn_id)
            self.assertEqual(persisted, completed)
            event = session.events.get_event(persisted.latest_event_id)
            self.assertEqual(event.event_type, AGENT_SESSION_TURN_COMPLETED_EVENT_TYPE)
            observations = session.events.list_events_by_type(
                event_types=(NATIVE_STATS_EVENT_TYPE,)
            )
            inference = [
                item for item in observations if item.payload["capability_name"] == "model.infer"
            ]
            self.assertEqual(len(inference), 2)  # Agent and independent memory retention.
            self.assertTrue(
                all(
                    item.payload["metrics"] == {INPUT_TOKENS: 1, OUTPUT_TOKENS: 1}
                    for item in inference
                )
            )
        visible = self.service.get_turn(
            session_id=self.claimed.conversation_id, turn_id=self.claimed.turn_id
        )
        self.assertEqual(visible.output_text_blocks, ("Hello from the selected store.",))
        self.assertEqual(visible.token_usage, AgentRunTokenUsage(1, 1, 2, 1, 1, 0))
        # Inspection must validate the whole durable lifecycle, including facts
        # outside the requested page, without mutating or repairing the store.
        inspector = SequentialAgentRunInspector(reader)
        self.assertEqual(
            inspector.inspect(
                job_id=result.job_id, after_sequence=256, page_limit=1
            ).classification,
            "completed",
        )
        with self.provider.session() as session, session.transaction():
            (intent,) = session.events.list_events_by_type(
                event_types=(AGENT_RUN_MODEL_INFERENCE_INTENT_EVENT_TYPE,),
                invocation_id=result.agent_run_invocation_id,
                limit=2,
            )
            session.events.append(
                event_type=intent.event_type,
                source=intent.source,
                actor_id=intent.actor_id,
                payload=intent.payload,
            )
        invalid = inspector.inspect(job_id=result.job_id, after_sequence=256, page_limit=1)
        self.assertEqual(invalid.classification, "invalid")
        self.assertEqual(invalid.reason_code, "structural_invalid")
        self.assertIsNone(invalid.record)

    def test_statistics_write_failure_does_not_fail_or_repeat_agent_or_retention(self):
        observations = []

        class UnavailableStatistics:
            def __bool__(self):
                return False

            def record(self, observation):
                observations.append(observation)
                raise OSError("synthetic optional statistics failure")

        self.statistics = UnavailableStatistics()
        result, model, _capture = self.execute_standard()
        self.assertEqual(result.state, "succeeded", result)
        self.assertEqual(model.server.retention_calls, 1)
        self.assertEqual(
            sum(path in {"/api/generate", "/api/chat"} for path in model.server.calls), 2
        )
        self.assertEqual(sum(item.capability_name == "model.infer" for item in observations), 2)
        with self.reopen().session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(
                session.events.list_events_by_type(event_types=(NATIVE_STATS_EVENT_TYPE,)), ()
            )

    def test_cancelled_claim_settles_without_starting_an_agent(self):
        self.prepare_case()
        self.service.cancel_turn(
            session_id=self.claimed.conversation_id,
            turn_id=self.claimed.turn_id,
            authority_scope=self.authority,
            idempotency_key="cancel-before-worker",
            command_origin="local.http",
        )
        cancelled = self.service.settle_requested_cancellation(
            claimed=self.claimed,
            generation_id=self.generation,
        )
        with self.reopen().session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(session.turns.get(self.claimed.turn_id), cancelled)
            self.assertEqual(cancelled.state.value, "cancelled")
            self.assertEqual(session.runtime.list_jobs(), ())

    def test_invalid_model_output_closes_run_and_publishes_known_turn_failure(self):
        result, model, _ = self.execute_standard(invalid_model_response=True)
        self.assertEqual(result.state, "failed", result)
        self.assertFalse(result.outcome_unknown)
        self.assertIsNone(result.response_payload)
        reader = SelectedSequentialInspectionReader(storage_provider=self.reopen())
        inspection = SequentialAgentRunInspector(reader).inspect(job_id=result.job_id)
        self.assertEqual(inspection.classification, "failed", inspection.to_payload())
        self.assertEqual(inspection.record["delegation_state"], "closed")
        failed = self.service.fail_turn(
            claimed=self.claimed,
            generation_id=self.generation,
            reason_code=result.reason_code,
            reason="The model returned invalid output.",
            outcome_unknown=False,
            agent_run_invocation_id=result.agent_run_invocation_id,
            job_id=result.job_id,
            run_id=result.run_id,
        )
        with self.reopen().session(readonly=True) as session, session.read_snapshot():
            self.assertEqual(session.turns.get(self.claimed.turn_id), failed)
            self.assertEqual(failed.state.value, "failed")
            self.assertIsNone(failed.output_message_id)

    def test_standard_bound_preparation_after_http_onboarding(self):
        prepared = self.prepare_standard()
        self.assertIs(self.durable(prepared).state, SequentialRunSupervisedChallengeState.PREPARED)

    def test_signed_approval_preflight_and_one_use_replay(self):
        prepared = self.prepare_standard()
        proof = self.approve(prepared)
        packet = prepared.prepare_result.challenge_packet
        classified = classify_local_http_sequential_run_initial_approval(
            prepared=prepared, challenge_packet=packet
        )
        self.assertIs(classified.state, SequentialRunApprovalDecisionResultState.APPROVED)
        preflight_local_http_sequential_run_start(
            prepared=prepared, challenge_packet=packet, verified_authority_scope=self.authority
        )
        initial = prepared._approval_inputs()[1]
        currentness, authority = initial.live_currentness.inspect_and_seal_before_consumption(
            challenge=self.durable(prepared),
            prepare_result=prepared.prepare_result,
            binding=initial.live_currentness.binding,
        )
        self.assertEqual(currentness.state, "current")
        self.assertIsNotNone(authority)
        replay = apply_verified_web_local_http_sequential_run_decision(
            prepared=prepared,
            challenge_packet=packet,
            decision=SequentialRunApprovalDecisionValue.APPROVE,
            presenter_proof=proof,
        )
        self.assertIs(replay.state, SequentialRunApprovalDecisionResultState.ALREADY_DECIDED)
        self.assertIs(self.durable(prepared).state, SequentialRunSupervisedChallengeState.APPROVED)

    def test_changed_worker_settings_deny_start_without_a_job(self):
        prepared = self.prepare_standard()
        self.approve(prepared)
        self.save_settings(max_moves=4)
        result = consume_approved_local_http_sequential_run(
            prepared=prepared, challenge_packet=prepared.prepare_result.challenge_packet
        )
        self.assertIs(result.state, SequentialRunInitialChallengeState.DENIED)
        self.assertIsNone(result.live_custody)
        current = self.durable(prepared)
        self.assertIs(current.state, SequentialRunSupervisedChallengeState.INVALIDATED)
        self.assertIs(
            current.invalidation_code,
            SequentialRunSupervisedChallengeInvalidationCode.AGENT_BINDING_CHANGED,
        )

    def test_new_history_during_authority_sealing_cannot_renew_preparation(self):
        prepared = self.prepare_standard()
        self.approve(prepared)
        initial = prepared._approval_inputs()[1]
        original = currentness._seal_sequential_run_consumption_authority
        observed = []

        def changed_history(**arguments):
            sealed = original(**arguments)
            # Model a history transition between runtime inspection and the
            # subsequent authority snapshot. This does not perform a restore.
            history = replace(
                sealed.history,
                history_id=str(uuid4()),
                transition_event_id=str(uuid4()),
                transition_sequence=1,
                transition_digest="a" * 64,
                cutover_iat=1,
                anchor_id=str(uuid4()),
                anchor_digest="b" * 64,
            )
            object.__setattr__(sealed, "history", history)
            observed.append(history)
            return sealed

        with patch.object(
            currentness, "_seal_sequential_run_consumption_authority", changed_history
        ):
            inspected, authority = initial.live_currentness.inspect_and_seal_before_consumption(
                challenge=self.durable(prepared),
                prepare_result=prepared.prepare_result,
                binding=initial.live_currentness.binding,
            )
        self.assertEqual(len(observed), 1)
        self.assertEqual(inspected.state, "unavailable")
        self.assertIsNone(authority)
        self.assertIs(self.durable(prepared).state, SequentialRunSupervisedChallengeState.APPROVED)


class SQLiteSelectedPreparationTests(SelectedPreparationContract, unittest.TestCase):
    reopen = native.SQLiteConversationStorageTests.reopen

    def setUp(self):
        from branespace.data_layer.sqlite.substrate.statistics.repository import (
            SQLiteNativeStatsRepository,
        )

        runtime_fixture.SQLiteRuntimeStorageTests.setUp(self)
        self.statistics = SQLiteNativeStatsRepository(self.path)


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"), "disposable PostgreSQL required"
)
class PostgreSQLSelectedPreparationTests(SelectedPreparationContract, unittest.TestCase):
    reopen = native.PostgreSQLConversationStorageTests.reopen

    def setUp(self):
        from branespace.data_layer.postgresql.database.connection import open_connection
        from branespace.data_layer.postgresql.database.schema import inspect_core_identity
        from branespace.data_layer.postgresql.substrate.statistics import (
            PostgreSQLNativeStatsRepository,
        )

        native.PostgreSQLConversationStorageTests.setUp(self)
        with open_connection(self.destination) as connection:
            identity = inspect_core_identity(connection, expected_store_id=self.store_id)
        self.statistics = PostgreSQLNativeStatsRepository(
            self.destination, expected_identity=identity
        )
