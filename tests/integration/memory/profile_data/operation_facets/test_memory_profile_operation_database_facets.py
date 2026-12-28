from __future__ import annotations

import unittest
from threading import Event, Thread
from typing import Any
from unittest.mock import patch

from branespace.app.services.memory.operation_coordination.active_generation import (
    admission as active_generation_admission,
)
from branespace.app.services.memory.operation_coordination.active_generation import (
    custody_types as active_generation_custody,
)
from branespace.app.services.memory.operation_databases.profile_database_facets import (
    _MEMORY_PROFILE_OPERATION_DATABASE_FACET_UNAVAILABLE_REASON,
    _MemoryProfileOperationDatabaseContext,
    _MemoryProfileOperationDatabaseFacetUnavailable,
    _open_memory_profile_operation_database_facet,
)
from branespace.app.services.memory.provider_databases import commands as database_commands
from branespace.app.services.memory.provider_databases.dtos import (
    MemoryProviderDatabaseSessionMode,
    MemoryProviderDatabaseSessionOutcome,
)
from branespace.plugin_api.memory.corpus_v1 import MemoryCorpusUnavailable

from .memory_profile_operation_database_facet_race_cases import (
    _MemoryProfileOperationDatabaseFacetRaceCases,
)
from .memory_profile_operation_database_facet_support import (
    _assert_known_committed_write_snapshot,
    _assert_profile_facet_unavailable,
    _corpus_binding,
    _MemoryProfileOperationDatabaseFacetAssertions,
    _read_memory_items,
    _retain_memory_item,
    _set_exact_authority,
    _single_facet_env,
    _SingleFacetEnv,
)


class MemoryProfileOperationDatabaseFacetTests(
    _MemoryProfileOperationDatabaseFacetAssertions,
    _MemoryProfileOperationDatabaseFacetRaceCases,
    unittest.TestCase,
):
    def _assert_write(self, context: _MemoryProfileOperationDatabaseContext, text: str) -> None:
        self.assertEqual(
            context.with_transaction(lambda database: _retain_memory_item(database, text)),
            1,
        )

    def _assert_items(self, env: _SingleFacetEnv, expected: tuple[str, ...]) -> None:
        self.assertEqual(
            _read_memory_items(env.joined, env.lane.participant.provider.provider_plugin_id),
            expected,
        )

    def _assert_context_closed(self, context: _MemoryProfileOperationDatabaseContext) -> None:
        _assert_profile_facet_unavailable(
            self, lambda: context.with_transaction(lambda _database: None)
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
                self._assert_write(env.operation.provider_context, "snapshot-wins-revoke-race")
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
                self._assert_items(env, ("snapshot-wins-revoke-race",))
            finally:
                release.set()
                if close_thread is not None:
                    close_thread.join(timeout=10)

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
                self._assert_write(env.operation.provider_context, "concurrent-outer-close")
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
                self._assert_items(env, ("concurrent-outer-close",))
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
                self._assert_write(retained_context, "recover-concurrent-close-snapshot")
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
                    self._assert_context_closed(retained_context)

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
                self._assert_context_closed(retained_context)
                self._assert_items(env, ("recover-concurrent-close-snapshot",))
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
                self._assert_items(env, ())

                retained_context = shared["context"]
                self._assert_context_closed(retained_context)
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

    def test_forged_loser_terminal_claim_cannot_consume_revoked_winner_evidence(self) -> None:
        with _single_facet_env() as env:
            winner = env.operation
            loser = _open_memory_profile_operation_database_facet(
                env.prepared, corpus_binding=_corpus_binding(env.prepared)
            )
            winner.__enter__()
            self._assert_write(winner.provider_context, "terminal-claim-winner")
            env.owner._revoke()

            loser._entered = True
            loser._activated = True
            loser._terminal_claim = object.__new__(
                active_generation_admission._MemoryProfileProviderDatabaseActivationAttempt
            )
            _assert_profile_facet_unavailable(self, loser.freeze_and_revoke)

            winner_snapshot = winner.freeze_and_revoke()
            _assert_known_committed_write_snapshot(self, winner_snapshot)
            self._assert_items(env, ("terminal-claim-winner",))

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
                self._assert_write(retained_context, "facet-publishes-during-capsule-revoke")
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
                self._assert_items(env, ("facet-publishes-during-capsule-revoke",))
                self._assert_context_closed(retained_context)
            finally:
                release_capsule_publication.set()
                for thread in (close_thread, owner_thread):
                    if thread is not None:
                        thread.join(timeout=10)


if __name__ == "__main__":
    unittest.main()
