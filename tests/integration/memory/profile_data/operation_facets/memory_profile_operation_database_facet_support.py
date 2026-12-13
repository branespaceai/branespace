from __future__ import annotations

import asyncio
import copy
import pickle
import struct
import tempfile
import unittest
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from dataclasses import dataclass, field
from pathlib import Path
from threading import Event, Thread
from typing import Any
from uuid import uuid4

from branespace.app.runtime.storage.selection import select_core_storage
from branespace.app.services.memory.operation_contracts import active_generation_pin_values
from branespace.app.services.memory.operation_contracts.observations import (
    _seal_memory_observe_envelope,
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
    _prepare_memory_recall_profile_database_facet,
)
from branespace.app.services.memory.provider_databases.corpus_binding import (
    observe_corpus_binding,
    recall_corpus_binding,
)
from branespace.app.services.memory.provider_databases.dtos import (
    MemoryProviderDatabaseSessionMode,
    MemoryProviderDatabaseSessionOutcome,
)
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.domain.models.model_embedding import ModelEmbeddingVectorSpace
from branespace.kernel.ports.memory.corpus import MemoryCorpusGeneration, MemoryRetainedItem
from branespace.kernel.services.permissions.scoped_grants import ScopedPermissionGrantService
from branespace.plugin_api.memory.corpus_v1 import MemoryCorpusUnavailable
from tests.support.memory.profiles.profile_coordination import (
    _build_join_fixture,
    _JoinFixture,
    _prepare_joined,
)


class _FatalProbe(BaseException):
    pass


@dataclass
class _SingleFacetEnv:
    tmpdir: str
    joined: _JoinFixture
    owner: Any
    other: Any
    custody: Any
    lane: Any
    prepared: Any
    operation: Any
    released: bool = False

    def release_lane(self) -> None:
        self.custody._release_after_invocation(
            _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
            prepared_owner=self.owner,
        )
        self.released = True


@dataclass
class _TwoObserveLanesEnv:
    tmpdir: str
    joined: _JoinFixture
    owner: Any
    other: Any
    custodies: tuple[Any, ...]
    lanes: tuple[Any, ...]
    prepared: Any
    operation: Any
    released: list[bool] = field(default_factory=lambda: [False, False])

    def release_lane(self, ordinal: int) -> None:
        self.custodies[ordinal]._release_after_invocation(
            _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
            prepared_owner=self.owner,
        )
        self.released[ordinal] = True


@contextmanager
def _single_facet_env(*, recall: bool = False) -> Iterator[_SingleFacetEnv]:
    with tempfile.TemporaryDirectory() as tmpdir:
        joined = _build_join_fixture(
            Path(tmpdir),
            recall_count=1 if recall else 0,
            observe_count=0 if recall else 1,
            with_memory_provider_databases=True,
        )
        owner = other = custody = None
        env: _SingleFacetEnv | None = None
        try:
            claim = _claim_recall_lane if recall else _claim_observe_lane
            prepare = (
                _prepare_memory_recall_profile_database_facet
                if recall
                else _prepare_memory_observe_profile_database_facet
            )
            owner, other, custody, lane = claim(joined)
            prepared = prepare(prepared_owner=owner, lane_custody=custody, admitted_lane=lane)
            operation = _open_memory_profile_operation_database_facet(
                prepared, corpus_binding=_corpus_binding(prepared)
            )
            env = _SingleFacetEnv(tmpdir, joined, owner, other, custody, lane, prepared, operation)
            yield env
        finally:
            _release_and_stop(
                joined,
                owner=owner,
                other=other,
                custody=None if (env is not None and env.released) else custody,
            )


@contextmanager
def _two_observe_lanes_env(testcase: unittest.TestCase) -> Iterator[_TwoObserveLanesEnv]:
    with tempfile.TemporaryDirectory() as tmpdir:
        joined = _build_join_fixture(
            Path(tmpdir),
            recall_count=0,
            observe_count=2,
            with_memory_provider_databases=True,
        )
        owner = other = None
        custodies: tuple[Any, ...] = ()
        env: _TwoObserveLanesEnv | None = None
        try:
            other, owner = _prepare_joined(joined)
            owner._claim_for_fanout()
            custodies = owner._ordered_lane_execution_custodies_for_fanout()
            testcase.assertEqual(len(custodies), 2)
            admitted_lanes = []
            for custody in custodies:
                participant, _ = custody._participant_and_operation_nonce_for_fanout(
                    _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                    prepared_owner=owner,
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
                prepared_owner=owner, lane_custody=custodies[0], admitted_lane=lanes[0]
            )
            operation = _open_memory_profile_operation_database_facet(
                prepared, corpus_binding=_corpus_binding(prepared)
            )
            env = _TwoObserveLanesEnv(
                tmpdir, joined, owner, other, custodies, lanes, prepared, operation
            )
            yield env
        finally:
            if owner is not None:
                for ordinal, custody in enumerate(custodies):
                    if env is not None and env.released[ordinal]:
                        continue
                    with suppress(BaseException):
                        custody._release_after_invocation(
                            _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                            prepared_owner=owner,
                        )
            _release_and_stop(joined, owner=owner, other=other, custody=None)


