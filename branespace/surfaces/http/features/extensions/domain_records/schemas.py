from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from branespace.surfaces.http.features.extensions.domain_records.contracts import (
    DomainRecordActionInspectionProjection,
    DomainRecordActionInspectionRecordProjection,
    DomainRecordDisplayProjection,
    DomainRecordMutationProjection,
    DomainRecordPageProjection,
    DomainRecordReadProjection,
    DomainRecordTypeCatalogProjection,
)

_CANONICAL_UUID_PATTERN = r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$"
_PLUGIN_ID_PATTERN = r"^[a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*)*$"
_SHA256_DIGEST_PATTERN = r"^sha256:[0-9a-f]{64}$"


class _StrictRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class DomainRecordTypeReferenceRequest(_StrictRequest):
    declaring_plugin_id: str
    record_type_id: str
    declaration_digest: str


class DomainRecordQueryRequest(DomainRecordTypeReferenceRequest):
    limit: int = Field(ge=1, le=50)
    cursor: str | None = None


class DomainRecordAuthorityExpectationRequest(_StrictRequest):
    mode_id: str = Field(min_length=1, max_length=255, pattern=_PLUGIN_ID_PATTERN)
    settings_revision: str | None = Field(min_length=1, max_length=255)
    scope_digest: str = Field(pattern=_SHA256_DIGEST_PATTERN)


class DomainRecordReadRequest(DomainRecordTypeReferenceRequest):
    record_id: str
    expected_authority: DomainRecordAuthorityExpectationRequest | None = None


class DomainRecordCreateRequest(DomainRecordTypeReferenceRequest):
    action_id: str
    document: dict[str, Any]


class DomainRecordReplaceRequest(DomainRecordCreateRequest):
    record_id: str
    expected_revision: int = Field(ge=1)
    expected_authority: DomainRecordAuthorityExpectationRequest | None = None


class DomainRecordTombstoneRequest(DomainRecordTypeReferenceRequest):
    action_id: str
    record_id: str
    expected_revision: int = Field(ge=1)


class DomainRecordActionInspectionRequest(_StrictRequest):
    declaring_plugin_id: str = Field(
        min_length=1,
        max_length=255,
        pattern=_PLUGIN_ID_PATTERN,
    )
    action_id: str = Field(pattern=_CANONICAL_UUID_PATTERN)
    request_digest: str = Field(pattern=_SHA256_DIGEST_PATTERN)
    authority_scope_digest: str = Field(pattern=_SHA256_DIGEST_PATTERN)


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
    version_brane_id: str
    record: DomainRecordDisplayResponse
    document: dict[str, Any] | None

    @classmethod
    def from_projection(cls, projection: DomainRecordReadProjection) -> DomainRecordReadResponse:
        return cls(
            declaring_plugin_id=projection.declaring_plugin_id,
            record_type_id=projection.record_type_id,
            declaration_digest=projection.declaration_digest,
            corpus_revision=projection.corpus_revision,
            version_brane_id=projection.version_brane_id,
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


class DomainRecordActionInspectionRecordResponse(BaseModel):
    record_id: str = Field(pattern=_CANONICAL_UUID_PATTERN)
    revision: int = Field(ge=1, le=9_007_199_254_740_991)
    lifecycle_state: Literal["active", "tombstoned"]

    @classmethod
    def from_projection(
        cls,
        projection: DomainRecordActionInspectionRecordProjection,
    ) -> DomainRecordActionInspectionRecordResponse:
        return cls(
            record_id=projection.record_id,
            revision=projection.revision,
            lifecycle_state=projection.lifecycle_state,
        )


class DomainRecordActionInspectionResponse(BaseModel):
    schema_version: Literal[1] = 1
    declaring_plugin_id: str = Field(pattern=_PLUGIN_ID_PATTERN)
    authority_kind: Literal["external_provider"]
    action_id: str = Field(pattern=_CANONICAL_UUID_PATTERN)
    request_digest: str = Field(pattern=_SHA256_DIGEST_PATTERN)
    authority_scope_digest: str = Field(pattern=_SHA256_DIGEST_PATTERN)
    inspection_state: Literal[
        "missing",
        "pending",
        "completed",
        "failed",
    ]
    corpus_revision: int | None = Field(default=None, ge=1, le=9_007_199_254_740_991)
    original_operation: Literal["create", "replace", "tombstone"] | None = None
    record_type_id: str | None = Field(default=None, pattern=_PLUGIN_ID_PATTERN)
    declaration_digest: str | None = Field(default=None, pattern=_SHA256_DIGEST_PATTERN)
    result_state: (
        Literal[
            "created",
            "updated",
            "tombstoned",
            "not_found",
            "revision_conflict",
            "already_tombstoned",
            "idempotency_conflict",
        ]
        | None
    ) = None
    replayed: bool | None = None
    record: DomainRecordActionInspectionRecordResponse | None = None

    @classmethod
    def from_projection(
        cls,
        projection: DomainRecordActionInspectionProjection,
    ) -> DomainRecordActionInspectionResponse:
        return cls(
            declaring_plugin_id=projection.declaring_plugin_id,
            authority_kind=projection.authority_kind,
            action_id=projection.action_id,
            request_digest=projection.request_digest,
            authority_scope_digest=projection.authority_scope_digest,
            inspection_state=projection.inspection_state,
            corpus_revision=projection.corpus_revision,
            original_operation=projection.original_operation,
            record_type_id=projection.record_type_id,
            declaration_digest=projection.declaration_digest,
            result_state=projection.result_state,
            replayed=projection.replayed,
            record=(
                None
                if projection.record is None
                else DomainRecordActionInspectionRecordResponse.from_projection(projection.record)
            ),
        )


class DomainRecordActionRecoveryInstruction(BaseModel):
    method: Literal["POST"] = "POST"
    path: Literal["/api/v1/domain-records/inspect-action"] = "/api/v1/domain-records/inspect-action"
    request: DomainRecordActionInspectionRequest


class DomainRecordMutationOutcomeUnknownResponse(BaseModel):
    schema_version: Literal[1] = 1
    result_state: Literal["outcome_unknown"] = "outcome_unknown"
    detail: str
    recovery: DomainRecordActionRecoveryInstruction | None = None
