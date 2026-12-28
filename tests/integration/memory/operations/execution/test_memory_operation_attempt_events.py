from __future__ import annotations

import inspect
import tempfile
import unittest
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch

import branespace.app.services.memory.operation_authority.invocation_events as invocation_events
from branespace.app.services.memory.operation_authority.invocation_events import (
    _MEMORY_OPERATION_INVOCATION_FACT_OUTCOME_UNKNOWN_REASON,
    _MemoryOperationInvocationFactUnavailable,
    _ProvenMemoryOperationIntent,
    _record_memory_observe_persistence_denied_outcome,
    _record_memory_operation_intent,
    _record_memory_operation_outcome,
)
from branespace.data_layer.sqlite.database.manager import (
    database_path,
)
from branespace.data_layer.sqlite.substrate.events.store import (
    SQLiteEventStore,
    read_events_by_type,
)
from branespace.kernel.domain.memory.memory_operation_invocations import (
    MEMORY_OBSERVE_SUCCEEDED_REASON,
    MEMORY_OPERATION_INTENT_RECORDED_EVENT_TYPE,
    MEMORY_OPERATION_OUTCOME_RECORDED_EVENT_TYPE,
    MEMORY_RECALL_SUCCEEDED_REASON,
)
from branespace.kernel.ports.substrate.transactions import (
    TransactionCommitOutcomeUnknownError,
    TransactionOutcomeUnknownError,
)
from tests.support.memory.operations import operation_plans as plan_fixtures

_PARENT_OPERATION_ID = "218447b1-d832-4ad3-b46e-23b912f44275"
_OPERATION_IDS = (
    "9f4602f6-eab2-4886-b416-84cd6aa4aed2",
    "527ba924-0323-4ff7-84c1-dfca487b6b54",
    "3460d7bb-bb6c-42eb-808b-a8d0e1083799",
    "f95ea13b-50f2-4377-9a4c-d578f0b25efd",
)
_CONTENT_SENTINEL = "private prompt sentinel 830f2"
_VECTOR_SENTINEL = "AACAPwAAgD8AAIA/private-vector-830f2"
_SCORE_SENTINEL = "0.991830f2"
_PRIVATE_ID_SENTINEL = "private-memory-row-830f2"
_PROVIDER_BODY_SENTINEL = "provider-body-830f2"
_DIAGNOSTIC_SENTINEL = "Traceback: private provider exploded 830f2"


class MemoryOperationAttemptEventTests(unittest.TestCase):
    def test_private_surface_has_only_the_three_narrow_writer_signatures(self) -> None:
        self.assertEqual(invocation_events.__all__, ())
        self.assertEqual(
            tuple(inspect.signature(_record_memory_operation_intent).parameters),
            (
                "app_home",
                "operation_id",
                "parent_operation_id",
                "participant",
                "participant_snapshot",
                "runtime_snapshot",
            ),
        )
        self.assertEqual(
            tuple(inspect.signature(_record_memory_operation_outcome).parameters),
            (
                "intent",
                "outcome_state",
                "outcome_reason",
                "recall_item_count",
                "observe_disposition",
            ),
        )
        self.assertEqual(
            tuple(inspect.signature(_record_memory_observe_persistence_denied_outcome).parameters),
            (
                "app_home",
                "operation_id",
                "parent_operation_id",
                "participant",
                "participant_snapshot",
                "runtime_snapshot",
            ),
        )
        for function in (
            _record_memory_operation_intent,
            _record_memory_operation_outcome,
            _record_memory_observe_persistence_denied_outcome,
        ):
            self.assertTrue(function.__name__.startswith("_"))
            self.assertTrue(
                all(
                    parameter.kind is inspect.Parameter.KEYWORD_ONLY
                    for parameter in inspect.signature(function).parameters.values()
                )
            )
        self.assertTrue(_ProvenMemoryOperationIntent.__name__.startswith("_"))
        self.assertTrue(_MemoryOperationInvocationFactUnavailable.__name__.startswith("_"))

    def test_missing_exact_intent_rolls_back_outcome_and_burns_claimed_token(self) -> None:
        with _fixture() as (fixture, observe, _recall):
            intent = _record_intent(fixture, observe)
            with (
                patch.object(SQLiteEventStore, "list_events_by_type", return_value=()),
                self.assertRaises(_MemoryOperationInvocationFactUnavailable),
            ):
                _observe_success(intent)

            with self.assertRaises(_MemoryOperationInvocationFactUnavailable):
                _observe_success(intent)
            self.assertEqual(
                tuple(event.event_type for event in _memory_events(fixture.app_home)),
                (MEMORY_OPERATION_INTENT_RECORDED_EVENT_TYPE,),
            )

    def test_lost_outcome_acknowledgement_is_unknown_committed_and_non_retryable(self) -> None:
        with _fixture() as (fixture, _observe, recall):
            intent = _record_intent(fixture, recall)
            provider = fixture.runtime._publication_metadata.storage_provider
            original = type(provider).phase_session

            @contextmanager
            def lose_acknowledgement(owner, **options):
                with original(owner, **options) as phase:
                    yield phase
                raise TransactionCommitOutcomeUnknownError("Fixture acknowledgement lost.")

            with (
                patch.object(type(provider), "phase_session", new=lose_acknowledgement),
                self.assertRaises(TransactionOutcomeUnknownError) as raised,
            ):
                _recall_success(intent, item_count=1)

            self.assertEqual(
                str(raised.exception),
                _MEMORY_OPERATION_INVOCATION_FACT_OUTCOME_UNKNOWN_REASON,
            )
            with self.assertRaises(_MemoryOperationInvocationFactUnavailable):
                _recall_success(intent, item_count=1)
            self.assertEqual(
                tuple(event.event_type for event in _memory_events(fixture.app_home)),
                (
                    MEMORY_OPERATION_INTENT_RECORDED_EVENT_TYPE,
                    MEMORY_OPERATION_OUTCOME_RECORDED_EVENT_TYPE,
                ),
            )


