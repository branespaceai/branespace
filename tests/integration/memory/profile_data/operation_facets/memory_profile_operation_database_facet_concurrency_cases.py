from __future__ import annotations

import tempfile
from contextlib import suppress
from pathlib import Path
from threading import Event, Thread
from typing import Any
from unittest.mock import patch

from branespace.app.services.memory.operation_coordination.active_generation import (
    admission as active_generation_admission,
)
from branespace.app.services.memory.operation_coordination.active_generation import (
    custody_types as active_generation_custody,
)
from branespace.app.services.memory.operation_coordination.active_generation import (
    profile_database_admission,
)
from branespace.app.services.memory.operation_coordination.active_generation.admission import (
    _MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
)
from branespace.app.services.memory.operation_databases.profile_database_facets import (
    _MemoryProfileOperationDatabaseContext,
    _MemoryProfileOperationDatabaseFacetUnavailable,
    _open_memory_profile_operation_database_facet,
    _prepare_memory_observe_profile_database_facet,
)
from branespace.app.services.memory.provider_databases import (
    commands as provider_database_commands,
)
from branespace.plugin_api.memory.corpus_v1 import MemoryCorpusUnavailable
from tests.support.memory.profiles.profile_coordination import (
    _build_join_fixture,
    _prepare_joined,
)

from .memory_profile_operation_database_facet_support import (
    _assert_known_committed_write_snapshot,
    _assert_profile_facet_unavailable,
    _claim_observe_lane,
    _corpus_binding,
    _profile_provider_database_custody,
    _read_memory_items,
    _release_and_stop,
    _retain_memory_item,
    _set_exact_authority,
)