def _assert_spent_custody(testcase: unittest.TestCase, owner: Any, *, ordinal: int = 0) -> None:
    spent = _profile_provider_database_custody(owner, ordinal=ordinal)
    testcase.assertEqual(spent.state, "spent")
    testcase.assertIsNone(spent.activation_attempt)
    testcase.assertIsNone(spent.prepared)
    testcase.assertIsNone(spent.operation)
    testcase.assertIsNone(spent.snapshot)
    testcase.assertIsNone(spent.transaction_attempt)


def _assert_sibling_lane_commits_and_releases(
    testcase: unittest.TestCase,
    env: _TwoObserveLanesEnv,
    sibling_marker: str,
    *,
    release_first_if_needed: bool = False,
) -> None:
    env.owner._revalidate_for_fanout()
    sibling_prepared = _prepare_memory_observe_profile_database_facet(
        prepared_owner=env.owner,
        lane_custody=env.custodies[1],
        admitted_lane=env.lanes[1],
    )
    sibling_operation = _open_memory_profile_operation_database_facet(
        sibling_prepared, corpus_binding=_corpus_binding(sibling_prepared)
    )
    with sibling_operation:
        testcase.assertEqual(
            sibling_operation.provider_context.with_transaction(
                lambda database: _retain_memory_item(database, sibling_marker)
            ),
            1,
        )
    _assert_known_committed_write_snapshot(testcase, sibling_operation.snapshot)
    testcase.assertEqual(
        _read_memory_items(env.joined, env.lanes[1].participant.provider.provider_plugin_id),
        (sibling_marker,),
    )
    env.owner._revalidate_for_fanout()
    if release_first_if_needed and not env.released[0]:
        env.release_lane(0)
    env.release_lane(1)
    env.owner._revalidate_for_fanout()


class _MemoryProfileOperationDatabaseFacetAssertions:
    def _assert_closed_in_flight_transaction_unwind_preserves_sibling(
        self,
        *,
        release_closed_lane_before_unwind: bool,
    ) -> None:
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
        with _two_observe_lanes_env(self) as env:
            provider_thread: Thread | None = None
            callback_started = Event()
            release_callback = Event()
            transaction_unwound = Event()
            shared: dict[str, Any] = {}
            try:

                def run_in_flight_transaction() -> None:
                    try:
                        env.operation.__enter__()
                        context = env.operation.provider_context
                        shared["context"] = context

                        def blocked_write(database: Any) -> None:
                            callback_started.set()
                            if not release_callback.wait(timeout=10):
                                raise AssertionError("in-flight Task-7 callback was not released")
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
                        transaction_unwound.set()

                provider_thread = Thread(target=run_in_flight_transaction, daemon=True)
                provider_thread.start()
                self.assertTrue(callback_started.wait(timeout=10))

                snapshot = env.operation.interrupt_and_revoke()
                self.assertIs(snapshot, env.operation.snapshot)
                self.assertIsNotNone(snapshot)
                self.assertTrue(snapshot.revoked)
                self.assertTrue(snapshot.outcome_unknown)
                self.assertEqual(len(snapshot.sessions), 1)
                self.assertIs(snapshot.sessions[0].mode, MemoryProviderDatabaseSessionMode.WRITE)
                self.assertIs(
                    snapshot.sessions[0].outcome,
                    MemoryProviderDatabaseSessionOutcome.OUTCOME_UNKNOWN,
                )
                self.assertFalse(transaction_unwound.is_set())
                env.owner._revalidate_for_fanout()

                _assert_profile_facet_unavailable(
                    self,
                    lambda: shared["context"].with_transaction(lambda _database: None),
                )

                if release_closed_lane_before_unwind:
                    env.release_lane(0)
                    self.assertFalse(transaction_unwound.is_set())
                    env.owner._revalidate_for_fanout()
                    tombstone = _profile_provider_database_custody(env.owner, ordinal=0)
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
                        env.lanes[0].participant.selection.provider_id,
                        str(env.joined.fixture.memory.app_home),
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
                self.assertIsInstance(shared.get("callback_error"), MemoryCorpusUnavailable)
                self.assertIsInstance(
                    shared.get("transaction_error"),
                    _MemoryProfileOperationDatabaseFacetUnavailable,
                )
                self.assertEqual(
                    _read_memory_items(
                        env.joined, env.lanes[0].participant.provider.provider_plugin_id
                    ),
                    (),
                )
                if release_closed_lane_before_unwind:
                    _assert_spent_custody(self, env.owner)
                _assert_sibling_lane_commits_and_releases(
                    self, env, sibling_marker, release_first_if_needed=True
                )
            finally:
                release_callback.set()
                if provider_thread is not None:
                    provider_thread.join(timeout=10)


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


