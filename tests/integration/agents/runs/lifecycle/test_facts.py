from __future__ import annotations

import tempfile
import unittest
import uuid
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    connect_readonly_database,
    database_path,
)
from branespace.data_layer.sqlite.extensions.runtime.store import SQLiteRuntimeStore
from branespace.data_layer.sqlite.serialization.json_codec import encode_canonical_json
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.substrate.relations.store import SQLiteRelationStore
from branespace.kernel.domain.agents.runs.agent_run_primitives import (
    AGENT_RUN_FAILURE_CLOSURE_EVENT_TYPE,
    AGENT_RUN_LIFECYCLE_INVALID_REASON,
    AGENT_RUN_MODEL_INFERENCE_INTENT_EVENT_TYPE,
    AGENT_RUN_MODEL_INFERENCE_RELATION_TYPE,
)
from branespace.kernel.domain.agents.runs.capability_invocation_traces import (
    CAPABILITY_INVOCATION_PROVIDER_ERROR_TYPE,
    CAPABILITY_INVOCATION_PROVIDER_FAILED_REASON,
    CAPABILITY_INVOCATION_RESPONSE_INVALID_REASON,
    CAPABILITY_INVOCATION_SUCCEEDED_REASON,
    CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,
)
from branespace.kernel.domain.extensions.runtime import (
    JOB_CREATED_EVENT_TYPE,
    JOB_STATE_CHANGED_EVENT_TYPE,
    MOVE_CREATED_EVENT_TYPE,
    MOVE_STATE_CHANGED_EVENT_TYPE,
    RUN_CREATED_EVENT_TYPE,
    RUN_STATE_CHANGED_EVENT_TYPE,
    RUNTIME_EVENT_SOURCE,
)
from branespace.kernel.domain.memory.memory_operation_invocations import (
    MEMORY_OPERATION_INTENT_RECORDED_EVENT_TYPE,
    MEMORY_OPERATION_OUTCOME_RECORDED_EVENT_TYPE,
)
from branespace.kernel.domain.models.model_invocations import (
    MODEL_INVOCATION_COMPLETED_EVENT_TYPE,
    MODEL_INVOCATION_STARTED_EVENT_TYPE,
    MODEL_PROVIDER_ERROR_TYPE,
    MODEL_PROVIDER_FAILED_REASON,
)
from branespace.kernel.services.agent_runs import (
    AGENT_RUN_COMPLETED_REASON,
    AGENT_RUN_FACTS_UNAVAILABLE_REASON,
    AGENT_RUN_INTERRUPTED_REASON,
    BOUND_MODEL_PROVENANCE_INVALID_REASON,
    AgentRunLifecycleIdentity,
    AgentRunRelationTargetAlreadyUsed,
    CapturedAgentRunChildFacts,
    canonical_captured_child_facts_match,
    captured_child_facts_contradict_durable,
    classify_agent_run_terminal_eligibility,
    require_agent_run_relation_targets_unused,
    strict_child_trace_result_semantic_errors,
    validate_agent_run_facts,
    validate_agent_run_running_prefix,
)
from branespace.kernel.services.agent_runs.event_candidates import read_agent_candidates
from branespace.kernel.services.agent_runs.facts import _MEMORY_AWARE_AGENT_FACT_EVENT_TYPES
from tests.support.agents.runs.facts import (
    _RUNTIME_EVENT_TYPES,
    _delete_fixture_events,
    _disable_event_immutability,
    _move_relations,
    _rebuild_event_projections,
    _remove_move_relations,
    _rewind_completed_to_running,
)
from tests.support.plugins.lifecycle import (
    CALLER_PLUGIN_ID,
    activate_fixture_plugins,
    grant_fixture_authority,
    initialized_home,
    invoke_fixture,
    write_fixture_plugins,
)

_EXPECTED_LIFECYCLE_TYPES = (
    JOB_CREATED_EVENT_TYPE,
    JOB_STATE_CHANGED_EVENT_TYPE,
    RUN_CREATED_EVENT_TYPE,
    RUN_STATE_CHANGED_EVENT_TYPE,
    MOVE_CREATED_EVENT_TYPE,
    MOVE_STATE_CHANGED_EVENT_TYPE,
    MOVE_STATE_CHANGED_EVENT_TYPE,
    RUN_STATE_CHANGED_EVENT_TYPE,
    JOB_STATE_CHANGED_EVENT_TYPE,
)


