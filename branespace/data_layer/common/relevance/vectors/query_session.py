"""Exact-only projection callbacks; mutable native ANN custody is adapter-owned."""

from contextlib import contextmanager

from branespace.kernel.domain.models.model_embedding import ModelEmbeddingVectorSpace
from branespace.kernel.domain.models.model_embedding_multimodal import (
    ModelMultimodalEmbeddingVectorSpace,
)
from branespace.kernel.domain.relevance.host_projection_jobs import (
    RelevanceHostProjectionBaseGeneration,
)
from branespace.kernel.domain.substrate.storage import CoreHistoryAdmission, CoreStorageUnavailable


@contextmanager
def exact_projection_query_session(
    provider,
    *,
    generation,
    authorization_digest,
    vector_space,
    expected_history,
):
    """Use one admitted snapshot when the adapter has no mutable ANN objects."""
    if (
        type(generation) is not RelevanceHostProjectionBaseGeneration
        or type(vector_space)
        not in (ModelEmbeddingVectorSpace, ModelMultimodalEmbeddingVectorSpace)
        or type(expected_history) is not CoreHistoryAdmission
        or type(authorization_digest) is not str
        or len(authorization_digest) != 71
        or not authorization_digest.startswith("sha256:")
        or any(char not in "0123456789abcdef" for char in authorization_digest[7:])
    ):
        raise CoreStorageUnavailable("Projection query coordinates are unavailable.")
    with (
        provider.phase_session(readonly=True, expected_history=expected_history) as owner,
        owner.admitted_read() as (session, _),
    ):
        yield session
