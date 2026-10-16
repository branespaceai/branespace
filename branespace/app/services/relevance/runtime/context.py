from __future__ import annotations

from collections.abc import Callable, Mapping
from contextlib import AbstractContextManager, nullcontext, suppress
from dataclasses import dataclass
from threading import Lock, get_ident
from typing import Any

from branespace.app.services.governance.connection_context import (
    ProviderInvocationContext,
    RuntimeConnection,
    RuntimeConnectionResolutionError,
)
from branespace.data_layer.sqlite.relevance.projections.provider_database import (
    SQLiteRelevanceProviderDatabaseController,
)
from branespace.kernel.domain.models.model_embedding import ModelEmbeddingVectorSpace
from branespace.kernel.domain.models.model_embedding_multimodal import (
    ModelMultimodalEmbeddingVectorSpace,
)
from branespace.kernel.domain.relevance.host_projection_jobs import (
    RelevanceHostProjectionBaseGeneration,
)
from branespace.kernel.domain.relevance.query_v1 import (
    MAX_RELEVANCE_QUERY_TEXT_CHARACTERS,
    MAX_RELEVANCE_QUERY_TEXT_ITEMS,
    MAX_RELEVANCE_QUERY_TEXT_UTF8_BYTES,
)
from branespace.kernel.domain.substrate.json_values import freeze_json_like
from branespace.kernel.ports.relevance.relevance_sources import RelevanceQuerySourceReader

from ..query.diagnostics import _RelevanceQueryTimings

RELEVANCE_QUERY_OPERATION_BINDING_SCHEMA_ID = "branespace.relevance_query.operation_binding.v1"
RELEVANCE_HOST_PROJECTION_WORKER_OPERATION_BINDING_SCHEMA_ID = (
    "branespace.relevance_projection.host_local.worker_operation_binding.v1"
)

_PROVIDER_CONTEXT_GUARD = object()
_CONTEXT_UNAVAILABLE = "relevance query context unavailable"
_PROJECTION_CONTEXT_UNAVAILABLE = "relevance projection context unavailable"

_MAX_DOCUMENT_INPUTS = 64
_MAX_DOCUMENT_CHARACTERS = 32_768
_MAX_DOCUMENT_BATCH_UTF8_BYTES = 1_048_576


class _RelevanceQueryCompletionEvidence:
    """Invocation-local host evidence; never exposed on the provider context."""

    def __init__(self) -> None:
        self._owner_thread_id = get_ident()
        self._opened = False
        self._closed = False
        self._returned = False
        self._pending = 0
        self._failed = False

    def _invoke_model(self, callback: Callable[..., Any], **kwargs: Any) -> Any:
        if get_ident() != self._owner_thread_id or self._closed:
            raise RuntimeConnectionResolutionError(_CONTEXT_UNAVAILABLE)
        self._pending += 1
        try:
            return callback(**kwargs)
        except BaseException:
            # A caught provider/model error still cannot prove the child effect.
            self._failed = True
            raise
        finally:
            self._pending -= 1

    @property
    def _proven(self) -> bool:
        return (
            get_ident() == self._owner_thread_id
            and self._opened
            and self._closed
            and self._returned
            and self._pending == 0
            and not self._failed
        )


