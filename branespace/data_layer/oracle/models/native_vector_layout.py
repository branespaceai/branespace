"""One admitted Oracle physical layout; names and SQL never come from plugins."""

from hashlib import sha256

from branespace.kernel.domain.relevance.host_projection_jobs import (
    RelevanceHostProjectionLifecycleState,
    RelevanceHostProjectionOperationKind,
)
from branespace.kernel.domain.relevance.message_source import (
    MESSAGE_SOURCE_AUTHORITY_ID,
    MESSAGE_SOURCE_CORPUS_ID,
    MESSAGE_SOURCE_PLUGIN_ID,
)
from branespace.kernel.domain.substrate.storage import storage_payload_digest
from branespace.kernel.ports.relevance.native_vector_layouts import (
    NativeVectorIndexCapability,
    NativeVectorLayoutUnavailable,
)

INDEX_KIND = "oracle.ivf.float32.cosine.v1"
INDEX_RECIPE = {
    "index_kind": INDEX_KIND,
    "representation": "float32",
    "metric": "cosine",
    "algorithm": "ivf",
    "neighbor_partitions": 8,
    "empty_catalog_partitions": 1,
    "target_accuracy": 95,
    "layout_version": 1,
}
INDEX_DIGEST = "sha256:" + storage_payload_digest(INDEX_RECIPE)
INDEX_CAPABILITY = NativeVectorIndexCapability(
    INDEX_KIND, INDEX_DIGEST, "ivf", "float32", "cosine", "unit_l2", 1, 8192
)


def admitted_index_version(version):
    """The exercised online-build profile, not a claim about other releases."""
    try:
        parts = tuple(int(value) for value in version.split(".")[:3])
    except AttributeError, TypeError, ValueError:
        return False
    return len(parts) == 3 and parts[0] == 23 and parts >= (23, 26, 3)


def layout_name(job_id):
    # The full Job identity is checked in the table constraint and retained
    # intent. A truncated-name collision is an error, never shared custody.
    return "BNV_" + sha256(job_id.encode("ascii")).hexdigest()[:24].upper()


def require_job(request, record, *, allow_finalize=False):
    if record is None:
        raise NativeVectorLayoutUnavailable("Native vector preparation Job is unavailable.")
    facts, descriptor = record.authorization.payload, record.ranking_descriptor
    space = request.vector_space
    if (
        record.job_id != request.job_id
        or record.authorization_digest != request.authorization_digest
        or record.acquisition_generation != request.acquisition_generation
        or record.lifecycle_state is not RelevanceHostProjectionLifecycleState.ACTIVE
        or (
            record.inflight_operation is not None
            and not (
                allow_finalize
                and record.inflight_operation.operation_kind
                is RelevanceHostProjectionOperationKind.FINALIZE
            )
        )
        or facts["source_authority_id"] != MESSAGE_SOURCE_AUTHORITY_ID
        or facts["source_corpus_id"] != MESSAGE_SOURCE_CORPUS_ID
        or facts["source_plugin_id"] != MESSAGE_SOURCE_PLUGIN_ID
        or len(record.facet_set.declarations) != 1
        or record.facet_set.declarations[0].facet_id != "message.text"
        or descriptor.index_kind_id != INDEX_KIND
        or descriptor.index_kind_digest != INDEX_DIGEST
        or descriptor.vector_space_digest != space.digest
        or descriptor.dimensions != space.dimensions
        or descriptor.normalization != space.payload["normalization"]
        or descriptor.metric != "cosine"
    ):
        raise NativeVectorLayoutUnavailable("Native vector preparation differs from its Job.")


def request_facts(request, revision, history, runtime_user):
    # Acquisition changes are checked live, not used to give an old intent a
    # different identity when a replacement maintenance owner reconciles it.
    return {
        "job_id": request.job_id,
        "authorization_digest": request.authorization_digest,
        "vector_space": dict(request.vector_space.payload),
        "storage_revision": revision.to_payload(),
        "history": history.to_payload(),
        "runtime_user": runtime_user,
        "index_recipe": INDEX_RECIPE,
    }


def create_layout_sql(request):
    table = layout_name(request.job_id)
    return (
        f'CREATE TABLE "{table}" ('
        f'job_id VARCHAR2(36 CHAR) CONSTRAINT "{table}_J" NOT NULL, '
        f'message_id VARCHAR2(36 CHAR) CONSTRAINT "{table}_M" NOT NULL, '
        f"vector_data VECTOR({request.vector_space.dimensions}, FLOAT32, DENSE) "
        f'CONSTRAINT "{table}_V" NOT NULL, '
        f'CONSTRAINT "{table}_P" PRIMARY KEY(job_id,message_id), '
        f"CONSTRAINT \"{table}_S\" CHECK(job_id='{request.job_id}'), "
        f'CONSTRAINT "{table}_F" FOREIGN KEY(job_id,message_id) '
        "REFERENCES relevance_message_vectors(job_id,message_id) ON DELETE CASCADE)"
    )
