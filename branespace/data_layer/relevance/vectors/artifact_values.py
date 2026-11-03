"""Exact derived-byte identity shared by selected vector adapters; no SQL or authority."""

import hashlib
from dataclasses import dataclass

from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.relevance.message_source import MESSAGE_SOURCE_PLUGIN_ID
from branespace.kernel.ports.relevance.message_vectors import (
    MessageVector,
    MessageVectorStorageError,
)
from branespace.kernel.ports.relevance.record_vectors import RecordVector


def digest(value):
    return "sha256:" + hashlib.sha256(canonical_json_bytes(value)).hexdigest()


def scope_coordinates(parent):
    route = parent.maintenance_route_digest
    space = parent.authorization.target_generation.projection_space_digest
    return digest(["projection.artifact.scope.v1", route, space]), route, space


def source_kind(parent):
    return (
        "message"
        if parent.authorization.payload["source_plugin_id"] == MESSAGE_SOURCE_PLUGIN_ID
        else "record"
    )


@dataclass(frozen=True, slots=True, repr=False)
class VectorArtifact:
    artifact_digest: str
    scope_digest: str
    source_kind: str
    source_id: str
    version_id: str
    facet_digest: str
    content_object_id: str
    space_digest: str
    vector_data: bytes
    lexical_terms: tuple

    @property
    def metadata(self):
        return tuple(getattr(self, name) for name in self.__dataclass_fields__)[:-2]


def artifact_value(parent, space, value):
    scope, _, _ = scope_coordinates(parent)
    if type(value) is MessageVector:
        facets = tuple(
            item for item in parent.facet_set.declarations if item.facet_id == "message.text"
        )
        if len(facets) != 1 or source_kind(parent) != "message":
            raise MessageVectorStorageError("Message vector facet is unavailable.")
        source = version = value.message_id
        facet = facets[0].facet_declaration_digest
        content = value.content_object_id.value
        kind = "message"
    elif type(value) is RecordVector and source_kind(parent) == "record":
        source, version = value.source.record_id, value.source.version_id
        facet, content = value.source.facet_declaration_digest, value.source.content_object_id.value
        kind = "record"
    else:
        raise MessageVectorStorageError("Vector artifact source differs.")
    payload_digest = "sha256:" + hashlib.sha256(value.vector_f32le).hexdigest()
    terms = tuple((term.token, term.count) for term in value.lexical_terms)
    fields = [scope, kind, source, version, facet, content, space.digest]
    identity = digest(
        ["projection.vector.artifact.v1", *fields, payload_digest, [list(term) for term in terms]]
    )
    return VectorArtifact(identity, *fields, value.vector_f32le, terms)


def require_operation_outputs(parent, artifacts, rows):
    """Only one exact operation's private output is immutable on repetition.

    Inherited membership and earlier operations may be replaced by a new
    artifact. Neither source immutability nor equal vector space guarantees
    bit-identical output from separate model invocations.
    """
    operation = parent.inflight_operation
    if operation is None:
        raise MessageVectorStorageError("Exact vector publication operation is unavailable.")
    expected = {(item.source_id, item.facet_digest): item.artifact_digest for item in artifacts}
    if any(
        row["operation_id"] == operation.operation_id
        and row["artifact_digest"] != expected[(row["source_id"], row["facet_digest"])]
        for row in rows
    ):
        raise MessageVectorStorageError("Vector output conflicts with its exact operation.")
