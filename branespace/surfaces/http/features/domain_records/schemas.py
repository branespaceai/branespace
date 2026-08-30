from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from branespace.surfaces.http.features.domain_records.contracts import (
    DomainRecordDisplayProjection,
    DomainRecordMutationProjection,
    DomainRecordPageProjection,
    DomainRecordReadProjection,
    DomainRecordTypeCatalogProjection,
)


class _StrictRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class DomainRecordTypeReferenceRequest(_StrictRequest):
    declaring_plugin_id: str
    record_type_id: str
    declaration_digest: str


class DomainRecordQueryRequest(DomainRecordTypeReferenceRequest):
    limit: int = Field(ge=1, le=50)
    cursor: str | None = None


class DomainRecordReadRequest(DomainRecordTypeReferenceRequest):
    record_id: str


class DomainRecordCreateRequest(DomainRecordTypeReferenceRequest):
    action_id: str
    document: dict[str, Any]


class DomainRecordReplaceRequest(DomainRecordCreateRequest):
    record_id: str
    expected_revision: int = Field(ge=1)


class DomainRecordTombstoneRequest(DomainRecordTypeReferenceRequest):
    action_id: str
    record_id: str
    expected_revision: int = Field(ge=1)


class DomainRecordTypeCatalogResponse(BaseModel):
    schema_version: int = 1
    record_types: tuple[dict[str, Any], ...]

    @classmethod
    def from_projection(
        cls,
        projection: DomainRecordTypeCatalogProjection,
    ) -> DomainRecordTypeCatalogResponse:
        return cls(record_types=tuple(dict(item) for item in projection.record_types))


class DomainRecordDisplayResponse(BaseModel):
    record_id: str
    revision: int
    lifecycle_state: str
    label: str
    summary: str
    created_event_sequence: int
    created_at: str
    changed_event_sequence: int
    changed_at: str

    @classmethod
    def from_projection(
        cls,
        projection: DomainRecordDisplayProjection,
    ) -> DomainRecordDisplayResponse:
        return cls(**{field: getattr(projection, field) for field in cls.model_fields})


class DomainRecordPageResponse(BaseModel):
    schema_version: int = 1
    declaring_plugin_id: str
    record_type_id: str
    declaration_digest: str
    corpus_revision: int
    records: tuple[DomainRecordDisplayResponse, ...]
    next_cursor: str | None = None

    @classmethod
    def from_projection(cls, projection: DomainRecordPageProjection) -> DomainRecordPageResponse:
        return cls(
            declaring_plugin_id=projection.declaring_plugin_id,
            record_type_id=projection.record_type_id,
            declaration_digest=projection.declaration_digest,
            corpus_revision=projection.corpus_revision,
            records=tuple(
                DomainRecordDisplayResponse.from_projection(item) for item in projection.records
            ),
            next_cursor=projection.next_cursor,
        )


class DomainRecordReadResponse(BaseModel):
    schema_version: int = 1
    declaring_plugin_id: str
    record_type_id: str
    declaration_digest: str
    corpus_revision: int
    record: DomainRecordDisplayResponse
    document: dict[str, Any] | None

    @classmethod
    def from_projection(cls, projection: DomainRecordReadProjection) -> DomainRecordReadResponse:
        return cls(
            declaring_plugin_id=projection.declaring_plugin_id,
            record_type_id=projection.record_type_id,
            declaration_digest=projection.declaration_digest,
            corpus_revision=projection.corpus_revision,
            record=DomainRecordDisplayResponse.from_projection(projection.record),
            document=(dict(projection.document) if projection.document is not None else None),
        )


class DomainRecordMutationResponse(BaseModel):
    schema_version: int = 1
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

    @classmethod
    def from_projection(
        cls,
        projection: DomainRecordMutationProjection,
    ) -> DomainRecordMutationResponse:
        return cls(
            **{
                field: getattr(projection, field)
                for field in cls.model_fields
                if field != "schema_version"
            }
        )