def _set_exact_authority(joined: _JoinFixture, participant: Any, *, active: bool) -> None:
    binding = participant.binding
    scope = participant.authority_scope
    with select_core_storage(joined.fixture.memory.app_home) as selected:
        provider = selected.conversation_storage()
        with provider.session() as session:
            service = ScopedPermissionGrantService(
                grants=session.scoped_permissions,
                events=session.events,
                transactions=session,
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


def _release_and_stop(joined: _JoinFixture, *, owner: Any, other: Any, custody: Any) -> None:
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


def _read_memory_items(joined: _JoinFixture, provider_plugin_id: str) -> tuple[str, ...]:
    home = joined.fixture.memory.app_home
    if (home / "data" / "plugins").exists():
        raise AssertionError("Profile facet created a private database")
    with select_core_storage(home) as selected:
        provider = selected.conversation_storage()
        with provider.session(readonly=True) as session, session.read_snapshot():
            return tuple(
                sorted(
                    item.proposition
                    for item in session.memory_corpus.query_items(plugin_id=provider_plugin_id)
                )
            )


def _corpus_binding(prepared):
    participant = prepared._participant
    snapshot = prepared._prepared_owner._participant_snapshot(participant)
    metadata = participant if snapshot is None else snapshot._materialize()
    if metadata.provider.capability_name == "memory.recall":
        return recall_corpus_binding(metadata, str(uuid4()), None)
    envelope = _seal_memory_observe_envelope(
        text_inputs=("Synthetic transaction probe",), causal_exclusion_id=str(uuid4())
    )
    return observe_corpus_binding(metadata, envelope, None)


def _retain_memory_item(database, text):
    """Exercise one real atomic corpus write, including its vector and receipt."""
    space = ModelEmbeddingVectorSpace.from_parts(
        provider_id="test.embedding",
        provider_plugin_id="test.model",
        provider_artifact_digest="sha256:" + "a" * 64,
        model_id="synthetic-only",
        revision_kind="immutable",
        revision_id="1",
        dimensions=3,
        query_preprocessing_id="q1",
        document_preprocessing_id="d1",
        normalization="unit_l2",
    )
    database.reserve()
    receipt = database.retain(
        generation=MemoryCorpusGeneration("fixture.transaction.v1", space, "settings-1"),
        items=(MemoryRetainedItem(str(uuid4()), 1, text, struct.pack("<fff", 1, 0, 0)),),
    )
    if receipt.disposition != "retained":
        raise AssertionError("Synthetic corpus write did not retain its item")
    return len(receipt.items)


def _profile_provider_database_custody(owner: Any, *, ordinal: int) -> Any:
    capsule = object.__getattribute__(owner, "_PreparedMemoryProfileCoordination__capsule")
    database_custodies = object.__getattribute__(
        capsule,
        "_VolatileMemoryProfilePlanCoordinationCapsule__profile_provider_database_custody",
    )
    return database_custodies[ordinal]


def _assert_profile_facet_unavailable(testcase: unittest.TestCase, callback: Any) -> None:
    with testcase.assertRaises(_MemoryProfileOperationDatabaseFacetUnavailable) as raised:
        callback()
    testcase.assertEqual(
        str(raised.exception),
        _MEMORY_PROFILE_OPERATION_DATABASE_FACET_UNAVAILABLE_REASON,
    )
    testcase.assertIsNone(raised.exception.__cause__)


def _assert_known_committed_write_snapshot(testcase: unittest.TestCase, snapshot: Any) -> None:
    testcase.assertIsNotNone(snapshot)
    testcase.assertFalse(snapshot.outcome_unknown)
    testcase.assertEqual(len(snapshot.sessions), 1)
    testcase.assertIs(snapshot.sessions[0].mode, MemoryProviderDatabaseSessionMode.WRITE)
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
