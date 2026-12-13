from __future__ import annotations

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
from branespace.app.services.memory.operation_databases.profile_database_facets import (
    _MemoryProfileOperationDatabaseContext,
    _MemoryProfileOperationDatabaseFacetOperation,
    _MemoryProfileOperationDatabaseFacetUnavailable,
)
from branespace.app.services.memory.provider_databases import (
    commands as provider_database_commands,
)
from branespace.app.services.memory.provider_databases.dtos import (
    MemoryProviderDatabaseSessionMode,
    MemoryProviderDatabaseSessionOutcome,
)
from branespace.plugin_api.memory.corpus_v1 import MemoryCorpusUnavailable

from .memory_profile_operation_database_facet_support import (
    _assert_profile_facet_unavailable,
    _assert_sibling_lane_commits_and_releases,
    _assert_spent_custody,
    _FatalProbe,
    _profile_provider_database_custody,
    _read_memory_items,
    _retain_memory_item,
    _set_exact_authority,
    _single_facet_env,
    _two_observe_lanes_env,
)


class _MemoryProfileOperationDatabaseFacetRaceCases:
    def test_direct_release_after_success_owns_late_outer_close_without_poison(self) -> None:
        marker = "committed-before-direct-release"
        sibling_marker = "sibling-after-successful-direct-release"
        with _two_observe_lanes_env(self) as env:
            env.operation.__enter__()
            retained_context = env.operation.provider_context
            self.assertEqual(
                retained_context.with_transaction(
                    lambda database: _retain_memory_item(database, marker)
                ),
                1,
            )
            active = _profile_provider_database_custody(env.owner, ordinal=0)
            self.assertEqual(active.state, "active")
            self.assertIsNone(active.transaction_attempt)

            env.release_lane(0)
            _assert_spent_custody(self, env.owner)
            env.owner._revalidate_for_fanout()

            self.assertIsNone(env.operation.freeze_and_revoke())
            self.assertIsNone(env.operation.interrupt_and_revoke())
            self.assertIsNone(env.operation.freeze_and_revoke())
            self.assertIsNone(env.operation.snapshot)
            _assert_profile_facet_unavailable(
                self,
                lambda: retained_context.with_transaction(lambda _database: None),
            )
            self.assertEqual(
                _read_memory_items(
                    env.joined, env.lanes[0].participant.provider.provider_plugin_id
                ),
                (marker,),
            )
            _assert_sibling_lane_commits_and_releases(self, env, sibling_marker)

    def test_failed_transaction_cleanup_reclassifies_direct_release_before_close(self) -> None:
        marker = "rolled-back-before-direct-release"
        sibling_marker = "sibling-after-stale-cleanup-classification"
        raw_failure = RuntimeError("raw provider failure before direct release")
        with _two_observe_lanes_env(self) as env:
            provider_thread: Thread | None = None
            active_classification_completed = Event()
            outer_interrupt_reached = Event()
            release_outer_interrupt = Event()
            transaction_finished = Event()
            shared: dict[str, Any] = {}
            try:
                lane_custody_type = type(env.custodies[0])
                cleanup_classifier_name = (
                    "_profile_provider_database_failure_is_release_owned_for_claimed_effect"
                )
                original_cleanup_classifier = getattr(lane_custody_type, cleanup_classifier_name)
                original_outer_interrupt = (
                    _MemoryProfileOperationDatabaseFacetOperation._interrupt_no_raise
                )

                def record_active_classification(
                    lane_custody: Any, *args: Any, **kwargs: Any
                ) -> bool:
                    result = original_cleanup_classifier(lane_custody, *args, **kwargs)
                    if (
                        lane_custody is env.custodies[0]
                        and not active_classification_completed.is_set()
                    ):
                        shared["active_classification"] = result
                        active_classification_completed.set()
                    return result

                def pause_before_outer_interrupt(outer_operation: Any) -> None:
                    if outer_operation is env.operation and not outer_interrupt_reached.is_set():
                        outer_interrupt_reached.set()
                        if not release_outer_interrupt.wait(timeout=10):
                            raise AssertionError("outer interrupt was not released")
                    original_outer_interrupt(outer_operation)

                def run_failed_transaction() -> None:
                    try:
                        env.operation.__enter__()
                        context = env.operation.provider_context
                        shared["context"] = context

                        def insert_then_fail(database: Any) -> None:
                            _retain_memory_item(database, marker)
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
                    active = _profile_provider_database_custody(env.owner, ordinal=0)
                    self.assertEqual(active.state, "active")
                    self.assertIsNone(active.transaction_attempt)

                    env.release_lane(0)
                    _assert_spent_custody(self, env.owner)
                    env.owner._revalidate_for_fanout()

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
                    _read_memory_items(
                        env.joined, env.lanes[0].participant.provider.provider_plugin_id
                    ),
                    (),
                )
                self.assertIsNone(env.operation.snapshot)
                self.assertIsNone(env.operation.freeze_and_revoke())
                self.assertIsNone(env.operation.interrupt_and_revoke())
                self.assertIsNone(env.operation.freeze_and_revoke())
                _assert_profile_facet_unavailable(
                    self,
                    lambda: shared["context"].with_transaction(lambda _database: None),
                )
                _assert_sibling_lane_commits_and_releases(self, env, sibling_marker)
            finally:
                release_outer_interrupt.set()
                if provider_thread is not None:
                    provider_thread.join(timeout=10)

    def test_release_handshake_consumes_in_flight_attempt_before_spent_publication(self) -> None:
        marker = "release-handshake-interrupted-write"
        sibling_marker = "sibling-after-release-handshake"
        with _two_observe_lanes_env(self) as env:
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
            try:
                task_7_operation_type = (
                    provider_database_commands._MemoryProfileProviderDatabaseOperation
                )
                original_task_7_interrupt = task_7_operation_type.interrupt_and_revoke
                capsule_type = (
                    active_generation_custody._VolatileMemoryProfilePlanCoordinationCapsule
                )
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
                    capsule: Any, *args: Any, **kwargs: Any
                ) -> bool:
                    result = original_classifier(capsule, *args, **kwargs)
                    if kwargs.get("transaction_attempt") is not None:
                        shared["classifier_result"] = result
                        classifier_completed.set()
                    return result

                def record_outer_cleanup(outer_operation: Any) -> None:
                    if outer_operation is env.operation:
                        outer_cleanup_called.set()
                    original_outer_interrupt_no_raise(outer_operation)

                def run_provider_transaction() -> None:
                    try:
                        env.operation.__enter__()
                        context = env.operation.provider_context
                        shared["context"] = context

                        def blocked_write(database: Any) -> None:
                            callback_started.set()
                            if not release_callback.wait(timeout=10):
                                raise AssertionError("release-handshake callback was not released")
                            try:
                                _retain_memory_item(database, marker)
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
                        env.release_lane(0)
                        shared["release_returned"] = True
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

                    releasing = _profile_provider_database_custody(env.owner, ordinal=0)
                    self.assertEqual(releasing.state, "releasing")
                    self.assertIsNotNone(releasing.activation_attempt)
                    self.assertIsNotNone(releasing.prepared)
                    self.assertIsNotNone(releasing.operation)
                    self.assertIsNone(releasing.snapshot)
                    self.assertIs(
                        type(releasing.transaction_attempt),
                        active_generation_admission._MemoryProfileProviderDatabaseTransactionAttempt,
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

                    _assert_spent_custody(self, env.owner)
                    env.owner._revalidate_for_fanout()

                self.assertNotIn("callback_write_returned", shared)
                self.assertNotIn("transaction_returned", shared)
                self.assertIsInstance(shared.get("callback_error"), MemoryCorpusUnavailable)
                self.assertIsInstance(
                    shared.get("transaction_error"),
                    _MemoryProfileOperationDatabaseFacetUnavailable,
                )
                self.assertEqual(len(lower_snapshots), 1)
                snapshot = lower_snapshots[0]
                self.assertTrue(snapshot.revoked)
                self.assertTrue(snapshot.outcome_unknown)
                self.assertEqual(len(snapshot.sessions), 1)
                self.assertIs(snapshot.sessions[0].mode, MemoryProviderDatabaseSessionMode.WRITE)
                self.assertIs(
                    snapshot.sessions[0].outcome,
                    MemoryProviderDatabaseSessionOutcome.OUTCOME_UNKNOWN,
                )
                self.assertNotIn(marker, repr(snapshot))
                self.assertEqual(
                    _read_memory_items(
                        env.joined, env.lanes[0].participant.provider.provider_plugin_id
                    ),
                    (),
                )
                _assert_profile_facet_unavailable(
                    self,
                    lambda: shared["context"].with_transaction(lambda _database: None),
                )
                self.assertIsNone(env.operation.snapshot)
                self.assertIsNone(env.operation.freeze_and_revoke())
                self.assertIsNone(env.operation.interrupt_and_revoke())
                _assert_sibling_lane_commits_and_releases(self, env, sibling_marker)
            finally:
                release_callback.set()
                release_capsule_publication.set()
                for thread in (provider_thread, release_thread):
                    if thread is not None:
                        thread.join(timeout=10)

    def test_reserved_precheck_release_preserves_primary_base_exception_identity(self) -> None:
        primary = _FatalProbe("reserved precheck control flow")
        with _single_facet_env() as env:
            provider_thread: Thread | None = None
            precheck_started = Event()
            release_precheck = Event()
            transaction_finished = Event()
            shared: dict[str, Any] = {}
            callback_called = False
            try:
                original_database_precheck = (
                    profile_database_admission._validate_memory_profile_provider_database_link
                )

                def abort_only_after_exact_reservation(**link: Any) -> None:
                    database_custody = _profile_provider_database_custody(env.owner, ordinal=0)
                    if database_custody.transaction_attempt is None or precheck_started.is_set():
                        original_database_precheck(**link)
                        return
                    self.assertIs(link["prepared"], database_custody.prepared)
                    precheck_started.set()
                    if not release_precheck.wait(timeout=10):
                        raise AssertionError("reserved precheck was not released")
                    raise primary

                def forbidden_callback(_database: Any) -> None:
                    nonlocal callback_called
                    callback_called = True

                def run_reserved_transaction() -> None:
                    try:
                        env.operation.__enter__()
                        context = env.operation.provider_context
                        shared["context"] = context
                        context.with_transaction(forbidden_callback)
                        shared["transaction_returned"] = True
                    except BaseException as error:
                        shared["transaction_error"] = error
                    finally:
                        transaction_finished.set()

                with patch.object(
                    profile_database_admission,
                    "_validate_memory_profile_provider_database_link",
                    new=abort_only_after_exact_reservation,
                ):
                    provider_thread = Thread(target=run_reserved_transaction, daemon=True)
                    provider_thread.start()
                    self.assertTrue(precheck_started.wait(timeout=10))

                    reserved = _profile_provider_database_custody(env.owner, ordinal=0)
                    self.assertEqual(reserved.state, "active")
                    self.assertIs(
                        type(reserved.transaction_attempt),
                        active_generation_admission._MemoryProfileProviderDatabaseTransactionAttempt,
                    )
                    self.assertFalse(callback_called)
                    self.assertFalse(transaction_finished.is_set())

                    env.release_lane()
                    tombstone = _profile_provider_database_custody(env.owner, ordinal=0)
                    self.assertEqual(tombstone.state, "spent_pending_transaction")
                    self.assertIsNone(tombstone.activation_attempt)
                    self.assertIsNone(tombstone.prepared)
                    self.assertIsNone(tombstone.operation)
                    self.assertIsNotNone(tombstone.snapshot)
                    self.assertIsNotNone(tombstone.transaction_attempt)
                    self.assertIsNone(env.operation.snapshot)
                    env.owner._revalidate_for_fanout()

                    release_precheck.set()
                    self.assertTrue(transaction_finished.wait(timeout=10))
                    provider_thread.join(timeout=10)
                    self.assertFalse(provider_thread.is_alive())

                self.assertNotIn("transaction_returned", shared)
                self.assertIs(shared.get("transaction_error"), primary)
                self.assertFalse(callback_called)
                _assert_spent_custody(self, env.owner)
                self.assertIsNone(env.operation.snapshot)
                self.assertIsNone(env.operation.freeze_and_revoke())
                self.assertIsNone(env.operation.interrupt_and_revoke())
                _assert_profile_facet_unavailable(
                    self,
                    lambda: shared["context"].with_transaction(lambda _database: None),
                )
                env.owner._revalidate_for_fanout()
            finally:
                release_precheck.set()
                if provider_thread is not None:
                    provider_thread.join(timeout=10)

    def test_admitted_transaction_precheck_close_release_preserves_sibling_lane(self) -> None:
        sibling_marker = "sibling-after-admitted-start-race"
        raw_failure = RuntimeError("raw post-admission currentness failure")
        with _two_observe_lanes_env(self) as env:
            provider_thread: Thread | None = None
            precheck_started = Event()
            release_precheck = Event()
            classifier_completed = Event()
            transaction_finished = Event()
            shared: dict[str, Any] = {}
            callback_called = False
            try:
                original_database_precheck = (
                    profile_database_admission._validate_memory_profile_provider_database_link
                )
                capsule_type = (
                    active_generation_custody._VolatileMemoryProfilePlanCoordinationCapsule
                )
                original_classifier = (
                    capsule_type._settle_exact_profile_provider_database_failure_custody
                )

                def pause_only_after_transaction_admission(**link: Any) -> None:
                    database_custody = _profile_provider_database_custody(env.owner, ordinal=0)
                    transaction_attempt = database_custody.transaction_attempt
                    if transaction_attempt is None or precheck_started.is_set():
                        original_database_precheck(**link)
                        return
                    shared["transaction_attempt"] = transaction_attempt
                    self.assertIs(link["prepared"], database_custody.prepared)
                    precheck_started.set()
                    if not release_precheck.wait(timeout=10):
                        raise AssertionError("post-admission precheck was not released")
                    raise raw_failure

                def record_exact_transaction_classification(
                    capsule: Any, *args: Any, **kwargs: Any
                ) -> bool:
                    result = original_classifier(capsule, *args, **kwargs)
                    if kwargs.get("transaction_attempt") is not None:
                        shared["classifier_result"] = result
                        classifier_completed.set()
                    return result

                def forbidden_provider_callback(_database: Any) -> None:
                    nonlocal callback_called
                    callback_called = True

                def run_admitted_transaction() -> None:
                    try:
                        env.operation.__enter__()
                        shared["context"] = env.operation.provider_context
                        shared["transaction_result"] = (
                            env.operation.provider_context.with_transaction(
                                forbidden_provider_callback
                            )
                        )
                    except BaseException as error:
                        shared["transaction_error"] = error
                    finally:
                        transaction_finished.set()

                with (
                    patch.object(
                        profile_database_admission,
                        "_validate_memory_profile_provider_database_link",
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

                    admitted = _profile_provider_database_custody(env.owner, ordinal=0)
                    self.assertEqual(admitted.state, "active")
                    self.assertIs(admitted.transaction_attempt, shared["transaction_attempt"])
                    self.assertFalse(callback_called)
                    self.assertFalse(transaction_finished.is_set())

                    snapshot = env.operation.interrupt_and_revoke()
                    self.assertIs(snapshot, env.operation.snapshot)
                    self.assertTrue(snapshot.revoked)
                    self.assertFalse(snapshot.outcome_unknown)
                    self.assertEqual(snapshot.sessions, ())
                    closed = _profile_provider_database_custody(env.owner, ordinal=0)
                    self.assertEqual(closed.state, "closed")
                    self.assertIs(closed.transaction_attempt, shared["transaction_attempt"])

                    env.release_lane(0)
                    tombstone = _profile_provider_database_custody(env.owner, ordinal=0)
                    self.assertEqual(tombstone.state, "spent_pending_transaction")
                    self.assertIsNone(tombstone.activation_attempt)
                    self.assertIsNone(tombstone.prepared)
                    self.assertIsNone(tombstone.operation)
                    self.assertIs(tombstone.snapshot, snapshot)
                    self.assertIs(tombstone.transaction_attempt, shared["transaction_attempt"])
                    env.owner._revalidate_for_fanout()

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
                _assert_spent_custody(self, env.owner)
                _assert_profile_facet_unavailable(
                    self,
                    lambda: shared["context"].with_transaction(lambda _database: None),
                )
                _assert_sibling_lane_commits_and_releases(self, env, sibling_marker)
            finally:
                release_precheck.set()
                if provider_thread is not None:
                    provider_thread.join(timeout=10)

    def test_pre_reservation_close_cannot_overtake_exact_transaction_registration(self) -> None:
        sibling_marker = "sibling-after-pre-reservation-close"
        raw_failure = RuntimeError("raw reserved-transaction currentness failure")
        with _two_observe_lanes_env(self) as env:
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
            callback_called = False
            try:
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

                def pause_capsule_reserve_at_entry(capsule: Any, *args: Any, **kwargs: Any) -> bool:
                    if not reserve_entered.is_set():
                        shared["transaction_attempt"] = kwargs["transaction_attempt"]
                        reserve_entered.set()
                        if not release_reserve.wait(timeout=10):
                            raise AssertionError("capsule transaction reserve was not released")
                    return original_reserve(capsule, *args, **kwargs)

                def pause_capsule_close_at_entry(capsule: Any, *args: Any, **kwargs: Any) -> Any:
                    if not capsule_close_entered.is_set():
                        capsule_close_entered.set()
                        if not release_capsule_close.wait(timeout=10):
                            raise AssertionError("capsule close was not released")
                    return original_capsule_close(capsule, *args, **kwargs)

                def pause_post_reservation_precheck(**link: Any) -> None:
                    database_custody = _profile_provider_database_custody(env.owner, ordinal=0)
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
                    capsule: Any, *args: Any, **kwargs: Any
                ) -> bool:
                    result = original_classifier(capsule, *args, **kwargs)
                    if kwargs.get("transaction_attempt") is not None:
                        shared["classifier_result"] = result
                        classifier_completed.set()
                    return result

                def forbidden_provider_callback(_database: Any) -> None:
                    nonlocal callback_called
                    callback_called = True

                def run_reserved_transaction() -> None:
                    try:
                        env.operation.__enter__()
                        shared["context"] = env.operation.provider_context
                        shared["transaction_result"] = (
                            env.operation.provider_context.with_transaction(
                                forbidden_provider_callback
                            )
                        )
                    except BaseException as error:
                        shared["transaction_error"] = error
                    finally:
                        transaction_finished.set()

                def close_outer_facet() -> None:
                    close_started.set()
                    try:
                        shared["close_snapshot"] = env.operation.interrupt_and_revoke()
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

                    outer_lock_acquired = env.operation._lock.acquire(blocking=False)
                    if outer_lock_acquired:
                        env.operation._lock.release()
                    self.assertFalse(outer_lock_acquired)
                    before_reservation = _profile_provider_database_custody(env.owner, ordinal=0)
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
                    reserved = _profile_provider_database_custody(env.owner, ordinal=0)
                    self.assertEqual(reserved.state, "active")
                    self.assertIs(reserved.transaction_attempt, shared["transaction_attempt"])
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

                    env.release_lane(0)
                    tombstone = _profile_provider_database_custody(env.owner, ordinal=0)
                    self.assertEqual(tombstone.state, "spent_pending_transaction")
                    self.assertIsNone(tombstone.activation_attempt)
                    self.assertIsNone(tombstone.prepared)
                    self.assertIsNone(tombstone.operation)
                    self.assertIs(tombstone.snapshot, snapshot)
                    self.assertIs(tombstone.transaction_attempt, shared["transaction_attempt"])
                    env.owner._revalidate_for_fanout()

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
                _assert_spent_custody(self, env.owner)
                _assert_profile_facet_unavailable(
                    self,
                    lambda: shared["context"].with_transaction(lambda _database: None),
                )
                _assert_sibling_lane_commits_and_releases(self, env, sibling_marker)
            finally:
                release_reserve.set()
                release_capsule_close.set()
                release_post_reservation_precheck.set()
                for thread in (provider_thread, close_thread):
                    if thread is not None:
                        thread.join(timeout=10)

    def test_outer_close_waits_for_in_flight_profile_activation(self) -> None:
        with _single_facet_env() as env:
            activation_completed = Event()
            release_activation = Event()
            close_started = Event()
            close_finished = Event()
            enter_finished = Event()
            shared: dict[str, Any] = {}
            enter_thread: Thread | None = None
            close_thread: Thread | None = None
            try:
                custody_type = type(env.custody)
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

                def activate_then_pause(lane_custody: Any, *args: Any, **kwargs: Any) -> Any:
                    terminal_claim = original_activate(lane_custody, *args, **kwargs)
                    shared["task_7_context"] = shared["task_7_operation"].provider_context
                    activation_completed.set()
                    if not release_activation.wait(timeout=10):
                        raise AssertionError("in-flight profile activation was not released")
                    return terminal_claim

                def capture_outer_context(
                    context: _MemoryProfileOperationDatabaseContext, invoke: Any
                ) -> None:
                    original_context_init(context, invoke)
                    shared["outer_context"] = context

                def enter_operation() -> None:
                    try:
                        shared["enter_result"] = env.operation.__enter__()
                    except BaseException as error:
                        shared["enter_error"] = error
                    finally:
                        enter_finished.set()

                def close_operation() -> None:
                    close_started.set()
                    try:
                        shared["close_snapshot"] = env.operation.interrupt_and_revoke()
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
                    patch.object(custody_type, activation_method_name, new=activate_then_pause),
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
                self.assertIs(shared.get("enter_result"), env.operation)
                snapshot = shared.get("close_snapshot")
                self.assertIsNotNone(snapshot)
                self.assertIs(snapshot, env.operation.snapshot)
                self.assertTrue(snapshot.revoked)
                self.assertFalse(snapshot.outcome_unknown)
                self.assertEqual(snapshot.sessions, ())
                self.assertNotIn(env.lane.participant.selection.provider_id, repr(snapshot))
                self.assertNotIn(str(env.joined.fixture.memory.app_home), repr(snapshot))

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
                self.assertEqual(str(raised.exception), "Memory corpus operation is unavailable.")
                self.assertIsNone(raised.exception.__cause__)
                self.assertFalse(task_7_callback_called)
                _assert_profile_facet_unavailable(
                    self,
                    lambda: outer_context.with_transaction(lambda _database: None),
                )
                _assert_profile_facet_unavailable(self, lambda: env.operation.provider_context)

                _set_exact_authority(env.joined, env.lane.participant, active=False)
                _set_exact_authority(env.joined, env.lane.participant, active=True)
                _assert_profile_facet_unavailable(
                    self,
                    lambda: outer_context.with_transaction(lambda _database: None),
                )
                with self.assertRaises(MemoryCorpusUnavailable):
                    task_7_context.with_transaction(forbidden_task_7_callback)
                self.assertFalse(task_7_callback_called)
                self.assertIs(env.operation.snapshot, snapshot)
            finally:
                release_activation.set()
                for thread in (enter_thread, close_thread):
                    if thread is not None:
                        thread.join(timeout=10)