class AgentRunFactValidationTests(unittest.TestCase):
    def test_completed_run_uses_scoped_event_reads(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            home, result = _invoke(Path(tmpdir), behavior="success")
            with (
                patch.object(
                    SQLiteEventStore,
                    "list_events_by_type",
                    side_effect=AssertionError("Unscoped event inventory"),
                ),
                patch.object(
                    SQLiteRuntimeStore,
                    "list_jobs",
                    side_effect=AssertionError("Unscoped Job inventory"),
                ),
            ):
                validation = _validate(home, result.job_id)
        self.assertEqual(validation.validation_state, "completed")

    def test_model_run_graph_matches_diagnostic_reader_in_two_native_statements(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            home, run = _invoke(Path(tmpdir), behavior="success")
            with closing(connect_readonly_database(database_path(home))) as connection:
                traced = []
                connection.execute("BEGIN")
                connection.set_trace_callback(traced.append)
                validation = validate_agent_run_facts(
                    runtime=SQLiteRuntimeStore(connection),
                    events=SQLiteEventStore(connection),
                    relations=SQLiteRelationStore(connection),
                    job_id=run.job_id,
                )
                connection.set_trace_callback(None)
            with patch.object(
                SQLiteEventStore, "read_model_run_candidates", return_value=NotImplemented
            ):
                diagnostic = _validate(home, run.job_id)
        self.assertEqual(validation, diagnostic)
        self.assertEqual(validation.validation_state, "completed")
        self.assertEqual(len(traced), 2)
        self.assertTrue(any("run_roots AS" in query for query in traced))

    def test_job_candidates_keep_duplicates_after_the_first_page(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            home, result = _invoke(Path(tmpdir), behavior="success")
            with closing(connect_database(database_path(home))) as connection:
                runtime = SQLiteRuntimeStore(connection)
                original = runtime.get_job(result.job_id)
                for _ in range(101):
                    runtime.create_job(job_type=original.job_type, payload=original.payload)

                class FullInventory:
                    def __getattr__(self, name):
                        if name == "read_jobs_for_agent_invocation":
                            raise AttributeError(name)
                        return getattr(runtime, name)

                arguments = dict(
                    events=SQLiteEventStore(connection),
                    relations=SQLiteRelationStore(connection),
                    job_id=result.job_id,
                )
                full = validate_agent_run_facts(runtime=FullInventory(), **arguments)
                scoped = validate_agent_run_facts(runtime=runtime, **arguments)
                self.assertEqual(scoped, full)
                self.assertEqual(scoped.validation_state, "invalid")
                self.assertTrue(any("102" in error for error in scoped.errors))

                class DeclinedInventory(FullInventory):
                    def read_jobs_for_agent_invocation(self, **kwargs):
                        return NotImplemented

                self.assertEqual(
                    validate_agent_run_facts(runtime=DeclinedInventory(), **arguments), full
                )

    def test_runtime_windows_keep_overlapping_and_late_contradictions(self) -> None:
        from branespace.kernel.services.agent_runs.parent_facts import _read_runtime_candidates

        job, run, move = (SimpleNamespace(id=value) for value in ("job", "run", "move"))
        with tempfile.TemporaryDirectory() as tmpdir:
            home = initialized_home(Path(tmpdir))
            with closing(connect_database(database_path(home))) as connection:
                events = SQLiteEventStore(connection)

                def append(kind, payload):
                    return events.append(
                        event_type=kind,
                        source=RUNTIME_EVENT_SOURCE,
                        actor_id=CALLER_PLUGIN_ID,
                        payload=payload,
                    )

                append(JOB_CREATED_EVENT_TYPE, {"job_id": "unrelated"})
                expected = [
                    append(RUN_CREATED_EVENT_TYPE, {"job_id": "job", "run_id": "wrong"}),
                    append(RUN_CREATED_EVENT_TYPE, {"job_id": "wrong", "run_id": "run"}),
                ]
                expected.extend(
                    append(MOVE_STATE_CHANGED_EVENT_TYPE, {"run_id": "run", "move_id": "move"})
                    for _ in range(256)
                )
                expected.append(
                    append(MOVE_CREATED_EVENT_TYPE, {"run_id": "wrong", "move_id": "move"})
                )
                actual = _read_runtime_candidates(events, job=job, run=run, move=move)
                self.assertEqual(actual, tuple(expected))

    def test_canonical_completed_restart_facts_have_exact_lifecycle(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            home, result = _invoke(Path(tmpdir), behavior="success")
            validation = _validate(home, result.job_id)
            lifecycle = _operation_lifecycle_events(home, result)

        self.assertTrue(validation.is_valid)
        self.assertEqual(validation.validation_state, "completed")
        self.assertEqual(validation.reason_code, AGENT_RUN_COMPLETED_REASON)
        self.assertEqual(validation.errors, ())
        self.assertEqual(tuple(event.event_type for event in lifecycle), _EXPECTED_LIFECYCLE_TYPES)
        self.assertEqual(len(lifecycle), 9)
        self.assertIsNotNone(validation.relation)
        self.assertIsNotNone(validation.outer_trace_event)
        self.assertIsNone(validation.failure_closure_event)

    def test_kernel_owns_terminal_eligibility_captured_facts_and_relation_reuse(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            home, result = _invoke(Path(tmpdir), behavior="success")
            completed = _validate(home, result.job_id)
            assert result.agent_run_invocation_id is not None
            assert result.job_id is not None
            assert result.run_id is not None
            assert result.move_id is not None
            identity = AgentRunLifecycleIdentity(
                agent_run_invocation_id=result.agent_run_invocation_id,
                job_id=result.job_id,
                run_id=result.run_id,
                move_id=result.move_id,
            )
            self.assertEqual(
                classify_agent_run_terminal_eligibility(completed, identity=identity).state,
                "unavailable",
            )
            assert completed.relation is not None
            with (
                closing(connect_readonly_database(database_path(home))) as connection,
                self.assertRaises(AgentRunRelationTargetAlreadyUsed),
            ):
                require_agent_run_relation_targets_unused(
                    SQLiteRelationStore(connection),
                    participants=completed.relation.participants,
                )

            with closing(connect_database(database_path(home))) as connection:
                _rewind_completed_to_running(connection, result, remove_relation=True)
            running = _validate(home, result.job_id)
            eligibility = classify_agent_run_terminal_eligibility(running, identity=identity)
            captured = CapturedAgentRunChildFacts(
                child_model_invocation_id=running.child_model_invocation_id,
                attempt_state="succeeded",
                provider_invocation_state="succeeded",
                intent_event=running.intent_event,
                started_event=running.started_event,
                terminal_event=running.terminal_event,
                trace_event=running.child_trace_event,
            )

        self.assertEqual(eligibility.state, "eligible")
        self.assertFalse(eligibility.child_provenance_invalid)
        self.assertTrue(canonical_captured_child_facts_match(running, captured))
        self.assertTrue(
            canonical_captured_child_facts_match(running, captured, require_success=True)
        )
        self.assertFalse(captured_child_facts_contradict_durable(running, captured))
        self.assertTrue(captured_child_facts_contradict_durable(running, None))
        mismatched = AgentRunLifecycleIdentity(
            agent_run_invocation_id=identity.agent_run_invocation_id,
            job_id=identity.job_id,
            run_id=identity.run_id,
            move_id="other-move",
        )
        self.assertEqual(
            classify_agent_run_terminal_eligibility(running, identity=mismatched).state,
            "structural_invalid",
        )

    def test_canonical_failed_restart_facts_have_exact_lifecycle(self) -> None:
        for behavior, expected_reason, relation_expected in (
            ("zero", "bound_model_not_attempted", False),
            ("double", "bound_model_cardinality_violated", True),
        ):
            with self.subTest(behavior=behavior), tempfile.TemporaryDirectory() as tmpdir:
                home, result = _invoke(Path(tmpdir), behavior=behavior)
                validation = _validate(home, result.job_id)
                lifecycle = _operation_lifecycle_events(home, result)

                self.assertTrue(validation.is_valid)
                self.assertEqual(validation.validation_state, "failed")
                self.assertEqual(validation.reason_code, expected_reason)
                self.assertEqual(validation.errors, ())
                self.assertEqual(
                    tuple(event.event_type for event in lifecycle),
                    _EXPECTED_LIFECYCLE_TYPES,
                )
                self.assertEqual(len(lifecycle), 9)
                self.assertIs(validation.relation is not None, relation_expected)
                self.assertIsNotNone(validation.failure_closure_event)

    def test_partial_child_chain_on_running_parent_is_interrupted_not_corrupt(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            home, result = _invoke(Path(tmpdir), behavior="success")
            with closing(connect_database(database_path(home))) as connection:
                _rewind_completed_to_running(connection, result, remove_relation=True)
                _delete_child_terminal_and_trace(connection, result.child_model_invocation_id)

            validation = _validate(home, result.job_id)
            running = _validate_running(home, result.job_id)

        self.assertTrue(validation.is_valid)
        self.assertEqual(validation.validation_state, "interrupted")
        self.assertEqual(validation.reason_code, AGENT_RUN_INTERRUPTED_REASON)
        self.assertEqual(validation.errors, ())
        self.assertEqual(running, validation)

    def test_malformed_child_on_canonical_running_parent_is_provenance_invalid(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            home, result = _invoke(Path(tmpdir), behavior="success")
            with closing(connect_database(database_path(home))) as connection:
                _rewind_completed_to_running(connection, result, remove_relation=True)
                _corrupt_started_actor(connection, result.child_model_invocation_id)

            validation = _validate(home, result.job_id)

        self.assertFalse(validation.is_valid)
        self.assertEqual(validation.validation_state, "invalid")
        self.assertEqual(validation.reason_code, BOUND_MODEL_PROVENANCE_INVALID_REASON)
        self.assertIn("model started actor is invalid.", validation.errors)
        assert result.agent_run_invocation_id is not None
        assert result.job_id is not None
        assert result.run_id is not None
        assert result.move_id is not None
        eligibility = classify_agent_run_terminal_eligibility(
            validation,
            identity=AgentRunLifecycleIdentity(
                agent_run_invocation_id=result.agent_run_invocation_id,
                job_id=result.job_id,
                run_id=result.run_id,
                move_id=result.move_id,
            ),
        )
        self.assertEqual(eligibility.state, "eligible")
        self.assertTrue(eligibility.child_provenance_invalid)

    def test_child_provider_metadata_must_recompute_bound_authority_digest(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            home, result = _invoke(Path(tmpdir), behavior="success")
            with closing(connect_database(database_path(home))) as connection:
                _disable_event_immutability(connection)
                for event in SQLiteEventStore(connection).list_events():
                    if event.payload.get(
                        "invocation_id"
                    ) == result.child_model_invocation_id and event.event_type in {
                        MODEL_INVOCATION_STARTED_EVENT_TYPE,
                        MODEL_INVOCATION_COMPLETED_EVENT_TYPE,
                    }:
                        payload = dict(event.payload)
                        payload.update(
                            {
                                "provider_class": "cloud_api",
                                "data_egress_class": "external_provider",
                                "connection_type_id": None,
                            }
                        )
                        _rewrite_event_payload(connection, event.id, payload)

            validation = _validate(home, result.job_id)

        self.assertFalse(validation.is_valid)
        self.assertEqual(validation.validation_state, "invalid")
        self.assertIn(
            "model started authority metadata does not match its scope digest.",
            validation.errors,
        )

    def test_completed_child_rejects_failed_terminal_error_metadata(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            home, result = _invoke(Path(tmpdir), behavior="success")
            with closing(connect_database(database_path(home))) as connection:
                _disable_event_immutability(connection)
                terminal = next(
                    event
                    for event in SQLiteEventStore(connection).list_events()
                    if event.event_type == MODEL_INVOCATION_COMPLETED_EVENT_TYPE
                    and event.payload.get("invocation_id") == result.child_model_invocation_id
                )
                payload = dict(terminal.payload)
                payload.update(
                    {
                        "terminal_reason": MODEL_PROVIDER_FAILED_REASON,
                        "provider_error_type": MODEL_PROVIDER_ERROR_TYPE,
                        "provider_error_reason": MODEL_PROVIDER_FAILED_REASON,
                    }
                )
                _rewrite_event_payload(connection, terminal.id, payload)

            validation = _validate(home, result.job_id)

        self.assertFalse(validation.is_valid)
        self.assertEqual(validation.validation_state, "invalid")
        self.assertIn(
            "model terminal result metadata is contradictory.",
            validation.errors,
        )

    def test_completed_child_rejects_noncanonical_durable_trace_reason(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            home, result = _invoke(Path(tmpdir), behavior="success")
            with closing(connect_database(database_path(home))) as connection:
                trace = next(
                    event
                    for event in SQLiteEventStore(connection).list_events()
                    if event.event_type == CAPABILITY_INVOCATION_TRACED_EVENT_TYPE
                    and event.payload.get("invocation_id") == result.child_model_invocation_id
                )
                payload = dict(trace.payload)
                payload["invocation_reason"] = "private-corrupt-diagnostic"
                _rewrite_event_payload(connection, trace.id, payload)

            validation = _validate(home, result.job_id)

        self.assertFalse(validation.is_valid)
        self.assertEqual(validation.validation_state, "invalid")
        self.assertIn(
            "child trace result metadata is contradictory.",
            validation.errors,
        )

    def test_strict_child_trace_diagnostic_matrix_is_exact(self) -> None:
        matrices = {
            "succeeded": {
                "invocation_reason": CAPABILITY_INVOCATION_SUCCEEDED_REASON,
                "provider_error_type": None,
                "provider_error_reason": None,
                "response_error": None,
            },
            "provider_failed": {
                "invocation_reason": CAPABILITY_INVOCATION_PROVIDER_FAILED_REASON,
                "provider_error_type": CAPABILITY_INVOCATION_PROVIDER_ERROR_TYPE,
                "provider_error_reason": "provider_failed",
                "response_error": None,
            },
            "response_invalid": {
                "invocation_reason": CAPABILITY_INVOCATION_RESPONSE_INVALID_REASON,
                "provider_error_type": None,
                "provider_error_reason": None,
                "response_error": CAPABILITY_INVOCATION_RESPONSE_INVALID_REASON,
            },
        }
        for state, diagnostics in matrices.items():
            with self.subTest(state=state):
                payload = {"invocation_state": state, **diagnostics}
                self.assertEqual(strict_child_trace_result_semantic_errors(payload), ())
                for field in diagnostics:
                    with self.subTest(state=state, field=field):
                        mutated = dict(payload)
                        mutated[field] = "private-corrupt-diagnostic"
                        self.assertEqual(
                            strict_child_trace_result_semantic_errors(mutated),
                            ("child trace result metadata is contradictory.",),
                        )

    def test_higher_precedence_failure_reason_survives_invalid_child_without_relation(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            home, result = _invoke(Path(tmpdir), behavior="double")
            with closing(connect_database(database_path(home))) as connection:
                _remove_move_relations(connection, result.move_id)
                _rewrite_failure_closure(connection, model_relation_recorded=False)
                _corrupt_started_actor(connection, result.child_model_invocation_id)

            validation = _validate(home, result.job_id)

        self.assertTrue(validation.is_valid)
        self.assertEqual(validation.validation_state, "failed")
        self.assertEqual(validation.reason_code, "bound_model_cardinality_violated")
        self.assertIsNone(validation.relation)
        self.assertIn("model started actor is invalid.", validation.errors)
        self.assertTrue(
            any("no canonical started event" in error for error in validation.errors),
            validation.errors,
        )

    def test_lower_precedence_failure_reason_cannot_mask_invalid_child(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            home, result = _invoke(Path(tmpdir), behavior="invalid_result")
            with closing(connect_database(database_path(home))) as connection:
                _remove_move_relations(connection, result.move_id)
                _rewrite_failure_closure(connection, model_relation_recorded=False)
                _corrupt_started_actor(connection, result.child_model_invocation_id)

            validation = _validate(home, result.job_id)

        self.assertFalse(validation.is_valid)
        self.assertEqual(validation.validation_state, "invalid")
        self.assertEqual(validation.reason_code, AGENT_RUN_LIFECYCLE_INVALID_REASON)
        self.assertIn(
            "failure closure reason violates observable child-fact precedence.",
            validation.errors,
        )

    def test_failure_relation_flag_requires_outer_trace_flag(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            home, result = _invoke(Path(tmpdir), behavior="double")
            with closing(connect_database(database_path(home))) as connection:
                _delete_outer_trace(connection, result.agent_run_invocation_id)
                _rewrite_failure_closure(connection, outer_trace_recorded=False)

            validation = _validate(home, result.job_id)

        self.assertEqual(validation.validation_state, "invalid")
        self.assertIn(
            "failure closure payload is malformed.",
            validation.errors,
        )

    def test_duplicate_lifecycle_event_is_structural_corruption(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            home, result = _invoke(Path(tmpdir), behavior="success")
            with closing(connect_database(database_path(home))) as connection:
                event = next(
                    event
                    for event in SQLiteEventStore(connection).list_events()
                    if event.event_type == JOB_STATE_CHANGED_EVENT_TYPE
                    and event.payload.get("job_id") == result.job_id
                    and event.payload.get("to_state") == "completed"
                )
                SQLiteEventStore(connection).append(
                    event_type=event.event_type,
                    actor_id=event.actor_id,
                    source=event.source,
                    payload=event.payload,
                )

            validation = _validate(home, result.job_id)

        self.assertEqual(validation.validation_state, "invalid")
        self.assertEqual(validation.reason_code, AGENT_RUN_LIFECYCLE_INVALID_REASON)
        self.assertTrue(
            any("lifecycle event count must be exactly 9" in error for error in validation.errors)
        )

    def test_failed_terminal_lifecycle_order_is_exact(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            home, result = _invoke(Path(tmpdir), behavior="zero")
            with closing(connect_database(database_path(home))) as connection:
                events = SQLiteEventStore(connection).list_events()
                move_event = next(
                    event
                    for event in events
                    if event.event_type == MOVE_STATE_CHANGED_EVENT_TYPE
                    and event.payload.get("move_id") == result.move_id
                    and event.payload.get("to_state") == "failed"
                )
                run_event = next(
                    event
                    for event in events
                    if event.event_type == RUN_STATE_CHANGED_EVENT_TYPE
                    and event.payload.get("run_id") == result.run_id
                    and event.payload.get("to_state") == "failed"
                )
                _disable_event_immutability(connection)
                _swap_event_sequences(connection, move_event.id, run_event.id)

            validation = _validate(home, result.job_id)

        self.assertEqual(validation.validation_state, "invalid")
        self.assertIn("lifecycle events are not in canonical order.", validation.errors)

    def test_duplicate_relation_is_rejected_instead_of_selecting_one(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            home, result = _invoke(Path(tmpdir), behavior="success")
            with closing(connect_database(database_path(home))) as connection:
                relations = SQLiteRelationStore(connection)
                relation = _move_relations(connection, result.move_id)[0]
                relations.create_relation(
                    relation_id=str(uuid.uuid4()),
                    relation_type=relation.relation_type,
                    participants=relation.participants,
                    source_event_id=relation.source_event_id,
                    weight=relation.weight,
                    schema_version=relation.schema_version,
                )

            validation = _validate(home, result.job_id)

        self.assertEqual(validation.validation_state, "invalid")
        self.assertTrue(
            any(
                "agent model relation count must be exactly 1" in error
                for error in validation.errors
            )
        )

    def test_relation_touching_malformed_child_is_found_without_current_move_participant(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            home, result = _invoke(Path(tmpdir), behavior="success")
            with closing(connect_database(database_path(home))) as connection:
                _rewind_completed_to_running(connection, result, remove_relation=False)
                relation = _move_relations(connection, result.move_id)[0]
                connection.execute(
                    """
                    UPDATE relation_participants
                    SET target_id = ?
                    WHERE relation_id = ? AND position = 1
                    """,
                    ("foreign-move", relation.id),
                )
                _corrupt_started_actor(connection, result.child_model_invocation_id)

            validation = _validate(home, result.job_id)

        self.assertEqual(validation.validation_state, "invalid")
        self.assertEqual(validation.reason_code, AGENT_RUN_LIFECYCLE_INVALID_REASON)
        self.assertTrue(
            any("preterminal agent model relations found" in error for error in validation.errors),
            validation.errors,
        )

    def test_relation_touching_move_is_found_when_intent_no_longer_matches_parent(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            home, result = _invoke(Path(tmpdir), behavior="success")
            with closing(connect_database(database_path(home))) as connection:
                _rewind_completed_to_running(connection, result, remove_relation=False)
                intent = next(
                    event
                    for event in SQLiteEventStore(connection).list_events()
                    if event.event_type == AGENT_RUN_MODEL_INFERENCE_INTENT_EVENT_TYPE
                )
                payload = dict(intent.payload)
                payload.update(
                    {
                        "agent_run_invocation_id": "foreign-agent-run",
                        "job_id": "foreign-job",
                        "run_id": "foreign-run",
                        "move_id": "foreign-move",
                    }
                )
                _rewrite_event_payload(connection, intent.id, payload)

            validation = _validate(home, result.job_id)

        self.assertEqual(validation.validation_state, "invalid")
        self.assertEqual(validation.reason_code, AGENT_RUN_LIFECYCLE_INVALID_REASON)
        self.assertTrue(
            any("preterminal agent model relations found" in error for error in validation.errors),
            validation.errors,
        )

    def test_targeted_malformed_job_is_invalid_and_sanitized(self) -> None:
        secret = "TOP-SECRET-RUNTIME-CONTENT"
        with tempfile.TemporaryDirectory() as tmpdir:
            home, result = _invoke(Path(tmpdir), behavior="success")
            with closing(connect_database(database_path(home))) as connection:
                connection.execute(
                    "UPDATE jobs SET payload_json = ? WHERE id = ?",
                    (encode_canonical_json({"secret": secret}), result.job_id),
                )

            validation = _validate(home, result.job_id)

        self.assertEqual(validation.validation_state, "invalid")
        self.assertEqual(validation.reason_code, AGENT_RUN_LIFECYCLE_INVALID_REASON)
        self.assertNotIn(secret, repr(validation))

    def test_reader_exception_is_unavailable_not_structural_corruption(self) -> None:
        class UnavailableRuntime:
            def get_job(self, job_id: str):
                raise RuntimeError(f"private read failure for {job_id}")

        validation = validate_agent_run_facts(
            runtime=UnavailableRuntime(),  # type: ignore[arg-type]
            events=object(),  # type: ignore[arg-type]
            relations=object(),  # type: ignore[arg-type]
            job_id="job-1",
        )

        self.assertFalse(validation.is_valid)
        self.assertEqual(validation.validation_state, "unavailable")
        self.assertEqual(validation.reason_code, AGENT_RUN_FACTS_UNAVAILABLE_REASON)
        self.assertEqual(validation.errors, ("agent run durable facts could not be read.",))
        self.assertNotIn("private read failure", repr(validation))

    def test_unrelated_unmaterializable_event_is_conservatively_unavailable(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            home, result = _invoke(Path(tmpdir), behavior="success")
            with closing(connect_database(database_path(home))) as connection:
                connection.execute("PRAGMA ignore_check_constraints = ON")
                # The fixture deliberately damages the ledger. JSON expression
                # indexes otherwise reject it before the reader is exercised.
                indexes = connection.execute(
                    "SELECT name FROM sqlite_master WHERE type='index' "
                    "AND tbl_name='events' AND lower(sql) LIKE '%json%'"
                ).fetchall()
                for (name,) in indexes:
                    connection.execute('DROP INDEX "' + name.replace('"', '""') + '"')
                # Its JSON-reading projection trigger also rejects corrupt input
                # before the validator can observe the deliberately damaged row.
                connection.execute("DROP TRIGGER corpus_event_insert")
                connection.execute(
                    """
                    INSERT INTO events (id, event_type, actor_id, source, payload_json)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    (
                        str(uuid.uuid4()),
                        JOB_CREATED_EVENT_TYPE,
                        CALLER_PLUGIN_ID,
                        RUNTIME_EVENT_SOURCE,
                        "not-json-and-not-this-operation",
                    ),
                )

            validation = _validate(home, result.job_id)

        self.assertEqual(validation.validation_state, "unavailable")
        self.assertEqual(validation.reason_code, AGENT_RUN_FACTS_UNAVAILABLE_REASON)
        self.assertNotEqual(validation.reason_code, AGENT_RUN_LIFECYCLE_INVALID_REASON)


class AgentCandidateWindowTests(unittest.TestCase):
    def test_same_child_foreign_parent_and_orphan_relation_match_full_inventory(self):
        with tempfile.TemporaryDirectory() as directory:
            home, result = _invoke(Path(directory), behavior="success")
            with closing(connect_database(database_path(home))) as connection:
                events = SQLiteEventStore(connection)
                inventory = events.list_events_by_type(
                    event_types=(
                        AGENT_RUN_MODEL_INFERENCE_INTENT_EVENT_TYPE,
                        "kernel.relation.created",
                    )
                )
                intent = next(
                    event
                    for event in inventory
                    if event.event_type == AGENT_RUN_MODEL_INFERENCE_INTENT_EVENT_TYPE
                )
                relation = next(
                    event
                    for event in inventory
                    if event.payload.get("relation_type") == AGENT_RUN_MODEL_INFERENCE_RELATION_TYPE
                )
                for label, event, payload in (
                    (
                        "foreign child reuse",
                        intent,
                        dict(intent.payload)
                        | {
                            "agent_run_invocation_id": "foreign",
                            "job_id": "foreign",
                            "run_id": "foreign",
                            "move_id": "foreign",
                        },
                    ),
                    (
                        "orphan relation",
                        relation,
                        dict(relation.payload) | {"relation_id": "orphan"},
                    ),
                ):
                    with self.subTest(label=label):
                        events.append(
                            event_type=event.event_type,
                            actor_id=event.actor_id,
                            source=event.source,
                            payload=payload,
                        )
                        full_reader = SimpleNamespace(
                            list_events_by_type=events.list_events_by_type,
                            get_event=events.get_event,
                        )
                        full = validate_agent_run_facts(
                            runtime=SQLiteRuntimeStore(connection),
                            events=full_reader,
                            relations=SQLiteRelationStore(connection),
                            job_id=result.job_id,
                        )
                        scoped = validate_agent_run_facts(
                            runtime=SQLiteRuntimeStore(connection),
                            events=events,
                            relations=SQLiteRelationStore(connection),
                            job_id=result.job_id,
                        )
                        self.assertEqual(scoped, full)
                        self.assertEqual(scoped.validation_state, "invalid")
                self.assertTrue(
                    any("orphan agent model relation" in error for error in scoped.errors)
                )

    def test_memory_same_operation_foreign_parent_and_late_duplicate_remain_visible(self):
        parent = SimpleNamespace(
            job_metadata={"agent_run_invocation_id": "parent"},
            job=SimpleNamespace(id="job"),
            run=SimpleNamespace(id="run"),
            move=SimpleNamespace(id="move"),
        )
        with tempfile.TemporaryDirectory() as directory:
            home = initialized_home(Path(directory))
            with closing(connect_database(database_path(home))) as connection:
                events = SQLiteEventStore(connection)

                def append(kind, **payload):
                    return events.append(
                        event_type=kind,
                        actor_id="fixture.actor",
                        source="fixture.test",
                        payload=payload,
                    )

                # Irrelevant operations are excluded; contradictory same-operation
                # evidence is still read, even after a complete first page.
                append(
                    MEMORY_OPERATION_INTENT_RECORDED_EVENT_TYPE,
                    parent_operation_id="foreign",
                    operation_id="unrelated",
                )
                expected = [
                    append(
                        MEMORY_OPERATION_INTENT_RECORDED_EVENT_TYPE,
                        parent_operation_id="parent",
                        operation_id="recall",
                    )
                ]
                expected.extend(
                    append(
                        MEMORY_OPERATION_OUTCOME_RECORDED_EVENT_TYPE,
                        parent_operation_id="parent",
                        operation_id="recall",
                    )
                    for _ in range(256)
                )
                expected.append(
                    append(
                        MEMORY_OPERATION_OUTCOME_RECORDED_EVENT_TYPE,
                        parent_operation_id="foreign",
                        operation_id="recall",
                    )
                )
                expected.append(
                    append(
                        MEMORY_OPERATION_INTENT_RECORDED_EVENT_TYPE,
                        parent_operation_id="parent",
                        operation_id="non-recall",
                    )
                )
                actual = read_agent_candidates(
                    events, parent=parent, event_types=_MEMORY_AWARE_AGENT_FACT_EVENT_TYPES
                )
                self.assertEqual(actual, tuple(expected))

    def test_window_read_failure_is_unavailable_and_sanitized(self):
        with tempfile.TemporaryDirectory() as directory:
            home, result = _invoke(Path(directory), behavior="success")
            with patch.object(
                SQLiteEventStore,
                "read_event_windows",
                side_effect=RuntimeError("private read details"),
            ):
                validation = _validate(home, result.job_id)
        self.assertEqual(validation.validation_state, "unavailable")
        self.assertNotIn("private read details", repr(validation))


def _invoke(root: Path, *, behavior: str):
    source_root = root / "plugins"
    write_fixture_plugins(source_root, behavior=behavior)
    home = initialized_home(root)
    activate_fixture_plugins(home, source_root)
    grant_fixture_authority(home, source_root)
    result = invoke_fixture(home, source_root)
    if result.job_id is None or result.run_id is None or result.move_id is None:
        raise AssertionError(f"fixture did not create a lifecycle: {result}")
    return home, result


def _validate(home: Path, job_id: str):
    with closing(connect_readonly_database(database_path(home))) as connection:
        return validate_agent_run_facts(
            runtime=SQLiteRuntimeStore(connection),
            events=SQLiteEventStore(connection),
            relations=SQLiteRelationStore(connection),
            job_id=job_id,
        )


def _validate_running(home: Path, job_id: str):
    with closing(connect_readonly_database(database_path(home))) as connection:
        return validate_agent_run_running_prefix(
            runtime=SQLiteRuntimeStore(connection),
            events=SQLiteEventStore(connection),
            relations=SQLiteRelationStore(connection),
            job_id=job_id,
        )


def _operation_lifecycle_events(home: Path, result):
    identifiers = {result.job_id, result.run_id, result.move_id}
    with closing(connect_readonly_database(database_path(home))) as connection:
        return tuple(
            event
            for event in SQLiteEventStore(connection).list_events()
            if event.event_type in _RUNTIME_EVENT_TYPES
            and any(value in identifiers for value in event.payload.values())
        )


def _delete_child_terminal_and_trace(connection, child_invocation_id: str | None) -> None:
    if child_invocation_id is None:
        raise AssertionError("fixture has no child invocation id")
    events = SQLiteEventStore(connection).list_events()
    event_ids = [
        event.id
        for event in events
        if event.payload.get("invocation_id") == child_invocation_id
        and event.event_type
        in {MODEL_INVOCATION_COMPLETED_EVENT_TYPE, CAPABILITY_INVOCATION_TRACED_EVENT_TYPE}
    ]
    _delete_fixture_events(connection, event_ids)


def _corrupt_started_actor(connection, child_invocation_id: str | None) -> None:
    if child_invocation_id is None:
        raise AssertionError("fixture has no child invocation id")
    _disable_event_immutability(connection)
    event = next(
        event
        for event in SQLiteEventStore(connection).list_events()
        if event.event_type == MODEL_INVOCATION_STARTED_EVENT_TYPE
        and event.payload.get("invocation_id") == child_invocation_id
    )
    connection.execute(
        "UPDATE events SET actor_id = ? WHERE id = ?",
        ("foreign.plugin", event.id),
    )


def _rewrite_failure_closure(connection, **changes: bool) -> None:
    event = next(
        event
        for event in SQLiteEventStore(connection).list_events()
        if event.event_type == AGENT_RUN_FAILURE_CLOSURE_EVENT_TYPE
    )
    payload = dict(event.payload)
    payload.update(changes)
    _rewrite_event_payload(connection, event.id, payload)


def _delete_outer_trace(connection, invocation_id: str | None) -> None:
    if invocation_id is None:
        raise AssertionError("fixture has no parent invocation id")
    _disable_event_immutability(connection)
    event = next(
        event
        for event in SQLiteEventStore(connection).list_events()
        if event.event_type == CAPABILITY_INVOCATION_TRACED_EVENT_TYPE
        and event.payload.get("invocation_id") == invocation_id
    )
    _delete_fixture_events(connection, (event.id,))


def _rewrite_event_payload(connection, event_id: str, payload: dict[str, object]) -> None:
    _disable_event_immutability(connection)
    connection.execute(
        "UPDATE events SET payload_json = ? WHERE id = ?",
        (encode_canonical_json(payload), event_id),
    )


def _swap_event_sequences(connection, left_id: str, right_id: str) -> None:
    left_sequence = connection.execute(
        "SELECT sequence FROM events WHERE id = ?", (left_id,)
    ).fetchone()[0]
    right_sequence = connection.execute(
        "SELECT sequence FROM events WHERE id = ?", (right_id,)
    ).fetchone()[0]
    temporary_sequence = connection.execute("SELECT MAX(sequence) + 100 FROM events").fetchone()[0]
    with _rebuild_event_projections(connection):
        connection.execute(
            "UPDATE events SET sequence = ? WHERE id = ?", (temporary_sequence, left_id)
        )
        connection.execute("UPDATE events SET sequence = ? WHERE id = ?", (left_sequence, right_id))
        connection.execute("UPDATE events SET sequence = ? WHERE id = ?", (right_sequence, left_id))


if __name__ == "__main__":
    unittest.main()
