from __future__ import annotations

import tempfile
import unittest
from contextlib import suppress
from dataclasses import replace
from pathlib import Path
from threading import Event, Thread
from typing import Any
from unittest.mock import patch

import branespace.app.services.memory.operation_databases.database_facets as generic_database_facets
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
from branespace.app.services.memory.operation_coordination.active_generation.custody_types import (
    _MemoryRecallProfileLaneExecutionCustody,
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
from branespace.app.services.memory.provider_databases import commands as database_commands
from branespace.app.services.memory.provider_databases import queries as database_queries
from branespace.app.services.memory.provider_databases.dtos import (
    MemoryProviderDatabaseSessionMode,
    MemoryProviderDatabaseSessionOutcome,
)
from branespace.plugin_api.memory.corpus_v1 import MemoryCorpusUnavailable
from tests.support.memory.profiles.profile_coordination import _build_join_fixture, _prepare_joined

from .memory_profile_operation_database_facet_race_cases import (
    _MemoryProfileOperationDatabaseFacetRaceCases,
)
from .memory_profile_operation_database_facet_support import (
    _assert_known_committed_write_snapshot,
    _assert_not_copyable_or_pickleable,
    _assert_profile_facet_unavailable,
    _corpus_binding,
    _FatalProbe,
    _MemoryProfileOperationDatabaseFacetAssertions,
    _read_memory_items,
    _release_and_stop,
    _retain_memory_item,
    _set_exact_authority,
    _single_facet_env,
)


class MemoryProfileOperationDatabaseFacetTests(
    _MemoryProfileOperationDatabaseFacetAssertions,
    _MemoryProfileOperationDatabaseFacetRaceCases,
    unittest.TestCase,
):
    def test_recall_profile_facet_uses_only_exact_custody_and_profile_database_seams(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            joined = _build_join_fixture(
                Path(tmpdir),
                recall_count=1,
                observe_count=0,
                with_memory_provider_databases=True,
            )
            owner = other = custody = None
            try:
                from .memory_profile_operation_database_facet_support import _claim_recall_lane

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
                        database_queries, "_prepare_memory_provider_database", side_effect=forbidden
                    ),
                    patch.object(
                        database_queries,
                        "_revalidate_prepared_memory_provider_database",
                        side_effect=forbidden,
                    ),
                    patch.object(
                        database_commands, "_open_memory_provider_database", side_effect=forbidden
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
                        prepared_owner=owner, lane_custody=custody, admitted_lane=lane
                    )
                    operation = _open_memory_profile_operation_database_facet(
                        prepared, corpus_binding=_corpus_binding(prepared)
                    )
                    self.assertIs(type(prepared), _PreparedMemoryProfileOperationDatabaseFacet)
                    self.assertIs(type(operation), _MemoryProfileOperationDatabaseFacetOperation)
                    _assert_not_copyable_or_pickleable(self, prepared)
                    _assert_not_copyable_or_pickleable(self, operation)
                    self.assertFalse(hasattr(prepared, "_provider_database"))
                    self.assertFalse(hasattr(operation, "_task_7_operation"))
                    with operation:
                        retained_context = operation.provider_context
                        _assert_not_copyable_or_pickleable(self, retained_context)
                        self.assertFalse(hasattr(retained_context, "_task_7_context"))
                        self.assertIsNone(
                            retained_context.with_transaction(
                                lambda database: database.snapshot().generation
                            ),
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
                custody = None
                _assert_profile_facet_unavailable(
                    self,
                    lambda: retained_context.with_transaction(lambda _database: None),
                )
            finally:
                _release_and_stop(joined, owner=owner, other=other, custody=custody)

    def test_post_task_7_currentness_drift_preserves_known_commit_evidence(self) -> None:
        with _single_facet_env() as env:
            drift_injected = False
            original_transaction = database_commands.MemoryProviderDatabaseContext.with_transaction

            def transaction_then_drift(context: Any, work: Any) -> Any:
                nonlocal drift_injected
                result = original_transaction(context, work)
                _set_exact_authority(env.joined, env.lane.participant, active=False)
                drift_injected = True
                return result

            with (
                patch.object(
                    database_commands.MemoryProviderDatabaseContext,
                    "with_transaction",
                    new=transaction_then_drift,
                ),
                env.operation,
            ):
                self.assertEqual(
                    env.operation.provider_context.with_transaction(
                        lambda database: _retain_memory_item(database, "post-task-7-drift")
                    ),
                    1,
                )

            self.assertTrue(drift_injected)
            _assert_known_committed_write_snapshot(self, env.operation.snapshot)
            self.assertEqual(
                _read_memory_items(env.joined, env.lane.participant.provider.provider_plugin_id),
                ("post-task-7-drift",),
            )

    def test_capsule_revoke_after_task_7_freeze_preserves_known_commit_evidence(self) -> None:
        with _single_facet_env() as env:
            frozen = Event()
            release = Event()
            close_results: list[Any] = []
            close_failures: list[BaseException] = []
            task_7_snapshots: list[Any] = []
            close_thread: Thread | None = None
            try:
                env.operation.__enter__()
                self.assertEqual(
                    env.operation.provider_context.with_transaction(
                        lambda database: _retain_memory_item(database, "snapshot-wins-revoke-race")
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
                        close_results.append(env.operation.freeze_and_revoke())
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
                    env.owner._revoke()
                    release.set()
                    close_thread.join(timeout=10)
                    self.assertFalse(close_thread.is_alive())

                self.assertEqual(close_failures, [])
                self.assertEqual(len(task_7_snapshots), 1)
                self.assertEqual(len(close_results), 1)
                for snapshot in (task_7_snapshots[0], close_results[0], env.operation.snapshot):
                    _assert_known_committed_write_snapshot(self, snapshot)
                self.assertEqual(
                    _read_memory_items(
                        env.joined, env.lane.participant.provider.provider_plugin_id
                    ),
                    ("snapshot-wins-revoke-race",),
                )
            finally:
                release.set()
                if close_thread is not None:
                    close_thread.join(timeout=10)

    def test_capsule_revoke_before_facet_close_preserves_known_commit_evidence(self) -> None:
        with _single_facet_env() as env:
            env.operation.__enter__()
            retained_context = env.operation.provider_context
            self.assertEqual(
                retained_context.with_transaction(
                    lambda database: _retain_memory_item(database, "revoke-before-facet-close")
                ),
                1,
            )
            env.owner._revoke()
            env.owner._revoke()
            returned_snapshot = env.operation.freeze_and_revoke()
            retained_snapshot = env.operation.snapshot

            self.assertIs(returned_snapshot, retained_snapshot)
            self.assertIs(env.operation.freeze_and_revoke(), retained_snapshot)
            _assert_known_committed_write_snapshot(self, returned_snapshot)
            self.assertEqual(
                _read_memory_items(env.joined, env.lane.participant.provider.provider_plugin_id),
                ("revoke-before-facet-close",),
            )
            _assert_profile_facet_unavailable(
                self,
                lambda: retained_context.with_transaction(lambda _database: None),
            )

    def test_concurrent_outer_facet_closes_share_one_terminal_snapshot(self) -> None:
        with _single_facet_env() as env:
            winning_close_started = Event()
            release_winning_close = Event()
            second_close_started = Event()
            second_close_finished = Event()
            close_results: dict[str, Any] = {}
            close_failures: list[BaseException] = []
            first_thread: Thread | None = None
            second_thread: Thread | None = None
            try:
                env.operation.__enter__()
                self.assertEqual(
                    env.operation.provider_context.with_transaction(
                        lambda database: _retain_memory_item(database, "concurrent-outer-close")
                    ),
                    1,
                )
                capsule_type = (
                    active_generation_custody._VolatileMemoryProfilePlanCoordinationCapsule
                )
                original_close = capsule_type._close_profile_provider_database_for_claimed_effect

                def pause_winning_close(capsule: Any, *args: Any, **kwargs: Any) -> Any:
                    if not winning_close_started.is_set():
                        winning_close_started.set()
                        if not release_winning_close.wait(timeout=10):
                            raise AssertionError("winning profile-facet close was not released")
                    return original_close(capsule, *args, **kwargs)

                def close_first() -> None:
                    try:
                        close_results["first"] = env.operation.freeze_and_revoke()
                    except BaseException as error:
                        close_failures.append(error)

                def close_second() -> None:
                    second_close_started.set()
                    try:
                        close_results["second"] = env.operation.interrupt_and_revoke()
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
                self.assertIs(first_snapshot, close_results["second"])
                self.assertIs(first_snapshot, env.operation.snapshot)
                _assert_known_committed_write_snapshot(self, first_snapshot)
                for sensitive in (
                    "concurrent-outer-close",
                    env.lane.participant.selection.provider_id,
                    str(env.joined.fixture.memory.app_home),
                ):
                    self.assertNotIn(sensitive, repr(first_snapshot))
                self.assertEqual(
                    _read_memory_items(
                        env.joined, env.lane.participant.provider.provider_plugin_id
                    ),
                    ("concurrent-outer-close",),
                )
            finally:
                release_winning_close.set()
                for thread in (first_thread, second_thread):
                    if thread is not None:
                        thread.join(timeout=10)

    def test_concurrent_outer_close_recovers_snapshot_after_winner_publication_failure(
        self,
    ) -> None:
        with _single_facet_env() as env:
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
                env.operation.__enter__()
                retained_context = env.operation.provider_context
                self.assertEqual(
                    retained_context.with_transaction(
                        lambda database: _retain_memory_item(
                            database, "recover-concurrent-close-snapshot"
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
                        close_results["first"] = env.operation.freeze_and_revoke()
                    except BaseException as error:
                        close_failures["first"] = error

                def retry_close() -> None:
                    retry_started.set()
                    try:
                        close_results["retry"] = env.operation.interrupt_and_revoke()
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
                    close_failures["first"], _MemoryProfileOperationDatabaseFacetUnavailable
                )
                self.assertEqual(set(close_results), {"retry"})
                self.assertEqual(len(lower_snapshots), 1)
                recovered_snapshot = close_results["retry"]
                self.assertIs(recovered_snapshot, lower_snapshots[0])
                self.assertIs(recovered_snapshot, env.operation.snapshot)
                _assert_known_committed_write_snapshot(self, recovered_snapshot)
                for sensitive in (
                    "recover-concurrent-close-snapshot",
                    env.lane.participant.selection.provider_id,
                    str(env.joined.fixture.memory.app_home),
                ):
                    self.assertNotIn(sensitive, repr(recovered_snapshot))
                _assert_profile_facet_unavailable(
                    self,
                    lambda: retained_context.with_transaction(lambda _database: None),
                )
                self.assertEqual(
                    _read_memory_items(
                        env.joined, env.lane.participant.provider.provider_plugin_id
                    ),
                    ("recover-concurrent-close-snapshot",),
                )
            finally:
                release_failing_close.set()
                for thread in (failing_thread, retry_thread):
                    if thread is not None:
                        thread.join(timeout=10)

    def test_capsule_revoke_interrupts_in_flight_profile_transaction(self) -> None:
        with _single_facet_env() as env:
            operation_ready = Event()
            callback_started = Event()
            release_callback = Event()
            revoke_started = Event()
            revoke_finished = Event()
            shared: dict[str, Any] = {}
            provider_thread: Thread | None = None
            revoke_thread: Thread | None = None
            try:

                def run_provider_transaction() -> None:
                    try:
                        env.operation.__enter__()
                        context = env.operation.provider_context
                        shared["context"] = context
                        operation_ready.set()

                        def blocked_write(database: Any) -> None:
                            callback_started.set()
                            if not release_callback.wait(timeout=10):
                                raise AssertionError("in-flight provider callback was not released")
                            try:
                                _retain_memory_item(database, "revoked-in-flight-write")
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
                        env.owner._revoke()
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
                self.assertIsInstance(shared.get("callback_error"), MemoryCorpusUnavailable)
                self.assertEqual(
                    str(shared["callback_error"]), "Memory corpus operation is unavailable."
                )
                self.assertIsInstance(
                    shared.get("transaction_error"),
                    _MemoryProfileOperationDatabaseFacetUnavailable,
                )
                self.assertEqual(
                    str(shared["transaction_error"]),
                    _MEMORY_PROFILE_OPERATION_DATABASE_FACET_UNAVAILABLE_REASON,
                )

                snapshot = env.operation.snapshot
                self.assertIsNotNone(snapshot)
                self.assertTrue(snapshot.revoked)
                self.assertTrue(snapshot.outcome_unknown)
                self.assertEqual(len(snapshot.sessions), 1)
                self.assertEqual(snapshot.sessions[0].ordinal, 1)
                self.assertIs(snapshot.sessions[0].mode, MemoryProviderDatabaseSessionMode.WRITE)
                self.assertIs(
                    snapshot.sessions[0].outcome,
                    MemoryProviderDatabaseSessionOutcome.OUTCOME_UNKNOWN,
                )
                for sensitive in (
                    "revoked-in-flight-write",
                    env.lane.participant.selection.provider_id,
                    str(env.joined.fixture.memory.app_home),
                ):
                    self.assertNotIn(sensitive, repr(snapshot))
                self.assertEqual(
                    _read_memory_items(
                        env.joined, env.lane.participant.provider.provider_plugin_id
                    ),
                    (),
                )

                retained_context = shared["context"]
                _assert_profile_facet_unavailable(
                    self,
                    lambda: retained_context.with_transaction(lambda _database: None),
                )
                _set_exact_authority(env.joined, env.lane.participant, active=False)
                _set_exact_authority(env.joined, env.lane.participant, active=True)
                revived_callback_called = False

                def forbidden_revival(_database: Any) -> None:
                    nonlocal revived_callback_called
                    revived_callback_called = True

                _assert_profile_facet_unavailable(
                    self,
                    lambda: retained_context.with_transaction(forbidden_revival),
                )
                self.assertFalse(revived_callback_called)
                self.assertIs(env.operation.snapshot, snapshot)
            finally:
                release_callback.set()
                for thread in (provider_thread, revoke_thread):
                    if thread is not None:
                        thread.join(timeout=10)

    def test_closed_in_flight_transaction_unwind_preserves_sibling_lane(self) -> None:
        self._assert_closed_in_flight_transaction_unwind_preserves_sibling(
            release_closed_lane_before_unwind=False,
        )

    def test_released_closed_lane_retains_only_tombstone_until_transaction_unwinds(self) -> None:
        self._assert_closed_in_flight_transaction_unwind_preserves_sibling(
            release_closed_lane_before_unwind=True,
        )

    def test_task_7_callback_failure_preserves_known_rollback_evidence(self) -> None:
        with _single_facet_env() as env:

            def insert_then_fail(database: Any) -> None:
                _retain_memory_item(database, "rolled-back")
                raise RuntimeError("provider callback failed")

            with env.operation:
                _assert_profile_facet_unavailable(
                    self,
                    lambda: env.operation.provider_context.with_transaction(insert_then_fail),
                )

            snapshot = env.operation.snapshot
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
                _read_memory_items(env.joined, env.lane.participant.provider.provider_plugin_id),
                (),
            )

    def test_task_7_base_exception_preserves_primary_and_rollback_evidence(self) -> None:
        with _single_facet_env() as env:
            primary = _FatalProbe("provider control flow")

            def insert_then_abort(database: Any) -> None:
                _retain_memory_item(database, "base-exception-rolled-back")
                raise primary

            with env.operation, self.assertRaises(_FatalProbe) as raised:
                env.operation.provider_context.with_transaction(insert_then_abort)

            self.assertIs(raised.exception, primary)
            snapshot = env.operation.snapshot
            self.assertIsNotNone(snapshot)
            self.assertFalse(snapshot.outcome_unknown)  # type: ignore[union-attr]
            self.assertEqual(len(snapshot.sessions), 1)  # type: ignore[union-attr]
            self.assertIs(
                snapshot.sessions[0].outcome,  # type: ignore[union-attr]
                MemoryProviderDatabaseSessionOutcome.KNOWN_ROLLED_BACK,
            )
            self.assertEqual(
                _read_memory_items(env.joined, env.lane.participant.provider.provider_plugin_id),
                (),
            )

    def test_observe_grant_revocation_blocks_next_transaction_before_callback(self) -> None:
        with _single_facet_env() as env:
            callback_called = False
            with env.operation:
                retained_context = env.operation.provider_context
                self.assertEqual(
                    retained_context.with_transaction(
                        lambda database: _retain_memory_item(database, "profile-observe")
                    ),
                    1,
                )
                _set_exact_authority(env.joined, env.lane.participant, active=False)

                def forbidden_callback(_database: Any) -> None:
                    nonlocal callback_called
                    callback_called = True

                _assert_profile_facet_unavailable(
                    self,
                    lambda: retained_context.with_transaction(forbidden_callback),
                )

            self.assertFalse(callback_called)
            snapshot = env.operation.snapshot
            self.assertIsNotNone(snapshot)
            self.assertFalse(snapshot.outcome_unknown)  # type: ignore[union-attr]
            self.assertEqual(
                tuple((entry.ordinal, entry.mode, entry.outcome) for entry in snapshot.sessions),
                (
                    (
                        1,
                        MemoryProviderDatabaseSessionMode.WRITE,
                        MemoryProviderDatabaseSessionOutcome.KNOWN_COMMITTED,
                    ),
                    (
                        2,
                        MemoryProviderDatabaseSessionMode.WRITE,
                        MemoryProviderDatabaseSessionOutcome.KNOWN_ROLLED_BACK,
                    ),
                ),
            )
            self.assertEqual(
                _read_memory_items(env.joined, env.lane.participant.provider.provider_plugin_id),
                ("profile-observe",),
            )
            _assert_profile_facet_unavailable(
                self,
                lambda: retained_context.with_transaction(lambda _database: None),
            )

    def test_cross_lane_substitution_is_rejected_before_database_open(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            joined = _build_join_fixture(
                Path(tmpdir),
                recall_count=2,
                observe_count=0,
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
                    prepared_owner=owner, lane_custody=custodies[0], admitted_lane=lanes[0]
                )
                forged = replace(
                    first,
                    _lane_custody=custodies[1],
                    _admitted_lane=lanes[1],
                    _participant=lanes[1].participant,
                )
                with (
                    patch(
                        "branespace.app.services.memory.operation_coordination."
                        "active_generation.profile_database_admission."
                        "_open_memory_profile_provider_database"
                    ) as open_database,
                    self.assertRaises(_MemoryProfileOperationDatabaseFacetUnavailable),
                ):
                    _open_memory_profile_operation_database_facet(
                        forged, corpus_binding=_corpus_binding(forged)
                    ).__enter__()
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
                        profile_database_admission,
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
        with _single_facet_env(recall=True) as env:
            primary = _FatalProbe("primary")
            secondary = _FatalProbe("secondary cleanup")
            with (
                patch.object(
                    _MemoryProfileOperationDatabaseFacetOperation,
                    "freeze_and_revoke",
                    side_effect=secondary,
                ),
                self.assertRaises(_FatalProbe) as raised,
                env.operation,
            ):
                raise primary
            self.assertIs(raised.exception, primary)
            env.operation.interrupt_and_revoke()
            env.custody._revalidate_claimed_for_effect(
                _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                prepared_owner=env.owner,
            )

    def test_forged_loser_terminal_claim_cannot_consume_revoked_winner_evidence(self) -> None:
        with _single_facet_env() as env:
            winner = env.operation
            loser = _open_memory_profile_operation_database_facet(
                env.prepared, corpus_binding=_corpus_binding(env.prepared)
            )
            winner.__enter__()
            self.assertEqual(
                winner.provider_context.with_transaction(
                    lambda database: _retain_memory_item(database, "terminal-claim-winner")
                ),
                1,
            )
            env.owner._revoke()

            loser._entered = True
            loser._activated = True
            loser._terminal_claim = object.__new__(
                active_generation_admission._MemoryProfileProviderDatabaseActivationAttempt
            )
            _assert_profile_facet_unavailable(self, loser.freeze_and_revoke)

            winner_snapshot = winner.freeze_and_revoke()
            _assert_known_committed_write_snapshot(self, winner_snapshot)
            self.assertEqual(
                _read_memory_items(env.joined, env.lane.participant.provider.provider_plugin_id),
                ("terminal-claim-winner",),
            )

    def test_facet_close_publishes_frozen_evidence_while_capsule_revoke_pauses(self) -> None:
        with _single_facet_env() as env:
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
                env.operation.__enter__()
                retained_context = env.operation.provider_context
                self.assertEqual(
                    retained_context.with_transaction(
                        lambda database: _retain_memory_item(
                            database, "facet-publishes-during-capsule-revoke"
                        )
                    ),
                    1,
                )
                database_operation_type = database_commands._MemoryProfileProviderDatabaseOperation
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

                def mark_facet_capsule_close(capsule: Any, *args: Any, **kwargs: Any) -> Any:
                    facet_capsule_close_started.set()
                    return original_capsule_close(capsule, *args, **kwargs)

                def revoke_owner() -> None:
                    try:
                        env.owner._revoke()
                    except BaseException as error:
                        owner_failures.append(error)

                def close_profile_facet() -> None:
                    try:
                        close_results.append(env.operation.freeze_and_revoke())
                    except BaseException as error:
                        close_failures.append(error)
                    finally:
                        facet_close_completed.set()

                with (
                    patch.object(
                        database_operation_type,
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
                retained_snapshot = env.operation.snapshot
                self.assertIs(returned_snapshot, retained_snapshot)
                _assert_known_committed_write_snapshot(self, lower_snapshots[0])
                _assert_known_committed_write_snapshot(self, returned_snapshot)
                self.assertEqual(
                    _read_memory_items(
                        env.joined, env.lane.participant.provider.provider_plugin_id
                    ),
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


if __name__ == "__main__":
    unittest.main()