@dataclass(frozen=True, slots=True, repr=False)
class RelevanceQueryOperationBindingContext:
    """Immutable authority and route coordinates for one provider operation."""

    schema_id: str
    schema_version: int
    operation_id: str
    caller_plugin_id: str
    purpose_id: str
    deadline_unix_ms: int
    request_digest: str
    route_digest: str
    authority_scope_digest: str
    source_plugin_id: str
    authority_kind: str
    authority_mode_id: str
    authority_id: str
    authority_binding_digest: str
    privacy_scope_digest: str
    tenant_scope_digest: str
    route_kind: str
    query_mode: str
    provider_id: str
    provider_plugin_id: str
    provider_runtime_artifact_digest: str
    contract_id: str
    contract_digest: str
    destination_id: str
    data_egress_class: str
    connection_type_id: str | None
    connection_binding_digest: str | None
    vector_space_digest: str | None
    settings_revision: str | None
    corpus_id: str
    corpus_revision: int

    def __post_init__(self) -> None:
        if (
            self.schema_id != RELEVANCE_QUERY_OPERATION_BINDING_SCHEMA_ID
            or type(self.schema_version) is not int
            or self.schema_version != 1
        ):
            raise ValueError(_CONTEXT_UNAVAILABLE)
        required_strings = (
            self.operation_id,
            self.caller_plugin_id,
            self.purpose_id,
            self.request_digest,
            self.route_digest,
            self.authority_scope_digest,
            self.source_plugin_id,
            self.authority_kind,
            self.authority_mode_id,
            self.authority_id,
            self.authority_binding_digest,
            self.privacy_scope_digest,
            self.tenant_scope_digest,
            self.route_kind,
            self.query_mode,
            self.provider_id,
            self.provider_plugin_id,
            self.provider_runtime_artifact_digest,
            self.contract_id,
            self.contract_digest,
            self.destination_id,
            self.data_egress_class,
            self.corpus_id,
        )
        optional_strings = (
            self.connection_type_id,
            self.connection_binding_digest,
            self.vector_space_digest,
            self.settings_revision,
        )
        if (
            not all(type(value) is str and value for value in required_strings)
            or not all(
                value is None or (type(value) is str and value) for value in optional_strings
            )
            or type(self.deadline_unix_ms) is not int
            or self.deadline_unix_ms <= 0
            or type(self.corpus_revision) is not int
            or self.corpus_revision < 0
            or (self.connection_type_id is None) != (self.connection_binding_digest is None)
        ):
            raise ValueError(_CONTEXT_UNAVAILABLE)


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


