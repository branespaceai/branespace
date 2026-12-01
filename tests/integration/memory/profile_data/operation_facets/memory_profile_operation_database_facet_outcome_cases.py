from __future__ import annotations

import tempfile
from contextlib import suppress
from dataclasses import replace
from pathlib import Path
from typing import Any
from unittest.mock import patch

from branespace.app.services.memory.operation_coordination.active_generation import (
    profile_database_admission,
)
from branespace.app.services.memory.operation_coordination.active_generation.admission import (
    _MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
)
from branespace.app.services.memory.operation_coordination.active_generation.custody_types import (
    _MemoryRecallProfileLaneExecutionCustody,
)
from branespace.app.services.memory.operation_databases.profile_database_facets import (
    _MemoryProfileOperationDatabaseFacetOperation,
    _MemoryProfileOperationDatabaseFacetUnavailable,
    _open_memory_profile_operation_database_facet,
    _prepare_memory_observe_profile_database_facet,
    _prepare_memory_recall_profile_database_facet,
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
    _assert_profile_facet_unavailable,
    _claim_observe_lane,
    _claim_recall_lane,
    _corpus_binding,
    _FatalProbe,
    _read_memory_items,
    _release_and_stop,
    _retain_memory_item,
    _set_exact_authority,
)


class _MemoryProfileOperationDatabaseFacetOutcomeCases:
    def test_task_7_callback_failure_preserves_known_rollback_evidence(self) -> None:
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
                operation = _open_memory_profile_operation_database_facet(
                    prepared, corpus_binding=_corpus_binding(prepared)
                )

                def insert_then_fail(database: Any) -> None:
                    _retain_memory_item(database, "rolled-back")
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
                    _read_memory_items(joined, lane.participant.provider.provider_plugin_id),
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
                operation = _open_memory_profile_operation_database_facet(
                    prepared, corpus_binding=_corpus_binding(prepared)
                )
                primary = _FatalProbe("provider control flow")

                def insert_then_abort(database: Any) -> None:
                    _retain_memory_item(database, "base-exception-rolled-back")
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
                    _read_memory_items(joined, lane.participant.provider.provider_plugin_id),
                    (),
                )
            finally:
                _release_and_stop(joined, owner=owner, other=other, custody=custody)

    def test_observe_grant_revocation_blocks_next_transaction_before_callback(self) -> None:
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
                operation = _open_memory_profile_operation_database_facet(
                    prepared, corpus_binding=_corpus_binding(prepared)
                )
                callback_called = False
                with operation:
                    retained_context = operation.provider_context
                    self.assertEqual(
                        retained_context.with_transaction(
                            lambda database: _retain_memory_item(database, "profile-observe")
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
                self.assertEqual(
                    tuple(
                        (entry.ordinal, entry.mode, entry.outcome) for entry in snapshot.sessions
                    ),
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
                    _read_memory_items(joined, lane.participant.provider.provider_plugin_id),
                    ("profile-observe",),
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
                prepared = _prepare_memory_recall_profile_database_facet(
                    prepared_owner=owner,
                    lane_custody=custody,
                    admitted_lane=lane,
                )
                operation = _open_memory_profile_operation_database_facet(
                    prepared, corpus_binding=_corpus_binding(prepared)
                )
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
