"""Host-sealed maintenance context with typed selected-database persistence."""

from collections.abc import Mapping
from dataclasses import dataclass
from threading import Lock, get_ident

from branespace.app.services.governance.connection_context import RuntimeConnectionResolutionError
from branespace.app.services.relevance.persistence.provider_state import (
    SelectedProjectionStateController,
)
from branespace.kernel.domain.models.model_embedding import ModelEmbeddingVectorSpace
from branespace.kernel.domain.models.model_embedding_multimodal import (
    ModelMultimodalEmbeddingVectorSpace,
)
from branespace.kernel.domain.relevance.host_projection_jobs import (
    RelevanceHostProjectionBaseGeneration,
)
from branespace.kernel.domain.substrate.json_values import freeze_json_like
from branespace.kernel.ports.substrate.transactions import TransactionOutcomeUnknownError
from branespace.plugin_api.contracts.relevance.projection_storage_v1 import ProjectionStateStorage

from .context import _valid_document_inputs

RELEVANCE_HOST_PROJECTION_WORKER_OPERATION_BINDING_SCHEMA_ID = (
    "branespace.relevance_projection.host_local.worker_operation_binding.v1"
)
_PROJECTION_CONTEXT_UNAVAILABLE = "relevance projection context unavailable"
_WORKER_CONTEXT_GUARD = object()


