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
    _MemoryProfileOperationDatabaseFacetOperation,
    _MemoryProfileOperationDatabaseFacetUnavailable,
    _open_memory_profile_operation_database_facet,
    _prepare_memory_observe_profile_database_facet,
)
from branespace.app.services.memory.provider_databases import (
    commands as provider_database_commands,
)
from branespace.app.services.memory.provider_databases.dtos import (
    MemoryProviderDatabaseSessionMode,
    MemoryProviderDatabaseSessionOutcome,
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
    _FatalProbe,
    _profile_provider_database_custody,
    _read_memory_items,
    _release_and_stop,
    _retain_memory_item,
    _set_exact_authority,
)


class _MemoryProfileOperationDatabaseFacetReleaseCases:
    def test_release_handshake_consumes_in_flight_attempt_before_spent_publication(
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
                operation = _open_memory_profile_operation_database_facet(
                    prepared, corpus_binding=_corpus_binding(prepared)
                )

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
                    MemoryCorpusUnavailable,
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
                    _read_memory_items(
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
                operation = _open_memory_profile_operation_database_facet(
                    prepared, corpus_binding=_corpus_binding(prepared)
                )
                original_database_precheck = (
                    profile_database_admission._validate_memory_profile_provider_database_link
                )

                def abort_only_after_exact_reservation(**link: Any) -> None:
                    database_custody = _profile_provider_database_custody(owner, ordinal=0)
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
                    profile_database_admission,
                    "_validate_memory_profile_provider_database_link",
                    new=abort_only_after_exact_reservation,
                ):
                    provider_thread = Thread(target=run_reserved_transaction, daemon=True)
                    provider_thread.start()
                    self.assertTrue(precheck_started.wait(timeout=10))

                    reserved = _profile_provider_database_custody(owner, ordinal=0)
                    self.assertEqual(reserved.state, "active")
                    self.assertIs(
                        type(reserved.transaction_attempt),
                        active_generation_admission._MemoryProfileProviderDatabaseTransactionAttempt,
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
                operation = _open_memory_profile_operation_database_facet(
                    prepared, corpus_binding=_corpus_binding(prepared)
                )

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
                    database_custody = _profile_provider_database_custody(owner, ordinal=0)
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
