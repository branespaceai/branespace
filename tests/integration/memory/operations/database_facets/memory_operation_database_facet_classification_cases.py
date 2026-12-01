from __future__ import annotations

import tempfile
from pathlib import Path
from unittest.mock import patch

import branespace.app.services.memory.operation_databases.database_facets as database_facets
from branespace.app.services.memory.operation_databases.database_facets import (
    _classify_memory_observe_database_snapshot,
    _classify_memory_recall_database_snapshot,
    _MemoryObserveDatabaseEvidenceState,
    _MemoryRecallDatabaseEvidenceState,
)
from branespace.app.services.memory.provider_databases.dtos import (
    MemoryProviderDatabaseOperationSnapshot,
    MemoryProviderDatabaseSessionMode,
    MemoryProviderDatabaseSessionOutcome,
    MemoryProviderDatabaseSessionSnapshot,
)
from branespace.kernel.domain.memory.memory_operations import MemoryProviderDatabaseMode
from tests.support.memory.operations import operation_plans as plan_fixtures
from tests.support.memory.operations.operation_database import (
    _build_database_fixture,
    _observe_participant,
    _recall_participant,
)

from .memory_operation_database_facet_support import (
    _assert_exact_link,
    _mount,
    _prepare_observe_facet,
    _prepare_recall_facet,
)


