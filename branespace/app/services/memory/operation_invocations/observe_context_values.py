from __future__ import annotations

import inspect
from collections.abc import Callable
from contextlib import suppress
from dataclasses import (
    dataclass,
    field,
)
from enum import StrEnum
from pathlib import Path
from typing import Any, Protocol

from branespace.app.services.extensions.runtime import MountedPluginRuntime
from branespace.app.services.memory.operation_authority.authority_checks import (
    _MemoryAuthorityRead,
    _MemoryOperationAuthorityInspectionState,
)
from branespace.app.services.memory.operation_contracts.execution_profiles import (
    _resolve_memory_observe_execution_profile,
)
from branespace.app.services.memory.operation_coordination.plans.models import (
    PreparedMemoryObserveParticipant,
)
from branespace.app.services.memory.operation_coordination.plans.preparation import (
    rederive_prepared_memory_observe_participant,
)
from branespace.kernel.domain.governance.commands import (
    LOCAL_CLI_COMMAND_ORIGIN,
    LOCAL_HTTP_COMMAND_ORIGIN,
)
from branespace.kernel.domain.memory.memory_operations import MemoryObserveResponse

__all__: tuple[str, ...] = ()

_OBSERVE_SUCCEEDED_REASON = "Memory observe succeeded."
_OBSERVE_PERSISTENCE_DENIED_REASON = "Memory observe persistence denied."
_OBSERVE_AUTHORITY_DENIED_REASON = "Memory observe authority denied."
_OBSERVE_UNAVAILABLE_REASON = "Memory observe unavailable."
_OBSERVE_REQUEST_INVALID_REASON = "Memory observe request invalid."
_OBSERVE_PROVIDER_FAILED_REASON = "Memory observe provider failed."
_OBSERVE_RESPONSE_INVALID_REASON = "Memory observe response invalid."
_OBSERVE_OUTCOME_UNKNOWN_REASON = "Memory observe outcome is unknown."
_OBSERVE_CONTEXT_UNAVAILABLE_REASON = "Memory observe context unavailable."


_RESULT_REASONS = {
    "succeeded": _OBSERVE_SUCCEEDED_REASON,
    "persistence_denied": _OBSERVE_PERSISTENCE_DENIED_REASON,
    "authority_denied": _OBSERVE_AUTHORITY_DENIED_REASON,
    "unavailable": _OBSERVE_UNAVAILABLE_REASON,
    "request_invalid": _OBSERVE_REQUEST_INVALID_REASON,
    "provider_failed": _OBSERVE_PROVIDER_FAILED_REASON,
    "response_invalid": _OBSERVE_RESPONSE_INVALID_REASON,
    "outcome_unknown": _OBSERVE_OUTCOME_UNKNOWN_REASON,
}
_COMMAND_ORIGINS = (LOCAL_CLI_COMMAND_ORIGIN, LOCAL_HTTP_COMMAND_ORIGIN)
_OUTER_AUTHORITY_DENIED = "authority_denied"


class _CurrentMemoryObserveState(StrEnum):
    READY = "ready"
    DENIED = "denied"
    UNAVAILABLE = "unavailable"


@dataclass(frozen=True, slots=True, repr=False)
class _CurrentMemoryObserveParticipant:
    state: _CurrentMemoryObserveState
    participant: PreparedMemoryObserveParticipant | None = field(default=None, repr=False)

    def __post_init__(self) -> None:
        if (
            type(self.state) is not _CurrentMemoryObserveState
            or (
                self.state is _CurrentMemoryObserveState.READY
                and type(self.participant) is not PreparedMemoryObserveParticipant
            )
            or (self.state is not _CurrentMemoryObserveState.READY and self.participant is not None)
        ):
            raise ValueError(_OBSERVE_UNAVAILABLE_REASON)


