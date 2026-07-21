from __future__ import annotations

import asyncio
import copy
import pickle
import tempfile
import unittest
from contextlib import closing, suppress
from dataclasses import replace
from pathlib import Path
from threading import Event, Thread
from typing import Any
from unittest.mock import patch

from branespace.app.services.memory_operations import (
    active_generation_pins,
)
from branespace.app.services.memory_operations import (
    database_facets as generic_database_facets,
)
from branespace.app.services.memory_operations import (
    plans as memory_plans,
)
from branespace.app.services.memory_operations.active_generation_pins import (
    _MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
    _MemoryRecallProfileLaneExecutionCustody,
)
from branespace.app.services.memory_operations.profile_database_facets import (
    _MEMORY_PROFILE_OPERATION_DATABASE_FACET_UNAVAILABLE_REASON,
    _MemoryProfileOperationDatabaseContext,
    _MemoryProfileOperationDatabaseFacetOperation,
    _MemoryProfileOperationDatabaseFacetUnavailable,
    _open_memory_profile_operation_database_facet,
    _prepare_memory_observe_profile_database_facet,
    _prepare_memory_recall_profile_database_facet,
    _PreparedMemoryProfileOperationDatabaseFacet,
)
from branespace.app.services.memory_provider_databases import (
    commands as database_commands,
)
from branespace.app.services.memory_provider_databases import (
    queries as database_queries,
)
from branespace.app.services.memory_provider_databases.dtos import (
    MemoryProviderDatabaseSessionMode,
    MemoryProviderDatabaseSessionOutcome,
)
from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    connect_readonly_database,
    database_path,
)
from branespace.data_layer.sqlite.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.permissions.scoped_store import (
    SQLiteScopedPermissionGrantStore,
)
from branespace.data_layer.sqlite.plugins.migrations import plugin_database_path
from branespace.data_layer.sqlite.plugins.provider_database import (
    MEMORY_PROVIDER_DATABASE_FAULT_AFTER_COMMIT,
    MEMORY_PROVIDER_DATABASE_UNAVAILABLE_REASON,
    MemoryProviderDatabaseUnavailable,
)
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.permissions import RiskClass
from branespace.kernel.services.permissions.scoped_grants import ScopedPermissionGrantService
from tests.test_memory_profile_finalized_coordination import (
    _build_join_fixture,
    _JoinFixture,
    _prepare_joined,
)


class _FatalProbe(BaseException):
    pass