class _RelevanceProviderExecutionContext:
    """Revocable app-private local database and embedding execution binding."""

    __slots__ = (
        "__active",
        "__authority_guard",
        "__database",
        "__embed_documents",
        "__embed_query",
        "__lock",
        "__operation_binding",
        "__owner_thread_id",
        "__query_completion",
        "__vector_space",
    )

    def __init__(
        self,
        *,
        operation_binding_context: object,
        provider_database: SQLiteRelevanceProviderDatabaseController,
        vector_space: ModelEmbeddingVectorSpace | ModelMultimodalEmbeddingVectorSpace | None,
        embed_documents: Callable[..., Any] | None,
        embed_query: Callable[[], Any] | None,
        operation_authority_guard: Callable[[], bool] | None,
        query_completion: _RelevanceQueryCompletionEvidence | None,
        _guard: object,
    ) -> None:
        if (
            _guard is not _PROVIDER_CONTEXT_GUARD
            or type(provider_database) is not SQLiteRelevanceProviderDatabaseController
            or (
                vector_space is not None
                and type(vector_space)
                not in (ModelEmbeddingVectorSpace, ModelMultimodalEmbeddingVectorSpace)
            )
            or (vector_space is None and (embed_documents is not None or embed_query is not None))
            or (embed_documents is not None and not callable(embed_documents))
            or (embed_query is not None and not callable(embed_query))
            or (operation_authority_guard is not None and not callable(operation_authority_guard))
            or (
                query_completion is not None
                and type(query_completion) is not _RelevanceQueryCompletionEvidence
            )
        ):
            raise RuntimeConnectionResolutionError(_PROJECTION_CONTEXT_UNAVAILABLE) from None
        self.__active = True
        self.__authority_guard = operation_authority_guard
        self.__database = provider_database
        self.__embed_documents = embed_documents
        self.__embed_query = embed_query
        self.__lock = Lock()
        self.__operation_binding = operation_binding_context
        self.__owner_thread_id = get_ident()
        self.__query_completion = query_completion
        self.__vector_space = (
            None if vector_space is None else type(vector_space).from_payload(vector_space.payload)
        )

    @property
    def operation_binding_context(self) -> object:
        with self.__lock:
            self.__require_active()
            return self.__operation_binding

    @property
    def provider_database(self) -> SQLiteRelevanceProviderDatabaseController:
        self.__require_authority()
        with self.__lock:
            self.__require_active()
            return self.__database

    @property
    def vector_space(self) -> ModelEmbeddingVectorSpace | ModelMultimodalEmbeddingVectorSpace:
        self.__require_authority()
        with self.__lock:
            self.__require_active()
            vector_space = self.__vector_space
            if vector_space is None:
                raise RuntimeConnectionResolutionError(_PROJECTION_CONTEXT_UNAVAILABLE) from None
            return type(vector_space).from_payload(vector_space.payload)

    def embed_documents(
        self, *, text_inputs: tuple[str, ...], before_dispatch: Callable[[], None] | None = None
    ) -> Any:
        self.__require_authority()
        with self.__lock:
            self.__require_active()
            callback = self.__embed_documents
            if (
                callback is None
                or not _valid_document_inputs(text_inputs)
                or (before_dispatch is not None and not callable(before_dispatch))
            ):
                raise RuntimeConnectionResolutionError(_PROJECTION_CONTEXT_UNAVAILABLE) from None
        try:
            self.__require_authority()
            if before_dispatch is not None:
                return callback(text_inputs=text_inputs, before_dispatch=before_dispatch)
            return callback(text_inputs=text_inputs)
        except Exception:
            raise RuntimeConnectionResolutionError(_PROJECTION_CONTEXT_UNAVAILABLE) from None

    def embed_materials(self, *, inputs: tuple, before_dispatch=None):
        self.__require_authority()
        with self.__lock:
            self.__require_active()
            callback = self.__embed_documents
            if (
                callback is None
                or type(inputs) is not tuple
                or type(self.__vector_space) is not ModelMultimodalEmbeddingVectorSpace
                or (before_dispatch is not None and not callable(before_dispatch))
            ):
                raise RuntimeConnectionResolutionError(_PROJECTION_CONTEXT_UNAVAILABLE)
        try:
            self.__require_authority()
            return callback(material_inputs=inputs, before_dispatch=before_dispatch)
        except Exception:
            raise RuntimeConnectionResolutionError(_PROJECTION_CONTEXT_UNAVAILABLE) from None

    def embed_query(self, *, text_inputs: tuple[str, ...] | None = None) -> Any:
        self.__require_authority()
        with self.__lock:
            self.__require_active()
            callback = self.__embed_query
            if callback is None:
                raise RuntimeConnectionResolutionError(_CONTEXT_UNAVAILABLE) from None
        try:
            self.__require_authority()
            if self.__query_completion is not None:
                if text_inputs is not None and not _valid_query_inputs(text_inputs):
                    raise ValueError(_CONTEXT_UNAVAILABLE)
                return self.__query_completion._invoke_model(
                    callback, **({} if text_inputs is None else {"text_inputs": text_inputs})
                )
            if text_inputs is None:
                return callback()
            if not _valid_query_inputs(text_inputs):
                raise ValueError(_CONTEXT_UNAVAILABLE)
            return callback(text_inputs=text_inputs)
        except Exception:
            raise RuntimeConnectionResolutionError(_CONTEXT_UNAVAILABLE) from None

    def _revoke(self) -> None:
        with self.__lock:
            if not self.__active:
                return
            self.__active = False
            self.__authority_guard = None
            self.__embed_documents = None
            self.__embed_query = None
            database = self.__database
        database.interrupt_and_revoke()
        if self.__query_completion is not None:
            self.__query_completion._closed = True

    def __require_active(self) -> None:
        if not self.__active or get_ident() != self.__owner_thread_id:
            raise RuntimeConnectionResolutionError(_PROJECTION_CONTEXT_UNAVAILABLE) from None

    def __require_authority(self) -> None:
        authority_guard = self.__authority_guard
        if authority_guard is None:
            return
        try:
            authorized = authority_guard()
        except BaseException:
            authorized = False
        if authorized is not True:
            raise RuntimeConnectionResolutionError(_CONTEXT_UNAVAILABLE) from None


