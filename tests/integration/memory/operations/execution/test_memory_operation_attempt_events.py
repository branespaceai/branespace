from __future__ import annotations

import inspect
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

import branespace.app.services.memory.operation_authority.invocation_events as invocation_events
from branespace.app.services.memory.operation_authority.invocation_events import (
    _MEMORY_OPERATION_INVOCATION_FACT_OUTCOME_UNKNOWN_REASON,
    _MEMORY_OPERATION_INVOCATION_FACT_UNAVAILABLE_REASON,
    _memory_operation_intent_draft_values,
    _MemoryOperationInvocationFactUnavailable,
    _prepare_memory_operation_intent_draft,
    _prove_memory_operation_intent_draft,
    _ProvenMemoryOperationIntent,
    _record_memory_observe_persistence_denied_outcome,
    _record_memory_operation_intent,
    _record_memory_operation_outcome,
    _take_memory_operation_outcome_draft,
)
from branespace.data_layer.sqlite.database.manager import (
    connect_existing_database,
    database_path,
)
from branespace.data_layer.sqlite.substrate.events.store import (
    SQLiteEventStore,
    read_events_by_type,
)
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.memory.memory_operation_invocations import (
    MEMORY_OBSERVE_PERSISTENCE_DENIED_REASON,
    MEMORY_OBSERVE_SUCCEEDED_REASON,
    MEMORY_OPERATION_EVENT_SOURCE,
    MEMORY_OPERATION_INTENT_RECORDED_EVENT_TYPE,
    MEMORY_OPERATION_OUTCOME_RECORDED_EVENT_TYPE,
    MEMORY_RECALL_SUCCEEDED_REASON,
    parse_memory_operation_intent_payload,
    parse_memory_operation_outcome_payload,
)
from branespace.kernel.ports.substrate.transactions import (
    TransactionCommitOutcomeUnknownError,
    TransactionOutcomeUnknownError,
    TransactionRollbackOutcomeUnknownError,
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
    def fixture(self, root):
        result = _fixture(root)
        self.addCleanup(result[0].runtime.close)
        return result

    def test_audit_requires_published_owner_and_never_selects_an_independent_store(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture, observe, _ = self.fixture(Path(tmpdir))
            before = _memory_events(fixture.app_home)
            with patch(
                "branespace.app.runtime.storage.selection.select_core_storage",
                side_effect=AssertionError("Independent audit owner"),
            ):
                with self.assertRaises(_MemoryOperationInvocationFactUnavailable):
                    _record_memory_operation_intent(
                        app_home=fixture.app_home,
                        operation_id=_OPERATION_IDS[0],
                        parent_operation_id=_PARENT_OPERATION_ID,
                        participant=observe,
                    )
                self.assertEqual(_memory_events(fixture.app_home), before)
                intent = _record_memory_operation_intent(
                    app_home=fixture.app_home,
                    operation_id=_OPERATION_IDS[0],
                    parent_operation_id=_PARENT_OPERATION_ID,
                    participant=observe,
                    runtime_snapshot=fixture.runtime,
                )
                _observe_success(intent)
                publication = fixture.runtime._publication_metadata
                with publication.storage_provider.session(readonly=True) as session:
                    session.history.require_current(publication.history)
            self.assertEqual(len(_memory_events(fixture.app_home)), len(before) + 2)

    def test_outcome_uses_current_operation_facts_without_rereading_intent(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture, observe, _ = self.fixture(Path(tmpdir))
            intent = _record_memory_operation_intent(
                runtime_snapshot=fixture.runtime, app_home=fixture.app_home,
                operation_id=_OPERATION_IDS[0], parent_operation_id=_PARENT_OPERATION_ID,
                participant=observe,
            )
            original = SQLiteEventStore.get_event
            reads = []

            def current_receipt(store, event_id):
                self.assertNotEqual(event_id, intent._intent_event.id)
                reads.append(event_id)
                return original(store, event_id)

            with patch.object(SQLiteEventStore, "get_event", current_receipt):
                outcome = _observe_success(intent)
            self.assertEqual(reads, [outcome.id])
            self.assertEqual(len(_memory_events(fixture.app_home)), 2)

    def test_changed_operation_intent_still_refuses_outcome_from_facts(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture, observe, _ = self.fixture(Path(tmpdir))
            intent = _record_memory_operation_intent(
                runtime_snapshot=fixture.runtime, app_home=fixture.app_home,
                operation_id=_OPERATION_IDS[0], parent_operation_id=_PARENT_OPERATION_ID,
                participant=observe,
            )
            original = invocation_events._facts_for_operation_id

            def changed_facts(*args, **kwargs):
                intents, outcomes = original(*args, **kwargs)
                return tuple(replace(event, id=_OPERATION_IDS[1]) for event in intents), outcomes

            with (
                patch.object(invocation_events, "_facts_for_operation_id", changed_facts),
                self.assertRaises(_MemoryOperationInvocationFactUnavailable),
            ):
                _observe_success(intent)
            self.assertEqual(len(_memory_events(fixture.app_home)), 1)

    def test_caller_owned_transactions_can_split_exact_intent_effect_and_outcome(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture, _observe, recall = self.fixture(Path(tmpdir))
            draft = _prepare_memory_operation_intent_draft(
                app_home=fixture.app_home,
                operation_id=_OPERATION_IDS[0],
                parent_operation_id=_PARENT_OPERATION_ID,
                participant=recall,
            )
            actor_id, intent_payload = _memory_operation_intent_draft_values(draft)
            connection = connect_existing_database(database_path(fixture.app_home))
            try:
                events = SQLiteEventStore(connection)
                transactions = SQLiteUnitOfWork(connection)
                with transactions.transaction() as scope:
                    transactions.require_active(scope)
                    intent_event = events.append(
                        event_type=MEMORY_OPERATION_INTENT_RECORDED_EVENT_TYPE,
                        actor_id=actor_id,
                        source=MEMORY_OPERATION_EVENT_SOURCE,
                        payload=intent_payload,
                    )
                self.assertEqual(events.get_event(intent_event.id), intent_event)
                intent = _prove_memory_operation_intent_draft(
                    draft=draft,
                    intent_event=intent_event,
                )

                written = _record_memory_operation_outcome(
                    intent=intent,
                    outcome_state="success",
                    outcome_reason=MEMORY_RECALL_SUCCEEDED_REASON,
                    recall_item_count=0,
                    observe_disposition=None,
                )
                outcome_payload = _take_memory_operation_outcome_draft(intent)

                self.assertIsNone(written)
                self.assertEqual(len(_memory_events(fixture.app_home)), 1)
                self.assertIsNotNone(outcome_payload)
                assert outcome_payload is not None
                with transactions.transaction() as scope:
                    transactions.require_active(scope)
                    outcome_event = events.append(
                        event_type=MEMORY_OPERATION_OUTCOME_RECORDED_EVENT_TYPE,
                        actor_id=actor_id,
                        source=MEMORY_OPERATION_EVENT_SOURCE,
                        payload=outcome_payload,
                    )
                self.assertEqual(events.get_event(outcome_event.id), outcome_event)
                self.assertEqual(len(_memory_events(fixture.app_home)), 2)
                _assert_metadata_only(self, _memory_events(fixture.app_home))
            finally:
                connection.close()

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

    def test_observe_and_recall_facts_are_exact_ordered_and_metadata_only(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture, observe, recall = self.fixture(Path(tmpdir))
            observe_intent = _record_memory_operation_intent(
                runtime_snapshot=fixture.runtime,
                app_home=fixture.app_home / ".",
                operation_id=_OPERATION_IDS[0],
                parent_operation_id=_PARENT_OPERATION_ID,
                participant=observe,
            )
            observe_outcome = _record_memory_operation_outcome(
                intent=observe_intent,
                outcome_state="success",
                outcome_reason=MEMORY_OBSERVE_SUCCEEDED_REASON,
                recall_item_count=None,
                observe_disposition="retained",
            )
            recall_intent = _record_memory_operation_intent(
                runtime_snapshot=fixture.runtime,
                app_home=fixture.app_home,
                operation_id=_OPERATION_IDS[1],
                parent_operation_id=_PARENT_OPERATION_ID,
                participant=recall,
            )
            recall_outcome = _record_memory_operation_outcome(
                intent=recall_intent,
                outcome_state="success",
                outcome_reason=MEMORY_RECALL_SUCCEEDED_REASON,
                recall_item_count=2,
                observe_disposition=None,
            )

            events = _memory_events(fixture.app_home)
            self.assertEqual(
                tuple(event.event_type for event in events),
                (
                    MEMORY_OPERATION_INTENT_RECORDED_EVENT_TYPE,
                    MEMORY_OPERATION_OUTCOME_RECORDED_EVENT_TYPE,
                    MEMORY_OPERATION_INTENT_RECORDED_EVENT_TYPE,
                    MEMORY_OPERATION_OUTCOME_RECORDED_EVENT_TYPE,
                ),
            )
            self.assertEqual(events[1], observe_outcome)
            self.assertEqual(events[3], recall_outcome)
            self.assertLess(events[0].sequence, events[1].sequence)
            self.assertLess(events[2].sequence, events[3].sequence)
            self.assertEqual(
                parse_memory_operation_intent_payload(events[0].payload),
                events[0].payload,
            )
            self.assertEqual(
                parse_memory_operation_outcome_payload(events[3].payload),
                events[3].payload,
            )
            self.assertEqual(events[0].actor_id, observe.binding.caller_plugin_id)
            self.assertEqual(events[2].actor_id, recall.binding.caller_plugin_id)
            self.assertTrue(all(event.source == MEMORY_OPERATION_EVENT_SOURCE for event in events))
            _assert_metadata_only(self, events)
            self.assertEqual(plan_fixtures._total_calls(fixture), 0)

    def test_persistence_denied_is_observe_only_standalone_and_fixed(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture, observe, recall = self.fixture(Path(tmpdir))
            omitted = _record_memory_observe_persistence_denied_outcome(
                runtime_snapshot=fixture.runtime,
                app_home=fixture.app_home,
                operation_id=_OPERATION_IDS[0],
                parent_operation_id=_PARENT_OPERATION_ID,
                participant=observe,
            )

            self.assertEqual(omitted.event_type, MEMORY_OPERATION_OUTCOME_RECORDED_EVENT_TYPE)
            self.assertEqual(omitted.payload["outcome_state"], "omitted")
            self.assertEqual(
                omitted.payload["outcome_reason"],
                MEMORY_OBSERVE_PERSISTENCE_DENIED_REASON,
            )
            self.assertIsNone(omitted.payload["recall_item_count"])
            self.assertIsNone(omitted.payload["observe_disposition"])
            self.assertEqual(_memory_events(fixture.app_home), (omitted,))

            with self.assertRaises(_MemoryOperationInvocationFactUnavailable):
                _record_memory_observe_persistence_denied_outcome(
                    runtime_snapshot=fixture.runtime,
                    app_home=fixture.app_home,
                    operation_id=_OPERATION_IDS[1],
                    parent_operation_id=_PARENT_OPERATION_ID,
                    participant=recall,  # type: ignore[arg-type]
                )
            self.assertEqual(_memory_events(fixture.app_home), (omitted,))
            self.assertEqual(plan_fixtures._total_calls(fixture), 0)

    def test_committed_intent_is_unknown_when_writer_release_fails(self) -> None:
        from contextlib import contextmanager

        with tempfile.TemporaryDirectory() as tmpdir:
            fixture, observe, _ = self.fixture(Path(tmpdir))
            provider = fixture.runtime._publication_metadata.storage_provider
            original = type(provider).phase_session

            @contextmanager
            def failed_release(owner, **options):
                with original(owner, **options) as phase:
                    yield phase
                if not options.get("readonly", False):
                    raise RuntimeError("fixture writer release acknowledgement lost")

            with (
                patch.object(type(provider), "phase_session", failed_release),
                self.assertRaises(TransactionOutcomeUnknownError),
            ):
                _record_memory_operation_intent(
                    runtime_snapshot=fixture.runtime,
                    app_home=fixture.app_home,
                    operation_id=_OPERATION_IDS[0],
                    parent_operation_id=_PARENT_OPERATION_ID,
                    participant=observe,
                )
            events = _memory_events(fixture.app_home)
            self.assertEqual(len(events), 1)
            self.assertEqual(events[0].event_type, MEMORY_OPERATION_INTENT_RECORDED_EVENT_TYPE)
            self.assertEqual(events[0].payload["operation_id"], _OPERATION_IDS[0])
            self.assertEqual(plan_fixtures._total_calls(fixture), 0)

    def test_audit_expectation_requires_fresh_writer_admission_before_any_append(self) -> None:
        from contextlib import contextmanager
        from uuid import uuid4

        from branespace.kernel.ports.agents.conversation_storage import ConversationStorageError

        for defect in ("stale_history", "withdrawn_provider"):
            with self.subTest(defect=defect), tempfile.TemporaryDirectory() as tmpdir:
                fixture, observe, _ = self.fixture(Path(tmpdir))
                publication = fixture.runtime._publication_metadata
                provider, history = publication.storage_provider, publication.history
                if defect == "stale_history":
                    history_id = str(uuid4())
                    history = replace(
                        history,
                        history_id=history_id,
                        identity=replace(history.identity, history_id=history_id),
                    )
                runtime = replace(
                    fixture.runtime,
                    _publication_metadata=replace(publication, history=history),
                )
                with patch.object(
                    type(provider), "session", side_effect=AssertionError("Audit expectation read"),
                ):
                    captured = invocation_events._capture_event_storage(fixture.app_home, runtime)
                self.assertEqual(captured, (provider, history))
                original = type(provider).phase_session
                writer_pins = []

                @contextmanager
                def admitted(
                    owner, *, writer_pins=writer_pins, defect=defect, original=original, **options
                ):
                    writer_pins.append(options.get("expected_history"))
                    if defect == "withdrawn_provider":
                        raise ConversationStorageError("Fixture provider was withdrawn.")
                    with original(owner, **options) as phase:
                        yield phase

                with (
                    patch.object(type(provider), "phase_session", admitted),
                    patch.object(SQLiteEventStore, "append_in_current_transaction") as append,
                    self.assertRaises(_MemoryOperationInvocationFactUnavailable),
                ):
                    _record_memory_operation_intent(
                        runtime_snapshot=runtime,
                        app_home=fixture.app_home,
                        operation_id=_OPERATION_IDS[0],
                        parent_operation_id=_PARENT_OPERATION_ID,
                        participant=observe,
                    )
                self.assertEqual(writer_pins, [history])
                append.assert_not_called()
                self.assertEqual(_memory_events(fixture.app_home), ())
                self.assertEqual(plan_fixtures._total_calls(fixture), 0)

    def test_false_writer_or_receipt_cleanup_is_unknown_without_repeating_append(self):
        from contextlib import contextmanager
        from types import SimpleNamespace

        for readonly in (False, True):
            with self.subTest(readonly=readonly), tempfile.TemporaryDirectory() as tmpdir:
                fixture, observe, _ = self.fixture(Path(tmpdir))
                provider = fixture.runtime._publication_metadata.storage_provider
                original = type(provider).phase_session
                phases = []

                @contextmanager
                def false_cleanup(
                    selected, _original=original, _phases=phases, _readonly=readonly, **kwargs
                ):
                    with _original(selected, **kwargs) as owner:
                        session = owner._session
                        yield owner
                    _phases.append(kwargs.get("readonly", False))
                    if kwargs.get("readonly", False) is _readonly:
                        session._fact_cleanup_receipt = SimpleNamespace(confirmed=False)

                with (
                    patch.object(type(provider), "phase_session", false_cleanup),
                    self.assertRaises(TransactionOutcomeUnknownError),
                ):
                    _record_memory_operation_intent(
                        runtime_snapshot=fixture.runtime,
                        app_home=fixture.app_home,
                        operation_id=_OPERATION_IDS[0],
                        parent_operation_id=_PARENT_OPERATION_ID,
                        participant=observe,
                    )
                self.assertEqual(phases, [False, True] if readonly else [False])
                events = _memory_events(fixture.app_home)
                self.assertEqual(len(events), 1)
                self.assertEqual(events[0].event_type, MEMORY_OPERATION_INTENT_RECORDED_EVENT_TYPE)
                self.assertEqual(plan_fixtures._total_calls(fixture), 0)

    def test_lost_and_mismatched_post_commit_intent_readbacks_are_unknown(self) -> None:
        for readback in ("lost", "mismatched"):
            with self.subTest(readback=readback), tempfile.TemporaryDirectory() as tmpdir:
                fixture, observe, _recall = self.fixture(Path(tmpdir))
                original_get_event = SQLiteEventStore.get_event

                def faulty_get_event(
                    store,
                    event_id,
                    readback=readback,
                    original_get_event=original_get_event,
                ):
                    event = original_get_event(store, event_id)
                    if (
                        event is not None
                        and event.event_type == MEMORY_OPERATION_INTENT_RECORDED_EVENT_TYPE
                    ):
                        if readback == "lost":
                            return None
                        return next(item for item in store.list_events() if item.id != event_id)
                    return event

                with (
                    patch.object(SQLiteEventStore, "get_event", new=faulty_get_event),
                    self.assertRaises(TransactionOutcomeUnknownError) as raised,
                ):
                    _record_memory_operation_intent(
                        runtime_snapshot=fixture.runtime,
                        app_home=fixture.app_home,
                        operation_id=_OPERATION_IDS[0],
                        parent_operation_id=_PARENT_OPERATION_ID,
                        participant=observe,
                    )

                self.assertEqual(
                    str(raised.exception),
                    _MEMORY_OPERATION_INVOCATION_FACT_OUTCOME_UNKNOWN_REASON,
                )
                self.assertEqual(
                    tuple(event.event_type for event in _memory_events(fixture.app_home)),
                    (MEMORY_OPERATION_INTENT_RECORDED_EVENT_TYPE,),
                )

    def test_mismatched_transactional_append_fact_rolls_back_as_unavailable(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture, observe, _recall = self.fixture(Path(tmpdir))
            append = SQLiteEventStore.append

            def mismatched_append(store, **values):
                written = append(store, **values)
                if written.event_type == MEMORY_OPERATION_INTENT_RECORDED_EVENT_TYPE:
                    return replace(written, actor_id="invalid.fixture.actor")
                return written

            with (
                patch.object(SQLiteEventStore, "append", new=mismatched_append),
                self.assertRaises(_MemoryOperationInvocationFactUnavailable) as raised,
            ):
                _record_memory_operation_intent(
                    runtime_snapshot=fixture.runtime,
                    app_home=fixture.app_home,
                    operation_id=_OPERATION_IDS[0],
                    parent_operation_id=_PARENT_OPERATION_ID,
                    participant=observe,
                )

            self.assertEqual(
                str(raised.exception),
                _MEMORY_OPERATION_INVOCATION_FACT_UNAVAILABLE_REASON,
            )
            self.assertEqual(_memory_events(fixture.app_home), ())

    def test_transaction_outcome_uncertainty_uses_one_fixed_classification(self) -> None:
        for error_type in (
            TransactionCommitOutcomeUnknownError,
            TransactionRollbackOutcomeUnknownError,
        ):
            with (
                self.subTest(error_type=error_type.__name__),
                tempfile.TemporaryDirectory() as tmpdir,
            ):
                fixture, observe, _recall = self.fixture(Path(tmpdir))
                private_detail = f"PRIVATE {error_type.__name__} {tmpdir}"

                with (
                    patch.object(
                        SQLiteUnitOfWork,
                        "transaction",
                        side_effect=error_type(private_detail),
                    ),
                    self.assertRaises(TransactionOutcomeUnknownError) as raised,
                ):
                    _record_memory_operation_intent(
                        runtime_snapshot=fixture.runtime,
                        app_home=fixture.app_home,
                        operation_id=_OPERATION_IDS[0],
                        parent_operation_id=_PARENT_OPERATION_ID,
                        participant=observe,
                    )

                self.assertEqual(
                    str(raised.exception),
                    _MEMORY_OPERATION_INVOCATION_FACT_OUTCOME_UNKNOWN_REASON,
                )
                self.assertNotIn(private_detail, str(raised.exception))
                self.assertIsNone(raised.exception.__cause__)
                self.assertTrue(raised.exception.__suppress_context__)

    def test_missing_exact_intent_rolls_back_outcome_and_burns_claimed_token(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture, observe, _recall = self.fixture(Path(tmpdir))
            intent = _record_memory_operation_intent(
                runtime_snapshot=fixture.runtime,
                app_home=fixture.app_home,
                operation_id=_OPERATION_IDS[0],
                parent_operation_id=_PARENT_OPERATION_ID,
                participant=observe,
            )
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

    def test_lost_outcome_confirmation_is_unknown_committed_and_non_retryable(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture, _observe, recall = self.fixture(Path(tmpdir))
            intent = _record_memory_operation_intent(
                runtime_snapshot=fixture.runtime,
                app_home=fixture.app_home,
                operation_id=_OPERATION_IDS[0],
                parent_operation_id=_PARENT_OPERATION_ID,
                participant=recall,
            )
            original_get_event = SQLiteEventStore.get_event

            def lose_confirmation(store, event_id):
                event = original_get_event(store, event_id)
                if (
                    event is not None
                    and event.event_type == MEMORY_OPERATION_OUTCOME_RECORDED_EVENT_TYPE
                ):
                    return None
                return event

            with (
                patch.object(SQLiteEventStore, "get_event", new=lose_confirmation),
                self.assertRaises(TransactionOutcomeUnknownError) as raised,
            ):
                _record_memory_operation_outcome(
                    intent=intent,
                    outcome_state="success",
                    outcome_reason=MEMORY_RECALL_SUCCEEDED_REASON,
                    recall_item_count=1,
                    observe_disposition=None,
                )

            self.assertEqual(
                str(raised.exception),
                _MEMORY_OPERATION_INVOCATION_FACT_OUTCOME_UNKNOWN_REASON,
            )
            with self.assertRaises(_MemoryOperationInvocationFactUnavailable):
                _record_memory_operation_outcome(
                    intent=intent,
                    outcome_state="success",
                    outcome_reason=MEMORY_RECALL_SUCCEEDED_REASON,
                    recall_item_count=1,
                    observe_disposition=None,
                )
            self.assertEqual(
                tuple(event.event_type for event in _memory_events(fixture.app_home)),
                (
                    MEMORY_OPERATION_INTENT_RECORDED_EVENT_TYPE,
                    MEMORY_OPERATION_OUTCOME_RECORDED_EVENT_TYPE,
                ),
            )

    def test_token_is_unforgeable_single_use_and_invalid_candidate_does_not_claim(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture, observe, _recall = self.fixture(Path(tmpdir))
            intent = _record_memory_operation_intent(
                runtime_snapshot=fixture.runtime,
                app_home=fixture.app_home,
                operation_id=_OPERATION_IDS[0],
                parent_operation_id=_PARENT_OPERATION_ID,
                participant=observe,
            )
            forged = object.__new__(_ProvenMemoryOperationIntent)
            with self.assertRaises(_MemoryOperationInvocationFactUnavailable):
                _observe_success(forged)
            with self.assertRaises(TypeError):
                _ProvenMemoryOperationIntent(
                    _guard=object(),
                    app_home=fixture.app_home,
                    operation_id=_OPERATION_IDS[1],
                    parent_operation_id=_PARENT_OPERATION_ID,
                    participant=observe,
                    intent_event=intent._intent_event,
                )

            cross_home = _record_memory_operation_intent(
                runtime_snapshot=fixture.runtime,
                app_home=fixture.app_home,
                operation_id=_OPERATION_IDS[1],
                parent_operation_id=_PARENT_OPERATION_ID,
                participant=observe,
            )
            object.__setattr__(
                cross_home,
                "_app_home",
                fixture.app_home.parent / "foreign-home",
            )
            with self.assertRaises(_MemoryOperationInvocationFactUnavailable):
                _observe_success(cross_home)

            with self.assertRaises(_MemoryOperationInvocationFactUnavailable) as diagnostic:
                _record_memory_operation_outcome(
                    intent=intent,
                    outcome_state="failed",
                    outcome_reason=_DIAGNOSTIC_SENTINEL,
                    recall_item_count=None,
                    observe_disposition=None,
                )
            self.assertEqual(
                str(diagnostic.exception),
                _MEMORY_OPERATION_INVOCATION_FACT_UNAVAILABLE_REASON,
            )
            with self.assertRaises(_MemoryOperationInvocationFactUnavailable) as invalid:
                _record_memory_operation_outcome(
                    intent=intent,
                    outcome_state="omitted",
                    outcome_reason=MEMORY_OBSERVE_PERSISTENCE_DENIED_REASON,
                    recall_item_count=None,
                    observe_disposition=None,
                )
            self.assertEqual(
                str(invalid.exception),
                _MEMORY_OPERATION_INVOCATION_FACT_UNAVAILABLE_REASON,
            )
            outcome = _observe_success(intent)
            self.assertEqual(outcome.payload["observe_disposition"], "retained")
            with self.assertRaises(_MemoryOperationInvocationFactUnavailable):
                _observe_success(intent)

            self.assertEqual(repr(intent), "<proven Memory operation intent>")
            self.assertNotIn(_OPERATION_IDS[0], repr(intent))
            self.assertFalse(any(name for name in dir(intent) if not name.startswith("_")))
            with self.assertRaises(TypeError):
                vars(intent)

            for sentinel in (
                _CONTENT_SENTINEL,
                _VECTOR_SENTINEL,
                _SCORE_SENTINEL,
                _PRIVATE_ID_SENTINEL,
                _PROVIDER_BODY_SENTINEL,
                _DIAGNOSTIC_SENTINEL,
            ):
                self.assertNotIn(
                    sentinel.encode("utf-8"),
                    database_path(fixture.app_home).read_bytes(),
                )
                self.assertNotIn(sentinel, repr(intent))
                self.assertNotIn(sentinel, str(invalid.exception))
            _assert_metadata_only(self, _memory_events(fixture.app_home))
            self.assertEqual(plan_fixtures._total_calls(fixture), 0)


def _fixture(root: Path):
    fixture = plan_fixtures._build_fixture(root)
    observe = plan_fixtures._prepare_observe_participant(
        fixture,
        plan_fixtures._observe_selection(
            fixture,
            provider_number=1,
            ordinal=0,
        ),
    )
    recall = plan_fixtures._prepare_recall_participant(
        fixture,
        plan_fixtures._recall_selection(
            fixture,
            provider_number=1,
            ordinal=1,
        ),
    )
    return fixture, observe, recall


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
