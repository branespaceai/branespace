from __future__ import annotations

import asyncio
import copy
import pickle
import tempfile
import unittest
from contextlib import closing, suppress
from pathlib import Path
from threading import Event, Thread
from typing import Any

from branespace.app.services.memory.operation_contracts import (
    active_generation_pin_values,
)
from branespace.app.services.memory.operation_coordination.active_generation import (
    admission as active_generation_admission,
)
from branespace.app.services.memory.operation_coordination.active_generation.admission import (
    _MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
)
from branespace.app.services.memory.operation_databases.profile_database_facets import (
    _MEMORY_PROFILE_OPERATION_DATABASE_FACET_UNAVAILABLE_REASON,
    _MemoryProfileOperationDatabaseFacetUnavailable,
    _open_memory_profile_operation_database_facet,
    _prepare_memory_observe_profile_database_facet,
)
from branespace.app.services.memory.provider_databases.dtos import (
    MemoryProviderDatabaseSessionMode,
    MemoryProviderDatabaseSessionOutcome,
)
from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    connect_readonly_database,
    database_path,
)
from branespace.data_layer.sqlite.extensions.plugins.migrations import plugin_database_path
from branespace.data_layer.sqlite.extensions.plugins.provider_database import (
    MemoryProviderDatabaseUnavailable,
)
from branespace.data_layer.sqlite.governance.permissions.scoped_store import (
    SQLiteScopedPermissionGrantStore,
)
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.services.permissions.scoped_grants import ScopedPermissionGrantService
from tests.support.memory.profiles.profile_coordination import (
    _build_join_fixture,
    _JoinFixture,
    _prepare_joined,
)


class _FatalProbe(BaseException):
    pass


class _MemoryProfileOperationDatabaseFacetAssertions:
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
                        active_generation_admission._MemoryProfileProviderDatabaseTransactionAttempt,
                    )
                    _assert_not_copyable_or_pickleable(
                        self,
                        tombstone.transaction_attempt,
                        expected_reason=(
                            active_generation_pin_values.MEMORY_ACTIVE_GENERATION_PIN_UNAVAILABLE_REASON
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
