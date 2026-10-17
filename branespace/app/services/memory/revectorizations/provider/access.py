"""The narrow plugin-facing views of one host-owned rebuild context."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from branespace.kernel.domain.models.model_embedding import ModelEmbeddingResponse

from .contracts import (
    _CONTEXT_UNAVAILABLE_REASON,
    _MemoryRevectorizationPrivateOutcomeProof,
    _MemoryRevectorizationTargetVectorSpace,
    _MemoryRevectorizationVectorSpaceIdentity,
)

if TYPE_CHECKING:
    from .context import _MemoryRevectorizationProviderContextController


class _MemoryRevectorizationActiveGeneration:
    """Same-context equality confirmation for one volatile private generation pin."""

    __slots__ = ("__controller",)

    def __init__(self, controller: _MemoryRevectorizationProviderContextController) -> None:
        self.__controller = controller

    @property
    def role(self) -> str:
        return self.__controller._active_generation_role()

    def confirm_current(
        self,
        *,
        generation_pin: object,
        embedding_provider_id: object,
        embedding_model_id: object,
        vector_space_schema_id: object,
        vector_space_digest: object,
    ) -> None:
        self.__controller._confirm_current_active_generation(
            generation_pin=generation_pin,
            embedding_provider_id=embedding_provider_id,
            embedding_model_id=embedding_model_id,
            vector_space_schema_id=vector_space_schema_id,
            vector_space_digest=vector_space_digest,
        )

    def __repr__(self) -> str:
        return "<Memory revectorization active generation>"


class _MemoryRevectorizationProviderDatabase:
    """Interlocked private-transaction surface for one revectorization handler."""

    __slots__ = ("__controller",)

    def __init__(self, controller: _MemoryRevectorizationProviderContextController) -> None:
        self.__controller = controller

    def with_transaction(self, *args: object, **kwargs: object) -> Any:
        return self.__controller._with_transaction(args=args, kwargs=kwargs)

    def __repr__(self) -> str:
        return "<Memory revectorization provider database>"


class _MemoryRevectorizationProviderContext:
    """The complete narrow API exposed to one exact Memory revectorization handler."""

    __slots__ = (
        "__active_generation",
        "__controller",
        "__desired_embedding_settings_revision",
        "__job_id",
        "__memory_scope_id",
        "__operation_binding_digest",
        "__phase",
        "__provider_database",
        "__source_vector_space",
        "__target_vector_space",
    )

    def __init__(
        self,
        *,
        controller: _MemoryRevectorizationProviderContextController,
    ) -> None:
        from .context import _MemoryRevectorizationProviderContextController

        if type(controller) is not _MemoryRevectorizationProviderContextController:
            raise ValueError(_CONTEXT_UNAVAILABLE_REASON)
        self.__controller = controller
        self.__job_id = controller._job_id
        self.__phase = controller._phase.value
        self.__memory_scope_id = controller._memory_scope_id
        self.__operation_binding_digest = controller._operation_binding_digest
        self.__desired_embedding_settings_revision = controller._desired_embedding_settings_revision
        self.__source_vector_space = controller._source_vector_space
        self.__target_vector_space = controller._target_vector_space
        self.__active_generation = _MemoryRevectorizationActiveGeneration(controller)
        self.__provider_database = _MemoryRevectorizationProviderDatabase(controller)

    @property
    def job_id(self) -> str:
        return self.__job_id

    @property
    def phase(self) -> str:
        return self.__phase

    @property
    def memory_scope_id(self) -> str:
        return self.__memory_scope_id

    @property
    def operation_binding_digest(self) -> str:
        return self.__operation_binding_digest

    @property
    def desired_embedding_settings_revision(self) -> str:
        return self.__desired_embedding_settings_revision

    @property
    def source_vector_space(self) -> _MemoryRevectorizationVectorSpaceIdentity:
        return self.__source_vector_space

    @property
    def target_vector_space(self) -> _MemoryRevectorizationTargetVectorSpace:
        return self.__target_vector_space

    @property
    def active_generation(self) -> _MemoryRevectorizationActiveGeneration:
        return self.__active_generation

    @property
    def provider_database(self) -> _MemoryRevectorizationProviderDatabase:
        return self.__provider_database

    def checkpoint(self, *args: object, **kwargs: object) -> str:
        return self.__controller._checkpoint(args=args, kwargs=kwargs)

    def prepare_generation(self, *args: object, **kwargs: object) -> None:
        return self.__controller._prepare_generation(args=args, kwargs=kwargs)

    def prepare_index(self, *args: object, **kwargs: object) -> None:
        return self.__controller._prepare_index(args=args, kwargs=kwargs)

    def embed_documents(self, *args: object, **kwargs: object) -> ModelEmbeddingResponse:
        return self.__controller._embed_documents(args=args, kwargs=kwargs)

    def promote(
        self,
        *args: object,
        **kwargs: object,
    ) -> _MemoryRevectorizationPrivateOutcomeProof:
        return self.__controller._promote(args=args, kwargs=kwargs)

    def confirm_promoted(
        self,
        *args: object,
        **kwargs: object,
    ) -> _MemoryRevectorizationPrivateOutcomeProof:
        return self.__controller._confirm_promoted(args=args, kwargs=kwargs)

    def complete_abandonment(
        self,
        *args: object,
        **kwargs: object,
    ) -> _MemoryRevectorizationPrivateOutcomeProof:
        return self.__controller._complete_abandonment(args=args, kwargs=kwargs)

    def __repr__(self) -> str:
        return "<Memory revectorization provider context>"