@dataclass(frozen=True, slots=True, repr=False)
class _MemoryObserveParticipantInvocationResult:
    invocation_state: str
    invocation_reason: str
    response: MemoryObserveResponse | None = field(default=None, repr=False)

    def __post_init__(self) -> None:
        expected_reason = (
            _RESULT_REASONS.get(self.invocation_state)
            if type(self.invocation_state) is str
            else None
        )
        if (
            expected_reason is None
            or type(self.invocation_reason) is not str
            or self.invocation_reason != expected_reason
            or (
                self.invocation_state == "succeeded"
                and type(self.response) is not MemoryObserveResponse
            )
            or (self.invocation_state != "succeeded" and self.response is not None)
        ):
            raise ValueError(_OBSERVE_UNAVAILABLE_REASON)


@dataclass(frozen=True, slots=True, repr=False)
class _MemoryObserveContextSnapshot:
    failure_state: str | None
    retention_inference_attempt_count: int
    document_embedding_attempt_count: int
    embedding_generation_state: str | None
    document_embedding_succeeded: bool
    generation_confirmed_after_embedding: bool

    def __post_init__(self) -> None:
        if (
            (self.failure_state is not None and self.failure_state not in _RESULT_REASONS)
            or self.failure_state in {"succeeded", "persistence_denied", "request_invalid"}
            or type(self.retention_inference_attempt_count) is not int
            or not 0 <= self.retention_inference_attempt_count <= 2
            or type(self.document_embedding_attempt_count) is not int
            or not 0 <= self.document_embedding_attempt_count <= 2
            or self.embedding_generation_state not in (None, "active", "empty")
            or type(self.document_embedding_succeeded) is not bool
            or type(self.generation_confirmed_after_embedding) is not bool
            or (
                self.embedding_generation_state is None
                and (self.document_embedding_succeeded or self.generation_confirmed_after_embedding)
            )
            or (self.generation_confirmed_after_embedding and not self.document_embedding_succeeded)
        ):
            raise ValueError(_OBSERVE_CONTEXT_UNAVAILABLE_REASON)


class _MemoryObserveContextUnavailable(RuntimeError):
    """Fixed provider-visible denial for an invalid or revoked observe callback."""


class _MemoryObserveContextControllerProtocol(Protocol):
    """Exact internal callback surface consumed by provider-visible values."""

    def _embedding_generation_state(self) -> str: ...

    def _desired_embedding_settings_revision(self) -> str | None: ...

    def _confirm_current_embedding_generation(
        self,
        *,
        generation_pin: object,
        embedding_provider_id: object,
        embedding_model_id: object,
        vector_space_schema_id: object,
        vector_space_digest: object,
    ) -> None: ...

    def _prepare_initial_generation(self, *, generation) -> None: ...

    def _confirm_established_embedding_generation(
        self,
        *,
        generation_pin: str,
        embedding_provider_id: str,
        embedding_model_id: str,
        vector_space_schema_id: str,
        vector_space_digest: str,
        desired_embedding_settings_revision: str,
    ) -> None: ...

    def _with_transaction(
        self,
        *,
        args: tuple[object, ...],
        kwargs: dict[str, object],
    ) -> Any: ...

    def _infer_retention(
        self,
        *,
        args: tuple[object, ...],
        kwargs: dict[str, object],
    ) -> Any: ...

    def _infer_retention_structured(
        self,
        *,
        args: tuple[object, ...],
        kwargs: dict[str, object],
    ) -> Any: ...

    def _embed_documents(
        self,
        *,
        args: tuple[object, ...],
        kwargs: dict[str, object],
    ) -> Any: ...