@dataclass(frozen=True, slots=True, repr=False)
class RelevanceHostProjectionWorkerOperationBindingContext:
    """Immutable exact coordinates for one durable worker operation."""

    schema_id: str
    schema_version: int
    operation_id: str
    operation_digest: str
    job_id: str
    operation_kind: str
    operation_route_digest: str
    maintenance_route_digest: str
    maintenance_authority_scope_digest: str
    source_authority_id: str
    authority_binding_digest: str
    privacy_scope_digest: str
    tenant_scope_digest: str
    target_authority_id: str
    source_corpus_id: str
    source_plugin_id: str
    provider_id: str
    provider_plugin_id: str
    provider_runtime_artifact_digest: str
    worker_facet_id: str
    target_generation_digest: str
    base_generation: RelevanceHostProjectionBaseGeneration | None
    base_generation_digest: str | None
    target_corpus_revision: int
    from_revision: int
    through_revision: int
    batch_digest: str | None
    base_generation_handoff: Mapping[str, str] | None = None

    @classmethod
    def from_operation(
        cls,
        *,
        record,
        operation,
        authority_binding_digest,
        target_authority_id,
        worker_facet_id,
        base_generation_handoff,
    ):
        """Bind an already-observed durable operation without opening storage."""
        return cls(
            schema_id=RELEVANCE_HOST_PROJECTION_WORKER_OPERATION_BINDING_SCHEMA_ID,
            schema_version=1,
            operation_id=operation.operation_id,
            operation_digest=operation.digest,
            job_id=record.job_id,
            operation_kind=operation.operation_kind.value,
            operation_route_digest=record.operation_route_digest,
            maintenance_route_digest=record.maintenance_route_digest,
            maintenance_authority_scope_digest=record.authorization.payload[
                "maintenance_authority_scope_digest"
            ],
            source_authority_id=record.authorization.payload["source_authority_id"],
            authority_binding_digest=authority_binding_digest,
            privacy_scope_digest=record.authorization.payload["privacy_scope_digest"],
            tenant_scope_digest=record.authorization.payload["tenant_scope_digest"],
            target_authority_id=target_authority_id,
            source_corpus_id=record.authorization.payload["source_corpus_id"],
            source_plugin_id=record.authorization.payload["source_plugin_id"],
            provider_id=record.authorization.payload["provider_id"],
            provider_plugin_id=record.authorization.payload["provider_plugin_id"],
            provider_runtime_artifact_digest=record.authorization.payload[
                "provider_runtime_artifact_digest"
            ],
            worker_facet_id=worker_facet_id,
            target_generation_digest=record.target_generation_digest,
            base_generation=record.base_generation,
            base_generation_digest=(
                None if record.base_generation is None else record.base_generation.digest
            ),
            target_corpus_revision=operation.target_corpus_revision,
            from_revision=operation.from_revision,
            through_revision=operation.through_revision,
            batch_digest=operation.batch_digest,
            base_generation_handoff=base_generation_handoff,
        )

    def __post_init__(self) -> None:
        if (
            self.schema_id != RELEVANCE_HOST_PROJECTION_WORKER_OPERATION_BINDING_SCHEMA_ID
            or type(self.schema_version) is not int
            or self.schema_version != 1
        ):
            raise ValueError(_PROJECTION_CONTEXT_UNAVAILABLE)
        required = (
            self.operation_id,
            self.operation_digest,
            self.job_id,
            self.operation_kind,
            self.operation_route_digest,
            self.maintenance_route_digest,
            self.maintenance_authority_scope_digest,
            self.source_authority_id,
            self.authority_binding_digest,
            self.privacy_scope_digest,
            self.tenant_scope_digest,
            self.target_authority_id,
            self.source_corpus_id,
            self.source_plugin_id,
            self.provider_id,
            self.provider_plugin_id,
            self.provider_runtime_artifact_digest,
            self.worker_facet_id,
            self.target_generation_digest,
        )
        base_generation = self.base_generation
        base_generation_digest = self.base_generation_digest
        handoff = _validated_base_generation_handoff(
            self.base_generation_handoff,
            base_generation=base_generation,
            operation_kind=self.operation_kind,
        )
        object.__setattr__(self, "base_generation_handoff", handoff)
        if (
            not all(type(value) is str and value and value == value.strip() for value in required)
            or self.operation_kind not in {"seed", "apply", "finalize"}
            or (
                base_generation is not None
                and type(base_generation) is not RelevanceHostProjectionBaseGeneration
            )
            or (base_generation is None) != (base_generation_digest is None)
            or (
                base_generation is not None
                and (
                    base_generation.digest != base_generation_digest
                    or (
                        self.operation_kind == "seed"
                        and handoff is None
                        and base_generation.maintenance_route_digest
                        != self.maintenance_route_digest
                    )
                )
            )
            or any(
                type(value) is not int or value < 0
                for value in (
                    self.target_corpus_revision,
                    self.from_revision,
                    self.through_revision,
                )
            )
            or self.from_revision > self.through_revision
            or (
                self.batch_digest is not None
                and (type(self.batch_digest) is not str or not self.batch_digest)
            )
        ):
            raise ValueError(_PROJECTION_CONTEXT_UNAVAILABLE)
        if self.operation_kind == "seed":
            if (
                base_generation is None
                or self.from_revision != 0
                or self.through_revision != base_generation.indexed_through_revision
                or self.batch_digest is not None
            ):
                raise ValueError(_PROJECTION_CONTEXT_UNAVAILABLE)
            return
        if self.operation_kind == "apply":
            if (
                self.from_revision == 0
                or self.through_revision > self.target_corpus_revision
                or self.batch_digest is None
            ):
                raise ValueError(_PROJECTION_CONTEXT_UNAVAILABLE)
            return
        if (
            self.from_revision != self.target_corpus_revision
            or self.through_revision != self.target_corpus_revision
            or self.batch_digest is not None
        ):
            raise ValueError(_PROJECTION_CONTEXT_UNAVAILABLE)


def _validated_base_generation_handoff(value, *, base_generation, operation_kind):
    """Canonical prior-scope coordinates, not authority to access that scope."""
    if value is None:
        return None
    fields = {
        "base_generation_digest",
        "authority_binding_digest",
        "privacy_scope_digest",
        "tenant_scope_digest",
        "provider_runtime_artifact_digest",
    }
    if (
        operation_kind != "seed"
        or type(base_generation) is not RelevanceHostProjectionBaseGeneration
        or not isinstance(value, Mapping)
        or set(value) != fields
        or any(
            type(digest) is not str
            or len(digest) != 71
            or not digest.startswith("sha256:")
            or any(character not in "0123456789abcdef" for character in digest[7:])
            for digest in value.values()
        )
        or value["base_generation_digest"] != base_generation.digest
    ):
        raise ValueError(_PROJECTION_CONTEXT_UNAVAILABLE)
    return freeze_json_like(dict(value))


