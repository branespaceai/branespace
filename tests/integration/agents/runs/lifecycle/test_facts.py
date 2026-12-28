from __future__ import annotations

import tempfile
import unittest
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
    AGENT_RUN_INTERRUPTED_REASON,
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
    _remove_move_relations,
    _rewind_completed_to_running,
)
from tests.support.agents.runs.invocation_fixtures import invoked_caller
from tests.support.plugins.lifecycle import (
    CALLER_PLUGIN_ID,
    initialized_home,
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
        with (
            invoked_caller() as (home, result),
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
        with invoked_caller() as (home, result):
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

    def test_canonical_failed_restart_facts_have_exact_lifecycle(self) -> None:
        for behavior, expected_reason, relation_expected in (
            ("zero", "bound_model_not_attempted", False),
            ("double", "bound_model_cardinality_violated", True),
        ):
            with (
                self.subTest(behavior=behavior),
                invoked_caller(behavior=behavior) as (home, result),
            ):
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
        with invoked_caller() as (home, result):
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

    def test_completed_child_rejects_failed_terminal_error_metadata(self) -> None:
        with invoked_caller() as (home, result):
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

    def test_lower_precedence_failure_reason_cannot_mask_invalid_child(self) -> None:
        with invoked_caller(behavior="invalid_result") as (home, result):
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
        with invoked_caller(behavior="double") as (home, result):
            with closing(connect_database(database_path(home))) as connection:
                _delete_outer_trace(connection, result.agent_run_invocation_id)
                _rewrite_failure_closure(connection, outer_trace_recorded=False)

            validation = _validate(home, result.job_id)

        self.assertEqual(validation.validation_state, "invalid")
        self.assertIn(
            "failure closure payload is malformed.",
            validation.errors,
        )

    def test_targeted_malformed_job_is_invalid_and_sanitized(self) -> None:
        secret = "TOP-SECRET-RUNTIME-CONTENT"
        with invoked_caller() as (home, result):
            with closing(connect_database(database_path(home))) as connection:
                connection.execute(
                    "UPDATE jobs SET payload_json = ? WHERE id = ?",
                    (encode_canonical_json({"secret": secret}), result.job_id),
                )

            validation = _validate(home, result.job_id)

        self.assertEqual(validation.validation_state, "invalid")
        self.assertEqual(validation.reason_code, AGENT_RUN_LIFECYCLE_INVALID_REASON)
        self.assertNotIn(secret, repr(validation))


class AgentCandidateWindowTests(unittest.TestCase):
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
        with (
            invoked_caller() as (home, result),
            patch.object(
                SQLiteEventStore,
                "read_event_windows",
                side_effect=RuntimeError("private read details"),
            ),
        ):
            validation = _validate(home, result.job_id)
        self.assertEqual(validation.validation_state, "unavailable")
        self.assertNotIn("private read details", repr(validation))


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


if __name__ == "__main__":
    unittest.main()