class _MemoryObserveEmbeddingGeneration:
    """Revocable same-provider confirmation surface for one generation pin."""

    __slots__ = ("__controller",)

    def __init__(self, controller: _MemoryObserveContextControllerProtocol) -> None:
        self.__controller = controller

    @property
    def state(self) -> str:
        return self.__controller._embedding_generation_state()

    @property
    def desired_embedding_settings_revision(self) -> str | None:
        return self.__controller._desired_embedding_settings_revision()

    def confirm_current(
        self,
        *,
        generation_pin: object,
        embedding_provider_id: object,
        embedding_model_id: object,
        vector_space_schema_id: object,
        vector_space_digest: object,
    ) -> None:
        self.__controller._confirm_current_embedding_generation(
            generation_pin=generation_pin,
            embedding_provider_id=embedding_provider_id,
            embedding_model_id=embedding_model_id,
            vector_space_schema_id=vector_space_schema_id,
            vector_space_digest=vector_space_digest,
        )

    def prepare_initial(self, *, generation) -> None:
        """Prepare this validated generation outside the publication callback."""
        self.__controller._prepare_initial_generation(generation=generation)

    def confirm_established(
        self,
        *,
        generation_pin: str,
        embedding_provider_id: str,
        embedding_model_id: str,
        vector_space_schema_id: str,
        vector_space_digest: str,
        desired_embedding_settings_revision: str,
    ) -> None:
        self.__controller._confirm_established_embedding_generation(
            generation_pin=generation_pin,
            embedding_provider_id=embedding_provider_id,
            embedding_model_id=embedding_model_id,
            vector_space_schema_id=vector_space_schema_id,
            vector_space_digest=vector_space_digest,
            desired_embedding_settings_revision=desired_embedding_settings_revision,
        )

    def __repr__(self) -> str:
        return "<Memory observe embedding generation>"


class _MemoryObserveProviderDatabase:
    """Interlocked write transaction surface exposed to one Memory handler."""

    __slots__ = ("__controller",)

    def __init__(self, controller: _MemoryObserveContextControllerProtocol) -> None:
        self.__controller = controller

    def with_transaction(self, *args: object, **kwargs: object) -> Any:
        return self.__controller._with_transaction(args=args, kwargs=kwargs)

    def __repr__(self) -> str:
        return "<Memory observe provider database>"


class _MemoryObserveInferRetention:
    """One-shot retention inference callback with a presealed model target."""

    __slots__ = ("__controller",)

    def __init__(self, controller: _MemoryObserveContextControllerProtocol) -> None:
        self.__controller = controller

    def __call__(self, *args: object, **kwargs: object) -> Any:
        return self.__controller._infer_retention(args=args, kwargs=kwargs)

    def __repr__(self) -> str:
        return "<Memory observe retention inference callback>"


class _MemoryObserveEmbedDocuments:
    """One-shot document embedding callback with a presealed vector space."""

    __slots__ = ("__controller",)

    def __init__(self, controller: _MemoryObserveContextControllerProtocol) -> None:
        self.__controller = controller

    def __call__(self, *args: object, **kwargs: object) -> Any:
        return self.__controller._embed_documents(args=args, kwargs=kwargs)

    def __repr__(self) -> str:
        return "<Memory observe document embedding callback>"


class _MemoryObserveInferRetentionStructured:
    """One-shot structured result callback with a presealed model target."""

    __slots__ = ("__controller",)

    def __init__(self, controller: _MemoryObserveContextControllerProtocol) -> None:
        self.__controller = controller

    def __call__(self, *args: object, **kwargs: object) -> Any:
        return self.__controller._infer_retention_structured(args=args, kwargs=kwargs)

    def __repr__(self) -> str:
        return "<Memory observe structured retention callback>"