class RelevanceHostProjectionWorkerContext:
    """Narrow provider-visible context for one host-local projection operation."""

    __slots__ = ("__execution",)

    def __init__(self, execution: _RelevanceProviderExecutionContext, *, _guard: object) -> None:
        if (
            _guard is not _PROVIDER_CONTEXT_GUARD
            or type(execution) is not _RelevanceProviderExecutionContext
        ):
            raise RuntimeConnectionResolutionError(_PROJECTION_CONTEXT_UNAVAILABLE) from None
        self.__execution = execution

    @property
    def operation_binding_context(self) -> object:
        return self.__execution.operation_binding_context

    @property
    def base_generation_handoff(self) -> Mapping[str, str] | None:
        return self.__execution.operation_binding_context.base_generation_handoff

    @property
    def provider_database(self) -> SQLiteRelevanceProviderDatabaseController:
        return self.__execution.provider_database

    @property
    def vector_space(self) -> ModelEmbeddingVectorSpace | ModelMultimodalEmbeddingVectorSpace:
        return self.__execution.vector_space

    def embed_documents(
        self, *, text_inputs: tuple[str, ...], before_dispatch: Callable[[], None] | None = None
    ) -> Any:
        """Reserve provider bookkeeping only after Core admits model dispatch."""
        return self.__execution.embed_documents(
            text_inputs=text_inputs, before_dispatch=before_dispatch
        )

    def embed_materials(self, *, inputs: tuple, before_dispatch=None):
        """Embed only the exact host-materialized batch under multimodal authority."""
        return self.__execution.embed_materials(inputs=inputs, before_dispatch=before_dispatch)

    def _revoke(self) -> None:
        self.__execution._revoke()


