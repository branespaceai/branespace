from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Protocol


class DomainRecordEndpointInvalid(ValueError):
    pass


class DomainRecordEndpointNotFound(LookupError):
    pass


class DomainRecordEndpointUnavailable(RuntimeError):
    pass


class DomainRecordEndpointOutcomeUnknown(DomainRecordEndpointUnavailable):
    pass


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