class _MemoryObserveSharedProviderContext:
    """Narrow Memory-only context with no generic provider facilities."""

    __slots__ = (
        "__causal_exclusion_id",
        "__embed_documents",
        "__embedding_generation",
        "__memory_scope_id",
        "__observation_id",
        "__operation_binding_digest",
        "__provider_database",
    )

    def __init__(
        self,
        *,
        controller: _MemoryObserveContextControllerProtocol,
        memory_scope_id: str,
        causal_exclusion_id: str,
        observation_id: str,
        operation_binding_digest: str,
    ) -> None:
        self.__memory_scope_id = memory_scope_id
        self.__causal_exclusion_id = causal_exclusion_id
        self.__observation_id = observation_id
        self.__operation_binding_digest = operation_binding_digest
        self.__provider_database = _MemoryObserveProviderDatabase(controller)
        self.__embed_documents = _MemoryObserveEmbedDocuments(controller)
        self.__embedding_generation = _MemoryObserveEmbeddingGeneration(controller)

    @property
    def memory_scope_id(self) -> str:
        return self.__memory_scope_id

    @property
    def causal_exclusion_id(self) -> str:
        return self.__causal_exclusion_id

    @property
    def observation_id(self) -> str:
        return self.__observation_id

    @property
    def operation_binding_digest(self) -> str:
        return self.__operation_binding_digest

    @property
    def provider_database(self) -> _MemoryObserveProviderDatabase:
        return self.__provider_database

    @property
    def embed_documents(self) -> _MemoryObserveEmbedDocuments:
        return self.__embed_documents

    @property
    def embedding_generation(self) -> _MemoryObserveEmbeddingGeneration:
        return self.__embedding_generation

    def __repr__(self) -> str:
        return "<Memory observe provider context>"


class _MemoryObserveProviderContext(_MemoryObserveSharedProviderContext):
    __slots__ = ("__infer_retention",)

    def __init__(self, *, controller: _MemoryObserveContextControllerProtocol, **fields) -> None:
        super().__init__(controller=controller, **fields)
        self.__infer_retention = _MemoryObserveInferRetention(controller)

    @property
    def infer_retention(self) -> _MemoryObserveInferRetention:
        return self.__infer_retention


class _MemoryObserveStructuredProviderContext(_MemoryObserveSharedProviderContext):
    __slots__ = ("__infer_retention_structured",)

    def __init__(self, *, controller: _MemoryObserveContextControllerProtocol, **fields) -> None:
        super().__init__(controller=controller, **fields)
        self.__infer_retention_structured = _MemoryObserveInferRetentionStructured(controller)

    @property
    def infer_retention_structured(self) -> _MemoryObserveInferRetentionStructured:
        return self.__infer_retention_structured


def _inspect_current_participant(
    *,
    app_home: Path,
    plugin_source_roots: tuple[Path, ...],
    mounted_runtime: MountedPluginRuntime,
    participant: PreparedMemoryObserveParticipant,
    input_owner=None,
) -> _CurrentMemoryObserveParticipant:
    try:
        if type(mounted_runtime) is not MountedPluginRuntime:
            raise ValueError
        if input_owner is not None:
            from branespace.app.services.memory.operation_coordination.plans.participant_read import (
                _MemoryParticipantRead,
            )

            if type(input_owner) is not _MemoryParticipantRead:
                raise ValueError
            state = input_owner.inspect(
                participant,
                home=app_home,
                roots=plugin_source_roots,
                runtime=mounted_runtime.loading_result_for_host(
                    app_home=app_home, source_roots=plugin_source_roots
                ),
            )
            if not _resolve_memory_observe_execution_profile(
                participant=participant
            ).persistence_admitted:
                raise ValueError
            if state is None:
                return _CurrentMemoryObserveParticipant(
                    _CurrentMemoryObserveState.READY, participant
                )
            return _CurrentMemoryObserveParticipant(
                _CurrentMemoryObserveState.DENIED
                if state == "authority_denied"
                else _CurrentMemoryObserveState.UNAVAILABLE
            )
        authority = _MemoryAuthorityRead(
            app_home=app_home,
            runtime_snapshot=mounted_runtime.loading_result,
            participant=participant,
        )
        current = rederive_prepared_memory_observe_participant(
            home=app_home,
            plugin_source_roots=plugin_source_roots,
            runtime_snapshot=mounted_runtime.loading_result,
            prepared=participant,
            _read_current_facts=authority.acquire,
        )
        profile = _resolve_memory_observe_execution_profile(participant=current)
        if not profile.persistence_admitted:
            raise ValueError
    except Exception:
        return _CurrentMemoryObserveParticipant(_CurrentMemoryObserveState.UNAVAILABLE)
    if not _same_prepared_observe_participant(current, participant):
        return _CurrentMemoryObserveParticipant(_CurrentMemoryObserveState.DENIED)
    grant_state = authority.inspect(current)
    if grant_state is _MemoryOperationAuthorityInspectionState.DENIED:
        return _CurrentMemoryObserveParticipant(_CurrentMemoryObserveState.DENIED)
    if grant_state is not _MemoryOperationAuthorityInspectionState.READY:
        return _CurrentMemoryObserveParticipant(_CurrentMemoryObserveState.UNAVAILABLE)
    return _CurrentMemoryObserveParticipant(
        _CurrentMemoryObserveState.READY,
        participant=current,
    )


