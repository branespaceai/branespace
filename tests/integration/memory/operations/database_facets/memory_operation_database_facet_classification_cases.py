from __future__ import annotations

from branespace.app.services.memory.operation_databases.database_facets import (
    _classify_memory_observe_database_snapshot,
    _classify_memory_recall_database_snapshot,
    _MemoryObserveDatabaseEvidenceState,
    _MemoryRecallDatabaseEvidenceState,
)
from branespace.app.services.memory.provider_databases.dtos import (
    MemoryProviderDatabaseOperationSnapshot,
    MemoryProviderDatabaseSessionSnapshot,
)
from branespace.app.services.memory.provider_databases.dtos import (
    MemoryProviderDatabaseSessionMode as SessionMode,
)
from branespace.app.services.memory.provider_databases.dtos import (
    MemoryProviderDatabaseSessionOutcome as Outcome,
)


def _revoked_snapshot(
    mode: SessionMode, outcomes: tuple[Outcome, ...], *, outcome_unknown: bool
) -> MemoryProviderDatabaseOperationSnapshot:
    return MemoryProviderDatabaseOperationSnapshot(
        sessions=tuple(
            MemoryProviderDatabaseSessionSnapshot(ordinal=ordinal, mode=mode, outcome=outcome)
            for ordinal, outcome in enumerate(outcomes, start=1)
        ),
        revoked=True,
        outcome_unknown=outcome_unknown,
    )


class _MemoryOperationDatabaseFacetClassificationCases:
    def test_observe_snapshot_classifier_preserves_unknown_and_partial_commits(
        self,
    ) -> None:
        outcome_sets = (
            (Outcome.OUTCOME_UNKNOWN,),
            (Outcome.KNOWN_COMMITTED, Outcome.KNOWN_ROLLED_BACK),
        )
        for outcomes in outcome_sets:
            with self.subTest(outcomes=outcomes):
                snapshot = _revoked_snapshot(
                    SessionMode.WRITE, outcomes, outcome_unknown=Outcome.OUTCOME_UNKNOWN in outcomes
                )

                evidence = _classify_memory_observe_database_snapshot(snapshot)

                self.assertIs(
                    evidence.state,
                    _MemoryObserveDatabaseEvidenceState.OUTCOME_UNKNOWN,
                )
                self.assertIsNone(evidence.committed_session_count)

    def test_recall_snapshot_classifier_preserves_any_exact_unknown_outcome(self) -> None:
        for mode in (SessionMode.READ, SessionMode.WRITE):
            with self.subTest(mode=mode):
                snapshot = _revoked_snapshot(mode, (Outcome.OUTCOME_UNKNOWN,), outcome_unknown=True)

                evidence = _classify_memory_recall_database_snapshot(snapshot)

                self.assertIs(
                    evidence.state,
                    _MemoryRecallDatabaseEvidenceState.OUTCOME_UNKNOWN,
                )
                self.assertIsNone(evidence.session_count)