@dataclass(frozen=True, slots=True, repr=False)
class RelevanceQueryLocalExecutionBinding:
    """App-private factories for one exact host-local query route."""

    vector_space: ModelEmbeddingVectorSpace | ModelMultimodalEmbeddingVectorSpace
    open_provider_database: Callable[
        [RelevanceQueryOperationBindingContext, Callable[[], bool]],
        SQLiteRelevanceProviderDatabaseController,
    ]
    embed_query: Callable[
        [RelevanceQueryOperationBindingContext, tuple[str, ...], Callable[[], bool]],
        Any,
    ]
    revalidate_currentness: Callable[[], None]
    revalidate_recovery_currentness: Callable[[], None] | None = None
    invocation_read_scope: Callable[[], AbstractContextManager] = nullcontext

    def __post_init__(self) -> None:
        if (
            type(self.vector_space)
            not in (ModelEmbeddingVectorSpace, ModelMultimodalEmbeddingVectorSpace)
            or not callable(self.open_provider_database)
            or not callable(self.embed_query)
            or not callable(self.revalidate_currentness)
            or not callable(self.invocation_read_scope)
            or (
                self.revalidate_recovery_currentness is not None
                and not callable(self.revalidate_recovery_currentness)
            )
        ):
            raise ValueError(_CONTEXT_UNAVAILABLE)
        object.__setattr__(
            self,
            "vector_space",
            type(self.vector_space).from_payload(self.vector_space.payload),
        )

    def _require_current(self) -> None:
        """Revalidate the exact host-local plan and maintenance grant before release."""

        self.revalidate_currentness()

    def _require_recovery_current(self) -> bool:
        """Check local owner fences only; absent evidence cannot resolve an incident."""
        if self.revalidate_recovery_currentness is None:
            return False
        self.revalidate_recovery_currentness()
        return True

    def _open(
        self,
        operation_binding: RelevanceQueryOperationBindingContext,
        *,
        query_text_inputs: tuple[str, ...],
        operation_authority_guard: Callable[[], bool],
        _completion: _RelevanceQueryCompletionEvidence | None = None,
        _timings: _RelevanceQueryTimings | None = None,
    ) -> _RelevanceProviderExecutionContext:
        if (
            type(operation_binding) is not RelevanceQueryOperationBindingContext
            or (query_text_inputs != () and not _valid_query_inputs(query_text_inputs))
            or not callable(operation_authority_guard)
        ):
            raise RuntimeConnectionResolutionError(_CONTEXT_UNAVAILABLE) from None
        if not _authority_guard_succeeds(operation_authority_guard):
            raise RuntimeConnectionResolutionError(_CONTEXT_UNAVAILABLE) from None
        try:
            database = self.open_provider_database(
                operation_binding,
                operation_authority_guard,
            )
        except Exception:
            raise RuntimeConnectionResolutionError(_CONTEXT_UNAVAILABLE) from None
        if (
            type(database) is not SQLiteRelevanceProviderDatabaseController
            or database.mode.value != "read"
            or database._binding.operation_binding.provider_id != operation_binding.provider_id
            or database._binding.operation_binding.provider_plugin_id
            != operation_binding.provider_plugin_id
            or database._binding.operation_binding.provider_runtime_artifact_digest
            != operation_binding.provider_runtime_artifact_digest
            or database._binding.operation_binding.operation_binding_digest
            != operation_binding.request_digest
        ):
            database.interrupt_and_revoke()
            raise RuntimeConnectionResolutionError(_CONTEXT_UNAVAILABLE) from None
        if not _authority_guard_succeeds(operation_authority_guard):
            database.interrupt_and_revoke()
            raise RuntimeConnectionResolutionError(_CONTEXT_UNAVAILABLE) from None
        if _timings is not None:
            with suppress(BaseException):
                database._set_transaction_observer(_timings.observe_database)

        def embed(text_inputs=None):
            inputs = query_text_inputs if text_inputs is None else text_inputs
            if _timings is None:
                return self.embed_query(operation_binding, inputs, operation_authority_guard)
            return _timings.invoke(
                "model_embedding",
                self.embed_query,
                operation_binding,
                inputs,
                operation_authority_guard,
            )

        execution = _seal_relevance_provider_execution_context(
            operation_binding_context=operation_binding,
            provider_database=database,
            vector_space=self.vector_space,
            embed_query=embed,
            operation_authority_guard=operation_authority_guard,
            query_completion=_completion,
        )
        if _completion is not None:
            _completion._opened = True
        return execution


