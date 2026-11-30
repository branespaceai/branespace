"""Scoped projection persistence; implementations expose neither SQL nor sessions.

The host binds one exact maintenance operation and its admitted source batch.
These operations grant no model, source, DDL, checkpoint or promotion authority.
The provider retains its workflow and authors its validated receipt.
"""

from branespace.kernel.ports.relevance.projection_storage import (
    MessageLexicalDocument,
    MessageLexicalTerm,
    MessageProjectionQuerySnapshot,
    MessageProjectionQueryStorage,
    MessageRasterFacet,
    MessageVector,
    MessageVectorCandidate,
    NativeVectorIndexCapability,
    ProjectionBaseInheritance,
    ProjectionGenerationRecord,
    ProjectionOperationRecord,
    ProjectionOperationState,
    ProjectionPublicationState,
    ProjectionQueryGeneration,
    ProjectionRetirementRecord,
    ProjectionStateStorage,
    ProjectionStateTransaction,
    ProjectionStorageBinding,
    ProjectionStorageUnavailable,
    RecordProjectionQuerySnapshot,
    RecordProjectionQueryStorage,
    RecordVector,
    RecordVectorReference,
    projection_request_digest,
)

__all__ = (
    "NativeVectorIndexCapability",
    "MessageProjectionQuerySnapshot",
    "MessageProjectionQueryStorage",
    "ProjectionQueryGeneration",
    "MessageLexicalDocument",
    "MessageLexicalTerm",
    "MessageRasterFacet",
    "MessageVector",
    "MessageVectorCandidate",
    "RecordProjectionQuerySnapshot",
    "RecordProjectionQueryStorage",
    "RecordVector",
    "RecordVectorReference",
    "ProjectionGenerationRecord",
    "ProjectionOperationRecord",
    "ProjectionOperationState",
    "ProjectionPublicationState",
    "ProjectionRetirementRecord",
    "ProjectionStateStorage",
    "ProjectionBaseInheritance",
    "ProjectionStateTransaction",
    "ProjectionStorageBinding",
    "ProjectionStorageUnavailable",
    "projection_request_digest",
)