@contextmanager
def _fixture():
    with tempfile.TemporaryDirectory() as tmpdir:
        fixture = plan_fixtures._build_fixture(Path(tmpdir))
        with fixture.runtime:
            observe = plan_fixtures._prepare_observe_participant(
                fixture, plan_fixtures._observe_selection(fixture, provider_number=1, ordinal=0)
            )
            recall = plan_fixtures._prepare_recall_participant(
                fixture, plan_fixtures._recall_selection(fixture, provider_number=1, ordinal=1)
            )
            yield fixture, observe, recall


def _record_intent(fixture, participant, *, operation_id=_OPERATION_IDS[0]):
    return _record_memory_operation_intent(
        runtime_snapshot=fixture.runtime,
        app_home=fixture.app_home,
        operation_id=operation_id,
        parent_operation_id=_PARENT_OPERATION_ID,
        participant=participant,
    )


def _recall_success(intent, *, item_count):
    return _record_memory_operation_outcome(
        intent=intent,
        outcome_state="success",
        outcome_reason=MEMORY_RECALL_SUCCEEDED_REASON,
        recall_item_count=item_count,
        observe_disposition=None,
    )


def _observe_success(intent):
    return _record_memory_operation_outcome(
        intent=intent,
        outcome_state="success",
        outcome_reason=MEMORY_OBSERVE_SUCCEEDED_REASON,
        recall_item_count=None,
        observe_disposition="retained",
    )


def _memory_events(app_home: Path):
    return read_events_by_type(
        database_path(app_home),
        event_types=(
            MEMORY_OPERATION_INTENT_RECORDED_EVENT_TYPE,
            MEMORY_OPERATION_OUTCOME_RECORDED_EVENT_TYPE,
        ),
    )


def _assert_metadata_only(test: unittest.TestCase, events) -> None:
    forbidden_fields = {
        "content",
        "content_hash",
        "diagnostics",
        "embedding",
        "handle",
        "private_id",
        "prompt",
        "provider_body",
        "score",
        "text",
        "vector",
    }
    forbidden_values = (
        _CONTENT_SENTINEL,
        _VECTOR_SENTINEL,
        _SCORE_SENTINEL,
        _PRIVATE_ID_SENTINEL,
        _PROVIDER_BODY_SENTINEL,
        _DIAGNOSTIC_SENTINEL,
    )
    for event in events:
        test.assertEqual(set(event.payload) & forbidden_fields, set())
        rendered = repr(dict(event.payload))
        for value in forbidden_values:
            test.assertNotIn(value, rendered)