class RelevanceQueryProviderContext:
    """Owner-thread context exposing only exact query binding and connection access."""

    __slots__ = (
        "__active",
        "__binding",
        "__lock",
        "__owner_thread_id",
        "__require_default_connection",
        "__local_execution",
        "__source_access",
    )

    def __init__(
        self,
        *,
        operation_binding_context: RelevanceQueryOperationBindingContext,
        generic_context: ProviderInvocationContext,
        local_execution: _RelevanceProviderExecutionContext | None = None,
        source_access: RelevanceQuerySourceReader | None = None,
        _guard: object,
    ) -> None:
        if (
            _guard is not _PROVIDER_CONTEXT_GUARD
            or type(operation_binding_context) is not RelevanceQueryOperationBindingContext
            or type(generic_context) is not ProviderInvocationContext
            or generic_context.operation_binding_context != operation_binding_context
            or (
                local_execution is not None
                and type(local_execution) is not _RelevanceProviderExecutionContext
            )
        ):
            raise RuntimeConnectionResolutionError(_CONTEXT_UNAVAILABLE) from None
        self.__active = True
        self.__binding = operation_binding_context
        self.__lock = Lock()
        self.__owner_thread_id = get_ident()
        self.__require_default_connection = generic_context.require_default_connection
        self.__local_execution = local_execution
        self.__source_access = source_access

    @property
    def operation_binding_context(self) -> RelevanceQueryOperationBindingContext:
        with self.__lock:
            self.__require_active()
            return self.__binding

    def require_default_connection(self, connection_type_id: str) -> RuntimeConnection:
        with self.__lock:
            self.__require_active()
            expected = self.__binding.connection_type_id
            require_connection = self.__require_default_connection
            if (
                expected is None
                or type(connection_type_id) is not str
                or connection_type_id != expected
                or require_connection is None
            ):
                raise RuntimeConnectionResolutionError("connection unavailable") from None
        connection = require_connection(connection_type_id)
        if (
            type(connection) is not RuntimeConnection
            or connection.connection_type_id != expected
            or connection.declaring_plugin_id != self.__binding.provider_plugin_id
        ):
            raise RuntimeConnectionResolutionError("connection unavailable") from None
        return connection

    @property
    def provider_database(self) -> SQLiteRelevanceProviderDatabaseController:
        with self.__lock:
            self.__require_active()
            execution = self.__local_execution
        if execution is None:
            raise RuntimeConnectionResolutionError(_CONTEXT_UNAVAILABLE) from None
        return execution.provider_database

    @property
    def vector_space(self) -> ModelEmbeddingVectorSpace | ModelMultimodalEmbeddingVectorSpace:
        with self.__lock:
            self.__require_active()
            execution = self.__local_execution
        if execution is None:
            raise RuntimeConnectionResolutionError(_CONTEXT_UNAVAILABLE) from None
        return execution.vector_space

    def embed_query(self) -> Any:
        with self.__lock:
            self.__require_active()
            execution = self.__local_execution
        if execution is None:
            raise RuntimeConnectionResolutionError(_CONTEXT_UNAVAILABLE) from None
        return execution.embed_query()

    def embed_focus_page(self, *, after: str = "", limit: int = 16):
        if type(limit) is not int or not 1 <= limit <= MAX_RELEVANCE_QUERY_TEXT_ITEMS:
            raise ValueError(_CONTEXT_UNAVAILABLE)
        page = self.read_focus_page(after=after, limit=limit, include_text=True)
        with self.__lock:
            self.__require_active()
            execution = self.__local_execution
        if execution is None or not page["items"]:
            raise RuntimeConnectionResolutionError(_CONTEXT_UNAVAILABLE)
        response = execution.embed_query(text_inputs=tuple(item["text"] for item in page["items"]))
        return {
            "items": [{"reference": item["reference"]} for item in page["items"]],
            "embedding_response": response,
            "next_cursor": page["next_cursor"],
        }

    def read_focus_page(self, *, after: str = "", limit: int = 128, include_text: bool = False):
        with self.__lock:
            self.__require_active()
            source = self.__source_access
        if source is None:
            raise RuntimeConnectionResolutionError(_CONTEXT_UNAVAILABLE)
        return source.read_focus_page(after=after, limit=limit, include_text=include_text)

    def read_feedback_page(self, *, after: str = "", limit: int = 256):
        with self.__lock:
            self.__require_active()
            source = self.__source_access
        if source is None:
            raise RuntimeConnectionResolutionError(_CONTEXT_UNAVAILABLE)
        return source.read_feedback_page(after=after, limit=limit)

    def _revoke(self) -> None:
        with self.__lock:
            self.__active = False
            self.__require_default_connection = None
            execution = self.__local_execution
            self.__local_execution = None
            self.__source_access = None
        if execution is not None:
            execution._revoke()

    def __require_active(self) -> None:
        if not self.__active or get_ident() != self.__owner_thread_id:
            raise RuntimeConnectionResolutionError(_CONTEXT_UNAVAILABLE) from None


def _seal_relevance_query_provider_context(
    *,
    operation_binding_context: RelevanceQueryOperationBindingContext,
    generic_context: ProviderInvocationContext,
    local_execution: _RelevanceProviderExecutionContext | None = None,
    source_access: RelevanceQuerySourceReader | None = None,
) -> RelevanceQueryProviderContext:
    return RelevanceQueryProviderContext(
        operation_binding_context=operation_binding_context,
        generic_context=generic_context,
        local_execution=local_execution,
        source_access=source_access,
        _guard=_PROVIDER_CONTEXT_GUARD,
    )