class _MemoryOperationDatabaseFacetClassificationCases:
    def test_observe_snapshot_classifier_accepts_only_exact_known_commits(self) -> None:
        for count in (1, 2):
            with self.subTest(count=count):
                snapshot = MemoryProviderDatabaseOperationSnapshot(
                    sessions=tuple(
                        MemoryProviderDatabaseSessionSnapshot(
                            ordinal=ordinal,
                            mode=MemoryProviderDatabaseSessionMode.WRITE,
                            outcome=MemoryProviderDatabaseSessionOutcome.KNOWN_COMMITTED,
                        )
                        for ordinal in range(1, count + 1)
                    ),
                    revoked=True,
                    outcome_unknown=False,
                )

                evidence = _classify_memory_observe_database_snapshot(snapshot)

                self.assertIs(evidence.state, _MemoryObserveDatabaseEvidenceState.READY)
                self.assertEqual(evidence.committed_session_count, count)
                self.assertNotIn("known_committed", repr(evidence))

    def test_observe_snapshot_classifier_preserves_unknown_and_partial_commits(
        self,
    ) -> None:
        outcome_sets = (
            (MemoryProviderDatabaseSessionOutcome.OUTCOME_UNKNOWN,),
            (
                MemoryProviderDatabaseSessionOutcome.KNOWN_COMMITTED,
                MemoryProviderDatabaseSessionOutcome.KNOWN_ROLLED_BACK,
            ),
        )
        for outcomes in outcome_sets:
            with self.subTest(outcomes=outcomes):
                snapshot = MemoryProviderDatabaseOperationSnapshot(
                    sessions=tuple(
                        MemoryProviderDatabaseSessionSnapshot(
                            ordinal=ordinal,
                            mode=MemoryProviderDatabaseSessionMode.WRITE,
                            outcome=outcome,
                        )
                        for ordinal, outcome in enumerate(outcomes, start=1)
                    ),
                    revoked=True,
                    outcome_unknown=(
                        MemoryProviderDatabaseSessionOutcome.OUTCOME_UNKNOWN in outcomes
                    ),
                )

                evidence = _classify_memory_observe_database_snapshot(snapshot)

                self.assertIs(
                    evidence.state,
                    _MemoryObserveDatabaseEvidenceState.OUTCOME_UNKNOWN,
                )
                self.assertIsNone(evidence.committed_session_count)

    def test_observe_snapshot_classifier_preserves_effects_under_wrong_mode(
        self,
    ) -> None:
        snapshots = (
            MemoryProviderDatabaseOperationSnapshot(
                sessions=(
                    MemoryProviderDatabaseSessionSnapshot(
                        ordinal=1,
                        mode=MemoryProviderDatabaseSessionMode.READ,
                        outcome=MemoryProviderDatabaseSessionOutcome.OUTCOME_UNKNOWN,
                    ),
                ),
                revoked=True,
                outcome_unknown=True,
            ),
            MemoryProviderDatabaseOperationSnapshot(
                sessions=(
                    MemoryProviderDatabaseSessionSnapshot(
                        ordinal=1,
                        mode=MemoryProviderDatabaseSessionMode.MAINTENANCE,
                        outcome=MemoryProviderDatabaseSessionOutcome.KNOWN_COMMITTED,
                    ),
                ),
                revoked=True,
                outcome_unknown=False,
            ),
        )

        for snapshot in snapshots:
            with self.subTest(snapshot=repr(snapshot)):
                evidence = _classify_memory_observe_database_snapshot(snapshot)

                self.assertIs(
                    evidence.state,
                    _MemoryObserveDatabaseEvidenceState.OUTCOME_UNKNOWN,
                )
                self.assertIsNone(evidence.committed_session_count)

    def test_observe_snapshot_classifier_treats_malformed_evidence_as_unknown(
        self,
    ) -> None:
        for snapshot in (None, object()):
            with self.subTest(snapshot=repr(snapshot)):
                evidence = _classify_memory_observe_database_snapshot(snapshot)

                self.assertIs(
                    evidence.state,
                    _MemoryObserveDatabaseEvidenceState.OUTCOME_UNKNOWN,
                )
                self.assertIsNone(evidence.committed_session_count)

    def test_observe_snapshot_classifier_is_unavailable_for_exact_no_commit_evidence(
        self,
    ) -> None:
        snapshots: list[object] = [
            MemoryProviderDatabaseOperationSnapshot(
                sessions=(),
                revoked=True,
                outcome_unknown=False,
            ),
            MemoryProviderDatabaseOperationSnapshot(
                sessions=(
                    MemoryProviderDatabaseSessionSnapshot(
                        ordinal=1,
                        mode=MemoryProviderDatabaseSessionMode.WRITE,
                        outcome=MemoryProviderDatabaseSessionOutcome.KNOWN_ROLLED_BACK,
                    ),
                ),
                revoked=True,
                outcome_unknown=False,
            ),
            MemoryProviderDatabaseOperationSnapshot(
                sessions=(
                    MemoryProviderDatabaseSessionSnapshot(
                        ordinal=1,
                        mode=MemoryProviderDatabaseSessionMode.READ,
                        outcome=MemoryProviderDatabaseSessionOutcome.KNOWN_READ,
                    ),
                ),
                revoked=True,
                outcome_unknown=False,
            ),
            MemoryProviderDatabaseOperationSnapshot(
                sessions=(
                    MemoryProviderDatabaseSessionSnapshot(
                        ordinal=1,
                        mode=MemoryProviderDatabaseSessionMode.MAINTENANCE,
                        outcome=MemoryProviderDatabaseSessionOutcome.KNOWN_ROLLED_BACK,
                    ),
                ),
                revoked=True,
                outcome_unknown=False,
            ),
        ]

        for snapshot in snapshots:
            with self.subTest(snapshot=repr(snapshot)):
                evidence = _classify_memory_observe_database_snapshot(snapshot)

                self.assertIs(
                    evidence.state,
                    _MemoryObserveDatabaseEvidenceState.UNAVAILABLE,
                )
                self.assertIsNone(evidence.committed_session_count)

    def test_recall_snapshot_classifier_accepts_only_exact_known_reads(self) -> None:
        for count in (0, 2):
            with self.subTest(count=count):
                snapshot = MemoryProviderDatabaseOperationSnapshot(
                    sessions=tuple(
                        MemoryProviderDatabaseSessionSnapshot(
                            ordinal=ordinal,
                            mode=MemoryProviderDatabaseSessionMode.READ,
                            outcome=MemoryProviderDatabaseSessionOutcome.KNOWN_READ,
                        )
                        for ordinal in range(1, count + 1)
                    ),
                    revoked=True,
                    outcome_unknown=False,
                )

                evidence = _classify_memory_recall_database_snapshot(snapshot)

                self.assertIs(evidence.state, _MemoryRecallDatabaseEvidenceState.READY)
                self.assertEqual(evidence.session_count, count)
                self.assertNotIn("known_read", repr(evidence))

    def test_recall_snapshot_classifier_preserves_any_exact_unknown_outcome(self) -> None:
        for mode in (
            MemoryProviderDatabaseSessionMode.READ,
            MemoryProviderDatabaseSessionMode.WRITE,
        ):
            with self.subTest(mode=mode):
                snapshot = MemoryProviderDatabaseOperationSnapshot(
                    sessions=(
                        MemoryProviderDatabaseSessionSnapshot(
                            ordinal=1,
                            mode=mode,
                            outcome=MemoryProviderDatabaseSessionOutcome.OUTCOME_UNKNOWN,
                        ),
                    ),
                    revoked=True,
                    outcome_unknown=True,
                )

                evidence = _classify_memory_recall_database_snapshot(snapshot)

                self.assertIs(
                    evidence.state,
                    _MemoryRecallDatabaseEvidenceState.OUTCOME_UNKNOWN,
                )
                self.assertIsNone(evidence.session_count)

    def test_recall_snapshot_classifier_fails_closed_for_all_other_inputs(self) -> None:
        snapshots: list[object] = [
            None,
            object(),
            MemoryProviderDatabaseOperationSnapshot(
                sessions=(
                    MemoryProviderDatabaseSessionSnapshot(
                        ordinal=1,
                        mode=MemoryProviderDatabaseSessionMode.READ,
                        outcome=MemoryProviderDatabaseSessionOutcome.KNOWN_ROLLED_BACK,
                    ),
                ),
                revoked=True,
                outcome_unknown=False,
            ),
            MemoryProviderDatabaseOperationSnapshot(
                sessions=(
                    MemoryProviderDatabaseSessionSnapshot(
                        ordinal=1,
                        mode=MemoryProviderDatabaseSessionMode.WRITE,
                        outcome=MemoryProviderDatabaseSessionOutcome.KNOWN_COMMITTED,
                    ),
                ),
                revoked=True,
                outcome_unknown=False,
            ),
        ]
        malformed = MemoryProviderDatabaseOperationSnapshot(
            sessions=(
                MemoryProviderDatabaseSessionSnapshot(
                    ordinal=1,
                    mode=MemoryProviderDatabaseSessionMode.READ,
                    outcome=MemoryProviderDatabaseSessionOutcome.OUTCOME_UNKNOWN,
                ),
            ),
            revoked=True,
            outcome_unknown=True,
        )
        object.__setattr__(malformed, "outcome_unknown", False)
        snapshots.append(malformed)

        for snapshot in snapshots:
            with self.subTest(snapshot=repr(snapshot)):
                evidence = _classify_memory_recall_database_snapshot(snapshot)

                self.assertIs(
                    evidence.state,
                    _MemoryRecallDatabaseEvidenceState.UNAVAILABLE,
                )
                self.assertIsNone(evidence.session_count)

    def test_current_memory_binding_is_revalidated_before_exact_task_7_derivation(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            fixture = _build_database_fixture(Path(tmpdir))
            mounted = _mount(fixture)
            observe_participant = _observe_participant(fixture)
            recall_participant = _recall_participant(fixture)
            events: list[object] = []
            original_observe_revalidation = (
                database_facets.revalidate_prepared_memory_observe_participant
            )
            original_recall_revalidation = (
                database_facets.revalidate_prepared_memory_recall_participant
            )
            original_task_7_prepare = database_facets._prepare_memory_provider_database
            original_link = database_facets._validate_database_facet_link

            def revalidate_observe(**kwargs):
                events.append("memory.observe.current")
                return original_observe_revalidation(**kwargs)

            def revalidate_recall(**kwargs):
                events.append("memory.recall.current")
                return original_recall_revalidation(**kwargs)

            def prepare_task_7(**kwargs):
                session = kwargs["storage_session"]
                session.require_coherent_read()
                session.require_observed_history(fixture.runtime._publication_metadata.history)
                events.append(
                    (
                        "task7.prepare",
                        kwargs["provider_id"],
                        kwargs["capability_name"],
                        kwargs["operation_binding_digest"],
                    )
                )
                return original_task_7_prepare(**kwargs)

            def validate_link(*, participant, provider_database):
                result = original_link(participant=participant, provider_database=provider_database)
                self.assertEqual(
                    provider_database.binding.operation_binding_digest, participant.binding.digest
                )
                events.append("task7.link")
                return result

            with (
                patch.object(
                    database_facets,
                    "revalidate_prepared_memory_observe_participant",
                    side_effect=revalidate_observe,
                ),
                patch.object(
                    database_facets,
                    "revalidate_prepared_memory_recall_participant",
                    side_effect=revalidate_recall,
                ),
                patch.object(
                    database_facets,
                    "_prepare_memory_provider_database",
                    side_effect=prepare_task_7,
                ),
                patch.object(
                    database_facets,
                    "_validate_database_facet_link",
                    side_effect=validate_link,
                ),
            ):
                observe = _prepare_observe_facet(fixture, mounted, observe_participant)
                recall = _prepare_recall_facet(fixture, mounted, recall_participant)

            self.assertEqual(
                events,
                [
                    "memory.observe.current",
                    (
                        "task7.prepare",
                        observe_participant.binding.provider_id,
                        observe_participant.binding.capability_name,
                        observe_participant.binding.digest,
                    ),
                    "task7.link",
                    "memory.recall.current",
                    (
                        "task7.prepare",
                        recall_participant.binding.provider_id,
                        recall_participant.binding.capability_name,
                        recall_participant.binding.digest,
                    ),
                    "task7.link",
                ],
            )
            _assert_exact_link(self, observe, MemoryProviderDatabaseMode.WRITE)
            _assert_exact_link(self, recall, MemoryProviderDatabaseMode.READ)
            self.assertEqual(plan_fixtures._total_calls(fixture), 0)
