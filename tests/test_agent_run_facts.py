from __future__ import annotations

import tempfile
import unittest
import uuid
from contextlib import closing
from pathlib import Path

from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    connect_readonly_database,
    database_path,
)
from branespace.data_layer.sqlite.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.relations.store import SQLiteRelationStore
from branespace.data_layer.sqlite.runtime.store import SQLiteRuntimeStore
from branespace.data_layer.sqlite.serialization.json_codec import encode_canonical_json
from branespace.kernel.domain.agent_runs import (
    AGENT_RUN_FAILURE_CLOSURE_EVENT_TYPE,
    AGENT_RUN_LIFECYCLE_INVALID_REASON,
    AGENT_RUN_MODEL_INFERENCE_INTENT_EVENT_TYPE,
    AGENT_RUN_MODEL_INFERENCE_RELATION_TYPE,
)
from branespace.kernel.domain.capability_invocation_traces import (
    CAPABILITY_INVOCATION_PROVIDER_ERROR_TYPE,
    CAPABILITY_INVOCATION_PROVIDER_FAILED_REASON,
    CAPABILITY_INVOCATION_RESPONSE_INVALID_REASON,
    CAPABILITY_INVOCATION_SUCCEEDED_REASON,
    CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,
)
from branespace.kernel.domain.model_invocations import (
    MODEL_INVOCATION_COMPLETED_EVENT_TYPE,
    MODEL_INVOCATION_STARTED_EVENT_TYPE,
    MODEL_PROVIDER_ERROR_TYPE,
    MODEL_PROVIDER_FAILED_REASON,
)
from branespace.kernel.domain.runtime import (
    JOB_CREATED_EVENT_TYPE,
    JOB_STATE_CHANGED_EVENT_TYPE,
    MOVE_CREATED_EVENT_TYPE,
    MOVE_STATE_CHANGED_EVENT_TYPE,
    RUN_CREATED_EVENT_TYPE,
    RUN_STATE_CHANGED_EVENT_TYPE,
    RUNTIME_EVENT_SOURCE,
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
from tests.test_agent_run_invocation import (
    CALLER_PLUGIN_ID,
    activate_fixture_plugins,
    grant_fixture_authority,
    initialized_home,
    invoke_fixture,
    write_fixture_plugins,
)

_RUNTIME_EVENT_TYPES = frozenset(
    {
        JOB_CREATED_EVENT_TYPE,
        JOB_STATE_CHANGED_EVENT_TYPE,
        RUN_CREATED_EVENT_TYPE,
        RUN_STATE_CHANGED_EVENT_TYPE,
        MOVE_CREATED_EVENT_TYPE,
        MOVE_STATE_CHANGED_EVENT_TYPE,
    }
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
                "provider_error_reason": CAPABILITY_INVOCATION_PROVIDER_FAILED_REASON,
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


def _disable_event_immutability(connection) -> None:
    connection.execute("DROP TRIGGER IF EXISTS events_no_update")
    connection.execute("DROP TRIGGER IF EXISTS events_no_delete")


def _rewind_completed_to_running(connection, result, *, remove_relation: bool) -> None:
    _disable_event_immutability(connection)
    if remove_relation:
        _remove_move_relations(connection, result.move_id)
    events = SQLiteEventStore(connection).list_events()
    delete_ids = [
        event.id
        for event in events
        if (
            event.event_type == CAPABILITY_INVOCATION_TRACED_EVENT_TYPE
            and event.payload.get("invocation_id") == result.agent_run_invocation_id
        )
        or (
            event.event_type in _RUNTIME_EVENT_TYPES
            and event.payload.get("from_state") == "running"
            and event.payload.get("to_state") == "completed"
            and any(
                event.payload.get(field) == value
                for field, value in (
                    ("job_id", result.job_id),
                    ("run_id", result.run_id),
                    ("move_id", result.move_id),
                )
            )
        )
    ]
    connection.executemany(
        "DELETE FROM events WHERE id = ?", ((event_id,) for event_id in delete_ids)
    )
    connection.execute("UPDATE jobs SET state = 'running' WHERE id = ?", (result.job_id,))
    connection.execute("UPDATE runs SET state = 'running' WHERE id = ?", (result.run_id,))
    connection.execute("UPDATE moves SET state = 'running' WHERE id = ?", (result.move_id,))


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
    connection.executemany(
        "DELETE FROM events WHERE id = ?", ((event_id,) for event_id in event_ids)
    )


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


def _move_relations(connection, move_id: str):
    return SQLiteRelationStore(connection).list_relations_for_target_by_types(
        target_type="move",
        target_id=move_id,
        relation_types=(AGENT_RUN_MODEL_INFERENCE_RELATION_TYPE,),
        limit=100,
    )


def _remove_move_relations(connection, move_id: str) -> None:
    _disable_event_immutability(connection)
    relations = _move_relations(connection, move_id)
    for relation in relations:
        connection.execute("DELETE FROM relations WHERE id = ?", (relation.id,))
        connection.execute("DELETE FROM events WHERE id = ?", (relation.source_event_id,))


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
    connection.execute("DELETE FROM events WHERE id = ?", (event.id,))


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
    connection.execute("UPDATE events SET sequence = ? WHERE id = ?", (temporary_sequence, left_id))
    connection.execute("UPDATE events SET sequence = ? WHERE id = ?", (left_sequence, right_id))
    connection.execute("UPDATE events SET sequence = ? WHERE id = ?", (right_sequence, left_id))


if __name__ == "__main__":
    unittest.main()
