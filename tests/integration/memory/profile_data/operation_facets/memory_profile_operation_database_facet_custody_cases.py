from __future__ import annotations

import tempfile
from pathlib import Path
from threading import Event, Thread
from typing import Any
from unittest.mock import patch

import branespace.app.services.memory.operation_databases.database_facets as generic_database_facets
from branespace.app.services.memory.operation_coordination.active_generation import (
    custody_types as active_generation_custody,
)
from branespace.app.services.memory.operation_coordination.active_generation.admission import (
    _MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
)
from branespace.app.services.memory.operation_coordination.plans import (
    preparation as plan_preparation,
)
from branespace.app.services.memory.operation_coordination.plans import (
    runtime_evidence as plan_runtime_evidence,
)
from branespace.app.services.memory.operation_databases.profile_database_facets import (
    _MEMORY_PROFILE_OPERATION_DATABASE_FACET_UNAVAILABLE_REASON,
    _MemoryProfileOperationDatabaseFacetOperation,
    _MemoryProfileOperationDatabaseFacetUnavailable,
    _open_memory_profile_operation_database_facet,
    _prepare_memory_observe_profile_database_facet,
    _prepare_memory_recall_profile_database_facet,
    _PreparedMemoryProfileOperationDatabaseFacet,
)
from branespace.app.services.memory.provider_databases import (
    commands as database_commands,
)
from branespace.app.services.memory.provider_databases import (
    queries as database_queries,
)
from branespace.app.services.memory.provider_databases.dtos import (
    MemoryProviderDatabaseSessionMode,
    MemoryProviderDatabaseSessionOutcome,
)
from branespace.data_layer.sqlite.extensions.plugins.provider_database import (
    MEMORY_PROVIDER_DATABASE_UNAVAILABLE_REASON,
    MemoryProviderDatabaseUnavailable,
)
from tests.support.memory.profiles.profile_coordination import (
    _build_join_fixture,
)

from .memory_profile_operation_database_facet_support import (
    _assert_known_committed_write_snapshot,
    _assert_not_copyable_or_pickleable,
    _assert_profile_facet_unavailable,
    _claim_observe_lane,
    _claim_recall_lane,
    _read_memory_item_keys,
    _release_and_stop,
    _set_exact_authority,
)


