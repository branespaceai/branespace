"""Caller-owned transactional projection of Core-local plugin-authored records."""

from typing import Protocol

from branespace.kernel.domain.domain_records.changes import DomainRecordRelevanceChange
from branespace.kernel.domain.domain_records.pages import (
    RecordPageEvidence,
    RecordPageRequest,
    RecordSetEvidence,
    RecordSetRequest,
)
from branespace.kernel.domain.domain_records.projections import DomainRecordCurrentRow
from branespace.kernel.domain.governance.identity import PrincipalScope


class DomainRecordProjectionStore(Protocol):
    def read_page_evidence(self, request: RecordPageRequest) -> RecordPageEvidence:
        """Acquire complete bounded page facts in the caller's private snapshot.

        Includes the requested pagination witness, exact native documents,
        canonical graph and historical references. Never invokes a feature
        callback, opens another snapshot or returns transferable authority.
        Missing, inconsistent or over-budget evidence fails as a whole.
        """
        ...

    def read_set_evidence(self, request: RecordSetRequest) -> RecordSetEvidence:
        """Complete exact-ID facts in the original private snapshot, including tombstones.

        Missing IDs remain explicit in the result. Typed acquisition overflow permits
        smaller chunks in the same owner; malformed canonical facts never do.
        """
        ...

    def get_many(
        self, selectors: tuple[tuple[str, str, str], ...]
    ) -> tuple[DomainRecordCurrentRow | None, ...]:
        """Aligned current rows for <=100 exact plugin/type/record selectors.

        Same private and canonical ownership checks as get; no new transaction,
        callback, retained authorization or silently truncated partial result.
        Empty selectors perform no I/O; duplicates and malformed selectors fail.
        """
        ...

    def for_private_scope(self, principal_scope: PrincipalScope) -> DomainRecordProjectionStore:
        """Bind all selection/mutation to a proven private resource owner."""
        ...

    def create(self, row: DomainRecordCurrentRow) -> DomainRecordCurrentRow: ...

    def replace(
        self,
        *,
        declaring_plugin_id: str,
        record_type_id: str,
        record_id: str,
        declaration_digest: str,
        expected_revision: int,
        current_version_brane_id: str,
        content_object_id: str,
        label: str,
        summary: str,
        semantic_text: str,
        changed_event_id: str,
        changed_event_sequence: int,
        changed_event_at: str,
    ) -> DomainRecordCurrentRow: ...

    def tombstone(
        self,
        *,
        declaring_plugin_id: str,
        record_type_id: str,
        record_id: str,
        declaration_digest: str,
        expected_revision: int,
        changed_event_id: str,
        changed_event_sequence: int,
        changed_event_at: str,
    ) -> DomainRecordCurrentRow: ...

    def get(
        self, *, declaring_plugin_id: str, record_type_id: str, record_id: str
    ) -> DomainRecordCurrentRow | None: ...

    def list_page(
        self,
        *,
        declaring_plugin_id: str,
        record_type_id: str,
        declaration_digest: str,
        limit: int,
        after_changed_event_sequence: int | None = None,
        after_record_id: str | None = None,
    ) -> tuple[DomainRecordCurrentRow, ...]: ...

    def list_semantic_snapshot(self, *, limit: int) -> tuple[DomainRecordCurrentRow, ...]: ...

    def list_semantic_snapshot_for_plugin(
        self,
        *,
        declaring_plugin_id: str,
        declaration_identities: tuple[tuple[str, str], ...],
        limit: int,
    ) -> tuple[DomainRecordCurrentRow, ...]: ...

    def count_active_records_for_declarations(
        self,
        *,
        declaring_plugin_id: str,
        declaration_identities: tuple[tuple[str, str], ...],
        expected_corpus_revision: int,
    ) -> tuple[int, ...]: ...

    def advance_corpus_revision(self, *, source_event_sequence: int) -> int: ...

    def corpus_revision(self) -> tuple[int, int]: ...


class DomainRecordChangeStore(Protocol):
    """Host-owned canonical metadata feed, separate from private document authority."""

    def current_revision(self) -> tuple[int, int]: ...

    def list_changes(
        self, *, after_revision: int, through_revision: int, limit: int
    ) -> tuple[DomainRecordRelevanceChange, ...]:
        """Bounded contiguous host ledger; each resource still requires read authority."""
        ...
