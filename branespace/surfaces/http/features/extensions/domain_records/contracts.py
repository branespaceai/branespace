from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Protocol


class DomainRecordEndpointInvalid(ValueError):
    pass


class DomainRecordEndpointConflict(ValueError):
    pass


class DomainRecordEndpointNotFound(LookupError):
    pass


class DomainRecordEndpointUnavailable(RuntimeError):
    pass


class DomainRecordEndpointOutcomeUnknown(DomainRecordEndpointUnavailable):
    def __init__(
        self,
        message: str,
        *,
        declaring_plugin_id: str | None = None,
        action_id: str | None = None,
        request_digest: str | None = None,
        authority_scope_digest: str | None = None,
    ) -> None:
        super().__init__(message)
        self.declaring_plugin_id = declaring_plugin_id
        self.action_id = action_id
        self.request_digest = request_digest
        self.authority_scope_digest = authority_scope_digest

    @property
    def has_recovery_correlation(self) -> bool:
        return all(
            type(value) is str and bool(value)
            for value in (
                self.declaring_plugin_id,
                self.action_id,
                self.request_digest,
                self.authority_scope_digest,
            )
        )


@dataclass(frozen=True, slots=True)
class DomainRecordTypeCatalogProjection:
    record_types: tuple[Mapping[str, Any], ...]


@dataclass(frozen=True, slots=True)
class DomainRecordDisplayProjection:
    record_id: str
    revision: int
    lifecycle_state: str
    label: str
    summary: str
    created_event_sequence: int
    created_at: str
    changed_event_sequence: int
    changed_at: str


@dataclass(frozen=True, slots=True)
class DomainRecordPageProjection:
    declaring_plugin_id: str
    record_type_id: str
    declaration_digest: str
    corpus_revision: int
    records: tuple[DomainRecordDisplayProjection, ...]
    next_cursor: str | None


@dataclass(frozen=True, slots=True)
class DomainRecordReadProjection:
    declaring_plugin_id: str
    record_type_id: str
    declaration_digest: str
    corpus_revision: int
    version_brane_id: str
    record: DomainRecordDisplayProjection
    document: Mapping[str, Any] | None


@dataclass(frozen=True, slots=True)
class DomainRecordMutationProjection:
    declaring_plugin_id: str
    record_type_id: str
    declaration_digest: str
    action_id: str
    result_state: str
    record_id: str | None
    revision: int | None
    lifecycle_state: str | None
    corpus_revision: int | None
    replayed: bool


@dataclass(frozen=True, slots=True)
class DomainRecordActionInspectionRecordProjection:
    record_id: str
    revision: int
    lifecycle_state: str


@dataclass(frozen=True, slots=True)
class DomainRecordActionInspectionProjection:
    declaring_plugin_id: str
    authority_kind: str
    action_id: str
    request_digest: str
    authority_scope_digest: str
    inspection_state: str
    corpus_revision: int | None
    original_operation: str | None
    record_type_id: str | None
    declaration_digest: str | None
    result_state: str | None
    replayed: bool | None
    record: DomainRecordActionInspectionRecordProjection | None


class DomainRecordEndpoint(Protocol):
    def list_record_types(self) -> DomainRecordTypeCatalogProjection: ...

    def query(
        self,
        *,
        declaring_plugin_id: str,
        record_type_id: str,
        declaration_digest: str,
        limit: int,
        cursor: str | None,
    ) -> DomainRecordPageProjection: ...

    def read(
        self,
        *,
        declaring_plugin_id: str,
        record_type_id: str,
        declaration_digest: str,
        record_id: str,
        expected_authority: Mapping[str, Any] | None = None,
    ) -> DomainRecordReadProjection: ...

    def create(
        self,
        *,
        authority_scope: str,
        idempotency_key: str,
        declaring_plugin_id: str,
        record_type_id: str,
        declaration_digest: str,
        action_id: str,
        document: Mapping[str, Any],
    ) -> DomainRecordMutationProjection: ...

    def replace(
        self,
        *,
        authority_scope: str,
        idempotency_key: str,
        declaring_plugin_id: str,
        record_type_id: str,
        declaration_digest: str,
        action_id: str,
        record_id: str,
        expected_revision: int,
        document: Mapping[str, Any],
        expected_authority: Mapping[str, Any] | None = None,
    ) -> DomainRecordMutationProjection: ...

    def tombstone(
        self,
        *,
        authority_scope: str,
        idempotency_key: str,
        declaring_plugin_id: str,
        record_type_id: str,
        declaration_digest: str,
        action_id: str,
        record_id: str,
        expected_revision: int,
    ) -> DomainRecordMutationProjection: ...

    def inspect_action(
        self,
        *,
        declaring_plugin_id: str,
        action_id: str,
        request_digest: str,
        authority_scope_digest: str,
    ) -> DomainRecordActionInspectionProjection: ...