class _MemoryProfileOperationDatabaseFacetCustodyCases:
    def test_recall_profile_facet_uses_only_exact_custody_and_profile_database_seams(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            joined = _build_join_fixture(
                Path(tmpdir),
                recall_count=1,
                observe_count=0,
                with_memory_provider_databases=True,
            )
            owner = other = custody = None
            try:
                owner, other, custody, lane = _claim_recall_lane(joined)
                forbidden = AssertionError("profile facet reached a generic seam")
                with (
                    patch.object(plan_runtime_evidence, "_validate_caller", side_effect=forbidden),
                    patch.object(
                        plan_preparation,
                        "revalidate_prepared_memory_recall_participant",
                        side_effect=forbidden,
                    ),
                    patch.object(
                        database_queries,
                        "_prepare_memory_provider_database",
                        side_effect=forbidden,
                    ),
                    patch.object(
                        database_queries,
                        "_revalidate_prepared_memory_provider_database",
                        side_effect=forbidden,
                    ),
                    patch.object(
                        database_commands,
                        "_open_memory_provider_database",
                        side_effect=forbidden,
                    ),
                    patch.object(
                        generic_database_facets,
                        "_prepare_memory_recall_database_facet",
                        side_effect=forbidden,
                    ),
                    patch.object(
                        generic_database_facets,
                        "_open_memory_operation_database_facet",
                        side_effect=forbidden,
                    ),
                ):
                    prepared = _prepare_memory_recall_profile_database_facet(
                        prepared_owner=owner,
                        lane_custody=custody,
                        admitted_lane=lane,
                    )
                    operation = _open_memory_profile_operation_database_facet(prepared)
                    self.assertIs(type(prepared), _PreparedMemoryProfileOperationDatabaseFacet)
                    self.assertIs(
                        type(operation),
                        _MemoryProfileOperationDatabaseFacetOperation,
                    )
                    _assert_not_copyable_or_pickleable(self, prepared)
                    _assert_not_copyable_or_pickleable(self, operation)
                    self.assertFalse(hasattr(prepared, "_provider_database"))
                    self.assertFalse(hasattr(operation, "_task_7_operation"))
                    with operation:
                        retained_context = operation.provider_context
                        _assert_not_copyable_or_pickleable(self, retained_context)
                        self.assertFalse(hasattr(retained_context, "_task_7_context"))
                        self.assertEqual(
                            retained_context.with_transaction(
                                lambda database: database.fetch_all(
                                    "SELECT item_key FROM memory_items ORDER BY item_key"
                                )
                            ),
                            (),
                        )

                self.assertIsNotNone(operation.snapshot)
                self.assertEqual(len(operation.snapshot.sessions), 1)  # type: ignore[union-attr]
                self.assertIs(
                    operation.snapshot.sessions[0].mode,  # type: ignore[union-attr]
                    MemoryProviderDatabaseSessionMode.READ,
                )
                self.assertIs(
                    operation.snapshot.sessions[0].outcome,  # type: ignore[union-attr]
                    MemoryProviderDatabaseSessionOutcome.KNOWN_READ,
                )
                self.assertNotIn(tmpdir, repr(prepared))
                self.assertNotIn(tmpdir, repr(operation))
                custody._release_after_invocation(
                    _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                    prepared_owner=owner,
                )
                _assert_profile_facet_unavailable(
                    self,
                    lambda: retained_context.with_transaction(lambda _database: None),
                )
            finally:
                _release_and_stop(joined, owner=owner, other=other, custody=custody)

    def test_post_task_7_currentness_drift_preserves_known_commit_evidence(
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
                operation = _open_memory_profile_operation_database_facet(prepared)
                drift_injected = False
                original_transaction = (
                    database_commands.MemoryProviderDatabaseContext.with_transaction
                )

                def transaction_then_drift(context: Any, work: Any) -> Any:
                    nonlocal drift_injected
                    result = original_transaction(context, work)
                    _set_exact_authority(joined, lane.participant, active=False)
                    drift_injected = True
                    return result

                with (
                    patch.object(
                        database_commands.MemoryProviderDatabaseContext,
                        "with_transaction",
                        new=transaction_then_drift,
                    ),
                    operation,
                ):
                    self.assertEqual(
                        operation.provider_context.with_transaction(
                            lambda database: database.execute(
                                "INSERT INTO memory_items(item_key) VALUES (?)",
                                ("post-task-7-drift",),
                            )
                        ),
                        1,
                    )

                self.assertTrue(drift_injected)
                snapshot = operation.snapshot
                self.assertIsNotNone(snapshot)
                self.assertFalse(snapshot.outcome_unknown)  # type: ignore[union-attr]
                self.assertEqual(len(snapshot.sessions), 1)  # type: ignore[union-attr]
                self.assertIs(
                    snapshot.sessions[0].mode,  # type: ignore[union-attr]
                    MemoryProviderDatabaseSessionMode.WRITE,
                )
                self.assertIs(
                    snapshot.sessions[0].outcome,  # type: ignore[union-attr]
                    MemoryProviderDatabaseSessionOutcome.KNOWN_COMMITTED,
                )
                self.assertEqual(
                    _read_memory_item_keys(joined, lane.participant.provider.provider_plugin_id),
                    ("post-task-7-drift",),
                )
            finally:
                _release_and_stop(joined, owner=owner, other=other, custody=custody)

    def test_capsule_revoke_after_task_7_freeze_preserves_known_commit_evidence(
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
            frozen = Event()
            release = Event()
            close_results: list[Any] = []
            close_failures: list[BaseException] = []
            task_7_snapshots: list[Any] = []
            close_thread: Thread | None = None
            try:
                owner, other, custody, lane = _claim_observe_lane(joined)
                prepared = _prepare_memory_observe_profile_database_facet(
                    prepared_owner=owner,
                    lane_custody=custody,
                    admitted_lane=lane,
                )
                operation = _open_memory_profile_operation_database_facet(prepared)
                operation.__enter__()
                self.assertEqual(
                    operation.provider_context.with_transaction(
                        lambda database: database.execute(
                            "INSERT INTO memory_items(item_key) VALUES (?)",
                            ("snapshot-wins-revoke-race",),
                        )
                    ),
                    1,
                )

                original_freeze = (
                    database_commands._MemoryProfileProviderDatabaseOperation.freeze_and_revoke
                )

                def freeze_then_pause(task_7_operation: Any) -> Any:
                    snapshot = original_freeze(task_7_operation)
                    task_7_snapshots.append(snapshot)
                    frozen.set()
                    if not release.wait(timeout=10):
                        raise AssertionError("Task-7 snapshot freeze was not released")
                    return snapshot

                def close_profile_facet() -> None:
                    try:
                        close_results.append(operation.freeze_and_revoke())
                    except BaseException as error:
                        close_failures.append(error)

                with patch.object(
                    database_commands._MemoryProfileProviderDatabaseOperation,
                    "freeze_and_revoke",
                    new=freeze_then_pause,
                ):
                    close_thread = Thread(target=close_profile_facet, daemon=True)
                    close_thread.start()
                    self.assertTrue(frozen.wait(timeout=10))
                    owner._revoke()
                    release.set()
                    close_thread.join(timeout=10)
                    self.assertFalse(close_thread.is_alive())

                self.assertEqual(close_failures, [])
                self.assertEqual(len(task_7_snapshots), 1)
                self.assertEqual(len(close_results), 1)
                returned_snapshot = close_results[0]
                retained_snapshot = operation.snapshot
                for snapshot in (
                    task_7_snapshots[0],
                    returned_snapshot,
                    retained_snapshot,
                ):
                    self.assertIsNotNone(snapshot)
                    self.assertFalse(snapshot.outcome_unknown)
                    self.assertEqual(len(snapshot.sessions), 1)
                    self.assertIs(
                        snapshot.sessions[0].mode,
                        MemoryProviderDatabaseSessionMode.WRITE,
                    )
                    self.assertIs(
                        snapshot.sessions[0].outcome,
                        MemoryProviderDatabaseSessionOutcome.KNOWN_COMMITTED,
                    )
                self.assertEqual(
                    _read_memory_item_keys(joined, lane.participant.provider.provider_plugin_id),
                    ("snapshot-wins-revoke-race",),
                )
            finally:
                release.set()
                if close_thread is not None:
                    close_thread.join(timeout=10)
                _release_and_stop(joined, owner=owner, other=other, custody=custody)

    def test_capsule_revoke_before_facet_close_preserves_known_commit_evidence(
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
                operation = _open_memory_profile_operation_database_facet(prepared)
                operation.__enter__()
                retained_context = operation.provider_context
                self.assertEqual(
                    retained_context.with_transaction(
                        lambda database: database.execute(
                            "INSERT INTO memory_items(item_key) VALUES (?)",
                            ("revoke-before-facet-close",),
                        )
                    ),
                    1,
                )

                owner._revoke()
                owner._revoke()
                returned_snapshot = operation.freeze_and_revoke()
                retained_snapshot = operation.snapshot

                self.assertIs(returned_snapshot, retained_snapshot)
                self.assertIs(operation.freeze_and_revoke(), retained_snapshot)
                _assert_known_committed_write_snapshot(self, returned_snapshot)
                self.assertEqual(
                    _read_memory_item_keys(joined, lane.participant.provider.provider_plugin_id),
                    ("revoke-before-facet-close",),
                )
                _assert_profile_facet_unavailable(
                    self,
                    lambda: retained_context.with_transaction(lambda _database: None),
                )
            finally:
                _release_and_stop(joined, owner=owner, other=other, custody=custody)

    def test_concurrent_outer_facet_closes_share_one_terminal_snapshot(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            joined = _build_join_fixture(
                Path(tmpdir),
                recall_count=0,
                observe_count=1,
                with_memory_provider_databases=True,
            )
            owner = other = custody = None
            winning_close_started = Event()
            release_winning_close = Event()
            second_close_started = Event()
            second_close_finished = Event()
            close_results: dict[str, Any] = {}
            close_failures: list[BaseException] = []
            first_thread: Thread | None = None
            second_thread: Thread | None = None
            try:
                owner, other, custody, lane = _claim_observe_lane(joined)
                prepared = _prepare_memory_observe_profile_database_facet(
                    prepared_owner=owner,
                    lane_custody=custody,
                    admitted_lane=lane,
                )
                operation = _open_memory_profile_operation_database_facet(prepared)
                operation.__enter__()
                self.assertEqual(
                    operation.provider_context.with_transaction(
                        lambda database: database.execute(
                            "INSERT INTO memory_items(item_key) VALUES (?)",
                            ("concurrent-outer-close",),
                        )
                    ),
                    1,
                )

                capsule_type = (
                    active_generation_custody._VolatileMemoryProfilePlanCoordinationCapsule
                )
                original_close = capsule_type._close_profile_provider_database_for_claimed_effect

                def pause_winning_close(
                    capsule: Any,
                    *args: Any,
                    **kwargs: Any,
                ) -> Any:
                    if not winning_close_started.is_set():
                        winning_close_started.set()
                        if not release_winning_close.wait(timeout=10):
                            raise AssertionError("winning profile-facet close was not released")
                    return original_close(capsule, *args, **kwargs)

                def close_first() -> None:
                    try:
                        close_results["first"] = operation.freeze_and_revoke()
                    except BaseException as error:
                        close_failures.append(error)

                def close_second() -> None:
                    second_close_started.set()
                    try:
                        close_results["second"] = operation.interrupt_and_revoke()
                    except BaseException as error:
                        close_failures.append(error)
                    finally:
                        second_close_finished.set()

                with patch.object(
                    capsule_type,
                    "_close_profile_provider_database_for_claimed_effect",
                    new=pause_winning_close,
                ):
                    first_thread = Thread(target=close_first, daemon=True)
                    first_thread.start()
                    self.assertTrue(winning_close_started.wait(timeout=10))

                    second_thread = Thread(target=close_second, daemon=True)
                    second_thread.start()
                    self.assertTrue(second_close_started.wait(timeout=10))
                    second_finished_before_release = second_close_finished.wait(timeout=0.25)

                    release_winning_close.set()
                    for thread in (first_thread, second_thread):
                        thread.join(timeout=10)
                        self.assertFalse(thread.is_alive())

                self.assertFalse(second_finished_before_release)
                self.assertEqual(close_failures, [])
                self.assertEqual(set(close_results), {"first", "second"})
                first_snapshot = close_results["first"]
                second_snapshot = close_results["second"]
                self.assertIs(first_snapshot, second_snapshot)
                self.assertIs(first_snapshot, operation.snapshot)
                _assert_known_committed_write_snapshot(self, first_snapshot)
                self.assertNotIn("concurrent-outer-close", repr(first_snapshot))
                self.assertNotIn(lane.participant.selection.provider_id, repr(first_snapshot))
                self.assertNotIn(str(joined.fixture.memory.app_home), repr(first_snapshot))
                self.assertEqual(
                    _read_memory_item_keys(joined, lane.participant.provider.provider_plugin_id),
                    ("concurrent-outer-close",),
                )
            finally:
                release_winning_close.set()
                for thread in (first_thread, second_thread):
                    if thread is not None:
                        thread.join(timeout=10)
                _release_and_stop(joined, owner=owner, other=other, custody=custody)

    def test_concurrent_outer_close_recovers_snapshot_after_winner_publication_failure(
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
            lower_snapshot_frozen = Event()
            release_failing_close = Event()
            retry_started = Event()
            retry_finished = Event()
            lower_snapshots: list[Any] = []
            close_results: dict[str, Any] = {}
            close_failures: dict[str, BaseException] = {}
            failing_thread: Thread | None = None
            retry_thread: Thread | None = None
            try:
                owner, other, custody, lane = _claim_observe_lane(joined)
                prepared = _prepare_memory_observe_profile_database_facet(
                    prepared_owner=owner,
                    lane_custody=custody,
                    admitted_lane=lane,
                )
                operation = _open_memory_profile_operation_database_facet(prepared)
                operation.__enter__()
                retained_context = operation.provider_context
                self.assertEqual(
                    retained_context.with_transaction(
                        lambda database: database.execute(
                            "INSERT INTO memory_items(item_key) VALUES (?)",
                            ("recover-concurrent-close-snapshot",),
                        )
                    ),
                    1,
                )

                original_freeze = (
                    database_commands._MemoryProfileProviderDatabaseOperation.freeze_and_revoke
                )

                def freeze_then_fail_once(task_7_operation: Any) -> Any:
                    snapshot = original_freeze(task_7_operation)
                    if not lower_snapshot_frozen.is_set():
                        lower_snapshots.append(snapshot)
                        lower_snapshot_frozen.set()
                        if not release_failing_close.wait(timeout=10):
                            raise AssertionError("failing profile-facet close was not released")
                        raise RuntimeError("post-freeze terminal publication failure")
                    return snapshot

                def fail_first_close() -> None:
                    try:
                        close_results["first"] = operation.freeze_and_revoke()
                    except BaseException as error:
                        close_failures["first"] = error

                def retry_close() -> None:
                    retry_started.set()
                    try:
                        close_results["retry"] = operation.interrupt_and_revoke()
                    except BaseException as error:
                        close_failures["retry"] = error
                    finally:
                        retry_finished.set()

                with patch.object(
                    database_commands._MemoryProfileProviderDatabaseOperation,
                    "freeze_and_revoke",
                    new=freeze_then_fail_once,
                ):
                    failing_thread = Thread(target=fail_first_close, daemon=True)
                    failing_thread.start()
                    self.assertTrue(lower_snapshot_frozen.wait(timeout=10))

                    retry_thread = Thread(target=retry_close, daemon=True)
                    retry_thread.start()
                    self.assertTrue(retry_started.wait(timeout=10))
                    retry_finished_before_release = retry_finished.wait(timeout=0.25)
                    _assert_profile_facet_unavailable(
                        self,
                        lambda: retained_context.with_transaction(lambda _database: None),
                    )

                    release_failing_close.set()
                    for thread in (failing_thread, retry_thread):
                        thread.join(timeout=10)
                        self.assertFalse(thread.is_alive())

                self.assertFalse(retry_finished_before_release)
                self.assertEqual(set(close_failures), {"first"})
                self.assertIsInstance(
                    close_failures["first"],
                    _MemoryProfileOperationDatabaseFacetUnavailable,
                )
                self.assertEqual(set(close_results), {"retry"})
                self.assertEqual(len(lower_snapshots), 1)
                recovered_snapshot = close_results["retry"]
                self.assertIs(recovered_snapshot, lower_snapshots[0])
                self.assertIs(recovered_snapshot, operation.snapshot)
                _assert_known_committed_write_snapshot(self, recovered_snapshot)
                self.assertNotIn("recover-concurrent-close-snapshot", repr(recovered_snapshot))
                self.assertNotIn(
                    lane.participant.selection.provider_id,
                    repr(recovered_snapshot),
                )
                self.assertNotIn(str(joined.fixture.memory.app_home), repr(recovered_snapshot))
                _assert_profile_facet_unavailable(
                    self,
                    lambda: retained_context.with_transaction(lambda _database: None),
                )
                self.assertEqual(
                    _read_memory_item_keys(joined, lane.participant.provider.provider_plugin_id),
                    ("recover-concurrent-close-snapshot",),
                )
            finally:
                release_failing_close.set()
                for thread in (failing_thread, retry_thread):
                    if thread is not None:
                        thread.join(timeout=10)
                _release_and_stop(joined, owner=owner, other=other, custody=custody)

    def test_capsule_revoke_interrupts_in_flight_profile_transaction(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            joined = _build_join_fixture(
                Path(tmpdir),
                recall_count=0,
                observe_count=1,
                with_memory_provider_databases=True,
            )
            owner = other = custody = None
            operation_ready = Event()
            callback_started = Event()
            release_callback = Event()
            revoke_started = Event()
            revoke_finished = Event()
            shared: dict[str, Any] = {}
            provider_thread: Thread | None = None
            revoke_thread: Thread | None = None
            try:
                owner, other, custody, lane = _claim_observe_lane(joined)
                prepared = _prepare_memory_observe_profile_database_facet(
                    prepared_owner=owner,
                    lane_custody=custody,
                    admitted_lane=lane,
                )
                operation = _open_memory_profile_operation_database_facet(prepared)

                def run_provider_transaction() -> None:
                    try:
                        operation.__enter__()
                        context = operation.provider_context
                        shared["context"] = context
                        operation_ready.set()

                        def blocked_write(database: Any) -> None:
                            callback_started.set()
                            if not release_callback.wait(timeout=10):
                                raise AssertionError("in-flight provider callback was not released")
                            try:
                                database.execute(
                                    "INSERT INTO memory_items(item_key) VALUES (?)",
                                    ("revoked-in-flight-write",),
                                )
                            except BaseException as error:
                                shared["callback_error"] = error
                                raise
                            shared["callback_write_returned"] = True

                        context.with_transaction(blocked_write)
                        shared["transaction_returned"] = True
                    except BaseException as error:
                        shared["transaction_error"] = error

                def revoke_profile_capsule() -> None:
                    revoke_started.set()
                    try:
                        owner._revoke()
                    except BaseException as error:
                        shared["revoke_error"] = error
                    finally:
                        revoke_finished.set()

                provider_thread = Thread(target=run_provider_transaction, daemon=True)
                provider_thread.start()
                self.assertTrue(operation_ready.wait(timeout=10))
                self.assertTrue(callback_started.wait(timeout=10))

                revoke_thread = Thread(target=revoke_profile_capsule, daemon=True)
                revoke_thread.start()
                self.assertTrue(revoke_started.wait(timeout=10))
                self.assertTrue(revoke_finished.wait(timeout=10))
                release_callback.set()

                for thread in (provider_thread, revoke_thread):
                    thread.join(timeout=10)
                    self.assertFalse(thread.is_alive())

                self.assertNotIn("revoke_error", shared)
                self.assertNotIn("callback_write_returned", shared)
                self.assertNotIn("transaction_returned", shared)
                self.assertIsInstance(
                    shared.get("callback_error"),
                    MemoryProviderDatabaseUnavailable,
                )
                self.assertEqual(
                    str(shared["callback_error"]),
                    MEMORY_PROVIDER_DATABASE_UNAVAILABLE_REASON,
                )
                self.assertIsInstance(
                    shared.get("transaction_error"),
                    _MemoryProfileOperationDatabaseFacetUnavailable,
                )
                self.assertEqual(
                    str(shared["transaction_error"]),
                    _MEMORY_PROFILE_OPERATION_DATABASE_FACET_UNAVAILABLE_REASON,
                )

                snapshot = operation.snapshot
                self.assertIsNotNone(snapshot)
                self.assertTrue(snapshot.revoked)
                self.assertTrue(snapshot.outcome_unknown)
                self.assertEqual(len(snapshot.sessions), 1)
                self.assertEqual(snapshot.sessions[0].ordinal, 1)
                self.assertIs(
                    snapshot.sessions[0].mode,
                    MemoryProviderDatabaseSessionMode.WRITE,
                )
                self.assertIs(
                    snapshot.sessions[0].outcome,
                    MemoryProviderDatabaseSessionOutcome.OUTCOME_UNKNOWN,
                )
                self.assertNotIn("revoked-in-flight-write", repr(snapshot))
                self.assertNotIn(lane.participant.selection.provider_id, repr(snapshot))
                self.assertNotIn(str(joined.fixture.memory.app_home), repr(snapshot))
                self.assertEqual(
                    _read_memory_item_keys(joined, lane.participant.provider.provider_plugin_id),
                    (),
                )

                retained_context = shared["context"]
                _assert_profile_facet_unavailable(
                    self,
                    lambda: retained_context.with_transaction(lambda _database: None),
                )
                _set_exact_authority(joined, lane.participant, active=False)
                _set_exact_authority(joined, lane.participant, active=True)
                revived_callback_called = False

                def forbidden_revival(_database: Any) -> None:
                    nonlocal revived_callback_called
                    revived_callback_called = True

                _assert_profile_facet_unavailable(
                    self,
                    lambda: retained_context.with_transaction(forbidden_revival),
                )
                self.assertFalse(revived_callback_called)
                self.assertIs(operation.snapshot, snapshot)
            finally:
                release_callback.set()
                for thread in (provider_thread, revoke_thread):
                    if thread is not None:
                        thread.join(timeout=10)
                _release_and_stop(joined, owner=owner, other=other, custody=custody)

    def test_closed_in_flight_transaction_unwind_preserves_sibling_lane(self) -> None:
        self._assert_closed_in_flight_transaction_unwind_preserves_sibling(
            release_closed_lane_before_unwind=False,
        )

    def test_released_closed_lane_retains_only_tombstone_until_transaction_unwinds(
        self,
    ) -> None:
        self._assert_closed_in_flight_transaction_unwind_preserves_sibling(
            release_closed_lane_before_unwind=True,
        )