class MemoryProfileOperationDatabaseFacetTests(unittest.TestCase):
    def test_recall_profile_facet_uses_only_exact_custody_and_profile_database_seams(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            joined = _build_join_fixture(
                Path(tmpdir),
                recall_count=1,
                observe_count=0,
                activate_memory_steward=True,
                with_memory_provider_databases=True,
            )
            owner = other = custody = None
            try:
                owner, other, custody, lane = _claim_recall_lane(joined)
                forbidden = AssertionError("profile facet reached a generic seam")
                with (
                    patch.object(memory_plans, "_validate_caller", side_effect=forbidden),
                    patch.object(
                        memory_plans,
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
                activate_memory_steward=True,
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
                activate_memory_steward=True,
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
                    active_generation_pins._MemoryProfileProviderDatabaseOperation.freeze_and_revoke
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
                    active_generation_pins._MemoryProfileProviderDatabaseOperation,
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
                activate_memory_steward=True,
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
                activate_memory_steward=True,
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

                capsule_type = active_generation_pins._VolatileMemoryProfilePlanCoordinationCapsule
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
                activate_memory_steward=True,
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
                    active_generation_pins._MemoryProfileProviderDatabaseOperation.freeze_and_revoke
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
                    active_generation_pins._MemoryProfileProviderDatabaseOperation,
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
                activate_memory_steward=True,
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

    def _assert_closed_in_flight_transaction_unwind_preserves_sibling(
        self,
        *,
        release_closed_lane_before_unwind: bool,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            joined = _build_join_fixture(
                Path(tmpdir),
                recall_count=0,
                observe_count=2,
                activate_memory_steward=True,
                with_memory_provider_databases=True,
            )
            owner = other = None
            custodies: tuple[Any, ...] = ()
            lanes: tuple[Any, ...] = ()
            operation = None
            provider_thread: Thread | None = None
            callback_started = Event()
            release_callback = Event()
            transaction_unwound = Event()
            shared: dict[str, Any] = {}
            first_lane_released = False
            second_lane_released = False
            marker = (
                "released-in-flight-write"
                if release_closed_lane_before_unwind
                else "closed-in-flight-write"
            )
            sibling_marker = (
                "sibling-after-released-unwind"
                if release_closed_lane_before_unwind
                else "sibling-after-closed-unwind"
            )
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

                def run_in_flight_transaction() -> None:
                    try:
                        operation.__enter__()
                        context = operation.provider_context
                        shared["context"] = context

                        def blocked_write(database: Any) -> None:
                            callback_started.set()
                            if not release_callback.wait(timeout=10):
                                raise AssertionError("in-flight Task-7 callback was not released")
                            try:
                                database.execute(
                                    "INSERT INTO memory_items(item_key) VALUES (?)",
                                    (marker,),
                                )
                            except BaseException as error:
                                shared["callback_error"] = error
                                raise
                            shared["callback_write_returned"] = True

                        context.with_transaction(blocked_write)
                        shared["transaction_returned"] = True
                    except BaseException as error:
                        shared["transaction_error"] = error
                    finally:
                        transaction_unwound.set()

                provider_thread = Thread(target=run_in_flight_transaction, daemon=True)
                provider_thread.start()
                self.assertTrue(callback_started.wait(timeout=10))

                snapshot = operation.interrupt_and_revoke()
                self.assertIs(snapshot, operation.snapshot)
                self.assertIsNotNone(snapshot)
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
                self.assertFalse(transaction_unwound.is_set())
                owner._revalidate_for_fanout()

                retained_context = shared["context"]
                _assert_profile_facet_unavailable(
                    self,
                    lambda: retained_context.with_transaction(lambda _database: None),
                )

                if release_closed_lane_before_unwind:
                    custodies[0]._release_after_invocation(
                        _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                        prepared_owner=owner,
                    )
                    first_lane_released = True
                    self.assertFalse(transaction_unwound.is_set())
                    owner._revalidate_for_fanout()
                    tombstone = _profile_provider_database_custody(owner, ordinal=0)
                    self.assertEqual(tombstone.state, "spent_pending_transaction")
                    self.assertIsNone(tombstone.activation_attempt)
                    self.assertIsNone(tombstone.prepared)
                    self.assertIsNone(tombstone.operation)
                    self.assertIs(tombstone.snapshot, snapshot)
                    self.assertIs(
                        type(tombstone.transaction_attempt),
                        active_generation_pins._MemoryProfileProviderDatabaseTransactionAttempt,
                    )
                    _assert_not_copyable_or_pickleable(
                        self,
                        tombstone.transaction_attempt,
                        expected_reason=(
                            active_generation_pins.MEMORY_ACTIVE_GENERATION_PIN_UNAVAILABLE_REASON
                        ),
                    )
                    for sensitive in (
                        marker,
                        lanes[0].participant.selection.provider_id,
                        str(joined.fixture.memory.app_home),
                    ):
                        self.assertNotIn(sensitive, repr(tombstone))
                        self.assertNotIn(sensitive, repr(tombstone.snapshot))
                        self.assertNotIn(sensitive, repr(tombstone.transaction_attempt))

                release_callback.set()
                self.assertTrue(transaction_unwound.wait(timeout=10))
                provider_thread.join(timeout=10)
                self.assertFalse(provider_thread.is_alive())

                self.assertNotIn("callback_write_returned", shared)
                self.assertNotIn("transaction_returned", shared)
                self.assertIsInstance(
                    shared.get("callback_error"),
                    MemoryProviderDatabaseUnavailable,
                )
                self.assertIsInstance(
                    shared.get("transaction_error"),
                    _MemoryProfileOperationDatabaseFacetUnavailable,
                )
                self.assertEqual(
                    _read_memory_item_keys(
                        joined,
                        lanes[0].participant.provider.provider_plugin_id,
                    ),
                    (),
                )

                if release_closed_lane_before_unwind:
                    spent = _profile_provider_database_custody(owner, ordinal=0)
                    self.assertEqual(spent.state, "spent")
                    self.assertIsNone(spent.activation_attempt)
                    self.assertIsNone(spent.prepared)
                    self.assertIsNone(spent.operation)
                    self.assertIsNone(spent.snapshot)
                    self.assertIsNone(spent.transaction_attempt)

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

                if not first_lane_released:
                    custodies[0]._release_after_invocation(
                        _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                        prepared_owner=owner,
                    )
                    first_lane_released = True
                custodies[1]._release_after_invocation(
                    _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                    prepared_owner=owner,
                )
                second_lane_released = True
                owner._revalidate_for_fanout()
            finally:
                release_callback.set()
                if provider_thread is not None:
                    provider_thread.join(timeout=10)
                if owner is not None:
                    for released, custody in zip(
                        (first_lane_released, second_lane_released),
                        custodies,
                        strict=False,
                    ):
                        if released:
                            continue
                        with suppress(BaseException):
                            custody._release_after_invocation(
                                _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                                prepared_owner=owner,
                            )
                _release_and_stop(joined, owner=owner, other=other, custody=None)

    def test_close_terminal_snapshot_wins_while_committed_session_is_finalizing(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            joined = _build_join_fixture(
                Path(tmpdir),
                recall_count=0,
                observe_count=2,
                activate_memory_steward=True,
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
                task_7_operation_type = (
                    active_generation_pins._MemoryProfileProviderDatabaseOperation
                )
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
                        active_generation_pins._MemoryProfileProviderDatabaseTransactionAttempt,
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
                activate_memory_steward=True,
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
                activate_memory_steward=True,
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

    def test_release_handshake_consumes_in_flight_attempt_before_spent_publication(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            joined = _build_join_fixture(
                Path(tmpdir),
                recall_count=0,
                observe_count=2,
                activate_memory_steward=True,
                with_memory_provider_databases=True,
            )
            owner = other = None
            custodies: tuple[Any, ...] = ()
            lanes: tuple[Any, ...] = ()
            operation = None
            provider_thread: Thread | None = None
            release_thread: Thread | None = None
            callback_started = Event()
            release_callback = Event()
            lower_snapshot_frozen = Event()
            release_capsule_publication = Event()
            classifier_completed = Event()
            outer_cleanup_called = Event()
            transaction_finished = Event()
            release_finished = Event()
            shared: dict[str, Any] = {}
            lower_snapshots: list[Any] = []
            released = [False, False]
            marker = "release-handshake-interrupted-write"
            sibling_marker = "sibling-after-release-handshake"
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

                task_7_operation_type = (
                    active_generation_pins._MemoryProfileProviderDatabaseOperation
                )
                original_task_7_interrupt = task_7_operation_type.interrupt_and_revoke
                capsule_type = active_generation_pins._VolatileMemoryProfilePlanCoordinationCapsule
                original_classifier = (
                    capsule_type._settle_exact_profile_provider_database_failure_custody
                )
                original_outer_interrupt_no_raise = (
                    _MemoryProfileOperationDatabaseFacetOperation._interrupt_no_raise
                )

                def freeze_then_pause_release_publication(task_7_operation: Any) -> Any:
                    snapshot = original_task_7_interrupt(task_7_operation)
                    lower_snapshots.append(snapshot)
                    if not lower_snapshot_frozen.is_set():
                        lower_snapshot_frozen.set()
                        if not release_capsule_publication.wait(timeout=10):
                            raise AssertionError("release terminal publication was not released")
                    return snapshot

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

                def record_outer_cleanup(outer_operation: Any) -> None:
                    if outer_operation is operation:
                        outer_cleanup_called.set()
                    original_outer_interrupt_no_raise(outer_operation)

                def run_provider_transaction() -> None:
                    try:
                        operation.__enter__()
                        context = operation.provider_context
                        shared["context"] = context

                        def blocked_write(database: Any) -> None:
                            callback_started.set()
                            if not release_callback.wait(timeout=10):
                                raise AssertionError("release-handshake callback was not released")
                            try:
                                database.execute(
                                    "INSERT INTO memory_items(item_key) VALUES (?)",
                                    (marker,),
                                )
                            except BaseException as error:
                                shared["callback_error"] = error
                                raise
                            shared["callback_write_returned"] = True

                        context.with_transaction(blocked_write)
                        shared["transaction_returned"] = True
                    except BaseException as error:
                        shared["transaction_error"] = error
                    finally:
                        transaction_finished.set()

                def release_first_lane() -> None:
                    try:
                        custodies[0]._release_after_invocation(
                            _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                            prepared_owner=owner,
                        )
                        shared["release_returned"] = True
                        released[0] = True
                    except BaseException as error:
                        shared["release_error"] = error
                    finally:
                        release_finished.set()

                with (
                    patch.object(
                        task_7_operation_type,
                        "interrupt_and_revoke",
                        new=freeze_then_pause_release_publication,
                    ),
                    patch.object(
                        capsule_type,
                        "_settle_exact_profile_provider_database_failure_custody",
                        new=record_exact_transaction_classification,
                    ),
                    patch.object(
                        _MemoryProfileOperationDatabaseFacetOperation,
                        "_interrupt_no_raise",
                        new=record_outer_cleanup,
                    ),
                ):
                    provider_thread = Thread(target=run_provider_transaction, daemon=True)
                    provider_thread.start()
                    self.assertTrue(callback_started.wait(timeout=10))

                    release_thread = Thread(target=release_first_lane, daemon=True)
                    release_thread.start()
                    self.assertTrue(lower_snapshot_frozen.wait(timeout=10))

                    releasing = _profile_provider_database_custody(owner, ordinal=0)
                    self.assertEqual(releasing.state, "releasing")
                    self.assertIsNotNone(releasing.activation_attempt)
                    self.assertIsNotNone(releasing.prepared)
                    self.assertIsNotNone(releasing.operation)
                    self.assertIsNone(releasing.snapshot)
                    self.assertIs(
                        type(releasing.transaction_attempt),
                        active_generation_pins._MemoryProfileProviderDatabaseTransactionAttempt,
                    )
                    self.assertFalse(release_finished.is_set())

                    release_callback.set()
                    self.assertTrue(classifier_completed.wait(timeout=10))
                    self.assertTrue(shared["classifier_result"])
                    self.assertTrue(transaction_finished.wait(timeout=10))
                    provider_thread.join(timeout=10)
                    self.assertFalse(provider_thread.is_alive())
                    self.assertFalse(outer_cleanup_called.is_set())
                    self.assertFalse(release_finished.is_set())
                    self.assertEqual(releasing.state, "releasing")
                    self.assertIsNone(releasing.transaction_attempt)

                    release_capsule_publication.set()
                    self.assertTrue(release_finished.wait(timeout=10))
                    release_thread.join(timeout=10)
                    self.assertFalse(release_thread.is_alive())
                    self.assertNotIn("release_error", shared)
                    self.assertTrue(shared.get("release_returned"))

                    spent = _profile_provider_database_custody(owner, ordinal=0)
                    self.assertEqual(spent.state, "spent")
                    self.assertIsNone(spent.activation_attempt)
                    self.assertIsNone(spent.prepared)
                    self.assertIsNone(spent.operation)
                    self.assertIsNone(spent.snapshot)
                    self.assertIsNone(spent.transaction_attempt)
                    owner._revalidate_for_fanout()

                self.assertNotIn("callback_write_returned", shared)
                self.assertNotIn("transaction_returned", shared)
                self.assertIsInstance(
                    shared.get("callback_error"),
                    MemoryProviderDatabaseUnavailable,
                )
                self.assertIsInstance(
                    shared.get("transaction_error"),
                    _MemoryProfileOperationDatabaseFacetUnavailable,
                )
                self.assertEqual(len(lower_snapshots), 1)
                snapshot = lower_snapshots[0]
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
                    (),
                )
                _assert_profile_facet_unavailable(
                    self,
                    lambda: shared["context"].with_transaction(lambda _database: None),
                )
                self.assertIsNone(operation.snapshot)
                self.assertIsNone(operation.freeze_and_revoke())
                self.assertIsNone(operation.interrupt_and_revoke())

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
                release_callback.set()
                release_capsule_publication.set()
                for thread in (provider_thread, release_thread):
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

    def test_reserved_precheck_release_preserves_primary_base_exception_identity(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            joined = _build_join_fixture(
                Path(tmpdir),
                recall_count=0,
                observe_count=1,
                activate_memory_steward=True,
                with_memory_provider_databases=True,
            )
            owner = other = custody = None
            operation = None
            provider_thread: Thread | None = None
            precheck_started = Event()
            release_precheck = Event()
            transaction_finished = Event()
            shared: dict[str, Any] = {}
            lane_released = False
            callback_called = False
            primary = _FatalProbe("reserved precheck control flow")
            try:
                owner, other, custody, lane = _claim_observe_lane(joined)
                prepared = _prepare_memory_observe_profile_database_facet(
                    prepared_owner=owner,
                    lane_custody=custody,
                    admitted_lane=lane,
                )
                operation = _open_memory_profile_operation_database_facet(prepared)
                original_database_precheck = (
                    active_generation_pins._revalidate_prepared_memory_profile_provider_database
                )

                def abort_only_after_exact_reservation(prepared_database: Any) -> None:
                    database_custody = _profile_provider_database_custody(owner, ordinal=0)
                    if database_custody.transaction_attempt is None or precheck_started.is_set():
                        original_database_precheck(prepared_database)
                        return
                    precheck_started.set()
                    if not release_precheck.wait(timeout=10):
                        raise AssertionError("reserved precheck was not released")
                    raise primary

                def forbidden_callback(_database: Any) -> None:
                    nonlocal callback_called
                    callback_called = True

                def run_reserved_transaction() -> None:
                    try:
                        operation.__enter__()
                        context = operation.provider_context
                        shared["context"] = context
                        context.with_transaction(forbidden_callback)
                        shared["transaction_returned"] = True
                    except BaseException as error:
                        shared["transaction_error"] = error
                    finally:
                        transaction_finished.set()

                with patch.object(
                    active_generation_pins,
                    "_revalidate_prepared_memory_profile_provider_database",
                    new=abort_only_after_exact_reservation,
                ):
                    provider_thread = Thread(target=run_reserved_transaction, daemon=True)
                    provider_thread.start()
                    self.assertTrue(precheck_started.wait(timeout=10))

                    reserved = _profile_provider_database_custody(owner, ordinal=0)
                    self.assertEqual(reserved.state, "active")
                    self.assertIs(
                        type(reserved.transaction_attempt),
                        active_generation_pins._MemoryProfileProviderDatabaseTransactionAttempt,
                    )
                    self.assertFalse(callback_called)
                    self.assertFalse(transaction_finished.is_set())

                    custody._release_after_invocation(
                        _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                        prepared_owner=owner,
                    )
                    lane_released = True
                    tombstone = _profile_provider_database_custody(owner, ordinal=0)
                    self.assertEqual(tombstone.state, "spent_pending_transaction")
                    self.assertIsNone(tombstone.activation_attempt)
                    self.assertIsNone(tombstone.prepared)
                    self.assertIsNone(tombstone.operation)
                    self.assertIsNotNone(tombstone.snapshot)
                    self.assertIsNotNone(tombstone.transaction_attempt)
                    self.assertIsNone(operation.snapshot)
                    owner._revalidate_for_fanout()

                    release_precheck.set()
                    self.assertTrue(transaction_finished.wait(timeout=10))
                    provider_thread.join(timeout=10)
                    self.assertFalse(provider_thread.is_alive())

                self.assertNotIn("transaction_returned", shared)
                self.assertIs(shared.get("transaction_error"), primary)
                self.assertFalse(callback_called)
                spent = _profile_provider_database_custody(owner, ordinal=0)
                self.assertEqual(spent.state, "spent")
                self.assertIsNone(spent.activation_attempt)
                self.assertIsNone(spent.prepared)
                self.assertIsNone(spent.operation)
                self.assertIsNone(spent.snapshot)
                self.assertIsNone(spent.transaction_attempt)
                self.assertIsNone(operation.snapshot)
                self.assertIsNone(operation.freeze_and_revoke())
                self.assertIsNone(operation.interrupt_and_revoke())
                _assert_profile_facet_unavailable(
                    self,
                    lambda: shared["context"].with_transaction(lambda _database: None),
                )
                owner._revalidate_for_fanout()
            finally:
                release_precheck.set()
                if provider_thread is not None:
                    provider_thread.join(timeout=10)
                if custody is not None and owner is not None and not lane_released:
                    with suppress(BaseException):
                        custody._release_after_invocation(
                            _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                            prepared_owner=owner,
                        )
                _release_and_stop(joined, owner=owner, other=other, custody=None)

    def test_admitted_transaction_precheck_close_release_preserves_sibling_lane(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            joined = _build_join_fixture(
                Path(tmpdir),
                recall_count=0,
                observe_count=2,
                activate_memory_steward=True,
                with_memory_provider_databases=True,
            )
            owner = other = None
            custodies: tuple[Any, ...] = ()
            lanes: tuple[Any, ...] = ()
            operation = None
            provider_thread: Thread | None = None
            precheck_started = Event()
            release_precheck = Event()
            classifier_completed = Event()
            transaction_finished = Event()
            shared: dict[str, Any] = {}
            released = [False, False]
            sibling_marker = "sibling-after-admitted-start-race"
            raw_failure = RuntimeError("raw post-admission currentness failure")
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

                original_database_precheck = (
                    active_generation_pins._revalidate_prepared_memory_profile_provider_database
                )
                capsule_type = active_generation_pins._VolatileMemoryProfilePlanCoordinationCapsule
                original_classifier = (
                    capsule_type._settle_exact_profile_provider_database_failure_custody
                )

                def pause_only_after_transaction_admission(prepared_database: Any) -> None:
                    database_custody = _profile_provider_database_custody(owner, ordinal=0)
                    transaction_attempt = database_custody.transaction_attempt
                    if transaction_attempt is None or precheck_started.is_set():
                        original_database_precheck(prepared_database)
                        return
                    shared["transaction_attempt"] = transaction_attempt
                    precheck_started.set()
                    if not release_precheck.wait(timeout=10):
                        raise AssertionError("post-admission precheck was not released")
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

                def run_admitted_transaction() -> None:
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

                with (
                    patch.object(
                        active_generation_pins,
                        "_revalidate_prepared_memory_profile_provider_database",
                        new=pause_only_after_transaction_admission,
                    ),
                    patch.object(
                        capsule_type,
                        "_settle_exact_profile_provider_database_failure_custody",
                        new=record_exact_transaction_classification,
                    ),
                ):
                    provider_thread = Thread(target=run_admitted_transaction, daemon=True)
                    provider_thread.start()
                    self.assertTrue(precheck_started.wait(timeout=10))

                    admitted = _profile_provider_database_custody(owner, ordinal=0)
                    self.assertEqual(admitted.state, "active")
                    self.assertIs(
                        admitted.transaction_attempt,
                        shared["transaction_attempt"],
                    )
                    self.assertFalse(callback_called)
                    self.assertFalse(transaction_finished.is_set())

                    snapshot = operation.interrupt_and_revoke()
                    self.assertIs(snapshot, operation.snapshot)
                    self.assertTrue(snapshot.revoked)
                    self.assertFalse(snapshot.outcome_unknown)
                    self.assertEqual(snapshot.sessions, ())
                    closed = _profile_provider_database_custody(owner, ordinal=0)
                    self.assertEqual(closed.state, "closed")
                    self.assertIs(
                        closed.transaction_attempt,
                        shared["transaction_attempt"],
                    )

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

                    release_precheck.set()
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
                release_precheck.set()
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

    def test_pre_reservation_close_cannot_overtake_exact_transaction_registration(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            joined = _build_join_fixture(
                Path(tmpdir),
                recall_count=0,
                observe_count=2,
                activate_memory_steward=True,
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
                operation = _open_memory_profile_operation_database_facet(prepared)

                capsule_type = active_generation_pins._VolatileMemoryProfilePlanCoordinationCapsule
                original_reserve = (
                    capsule_type._reserve_profile_provider_database_transaction_for_claimed_effect
                )
                original_capsule_close = (
                    capsule_type._close_profile_provider_database_for_claimed_effect
                )
                original_database_precheck = (
                    active_generation_pins._revalidate_prepared_memory_profile_provider_database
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

                def pause_post_reservation_precheck(prepared_database: Any) -> None:
                    database_custody = _profile_provider_database_custody(owner, ordinal=0)
                    transaction_attempt = shared.get("transaction_attempt")
                    if (
                        transaction_attempt is None
                        or database_custody.transaction_attempt is not transaction_attempt
                        or post_reservation_precheck_started.is_set()
                    ):
                        original_database_precheck(prepared_database)
                        return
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
                        active_generation_pins,
                        "_revalidate_prepared_memory_profile_provider_database",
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
                activate_memory_steward=True,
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
                operation = _open_memory_profile_operation_database_facet(prepared)
                custody_type = type(custody)
                activation_method_name = (
                    "_activate_profile_provider_database_"
                    "and_retain_terminal_claim_for_claimed_effect"
                )
                original_activate = getattr(custody_type, activation_method_name)
                original_open = active_generation_pins._open_memory_profile_provider_database
                original_context_init = _MemoryProfileOperationDatabaseContext.__init__

                def capture_task_7_operation(prepared_database: Any) -> Any:
                    task_7_operation = original_open(prepared_database)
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
                        active_generation_pins,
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

                with self.assertRaises(MemoryProviderDatabaseUnavailable) as raised:
                    task_7_context.with_transaction(forbidden_task_7_callback)
                self.assertEqual(
                    str(raised.exception),
                    MEMORY_PROVIDER_DATABASE_UNAVAILABLE_REASON,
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
                with self.assertRaises(MemoryProviderDatabaseUnavailable):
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
                activate_memory_steward=True,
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
                winner = _open_memory_profile_operation_database_facet(prepared)
                loser = _open_memory_profile_operation_database_facet(prepared)
                winner.__enter__()
                self.assertEqual(
                    winner.provider_context.with_transaction(
                        lambda database: database.execute(
                            "INSERT INTO memory_items(item_key) VALUES (?)",
                            ("terminal-claim-winner",),
                        )
                    ),
                    1,
                )
                owner._revoke()

                loser._entered = True
                loser._activated = True
                loser._terminal_claim = object.__new__(
                    active_generation_pins._MemoryProfileProviderDatabaseActivationAttempt
                )
                _assert_profile_facet_unavailable(self, loser.freeze_and_revoke)

                winner_snapshot = winner.freeze_and_revoke()
                _assert_known_committed_write_snapshot(self, winner_snapshot)
                self.assertEqual(
                    _read_memory_item_keys(joined, lane.participant.provider.provider_plugin_id),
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
                activate_memory_steward=True,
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
                operation = _open_memory_profile_operation_database_facet(prepared)
                operation.__enter__()
                retained_context = operation.provider_context
                self.assertEqual(
                    retained_context.with_transaction(
                        lambda database: database.execute(
                            "INSERT INTO memory_items(item_key) VALUES (?)",
                            ("facet-publishes-during-capsule-revoke",),
                        )
                    ),
                    1,
                )

                original_interrupt = active_generation_pins._MemoryProfileProviderDatabaseOperation.interrupt_and_revoke
                capsule_type = active_generation_pins._VolatileMemoryProfilePlanCoordinationCapsule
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
                        active_generation_pins._MemoryProfileProviderDatabaseOperation,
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
                    _read_memory_item_keys(joined, lane.participant.provider.provider_plugin_id),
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

    def test_task_7_callback_failure_preserves_known_rollback_evidence(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            joined = _build_join_fixture(
                Path(tmpdir),
                recall_count=0,
                observe_count=1,
                activate_memory_steward=True,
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

                def insert_then_fail(database: Any) -> None:
                    database.execute(
                        "INSERT INTO memory_items(item_key) VALUES (?)",
                        ("rolled-back",),
                    )
                    raise RuntimeError("provider callback failed")

                with operation:
                    _assert_profile_facet_unavailable(
                        self,
                        lambda: operation.provider_context.with_transaction(insert_then_fail),
                    )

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
                    MemoryProviderDatabaseSessionOutcome.KNOWN_ROLLED_BACK,
                )
                self.assertEqual(
                    _read_memory_item_keys(joined, lane.participant.provider.provider_plugin_id),
                    (),
                )
            finally:
                _release_and_stop(joined, owner=owner, other=other, custody=custody)

    def test_task_7_base_exception_preserves_primary_and_rollback_evidence(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            joined = _build_join_fixture(
                Path(tmpdir),
                recall_count=0,
                observe_count=1,
                activate_memory_steward=True,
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
                primary = _FatalProbe("provider control flow")

                def insert_then_abort(database: Any) -> None:
                    database.execute(
                        "INSERT INTO memory_items(item_key) VALUES (?)",
                        ("base-exception-rolled-back",),
                    )
                    raise primary

                with operation, self.assertRaises(_FatalProbe) as raised:
                    operation.provider_context.with_transaction(insert_then_abort)

                self.assertIs(raised.exception, primary)
                snapshot = operation.snapshot
                self.assertIsNotNone(snapshot)
                self.assertFalse(snapshot.outcome_unknown)  # type: ignore[union-attr]
                self.assertEqual(len(snapshot.sessions), 1)  # type: ignore[union-attr]
                self.assertIs(
                    snapshot.sessions[0].outcome,  # type: ignore[union-attr]
                    MemoryProviderDatabaseSessionOutcome.KNOWN_ROLLED_BACK,
                )
                self.assertEqual(
                    _read_memory_item_keys(joined, lane.participant.provider.provider_plugin_id),
                    (),
                )
            finally:
                _release_and_stop(joined, owner=owner, other=other, custody=custody)

    def test_task_7_commit_uncertainty_preserves_outcome_unknown_evidence(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            joined = _build_join_fixture(
                Path(tmpdir),
                recall_count=0,
                observe_count=1,
                activate_memory_steward=True,
                with_memory_provider_databases=True,
            )
            owner = other = custody = None
            try:
                owner, other, custody, lane = _claim_observe_lane(joined)
                original_controller_init = (
                    database_commands.SQLiteMemoryProviderDatabaseController.__init__
                )

                def initialize_with_commit_fault(
                    controller: Any,
                    *args: Any,
                    **kwargs: Any,
                ) -> None:
                    original_controller_init(controller, *args, **kwargs)

                    def fail_after_commit(point: str) -> None:
                        if point == MEMORY_PROVIDER_DATABASE_FAULT_AFTER_COMMIT:
                            raise RuntimeError("uncertain commit readback")

                    controller._fault_hook = fail_after_commit

                with patch.object(
                    database_commands.SQLiteMemoryProviderDatabaseController,
                    "__init__",
                    new=initialize_with_commit_fault,
                ):
                    prepared = _prepare_memory_observe_profile_database_facet(
                        prepared_owner=owner,
                        lane_custody=custody,
                        admitted_lane=lane,
                    )
                    operation = _open_memory_profile_operation_database_facet(prepared)
                    with operation:
                        _assert_profile_facet_unavailable(
                            self,
                            lambda: operation.provider_context.with_transaction(
                                lambda database: database.execute(
                                    "INSERT INTO memory_items(item_key) VALUES (?)",
                                    ("outcome-unknown",),
                                )
                            ),
                        )

                snapshot = operation.snapshot
                self.assertIsNotNone(snapshot)
                self.assertTrue(snapshot.outcome_unknown)  # type: ignore[union-attr]
                self.assertEqual(len(snapshot.sessions), 1)  # type: ignore[union-attr]
                self.assertIs(
                    snapshot.sessions[0].mode,  # type: ignore[union-attr]
                    MemoryProviderDatabaseSessionMode.WRITE,
                )
                self.assertIs(
                    snapshot.sessions[0].outcome,  # type: ignore[union-attr]
                    MemoryProviderDatabaseSessionOutcome.OUTCOME_UNKNOWN,
                )
            finally:
                _release_and_stop(joined, owner=owner, other=other, custody=custody)

    def test_observe_grant_revocation_blocks_next_transaction_before_callback(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            joined = _build_join_fixture(
                Path(tmpdir),
                recall_count=0,
                observe_count=1,
                activate_memory_steward=True,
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
                callback_called = False
                with operation:
                    retained_context = operation.provider_context
                    self.assertEqual(
                        retained_context.with_transaction(
                            lambda database: database.execute(
                                "INSERT INTO memory_items(item_key) VALUES (?)",
                                ("profile-observe",),
                            )
                        ),
                        1,
                    )
                    _set_exact_authority(joined, lane.participant, active=False)

                    def forbidden_callback(_database: Any) -> None:
                        nonlocal callback_called
                        callback_called = True

                    _assert_profile_facet_unavailable(
                        self,
                        lambda: retained_context.with_transaction(forbidden_callback),
                    )

                self.assertFalse(callback_called)
                snapshot = operation.snapshot
                self.assertIsNotNone(snapshot)
                self.assertFalse(snapshot.outcome_unknown)  # type: ignore[union-attr]
                self.assertEqual(len(snapshot.sessions), 1)  # type: ignore[union-attr]
                self.assertIs(
                    snapshot.sessions[0].outcome,  # type: ignore[union-attr]
                    MemoryProviderDatabaseSessionOutcome.KNOWN_COMMITTED,
                )
                _assert_profile_facet_unavailable(
                    self,
                    lambda: retained_context.with_transaction(lambda _database: None),
                )
            finally:
                _release_and_stop(joined, owner=owner, other=other, custody=custody)

    def test_cross_lane_substitution_is_rejected_before_database_open(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            joined = _build_join_fixture(
                Path(tmpdir),
                recall_count=2,
                observe_count=0,
                activate_memory_steward=True,
                with_memory_provider_databases=True,
            )
            owner = other = None
            custodies: tuple[_MemoryRecallProfileLaneExecutionCustody, ...] = ()
            try:
                owner, other = _prepare_joined(joined)
                owner._claim_for_fanout()
                for participant in owner._plan_for_fanout().participants:
                    _set_exact_authority(joined, participant, active=True)
                custodies = owner._ordered_lane_execution_custodies_for_fanout()
                lanes = []
                for custody in custodies:
                    custody._claim_for_recall_execution(
                        _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                        prepared_owner=owner,
                    )
                    lanes.append(
                        custody._admitted_lane_for_effect(
                            _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                            prepared_owner=owner,
                        )
                    )
                first = _prepare_memory_recall_profile_database_facet(
                    prepared_owner=owner,
                    lane_custody=custodies[0],
                    admitted_lane=lanes[0],
                )
                forged = replace(
                    first,
                    _lane_custody=custodies[1],
                    _admitted_lane=lanes[1],
                    _participant=lanes[1].participant,
                )
                with (
                    patch(
                        "branespace.app.services.memory_operations.active_generation_pins."
                        "_open_memory_profile_provider_database"
                    ) as open_database,
                    self.assertRaises(_MemoryProfileOperationDatabaseFacetUnavailable),
                ):
                    _open_memory_profile_operation_database_facet(forged).__enter__()
                open_database.assert_not_called()
            finally:
                if owner is not None:
                    for custody in custodies:
                        with suppress(BaseException):
                            custody._release_after_invocation(
                                _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                                prepared_owner=owner,
                            )
                _release_and_stop(joined, owner=owner, other=other, custody=None)

    def test_no_persistence_observe_cannot_prepare_a_profile_database_facet(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            joined = _build_join_fixture(
                Path(tmpdir),
                recall_count=0,
                observe_count=1,
                no_persistence_observe=True,
                activate_memory_steward=True,
                with_memory_provider_databases=True,
            )
            owner = other = custody = None
            try:
                other, owner = _prepare_joined(joined)
                owner._claim_for_fanout()
                custody = owner._ordered_lane_execution_custodies_for_fanout()[0]
                custody._claim_for_persistence_denied_outcome(
                    _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                    prepared_owner=owner,
                )
                custody._participant_and_operation_nonce_for_persistence_denied_outcome(
                    _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                    prepared_owner=owner,
                )
                with (
                    patch.object(
                        active_generation_pins,
                        "_prepare_memory_profile_provider_database",
                        side_effect=AssertionError(
                            "no-persistence Observe reached database preparation"
                        ),
                    ) as prepare_database,
                    self.assertRaises(_MemoryProfileOperationDatabaseFacetUnavailable),
                ):
                    _prepare_memory_observe_profile_database_facet(
                        prepared_owner=owner,
                        lane_custody=custody,
                        admitted_lane=joined.observe_admitted.lanes[0],
                    )
                prepare_database.assert_not_called()
            finally:
                _release_and_stop(joined, owner=owner, other=other, custody=custody)

    def test_primary_base_exception_survives_secondary_context_cleanup_failure(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            joined = _build_join_fixture(
                Path(tmpdir),
                recall_count=1,
                observe_count=0,
                activate_memory_steward=True,
                with_memory_provider_databases=True,
            )
            owner = other = custody = None
            try:
                owner, other, custody, lane = _claim_recall_lane(joined)
                prepared = _prepare_memory_recall_profile_database_facet(
                    prepared_owner=owner,
                    lane_custody=custody,
                    admitted_lane=lane,
                )
                operation = _open_memory_profile_operation_database_facet(prepared)
                primary = _FatalProbe("primary")
                secondary = _FatalProbe("secondary cleanup")
                with (
                    patch.object(
                        _MemoryProfileOperationDatabaseFacetOperation,
                        "freeze_and_revoke",
                        side_effect=secondary,
                    ),
                    self.assertRaises(_FatalProbe) as raised,
                    operation,
                ):
                    raise primary
                self.assertIs(raised.exception, primary)
                operation.interrupt_and_revoke()
                custody._revalidate_claimed_for_effect(
                    _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                    prepared_owner=owner,
                )
            finally:
                _release_and_stop(joined, owner=owner, other=other, custody=custody)


def _claim_recall_lane(joined: _JoinFixture):
    recall, observe = _prepare_joined(joined)
    recall._claim_for_fanout()
    custody = recall._ordered_lane_execution_custodies_for_fanout()[0]
    participant, _operation_nonce = custody._participant_and_operation_nonce_for_fanout(
        _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
        prepared_owner=recall,
    )
    _set_exact_authority(joined, participant, active=True)
    custody._claim_for_recall_execution(
        _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
        prepared_owner=recall,
    )
    lane = custody._admitted_lane_for_effect(
        _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
        prepared_owner=recall,
    )
    return recall, observe, custody, lane


def _claim_observe_lane(joined: _JoinFixture):
    recall, observe = _prepare_joined(joined)
    observe._claim_for_fanout()
    custody = observe._ordered_lane_execution_custodies_for_fanout()[0]
    participant, _operation_nonce = custody._participant_and_operation_nonce_for_fanout(
        _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
        prepared_owner=observe,
    )
    _set_exact_authority(joined, participant, active=True)
    custody._claim_for_observe_execution(
        _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
        prepared_owner=observe,
    )
    lane = custody._admitted_lane_for_effect(
        _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
        prepared_owner=observe,
    )
    return observe, recall, custody, lane


def _set_exact_authority(
    joined: _JoinFixture,
    participant: Any,
    *,
    active: bool,
) -> None:
    binding = participant.binding
    scope = participant.authority_scope
    with closing(connect_database(database_path(joined.fixture.memory.app_home))) as connection:
        service = ScopedPermissionGrantService(
            grants=SQLiteScopedPermissionGrantStore(connection),
            events=SQLiteEventStore(connection),
            transactions=SQLiteUnitOfWork(connection),
        )
        arguments = {
            "caller_plugin_id": binding.caller_plugin_id,
            "capability_name": binding.capability_name,
            "risk_class": RiskClass.HIGH,
            "authority_scope_schema_id": scope.schema_id,
            "authority_scope_digest": scope.digest,
            "actor_id": None,
        }
        if active:
            service.grant(authority_scope=scope.payload, **arguments)
        else:
            service.revoke(**arguments)


def _release_and_stop(
    joined: _JoinFixture,
    *,
    owner: Any,
    other: Any,
    custody: Any,
) -> None:
    if custody is not None and owner is not None:
        with suppress(BaseException):
            custody._release_after_invocation(
                _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                prepared_owner=owner,
            )
    for coordination in (owner, other):
        if coordination is not None:
            with suppress(BaseException):
                coordination._revoke()
    asyncio.run(joined.fixture.mounted_runtime.stop())


def _read_memory_item_keys(
    joined: _JoinFixture,
    provider_plugin_id: str,
) -> tuple[str, ...]:
    path = plugin_database_path(
        joined.fixture.memory.app_home,
        plugin_id=provider_plugin_id,
    )
    with closing(connect_readonly_database(path)) as connection:
        return tuple(
            str(row[0])
            for row in connection.execute(
                "SELECT item_key FROM memory_items ORDER BY item_key"
            ).fetchall()
        )


def _profile_provider_database_custody(owner: Any, *, ordinal: int) -> Any:
    capsule = object.__getattribute__(
        owner,
        "_PreparedMemoryProfileCoordination__capsule",
    )
    database_custodies = object.__getattribute__(
        capsule,
        "_VolatileMemoryProfilePlanCoordinationCapsule__profile_provider_database_custody",
    )
    return database_custodies[ordinal]


def _assert_profile_facet_unavailable(
    testcase: unittest.TestCase,
    callback: Any,
) -> None:
    with testcase.assertRaises(_MemoryProfileOperationDatabaseFacetUnavailable) as raised:
        callback()
    testcase.assertEqual(
        str(raised.exception),
        _MEMORY_PROFILE_OPERATION_DATABASE_FACET_UNAVAILABLE_REASON,
    )
    testcase.assertIsNone(raised.exception.__cause__)


def _assert_known_committed_write_snapshot(
    testcase: unittest.TestCase,
    snapshot: Any,
) -> None:
    testcase.assertIsNotNone(snapshot)
    testcase.assertFalse(snapshot.outcome_unknown)
    testcase.assertEqual(len(snapshot.sessions), 1)
    testcase.assertIs(
        snapshot.sessions[0].mode,
        MemoryProviderDatabaseSessionMode.WRITE,
    )
    testcase.assertIs(
        snapshot.sessions[0].outcome,
        MemoryProviderDatabaseSessionOutcome.KNOWN_COMMITTED,
    )


def _assert_not_copyable_or_pickleable(
    testcase: unittest.TestCase,
    value: Any,
    *,
    expected_reason: str = _MEMORY_PROFILE_OPERATION_DATABASE_FACET_UNAVAILABLE_REASON,
) -> None:
    for operation in (
        lambda: copy.copy(value),
        lambda: copy.deepcopy(value),
        lambda: pickle.dumps(value),
    ):
        with testcase.assertRaises(TypeError) as raised:
            operation()
        testcase.assertEqual(str(raised.exception), expected_reason)


if __name__ == "__main__":
    unittest.main()
