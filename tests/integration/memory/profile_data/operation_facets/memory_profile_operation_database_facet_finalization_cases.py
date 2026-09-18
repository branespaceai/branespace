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
from branespace.app.services.memory.operation_coordination.active_generation.admission import (
    _MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
)
from branespace.app.services.memory.operation_databases.profile_database_facets import (
    _MemoryProfileOperationDatabaseFacetOperation,
    _MemoryProfileOperationDatabaseFacetUnavailable,
    _open_memory_profile_operation_database_facet,
    _prepare_memory_observe_profile_database_facet,
)
from branespace.app.services.memory.provider_databases import (
    commands as database_commands,
)
from branespace.app.services.memory.provider_databases.dtos import (
    MemoryProviderDatabaseSessionMode,
    MemoryProviderDatabaseSessionOutcome,
)
from tests.support.memory.profiles.profile_coordination import (
    _build_join_fixture,
    _prepare_joined,
)

from .memory_profile_operation_database_facet_support import (
    _assert_known_committed_write_snapshot,
    _assert_profile_facet_unavailable,
    _profile_provider_database_custody,
    _read_memory_item_keys,
    _release_and_stop,
    _set_exact_authority,
)


class _MemoryProfileOperationDatabaseFacetFinalizationCases:
    def test_close_terminal_snapshot_wins_while_committed_session_is_finalizing(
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
            finish_reached = Event()
            release_finish = Event()
            finish_completed = Event()
            lower_snapshot_frozen = Event()
            release_capsule_publication = Event()
            transaction_cleanup_started = Event()
            transaction_finished = Event()
            close_finished = Event()
            shared: dict[str, Any] = {}
            lower_snapshots: list[Any] = []
            released = [False, False]
            marker = "committed-before-provisional-close"
            sibling_marker = "sibling-after-provisional-close"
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
                operation = _open_memory_profile_operation_database_facet(prepared)

                controller_type = database_commands.SQLiteMemoryProviderDatabaseController
                original_finish_session = controller_type._finish_session
                task_7_operation_type = database_commands._MemoryProfileProviderDatabaseOperation
                original_task_7_interrupt = task_7_operation_type.interrupt_and_revoke
                original_outer_interrupt_no_raise = (
                    _MemoryProfileOperationDatabaseFacetOperation._interrupt_no_raise
                )

                def pause_first_session_finalization(
                    controller: Any,
                    ordinal: int,
                    outcome: Any,
                    *,
                    stop: bool,
                ) -> None:
                    if not finish_reached.is_set():
                        shared["finish_outcome"] = outcome
                        finish_reached.set()
                        if not release_finish.wait(timeout=10):
                            raise AssertionError("controller session finalization was not released")
                    original_finish_session(
                        controller,
                        ordinal,
                        outcome,
                        stop=stop,
                    )
                    finish_completed.set()

                def freeze_then_pause_capsule_publication(task_7_operation: Any) -> Any:
                    snapshot = original_task_7_interrupt(task_7_operation)
                    lower_snapshots.append(snapshot)
                    if not lower_snapshot_frozen.is_set():
                        lower_snapshot_frozen.set()
                        if not release_capsule_publication.wait(timeout=10):
                            raise AssertionError(
                                "capsule terminal-snapshot publication was not released"
                            )
                    return snapshot

                def mark_transaction_cleanup(outer_operation: Any) -> None:
                    if outer_operation is operation:
                        transaction_cleanup_started.set()
                    original_outer_interrupt_no_raise(outer_operation)

                def run_provider_transaction() -> None:
                    try:
                        operation.__enter__()
                        shared["context"] = operation.provider_context
                        shared["transaction_result"] = operation.provider_context.with_transaction(
                            lambda database: database.execute(
                                "INSERT INTO memory_items(item_key) VALUES (?)",
                                (marker,),
                            )
                        )
                    except BaseException as error:
                        shared["transaction_error"] = error
                    finally:
                        transaction_finished.set()

                def close_outer_facet() -> None:
                    try:
                        shared["close_snapshot"] = operation.interrupt_and_revoke()
                    except BaseException as error:
                        shared["close_error"] = error
                    finally:
                        close_finished.set()

                with (
                    patch.object(
                        controller_type,
                        "_finish_session",
                        new=pause_first_session_finalization,
                    ),
                    patch.object(
                        task_7_operation_type,
                        "interrupt_and_revoke",
                        new=freeze_then_pause_capsule_publication,
                    ),
                    patch.object(
                        _MemoryProfileOperationDatabaseFacetOperation,
                        "_interrupt_no_raise",
                        new=mark_transaction_cleanup,
                    ),
                ):
                    provider_thread = Thread(target=run_provider_transaction, daemon=True)
                    provider_thread.start()
                    self.assertTrue(finish_reached.wait(timeout=10))
                    self.assertEqual(shared["finish_outcome"].value, "known_committed")
                    self.assertFalse(transaction_finished.is_set())

                    close_thread = Thread(target=close_outer_facet, daemon=True)
                    close_thread.start()
                    self.assertTrue(lower_snapshot_frozen.wait(timeout=10))

                    closing = _profile_provider_database_custody(owner, ordinal=0)
                    self.assertEqual(closing.state, "closing")
                    self.assertIsNotNone(closing.activation_attempt)
                    self.assertIsNotNone(closing.prepared)
                    self.assertIsNotNone(closing.operation)
                    self.assertIsNone(closing.snapshot)
                    self.assertIs(
                        type(closing.transaction_attempt),
                        active_generation_admission._MemoryProfileProviderDatabaseTransactionAttempt,
                    )
                    self.assertFalse(close_finished.is_set())

                    release_finish.set()
                    self.assertTrue(finish_completed.wait(timeout=10))
                    self.assertTrue(transaction_cleanup_started.wait(timeout=10))
                    self.assertFalse(transaction_finished.is_set())
                    self.assertFalse(close_finished.is_set())
                    self.assertNotIn("transaction_result", shared)

                    release_capsule_publication.set()
                    for thread in (provider_thread, close_thread):
                        thread.join(timeout=10)
                        self.assertFalse(thread.is_alive())

                self.assertTrue(transaction_finished.is_set())
                self.assertTrue(close_finished.is_set())
                self.assertNotIn("close_error", shared)
                self.assertNotIn("transaction_result", shared)
                self.assertIsInstance(
                    shared.get("transaction_error"),
                    _MemoryProfileOperationDatabaseFacetUnavailable,
                )
                self.assertEqual(len(lower_snapshots), 1)
                snapshot = shared["close_snapshot"]
                self.assertIs(snapshot, lower_snapshots[0])
                self.assertIs(snapshot, operation.snapshot)
                self.assertTrue(snapshot.revoked)
                self.assertTrue(snapshot.outcome_unknown)
                self.assertEqual(len(snapshot.sessions), 1)
                self.assertIs(
                    snapshot.sessions[0].mode,
                    MemoryProviderDatabaseSessionMode.WRITE,
                )
                self.assertIs(
                    snapshot.sessions[0].outcome,
                    MemoryProviderDatabaseSessionOutcome.OUTCOME_UNKNOWN,
                )
                self.assertNotIn(marker, repr(snapshot))
                self.assertEqual(
                    _read_memory_item_keys(
                        joined,
                        lanes[0].participant.provider.provider_plugin_id,
                    ),
                    (marker,),
                )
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
                sibling_operation = _open_memory_profile_operation_database_facet(sibling_prepared)
                with sibling_operation:
                    self.assertEqual(
                        sibling_operation.provider_context.with_transaction(
                            lambda database: database.execute(
                                "INSERT INTO memory_items(item_key) VALUES (?)",
                                (sibling_marker,),
                            )
                        ),
                        1,
                    )
                _assert_known_committed_write_snapshot(self, sibling_operation.snapshot)
                self.assertEqual(
                    _read_memory_item_keys(
                        joined,
                        lanes[1].participant.provider.provider_plugin_id,
                    ),
                    (sibling_marker,),
                )
                owner._revalidate_for_fanout()

                for ordinal, custody in enumerate(custodies):
                    custody._release_after_invocation(
                        _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                        prepared_owner=owner,
                    )
                    released[ordinal] = True
                owner._revalidate_for_fanout()
            finally:
                release_finish.set()
                release_capsule_publication.set()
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

    def test_direct_release_after_success_owns_late_outer_close_without_poison(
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
            released = [False, False]
            marker = "committed-before-direct-release"
            sibling_marker = "sibling-after-successful-direct-release"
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
                operation = _open_memory_profile_operation_database_facet(prepared)
                operation.__enter__()
                retained_context = operation.provider_context
                self.assertEqual(
                    retained_context.with_transaction(
                        lambda database: database.execute(
                            "INSERT INTO memory_items(item_key) VALUES (?)",
                            (marker,),
                        )
                    ),
                    1,
                )
                active = _profile_provider_database_custody(owner, ordinal=0)
                self.assertEqual(active.state, "active")
                self.assertIsNone(active.transaction_attempt)

                custodies[0]._release_after_invocation(
                    _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                    prepared_owner=owner,
                )
                released[0] = True
                spent = _profile_provider_database_custody(owner, ordinal=0)
                self.assertEqual(spent.state, "spent")
                self.assertIsNone(spent.activation_attempt)
                self.assertIsNone(spent.prepared)
                self.assertIsNone(spent.operation)
                self.assertIsNone(spent.snapshot)
                self.assertIsNone(spent.transaction_attempt)
                owner._revalidate_for_fanout()

                self.assertIsNone(operation.freeze_and_revoke())
                self.assertIsNone(operation.interrupt_and_revoke())
                self.assertIsNone(operation.freeze_and_revoke())
                self.assertIsNone(operation.snapshot)
                _assert_profile_facet_unavailable(
                    self,
                    lambda: retained_context.with_transaction(lambda _database: None),
                )
                self.assertEqual(
                    _read_memory_item_keys(
                        joined,
                        lanes[0].participant.provider.provider_plugin_id,
                    ),
                    (marker,),
                )
                owner._revalidate_for_fanout()

                sibling_prepared = _prepare_memory_observe_profile_database_facet(
                    prepared_owner=owner,
                    lane_custody=custodies[1],
                    admitted_lane=lanes[1],
                )
                sibling_operation = _open_memory_profile_operation_database_facet(sibling_prepared)
                with sibling_operation:
                    self.assertEqual(
                        sibling_operation.provider_context.with_transaction(
                            lambda database: database.execute(
                                "INSERT INTO memory_items(item_key) VALUES (?)",
                                (sibling_marker,),
                            )
                        ),
                        1,
                    )
                _assert_known_committed_write_snapshot(self, sibling_operation.snapshot)
                self.assertEqual(
                    _read_memory_item_keys(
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

    def test_failed_transaction_cleanup_reclassifies_direct_release_before_close(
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
            active_classification_completed = Event()
            outer_interrupt_reached = Event()
            release_outer_interrupt = Event()
            transaction_finished = Event()
            shared: dict[str, Any] = {}
            released = [False, False]
            marker = "rolled-back-before-direct-release"
            sibling_marker = "sibling-after-stale-cleanup-classification"
            raw_failure = RuntimeError("raw provider failure before direct release")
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
                operation = _open_memory_profile_operation_database_facet(prepared)
                lane_custody_type = type(custodies[0])
                cleanup_classifier_name = (
                    "_profile_provider_database_failure_is_release_owned_for_claimed_effect"
                )
                original_cleanup_classifier = getattr(
                    lane_custody_type,
                    cleanup_classifier_name,
                )
                original_outer_interrupt = (
                    _MemoryProfileOperationDatabaseFacetOperation._interrupt_no_raise
                )

                def record_active_classification(
                    lane_custody: Any,
                    *args: Any,
                    **kwargs: Any,
                ) -> bool:
                    result = original_cleanup_classifier(lane_custody, *args, **kwargs)
                    if (
                        lane_custody is custodies[0]
                        and not active_classification_completed.is_set()
                    ):
                        shared["active_classification"] = result
                        active_classification_completed.set()
                    return result

                def pause_before_outer_interrupt(outer_operation: Any) -> None:
                    if outer_operation is operation and not outer_interrupt_reached.is_set():
                        outer_interrupt_reached.set()
                        if not release_outer_interrupt.wait(timeout=10):
                            raise AssertionError("outer interrupt was not released")
                    original_outer_interrupt(outer_operation)

                def run_failed_transaction() -> None:
                    try:
                        operation.__enter__()
                        context = operation.provider_context
                        shared["context"] = context

                        def insert_then_fail(database: Any) -> None:
                            database.execute(
                                "INSERT INTO memory_items(item_key) VALUES (?)",
                                (marker,),
                            )
                            raise raw_failure

                        context.with_transaction(insert_then_fail)
                        shared["transaction_returned"] = True
                    except BaseException as error:
                        shared["transaction_error"] = error
                    finally:
                        transaction_finished.set()

                with (
                    patch.object(
                        lane_custody_type,
                        cleanup_classifier_name,
                        new=record_active_classification,
                    ),
                    patch.object(
                        _MemoryProfileOperationDatabaseFacetOperation,
                        "_interrupt_no_raise",
                        new=pause_before_outer_interrupt,
                    ),
                ):
                    provider_thread = Thread(target=run_failed_transaction, daemon=True)
                    provider_thread.start()
                    self.assertTrue(active_classification_completed.wait(timeout=10))
                    self.assertTrue(outer_interrupt_reached.wait(timeout=10))
                    self.assertIs(shared["active_classification"], False)
                    self.assertFalse(transaction_finished.is_set())
                    active = _profile_provider_database_custody(owner, ordinal=0)
                    self.assertEqual(active.state, "active")
                    self.assertIsNone(active.transaction_attempt)

                    custodies[0]._release_after_invocation(
                        _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                        prepared_owner=owner,
                    )
                    released[0] = True
                    spent = _profile_provider_database_custody(owner, ordinal=0)
                    self.assertEqual(spent.state, "spent")
                    self.assertIsNone(spent.activation_attempt)
                    self.assertIsNone(spent.prepared)
                    self.assertIsNone(spent.operation)
                    self.assertIsNone(spent.snapshot)
                    self.assertIsNone(spent.transaction_attempt)
                    owner._revalidate_for_fanout()

                    release_outer_interrupt.set()
                    self.assertTrue(transaction_finished.wait(timeout=10))
                    provider_thread.join(timeout=10)
                    self.assertFalse(provider_thread.is_alive())

                self.assertNotIn("transaction_returned", shared)
                self.assertIsInstance(
                    shared.get("transaction_error"),
                    _MemoryProfileOperationDatabaseFacetUnavailable,
                )
                self.assertNotIn(str(raw_failure), str(shared["transaction_error"]))
                self.assertEqual(
                    _read_memory_item_keys(
                        joined,
                        lanes[0].participant.provider.provider_plugin_id,
                    ),
                    (),
                )
                self.assertIsNone(operation.snapshot)
                self.assertIsNone(operation.freeze_and_revoke())
                self.assertIsNone(operation.interrupt_and_revoke())
                self.assertIsNone(operation.freeze_and_revoke())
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
                sibling_operation = _open_memory_profile_operation_database_facet(sibling_prepared)
                with sibling_operation:
                    self.assertEqual(
                        sibling_operation.provider_context.with_transaction(
                            lambda database: database.execute(
                                "INSERT INTO memory_items(item_key) VALUES (?)",
                                (sibling_marker,),
                            )
                        ),
                        1,
                    )
                _assert_known_committed_write_snapshot(self, sibling_operation.snapshot)
                self.assertEqual(
                    _read_memory_item_keys(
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
                release_outer_interrupt.set()
                if provider_thread is not None:
                    provider_thread.join(timeout=10)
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