class RelevanceHostProjectionWorkerContext:
    """One revocable operation; storage callbacks cannot enclose model effects."""

    __slots__ = (
        "__binding",
        "__storage",
        "__space",
        "__embed",
        "__thread",
        "__lock",
        "__active",
        "__embedding_entered",
    )

    def __init__(self, *, binding, storage, vector_space, embed_documents, _guard):
        if (
            _guard is not _WORKER_CONTEXT_GUARD
            or type(binding) is not RelevanceHostProjectionWorkerOperationBindingContext
            or type(storage) is not SelectedProjectionStateController
            or (
                vector_space is not None
                and type(vector_space)
                not in (
                    ModelEmbeddingVectorSpace,
                    ModelMultimodalEmbeddingVectorSpace,
                )
            )
            or (embed_documents is not None and not callable(embed_documents))
            or (vector_space is None and embed_documents is not None)
        ):
            raise RuntimeConnectionResolutionError(_PROJECTION_CONTEXT_UNAVAILABLE)
        captured = storage.binding
        if (
            captured.job_id != binding.job_id
            or captured.operation.operation_id != binding.operation_id
            or captured.operation.digest != binding.operation_digest
            or (
                captured.phase == "recover_receipt"
                and (vector_space is not None or embed_documents is not None)
            )
        ):
            raise RuntimeConnectionResolutionError(_PROJECTION_CONTEXT_UNAVAILABLE)
        self.__binding, self.__storage = binding, storage
        self.__space, self.__embed = vector_space, embed_documents
        self.__thread, self.__lock = get_ident(), Lock()
        self.__active, self.__embedding_entered = True, False

    def __require_active(self):
        with self.__lock:
            if not self.__active or get_ident() != self.__thread:
                raise RuntimeConnectionResolutionError(_PROJECTION_CONTEXT_UNAVAILABLE)
        _ = self.__storage.binding

    @property
    def operation_binding_context(self):
        self.__require_active()
        return self.__binding

    @property
    def base_generation_handoff(self):
        return self.operation_binding_context.base_generation_handoff

    @property
    def projection_storage(self) -> ProjectionStateStorage:
        self.__require_active()
        return self.__storage

    @property
    def vector_space(self):
        self.__require_active()
        if self.__space is None:
            raise RuntimeConnectionResolutionError(_PROJECTION_CONTEXT_UNAVAILABLE)
        return type(self.__space).from_payload(self.__space.payload)

    def embed_documents(self, *, text_inputs, before_dispatch=None):
        if not _valid_document_inputs(text_inputs):
            raise RuntimeConnectionResolutionError(_PROJECTION_CONTEXT_UNAVAILABLE)
        return self.__embed_once(before_dispatch=before_dispatch, text_inputs=text_inputs)

    def embed_materials(self, *, inputs, before_dispatch=None):
        if (
            type(inputs) is not tuple
            or type(self.__space) is not ModelMultimodalEmbeddingVectorSpace
        ):
            raise RuntimeConnectionResolutionError(_PROJECTION_CONTEXT_UNAVAILABLE)
        return self.__embed_once(before_dispatch=before_dispatch, material_inputs=inputs)

    def __embed_once(self, *, before_dispatch, **kwargs):
        self.__require_active()
        self.__storage.require_outside_transaction()
        with self.__lock:
            if (
                not self.__active
                or self.__embed is None
                or self.__embedding_entered
                or not callable(before_dispatch)
            ):
                raise RuntimeConnectionResolutionError(_PROJECTION_CONTEXT_UNAVAILABLE)
            self.__embedding_entered = True
            callback = self.__embed
        try:
            result = callback(before_dispatch=before_dispatch, **kwargs)
            self.__require_active()
            return result
        except TransactionOutcomeUnknownError:
            raise
        except Exception:
            raise RuntimeConnectionResolutionError(_PROJECTION_CONTEXT_UNAVAILABLE) from None

    def _revoke(self):
        with self.__lock:
            self.__active = False
            self.__embed = None
        self.__storage.revoke()


def _seal_relevance_host_projection_worker_context(
    *,
    operation_binding_context,
    projection_storage,
    vector_space,
    embed_documents,
):
    return RelevanceHostProjectionWorkerContext(
        binding=operation_binding_context,
        storage=projection_storage,
        vector_space=vector_space,
        embed_documents=embed_documents,
        _guard=_WORKER_CONTEXT_GUARD,
    )