def _seal_relevance_provider_execution_context(
    *,
    operation_binding_context: object,
    provider_database: SQLiteRelevanceProviderDatabaseController,
    vector_space: ModelEmbeddingVectorSpace | ModelMultimodalEmbeddingVectorSpace | None,
    embed_documents: Callable[..., Any] | None = None,
    embed_query: Callable[[], Any] | None = None,
    operation_authority_guard: Callable[[], bool] | None = None,
    query_completion: _RelevanceQueryCompletionEvidence | None = None,
) -> _RelevanceProviderExecutionContext:
    return _RelevanceProviderExecutionContext(
        operation_binding_context=operation_binding_context,
        provider_database=provider_database,
        vector_space=vector_space,
        embed_documents=embed_documents,
        embed_query=embed_query,
        operation_authority_guard=operation_authority_guard,
        query_completion=query_completion,
        _guard=_PROVIDER_CONTEXT_GUARD,
    )


def _seal_relevance_host_projection_worker_context(
    *,
    operation_binding_context: RelevanceHostProjectionWorkerOperationBindingContext,
    provider_database: SQLiteRelevanceProviderDatabaseController,
    vector_space: ModelEmbeddingVectorSpace | ModelMultimodalEmbeddingVectorSpace | None,
    embed_documents: Callable[..., Any] | None,
) -> RelevanceHostProjectionWorkerContext:
    if type(operation_binding_context) is not RelevanceHostProjectionWorkerOperationBindingContext:
        raise RuntimeConnectionResolutionError(_PROJECTION_CONTEXT_UNAVAILABLE) from None
    execution = _seal_relevance_provider_execution_context(
        operation_binding_context=operation_binding_context,
        provider_database=provider_database,
        vector_space=vector_space,
        embed_documents=embed_documents,
        operation_authority_guard=None,
    )
    return RelevanceHostProjectionWorkerContext(execution, _guard=_PROVIDER_CONTEXT_GUARD)


def _valid_document_inputs(value: object) -> bool:
    if type(value) is not tuple or not 1 <= len(value) <= _MAX_DOCUMENT_INPUTS:
        return False
    try:
        return sum(
            len(item.encode("utf-8", errors="strict")) for item in value
        ) <= _MAX_DOCUMENT_BATCH_UTF8_BYTES and all(
            type(item) is str and item and len(item) <= _MAX_DOCUMENT_CHARACTERS for item in value
        )
    except AttributeError, UnicodeError:
        return False


def _valid_query_inputs(value: object) -> bool:
    if type(value) is not tuple or not 1 <= len(value) <= MAX_RELEVANCE_QUERY_TEXT_ITEMS:
        return False
    try:
        encoded_lengths = tuple(len(item.encode("utf-8", errors="strict")) for item in value)
        return (
            all(
                type(item) is str and item and len(item) <= MAX_RELEVANCE_QUERY_TEXT_CHARACTERS
                for item in value
            )
            and sum(encoded_lengths) <= MAX_RELEVANCE_QUERY_TEXT_UTF8_BYTES
        )
    except AttributeError, UnicodeError:
        return False


def _authority_guard_succeeds(callback: Callable[[], bool]) -> bool:
    try:
        return callback() is True
    except BaseException:
        return False


__all__ = (
    "RELEVANCE_HOST_PROJECTION_WORKER_OPERATION_BINDING_SCHEMA_ID",
    "RELEVANCE_QUERY_OPERATION_BINDING_SCHEMA_ID",
    "RelevanceHostProjectionWorkerContext",
    "RelevanceHostProjectionWorkerOperationBindingContext",
    "RelevanceQueryLocalExecutionBinding",
    "RelevanceQueryOperationBindingContext",
    "RelevanceQueryProviderContext",
)