def _same_prepared_observe_participant(
    left: object,
    right: object,
) -> bool:
    if (
        type(left) is not PreparedMemoryObserveParticipant
        or type(right) is not PreparedMemoryObserveParticipant
        or left != right
    ):
        return False
    try:
        left_handler = left.handler
        right_handler = right.handler
        return (
            left_handler.provider_id == right_handler.provider_id
            and left_handler.provider_plugin_id == right_handler.provider_plugin_id
            and left_handler.capability_name == right_handler.capability_name
            and left_handler.accepts_context is right_handler.accepts_context
            and left_handler.handler is right_handler.handler
        )
    except Exception:
        return False


def _inspect_outer_revalidation(
    callback: Callable[[], str | None],
) -> _CurrentMemoryObserveState:
    try:
        state = callback()
    except Exception:
        return _CurrentMemoryObserveState.UNAVAILABLE
    if inspect.isawaitable(state) or inspect.isgenerator(state) or inspect.isasyncgen(state):
        _close_escaped_callable_result(state)
        return _CurrentMemoryObserveState.UNAVAILABLE
    if state is None:
        return _CurrentMemoryObserveState.READY
    if type(state) is str and state == _OUTER_AUTHORITY_DENIED:
        return _CurrentMemoryObserveState.DENIED
    return _CurrentMemoryObserveState.UNAVAILABLE


def _inspect_profile_revalidation(
    callback: Callable[[], str | None],
) -> _CurrentMemoryObserveState:
    """Normalize one host-owned exact profile-currentness checkpoint."""

    return _inspect_outer_revalidation(callback)


def _child_failure_state(state: str) -> str:
    return {
        "authority_denied": "authority_denied",
        "unavailable": "unavailable",
        "request_invalid": "response_invalid",
        "provider_failed": "provider_failed",
        "max_output_tokens": "provider_failed",
        "provider_stopped": "provider_failed",
        "refused": "provider_failed",
        "response_invalid": "response_invalid",
        "outcome_unknown": "outcome_unknown",
    }.get(state, "unavailable")


def _close_escaped_callable_result(result: object) -> None:
    if inspect.isasyncgen(result):
        pending_close = result.aclose()
        try:
            pending_close.send(None)
        except StopIteration:
            pass
        except Exception:
            pass
        finally:
            close = getattr(pending_close, "close", None)
            if callable(close):
                with suppress(Exception):
                    close()
        return
    if inspect.iscoroutine(result) or inspect.isgenerator(result):
        with suppress(Exception):
            result.close()


def _is_valid_opaque_generation_pin(value: object) -> bool:
    if type(value) is not str or not value or value.strip() != value:
        return False
    try:
        return len(value.encode("utf-8")) <= 1_024
    except UnicodeEncodeError:
        return False


def _context_unavailable() -> _MemoryObserveContextUnavailable:
    return _MemoryObserveContextUnavailable(_OBSERVE_CONTEXT_UNAVAILABLE_REASON)
