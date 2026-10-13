"""Caller-owned transactional projection of Core-local plugin-authored records."""

from typing import Protocol

from branespace.kernel.domain.domain_records.changes import DomainRecordRelevanceChange
from branespace.kernel.domain.domain_records.projections import DomainRecordCurrentRow
from branespace.kernel.domain.governance.identity import PrincipalScope


class DomainRecordProjectionStore(Protocol):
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