class _MemoryProfileOperationDatabaseFacetConcurrencyCases:
    def test_pre_reservation_close_cannot_overtake_exact_transaction_registration(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            joined = _build_join_fixture(
                Path(tmpdir),
                recall_count=0,
                observe_count=2,
                with_memory_provider_databases=True,
            )
            owner = other = None
            custodies: tuple[Any, ...] = ()
            lanes: tuple[Any, ...] = ()
            operation = None
            provider_thread: Thread | None = None
            close_thread: Thread | None = None
            reserve_entered = Event()
            release_reserve = Event()
            capsule_close_entered = Event()
            release_capsule_close = Event()
            post_reservation_precheck_started = Event()
            release_post_reservation_precheck = Event()
            classifier_completed = Event()
            close_started = Event()
            close_finished = Event()
            transaction_finished = Event()
            shared: dict[str, Any] = {}
            released = [False, False]
            sibling_marker = "sibling-after-pre-reservation-close"
            raw_failure = RuntimeError("raw reserved-transaction currentness failure")
            try:
                other, owner = _prepare_joined(joined)
                owner._claim_for_fanout()
                custodies = owner._ordered_lane_execution_custodies_for_fanout()
                self.assertEqual(len(custodies), 2)
                admitted_lanes = []
                for custody in custodies:
                    participant, _operation_nonce = (
                        custody._participant_and_operation_nonce_for_fanout(
                            _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                            prepared_owner=owner,
                        )
                    )
                    _set_exact_authority(joined, participant, active=True)
                    custody._claim_for_observe_execution(
                        _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                        prepared_owner=owner,
                    )
                    admitted_lanes.append(
                        custody._admitted_lane_for_effect(
                            _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                            prepared_owner=owner,
                        )
                    )
                lanes = tuple(admitted_lanes)

                prepared = _prepare_memory_observe_profile_database_facet(
                    prepared_owner=owner,
                    lane_custody=custodies[0],
                    admitted_lane=lanes[0],
                )
                operation = _open_memory_profile_operation_database_facet(
                    prepared, corpus_binding=_corpus_binding(prepared)
                )

                capsule_type = (
                    active_generation_custody._VolatileMemoryProfilePlanCoordinationCapsule
                )
                original_reserve = (
                    capsule_type._reserve_profile_provider_database_transaction_for_claimed_effect
                )
                original_capsule_close = (
                    capsule_type._close_profile_provider_database_for_claimed_effect
                )
                original_database_precheck = (
                    profile_database_admission._validate_memory_profile_provider_database_link
                )
                original_classifier = (
                    capsule_type._settle_exact_profile_provider_database_failure_custody
                )

                def pause_capsule_reserve_at_entry(
                    capsule: Any,
                    *args: Any,
                    **kwargs: Any,
                ) -> bool:
                    if not reserve_entered.is_set():
                        shared["transaction_attempt"] = kwargs["transaction_attempt"]
                        reserve_entered.set()
                        if not release_reserve.wait(timeout=10):
                            raise AssertionError("capsule transaction reserve was not released")
                    return original_reserve(capsule, *args, **kwargs)

                def pause_capsule_close_at_entry(
                    capsule: Any,
                    *args: Any,
                    **kwargs: Any,
                ) -> Any:
                    if not capsule_close_entered.is_set():
                        capsule_close_entered.set()
                        if not release_capsule_close.wait(timeout=10):
                            raise AssertionError("capsule close was not released")
                    return original_capsule_close(capsule, *args, **kwargs)

                def pause_post_reservation_precheck(**link: Any) -> None:
                    database_custody = _profile_provider_database_custody(owner, ordinal=0)
                    transaction_attempt = shared.get("transaction_attempt")
                    if (
                        transaction_attempt is None
                        or database_custody.transaction_attempt is not transaction_attempt
                        or post_reservation_precheck_started.is_set()
                    ):
                        original_database_precheck(**link)
                        return
                    self.assertIs(link["prepared"], database_custody.prepared)
                    post_reservation_precheck_started.set()
                    if not release_post_reservation_precheck.wait(timeout=10):
                        raise AssertionError("post-reservation currentness check was not released")
                    raise raw_failure

                def record_exact_transaction_classification(
                    capsule: Any,
                    *args: Any,
                    **kwargs: Any,
                ) -> bool:
                    result = original_classifier(capsule, *args, **kwargs)
                    if kwargs.get("transaction_attempt") is not None:
                        shared["classifier_result"] = result
                        classifier_completed.set()
                    return result

                callback_called = False

                def forbidden_provider_callback(_database: Any) -> None:
                    nonlocal callback_called
                    callback_called = True

                def run_reserved_transaction() -> None:
                    try:
                        operation.__enter__()
                        shared["context"] = operation.provider_context
                        shared["transaction_result"] = operation.provider_context.with_transaction(
                            forbidden_provider_callback
                        )
                    except BaseException as error:
                        shared["transaction_error"] = error
                    finally:
                        transaction_finished.set()

                def close_outer_facet() -> None:
                    close_started.set()
                    try:
                        shared["close_snapshot"] = operation.interrupt_and_revoke()
                    except BaseException as error:
                        shared["close_error"] = error
                    finally:
                        close_finished.set()

                with (
                    patch.object(
                        capsule_type,
                        "_reserve_profile_provider_database_transaction_for_claimed_effect",
                        new=pause_capsule_reserve_at_entry,
                    ),
                    patch.object(
                        capsule_type,
                        "_close_profile_provider_database_for_claimed_effect",
                        new=pause_capsule_close_at_entry,
                    ),
                    patch.object(
                        profile_database_admission,
                        "_validate_memory_profile_provider_database_link",
                        new=pause_post_reservation_precheck,
                    ),
                    patch.object(
                        capsule_type,
                        "_settle_exact_profile_provider_database_failure_custody",
                        new=record_exact_transaction_classification,
                    ),
                ):
                    provider_thread = Thread(target=run_reserved_transaction, daemon=True)
                    provider_thread.start()
                    self.assertTrue(reserve_entered.wait(timeout=10))

                    outer_lock_acquired = operation._lock.acquire(blocking=False)
                    if outer_lock_acquired:
                        operation._lock.release()
                    self.assertFalse(outer_lock_acquired)
                    before_reservation = _profile_provider_database_custody(owner, ordinal=0)
                    self.assertEqual(before_reservation.state, "active")
                    self.assertIsNone(before_reservation.transaction_attempt)

                    close_thread = Thread(target=close_outer_facet, daemon=True)
                    close_thread.start()
                    self.assertTrue(close_started.wait(timeout=10))
                    self.assertFalse(close_finished.is_set())
                    self.assertFalse(capsule_close_entered.is_set())
                    self.assertIsNone(before_reservation.transaction_attempt)

                    release_reserve.set()
                    self.assertTrue(capsule_close_entered.wait(timeout=10))
                    self.assertTrue(post_reservation_precheck_started.wait(timeout=10))
                    reserved = _profile_provider_database_custody(owner, ordinal=0)
                    self.assertEqual(reserved.state, "active")
                    self.assertIs(
                        reserved.transaction_attempt,
                        shared["transaction_attempt"],
                    )
                    self.assertFalse(close_finished.is_set())
                    self.assertFalse(callback_called)

                    release_capsule_close.set()
                    self.assertTrue(close_finished.wait(timeout=10))
                    close_thread.join(timeout=10)
                    self.assertFalse(close_thread.is_alive())
                    self.assertNotIn("close_error", shared)
                    snapshot = shared["close_snapshot"]
                    self.assertTrue(snapshot.revoked)
                    self.assertFalse(snapshot.outcome_unknown)
                    self.assertEqual(snapshot.sessions, ())

                    custodies[0]._release_after_invocation(
                        _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                        prepared_owner=owner,
                    )
                    released[0] = True
                    tombstone = _profile_provider_database_custody(owner, ordinal=0)
                    self.assertEqual(tombstone.state, "spent_pending_transaction")
                    self.assertIsNone(tombstone.activation_attempt)
                    self.assertIsNone(tombstone.prepared)
                    self.assertIsNone(tombstone.operation)
                    self.assertIs(tombstone.snapshot, snapshot)
                    self.assertIs(
                        tombstone.transaction_attempt,
                        shared["transaction_attempt"],
                    )
                    owner._revalidate_for_fanout()

                    release_post_reservation_precheck.set()
                    self.assertTrue(classifier_completed.wait(timeout=10))
                    self.assertTrue(shared["classifier_result"])
                    self.assertTrue(transaction_finished.wait(timeout=10))
                    provider_thread.join(timeout=10)
                    self.assertFalse(provider_thread.is_alive())

                self.assertFalse(callback_called)
                self.assertNotIn("transaction_result", shared)
                self.assertIsInstance(
                    shared.get("transaction_error"),
                    _MemoryProfileOperationDatabaseFacetUnavailable,
                )
                self.assertNotIn(str(raw_failure), str(shared["transaction_error"]))
                spent = _profile_provider_database_custody(owner, ordinal=0)
                self.assertEqual(spent.state, "spent")
                self.assertIsNone(spent.activation_attempt)
                self.assertIsNone(spent.prepared)
                self.assertIsNone(spent.operation)
                self.assertIsNone(spent.snapshot)
                self.assertIsNone(spent.transaction_attempt)
                _assert_profile_facet_unavailable(
                    self,
                    lambda: shared["context"].with_transaction(lambda _database: None),
                )

                owner._revalidate_for_fanout()
                sibling_prepared = _prepare_memory_observe_profile_database_facet(
                    prepared_owner=owner,
                    lane_custody=custodies[1],
                    admitted_lane=lanes[1],
                )
                sibling_operation = _open_memory_profile_operation_database_facet(
                    sibling_prepared, corpus_binding=_corpus_binding(sibling_prepared)
                )
                with sibling_operation:
                    self.assertEqual(
                        sibling_operation.provider_context.with_transaction(
                            lambda database: _retain_memory_item(database, sibling_marker)
                        ),
                        1,
                    )
                _assert_known_committed_write_snapshot(self, sibling_operation.snapshot)
                self.assertEqual(
                    _read_memory_items(
                        joined,
                        lanes[1].participant.provider.provider_plugin_id,
                    ),
                    (sibling_marker,),
                )
                owner._revalidate_for_fanout()

                custodies[1]._release_after_invocation(
                    _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                    prepared_owner=owner,
                )
                released[1] = True
                owner._revalidate_for_fanout()
            finally:
                release_reserve.set()
                release_capsule_close.set()
                release_post_reservation_precheck.set()
                for thread in (provider_thread, close_thread):
                    if thread is not None:
                        thread.join(timeout=10)
                if owner is not None:
                    for ordinal, custody in enumerate(custodies):
                        if released[ordinal]:
                            continue
                        with suppress(BaseException):
                            custody._release_after_invocation(
                                _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                                prepared_owner=owner,
                            )
                _release_and_stop(joined, owner=owner, other=other, custody=None)

    def test_outer_close_waits_for_in_flight_profile_activation(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            joined = _build_join_fixture(
                Path(tmpdir),
                recall_count=0,
                observe_count=1,
                with_memory_provider_databases=True,
            )
            owner = other = custody = None
            activation_completed = Event()
            release_activation = Event()
            close_started = Event()
            close_finished = Event()
            enter_finished = Event()
            shared: dict[str, Any] = {}
            enter_thread: Thread | None = None
            close_thread: Thread | None = None
            try:
                owner, other, custody, lane = _claim_observe_lane(joined)
                prepared = _prepare_memory_observe_profile_database_facet(
                    prepared_owner=owner,
                    lane_custody=custody,
                    admitted_lane=lane,
                )
                operation = _open_memory_profile_operation_database_facet(
                    prepared, corpus_binding=_corpus_binding(prepared)
                )
                custody_type = type(custody)
                activation_method_name = (
                    "_activate_profile_provider_database_"
                    "and_retain_terminal_claim_for_claimed_effect"
                )
                original_activate = getattr(custody_type, activation_method_name)
                original_open = profile_database_admission._open_memory_profile_provider_database
                original_context_init = _MemoryProfileOperationDatabaseContext.__init__

                def capture_task_7_operation(prepared_database: Any, **kwargs: Any) -> Any:
                    task_7_operation = original_open(prepared_database, **kwargs)
                    shared["task_7_operation"] = task_7_operation
                    return task_7_operation

                def activate_then_pause(
                    lane_custody: Any,
                    *args: Any,
                    **kwargs: Any,
                ) -> Any:
                    terminal_claim = original_activate(lane_custody, *args, **kwargs)
                    task_7_operation = shared["task_7_operation"]
                    shared["task_7_context"] = task_7_operation.provider_context
                    activation_completed.set()
                    if not release_activation.wait(timeout=10):
                        raise AssertionError("in-flight profile activation was not released")
                    return terminal_claim

                def capture_outer_context(
                    context: _MemoryProfileOperationDatabaseContext,
                    invoke: Any,
                ) -> None:
                    original_context_init(context, invoke)
                    shared["outer_context"] = context

                def enter_operation() -> None:
                    try:
                        shared["enter_result"] = operation.__enter__()
                    except BaseException as error:
                        shared["enter_error"] = error
                    finally:
                        enter_finished.set()

                def close_operation() -> None:
                    close_started.set()
                    try:
                        shared["close_snapshot"] = operation.interrupt_and_revoke()
                    except BaseException as error:
                        shared["close_error"] = error
                    finally:
                        close_finished.set()

                with (
                    patch.object(
                        profile_database_admission,
                        "_open_memory_profile_provider_database",
                        new=capture_task_7_operation,
                    ),
                    patch.object(
                        custody_type,
                        activation_method_name,
                        new=activate_then_pause,
                    ),
                    patch.object(
                        _MemoryProfileOperationDatabaseContext,
                        "__init__",
                        new=capture_outer_context,
                    ),
                ):
                    enter_thread = Thread(target=enter_operation, daemon=True)
                    enter_thread.start()
                    self.assertTrue(activation_completed.wait(timeout=10))

                    close_thread = Thread(target=close_operation, daemon=True)
                    close_thread.start()
                    self.assertTrue(close_started.wait(timeout=10))
                    close_finished_before_activation_release = close_finished.wait(timeout=0.25)

                    release_activation.set()
                    self.assertTrue(enter_finished.wait(timeout=10))
                    self.assertTrue(close_finished.wait(timeout=10))
                    for thread in (enter_thread, close_thread):
                        thread.join(timeout=10)
                        self.assertFalse(thread.is_alive())

                self.assertFalse(close_finished_before_activation_release)
                self.assertNotIn("enter_error", shared)
                self.assertNotIn("close_error", shared)
                self.assertIs(shared.get("enter_result"), operation)
                snapshot = shared.get("close_snapshot")
                self.assertIsNotNone(snapshot)
                self.assertIs(snapshot, operation.snapshot)
                self.assertTrue(snapshot.revoked)
                self.assertFalse(snapshot.outcome_unknown)
                self.assertEqual(snapshot.sessions, ())
                self.assertNotIn(lane.participant.selection.provider_id, repr(snapshot))
                self.assertNotIn(str(joined.fixture.memory.app_home), repr(snapshot))

                task_7_operation = shared["task_7_operation"]
                task_7_context = shared["task_7_context"]
                outer_context = shared["outer_context"]
                self.assertIs(task_7_operation.snapshot, snapshot)
                task_7_callback_called = False

                def forbidden_task_7_callback(_database: Any) -> None:
                    nonlocal task_7_callback_called
                    task_7_callback_called = True

                with self.assertRaises(MemoryCorpusUnavailable) as raised:
                    task_7_context.with_transaction(forbidden_task_7_callback)
                self.assertEqual(
                    str(raised.exception),
                    "Memory corpus operation is unavailable.",
                )
                self.assertIsNone(raised.exception.__cause__)
                self.assertFalse(task_7_callback_called)
                _assert_profile_facet_unavailable(
                    self,
                    lambda: outer_context.with_transaction(lambda _database: None),
                )
                _assert_profile_facet_unavailable(self, lambda: operation.provider_context)

                _set_exact_authority(joined, lane.participant, active=False)
                _set_exact_authority(joined, lane.participant, active=True)
                _assert_profile_facet_unavailable(
                    self,
                    lambda: outer_context.with_transaction(lambda _database: None),
                )
                with self.assertRaises(MemoryCorpusUnavailable):
                    task_7_context.with_transaction(forbidden_task_7_callback)
                self.assertFalse(task_7_callback_called)
                self.assertIs(operation.snapshot, snapshot)
            finally:
                release_activation.set()
                for thread in (enter_thread, close_thread):
                    if thread is not None:
                        thread.join(timeout=10)
                _release_and_stop(joined, owner=owner, other=other, custody=custody)

    def test_forged_loser_terminal_claim_cannot_consume_revoked_winner_evidence(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            joined = _build_join_fixture(
                Path(tmpdir),
                recall_count=0,
                observe_count=1,
                with_memory_provider_databases=True,
            )
            owner = other = custody = None
            try:
                owner, other, custody, lane = _claim_observe_lane(joined)
                prepared = _prepare_memory_observe_profile_database_facet(
                    prepared_owner=owner,
                    lane_custody=custody,
                    admitted_lane=lane,
                )
                winner = _open_memory_profile_operation_database_facet(
                    prepared, corpus_binding=_corpus_binding(prepared)
                )
                loser = _open_memory_profile_operation_database_facet(
                    prepared, corpus_binding=_corpus_binding(prepared)
                )
                winner.__enter__()
                self.assertEqual(
                    winner.provider_context.with_transaction(
                        lambda database: _retain_memory_item(database, "terminal-claim-winner")
                    ),
                    1,
                )
                owner._revoke()

                loser._entered = True
                loser._activated = True
                loser._terminal_claim = object.__new__(
                    active_generation_admission._MemoryProfileProviderDatabaseActivationAttempt
                )
                _assert_profile_facet_unavailable(self, loser.freeze_and_revoke)

                winner_snapshot = winner.freeze_and_revoke()
                _assert_known_committed_write_snapshot(self, winner_snapshot)
                self.assertEqual(
                    _read_memory_items(joined, lane.participant.provider.provider_plugin_id),
                    ("terminal-claim-winner",),
                )
            finally:
                _release_and_stop(joined, owner=owner, other=other, custody=custody)

    def test_facet_close_publishes_frozen_evidence_while_capsule_revoke_pauses(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            joined = _build_join_fixture(
                Path(tmpdir),
                recall_count=0,
                observe_count=1,
                with_memory_provider_databases=True,
            )
            owner = other = custody = None
            lower_frozen = Event()
            facet_capsule_close_started = Event()
            release_capsule_publication = Event()
            owner_failures: list[BaseException] = []
            close_results: list[Any] = []
            close_failures: list[BaseException] = []
            lower_snapshots: list[Any] = []
            facet_close_completed = Event()
            owner_thread: Thread | None = None
            close_thread: Thread | None = None
            try:
                owner, other, custody, lane = _claim_observe_lane(joined)
                prepared = _prepare_memory_observe_profile_database_facet(
                    prepared_owner=owner,
                    lane_custody=custody,
                    admitted_lane=lane,
                )
                operation = _open_memory_profile_operation_database_facet(
                    prepared, corpus_binding=_corpus_binding(prepared)
                )
                operation.__enter__()
                retained_context = operation.provider_context
                self.assertEqual(
                    retained_context.with_transaction(
                        lambda database: _retain_memory_item(
                            database, "facet-publishes-during-capsule-revoke"
                        )
                    ),
                    1,
                )

                database_operation_type = (
                    provider_database_commands._MemoryProfileProviderDatabaseOperation
                )
                original_interrupt = database_operation_type.interrupt_and_revoke
                capsule_type = (
                    active_generation_custody._VolatileMemoryProfilePlanCoordinationCapsule
                )
                original_capsule_close = (
                    capsule_type._close_profile_provider_database_for_claimed_effect
                )

                def interrupt_then_pause_first_publication(task_7_operation: Any) -> Any:
                    snapshot = original_interrupt(task_7_operation)
                    lower_snapshots.append(snapshot)
                    if not lower_frozen.is_set():
                        lower_frozen.set()
                        if not release_capsule_publication.wait(timeout=30):
                            raise AssertionError("capsule snapshot publication was not released")
                    return snapshot

                def mark_facet_capsule_close(
                    capsule: Any,
                    *args: Any,
                    **kwargs: Any,
                ) -> Any:
                    facet_capsule_close_started.set()
                    return original_capsule_close(capsule, *args, **kwargs)

                def revoke_owner() -> None:
                    try:
                        owner._revoke()
                    except BaseException as error:
                        owner_failures.append(error)

                def close_profile_facet() -> None:
                    try:
                        close_results.append(operation.freeze_and_revoke())
                    except BaseException as error:
                        close_failures.append(error)
                    finally:
                        facet_close_completed.set()

                with (
                    patch.object(
                        provider_database_commands._MemoryProfileProviderDatabaseOperation,
                        "interrupt_and_revoke",
                        new=interrupt_then_pause_first_publication,
                    ),
                    patch.object(
                        capsule_type,
                        "_close_profile_provider_database_for_claimed_effect",
                        new=mark_facet_capsule_close,
                    ),
                ):
                    owner_thread = Thread(target=revoke_owner, daemon=True)
                    owner_thread.start()
                    self.assertTrue(lower_frozen.wait(timeout=10))

                    close_thread = Thread(target=close_profile_facet, daemon=True)
                    close_thread.start()
                    self.assertTrue(facet_capsule_close_started.wait(timeout=10))

                    self.assertTrue(facet_close_completed.wait(timeout=10))
                    close_thread.join(timeout=10)
                    self.assertFalse(close_thread.is_alive())
                    self.assertEqual(close_failures, [])
                    self.assertEqual(len(lower_snapshots), 1)
                    self.assertEqual(len(close_results), 1)
                    self.assertIs(close_results[0], lower_snapshots[0])
                    _assert_known_committed_write_snapshot(self, close_results[0])

                    release_capsule_publication.set()
                    owner_thread.join(timeout=10)
                    self.assertFalse(owner_thread.is_alive())

                self.assertEqual(owner_failures, [])
                self.assertEqual(close_failures, [])
                self.assertEqual(len(lower_snapshots), 1)
                self.assertEqual(len(close_results), 1)
                returned_snapshot = close_results[0]
                retained_snapshot = operation.snapshot
                self.assertIs(returned_snapshot, retained_snapshot)
                _assert_known_committed_write_snapshot(self, lower_snapshots[0])
                _assert_known_committed_write_snapshot(self, returned_snapshot)
                self.assertEqual(
                    _read_memory_items(joined, lane.participant.provider.provider_plugin_id),
                    ("facet-publishes-during-capsule-revoke",),
                )
                _assert_profile_facet_unavailable(
                    self,
                    lambda: retained_context.with_transaction(lambda _database: None),
                )
            finally:
                release_capsule_publication.set()
                for thread in (close_thread, owner_thread):
                    if thread is not None:
                        thread.join(timeout=10)
                _release_and_stop(joined, owner=owner, other=other, custody=custody)
