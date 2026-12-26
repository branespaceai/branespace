"""Exact derived-byte identity shared by selected vector adapters; no SQL or authority."""

import hashlib
from dataclasses import dataclass

from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.relevance.message_source import MESSAGE_SOURCE_PLUGIN_ID
from branespace.kernel.ports.relevance.message_vectors import (
    MessageVector,
    MessageVectorStorageError,
)
from branespace.kernel.ports.relevance.projection_generations import ProjectionGenerationError
from branespace.kernel.ports.relevance.record_vectors import RecordVector


def digest(value):
    return "sha256:" + hashlib.sha256(canonical_json_bytes(value)).hexdigest()


def scope_coordinates(parent):
    route = parent.maintenance_route_digest
    space = parent.authorization.target_generation.projection_space_digest
    return digest(["projection.artifact.scope.v1", route, space]), route, space


def inherited_scope_coordinates(parent, base, scope):
    """Keep immutable artifact custody across a host-proved compatible handoff.

    The current Job retains its own route and authority. Its exact published
    base identifies the physical lineage, including through multiple handoffs;
    the base's current route need not be the lineage's original route.
    """
    expected = parent.base_generation
    if (
        expected is None
        or base is None
        or scope is None
        or base["job_id"] != expected.job_id
        or base["epoch"] != expected.generation
        or base["published_epoch"] != expected.generation
        or base["retired"]
        or parent.authorization.target_generation.generation <= expected.generation
        or scope["scope_digest"] != base["scope_digest"]
        or scope["projection_space_digest"] != expected.projection_space_digest
        or scope["projection_space_digest"]
        != parent.authorization.target_generation.projection_space_digest
        or scope["scope_digest"]
        != digest(
            [
                "projection.artifact.scope.v1",
                scope["maintenance_route_digest"],
                scope["projection_space_digest"],
            ]
        )
    ):
        raise ProjectionGenerationError("Published base membership is unavailable.")
    return (
        scope["scope_digest"],
        scope["maintenance_route_digest"],
        scope["projection_space_digest"],
    )


def require_generation_match(current, coordinates, epoch, base_id):
    if (
        current["scope_digest"] != coordinates[0]
        or current["epoch"] != epoch
        or current["base_job_id"] != base_id
        or current["retired"]
    ):
        raise ProjectionGenerationError("Vector membership generation differs.")


def require_base_membership(base_id, base, coordinates, epoch):
    if base_id is not None and (
        base is None
        or base["scope_digest"] != coordinates[0]
        or base["published_epoch"] is None
        or base["retired"]
        or epoch <= base["epoch"]
    ):
        raise ProjectionGenerationError("Published base membership is unavailable.")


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
    material_evidence_digest: str | None
    vector_data: bytes
    lexical_terms: tuple

    @property
    def metadata(self):
        return tuple(getattr(self, name) for name in self.__dataclass_fields__)[:-2]


def artifact_value(parent, space, value, *, scope_digest):
    scope = scope_digest
    if type(value) is MessageVector:
        image = value.image_facet
        facet_id = "message.text" if image is None else image.facet_id
        facets = tuple(item for item in parent.facet_set.declarations if item.facet_id == facet_id)
        if (
            len(facets) != 1
            or source_kind(parent) != "message"
            or (
                image is not None
                and image.facet_declaration_digest != facets[0].facet_declaration_digest
            )
        ):
            raise MessageVectorStorageError("Message vector facet is unavailable.")
        source = version = value.message_id
        facet = facets[0].facet_declaration_digest
        content = value.content_object_id.value
        kind = "message"
        material = None if image is None else image.material_evidence_digest
    elif type(value) is RecordVector and source_kind(parent) == "record":
        source, version = value.source.record_id, value.source.version_id
        facet, content = value.source.facet_declaration_digest, value.source.content_object_id.value
        kind = "record"
        material = None
    else:
        raise MessageVectorStorageError("Vector artifact source differs.")
    payload_digest = "sha256:" + hashlib.sha256(value.vector_f32le).hexdigest()
    terms = tuple((term.token, term.count) for term in value.lexical_terms)
    fields = [scope, kind, source, version, facet, content, space.digest]
    identity_fields = [
        "projection.vector.artifact.v1",
        *fields,
        payload_digest,
        [list(term) for term in terms],
    ]
    # Existing text/record artifact identities remain byte-for-byte unchanged.
    if material is not None:
        identity_fields.append(["relevance.material.raster_image.v1", material])
    return VectorArtifact(digest(identity_fields), *fields, material, value.vector_f32le, terms)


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


def require_facet_identities(wanted, old_facets, plugin, facets):
    for facet in wanted:
        old = old_facets.get(facet)
        if old is not None and (old["source_plugin_id"], old["facet_id"]) != (
            plugin,
            facets[facet],
        ):
            raise ProjectionGenerationError("Vector facet identity conflicts.")


def require_artifact_values(artifacts, old_metadata, old_payload, term_rows):
    old_terms = {}
    if len(term_rows) > 65536:
        raise ProjectionGenerationError("Vector artifact terms exceed their bound.")
    for row in term_rows:
        old_terms.setdefault(row["artifact_digest"], []).append((row["token"], row["term_count"]))
    for item in artifacts:
        old = old_metadata.get(item.artifact_digest)
        if old is not None and tuple(old.values()) != item.metadata:
            raise ProjectionGenerationError("Vector artifact metadata conflicts.")
        if item.artifact_digest in old_payload and (
            old_payload[item.artifact_digest] != item.vector_data
            or tuple(old_terms.get(item.artifact_digest, ())) != item.lexical_terms
        ):
            raise ProjectionGenerationError("Vector artifact payload conflicts.")


def require_apply_operation(parent, generation):
    if generation["published_epoch"] is not None or (
        generation["base_job_id"] is not None and generation["base_epoch"] is None
    ):
        raise ProjectionGenerationError("Vector generation is not writable.")
    operation = parent.inflight_operation
    if operation is None or operation.operation_kind.value != "apply":
        raise ProjectionGenerationError("Exact vector apply operation is unavailable.")
    return operation


def replaced_payloads(previous, changes):
    return tuple(
        sorted(
            {row["artifact_digest"] for row in previous if row["artifact_digest"] is not None}
            - {artifact for _, _, artifact in changes if artifact is not None}
        )
    )
