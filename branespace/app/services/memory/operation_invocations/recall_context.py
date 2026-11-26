from __future__ import annotations

import inspect
from collections.abc import Callable
from contextlib import contextmanager
from dataclasses import (
    dataclass,
    field,
    replace,
)
from enum import StrEnum
from pathlib import Path
from threading import (
    RLock,
    get_ident,
)
from typing import Any

from branespace.app.services.extensions.runtime import (
    MountedPluginRuntime,
    PluginRuntimeOperationScope,
)
from branespace.app.services.memory.operation_authority.authority_checks import (
    _inspect_current_memory_recall_authority,
    _MemoryAuthorityRead,
    _MemoryOperationAuthorityInspectionState,
)
from branespace.app.services.memory.operation_contracts.active_generation_pin_values import (
    _MemoryActiveGenerationPinState,
    _VolatileMemoryActiveGenerationPin,
)
from branespace.app.services.memory.operation_contracts.execution_profiles import (
    _resolve_memory_recall_execution_profile,
)
from branespace.app.services.memory.operation_coordination.plans.models import (
    PreparedMemoryRecallParticipant,
)
from branespace.app.services.memory.operation_coordination.plans.preparation import (
    rederive_prepared_memory_recall_participant,
)
from branespace.app.services.memory.operation_databases.database_facets import (
    _MemoryOperationDatabaseContext,
)
from branespace.app.services.models.embedding.bound_invocations import (
    _invoke_presealed_model_embedding,
    _PresealedModelEmbeddingChild,
)
from branespace.app.services.models.embedding.bound_storage import _EmbeddingParentRead
from branespace.kernel.domain.governance.commands import (
    LOCAL_CLI_COMMAND_ORIGIN,
    LOCAL_HTTP_COMMAND_ORIGIN,
)
from branespace.kernel.domain.memory.memory_operations import MemoryRecallResponse
from branespace.kernel.domain.models.model_embedding import MODEL_EMBED_VECTOR_SPACE_SCHEMA_ID
from branespace.kernel.ports.substrate.secrets import SecretVault

__all__: tuple[str, ...] = ()

_RECALL_SUCCEEDED_REASON = "Memory recall succeeded."
_RECALL_AUTHORITY_DENIED_REASON = "Memory recall authority denied."
_RECALL_UNAVAILABLE_REASON = "Memory recall unavailable."
_RECALL_REQUEST_INVALID_REASON = "Memory recall request invalid."
_RECALL_PROVIDER_FAILED_REASON = "Memory recall provider failed."
_RECALL_RESPONSE_INVALID_REASON = "Memory recall response invalid."
_RECALL_REVEAL_DENIED_REASON = "Memory recall reveal denied."
_RECALL_OUTCOME_UNKNOWN_REASON = "Memory recall outcome is unknown."
_RECALL_CONTEXT_UNAVAILABLE_REASON = "Memory recall context unavailable."


_RESULT_REASONS = {
    "succeeded": _RECALL_SUCCEEDED_REASON,
    "authority_denied": _RECALL_AUTHORITY_DENIED_REASON,
    "unavailable": _RECALL_UNAVAILABLE_REASON,
    "request_invalid": _RECALL_REQUEST_INVALID_REASON,
    "provider_failed": _RECALL_PROVIDER_FAILED_REASON,
    "response_invalid": _RECALL_RESPONSE_INVALID_REASON,
    "reveal_denied": _RECALL_REVEAL_DENIED_REASON,
    "outcome_unknown": _RECALL_OUTCOME_UNKNOWN_REASON,
}
_COMMAND_ORIGINS = (LOCAL_CLI_COMMAND_ORIGIN, LOCAL_HTTP_COMMAND_ORIGIN)
_OUTER_AUTHORITY_DENIED = "authority_denied"


class _CurrentMemoryRecallState(StrEnum):
    READY = "ready"
    DENIED = "denied"
    UNAVAILABLE = "unavailable"


@dataclass(frozen=True, slots=True, repr=False)
class _CurrentMemoryRecallParticipant:
    state: _CurrentMemoryRecallState
    participant: PreparedMemoryRecallParticipant | None = field(default=None, repr=False)

    def __post_init__(self) -> None:
        if (
            type(self.state) is not _CurrentMemoryRecallState
            or (
                self.state is _CurrentMemoryRecallState.READY
                and type(self.participant) is not PreparedMemoryRecallParticipant
            )
            or (self.state is not _CurrentMemoryRecallState.READY and self.participant is not None)
        ):
            raise ValueError(_RECALL_UNAVAILABLE_REASON)


@dataclass(frozen=True, slots=True, repr=False)
class _MemoryRecallParticipantInvocationResult:
    invocation_state: str
    invocation_reason: str
    response: MemoryRecallResponse | None = field(default=None, repr=False)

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
                and type(self.response) is not MemoryRecallResponse
            )
            or (self.invocation_state != "succeeded" and self.response is not None)
        ):
            raise ValueError(_RECALL_UNAVAILABLE_REASON)


@dataclass(frozen=True, slots=True, repr=False)
class _MemoryRecallContextSnapshot:
    failure_state: str | None
    embedding_attempt_count: int
    active_generation_confirmed: bool = True

    def __post_init__(self) -> None:
        if (
            (self.failure_state is not None and self.failure_state not in _RESULT_REASONS)
            or self.failure_state in {"succeeded", "request_invalid", "reveal_denied"}
            or type(self.embedding_attempt_count) is not int
            or self.embedding_attempt_count < 0
            or self.embedding_attempt_count > 2
            or type(self.active_generation_confirmed) is not bool
        ):
            raise ValueError(_RECALL_CONTEXT_UNAVAILABLE_REASON)


class _MemoryRecallContextUnavailable(RuntimeError):
    """Fixed provider-visible denial for an invalid or revoked recall callback."""


class _MemoryRecallProviderDatabase:
    """Interlocked transaction surface exposed to exactly one Memory handler."""

    __slots__ = ("__controller",)

    def __init__(self, controller: _MemoryRecallContextController) -> None:
        self.__controller = controller

    def with_transaction(self, *args: object, **kwargs: object) -> Any:
        return self.__controller._with_transaction(args=args, kwargs=kwargs)

    def __repr__(self) -> str:
        return "<Memory recall provider database>"


class _MemoryRecallEmbedQuery:
    """Zero-semantic-argument query embedding callback."""

    __slots__ = ("__controller",)

    def __init__(self, controller: _MemoryRecallContextController) -> None:
        self.__controller = controller

    def __call__(self, *args: object, **kwargs: object) -> Any:
        return self.__controller._embed_query(args=args, kwargs=kwargs)

    def __repr__(self) -> str:
        return "<Memory recall query embedding callback>"


class _MemoryRecallEmbeddingGeneration:
    """Revocable proof surface for the provider's own active generation row."""

    __slots__ = ("__controller",)

    def __init__(self, controller: _MemoryRecallContextController) -> None:
        self.__controller = controller

    @property
    def state(self) -> str:
        return self.__controller._active_generation_state()

    @property
    def desired_embedding_settings_revision(self) -> None:
        self.__controller._active_generation_state()
        return None

    def confirm_current(
        self,
        *,
        generation_pin: object,
        embedding_provider_id: object,
        embedding_model_id: object,
        vector_space_schema_id: object,
        vector_space_digest: object,
    ) -> None:
        self.__controller._confirm_active_generation(
            generation_pin=generation_pin,
            embedding_provider_id=embedding_provider_id,
            embedding_model_id=embedding_model_id,
            vector_space_schema_id=vector_space_schema_id,
            vector_space_digest=vector_space_digest,
        )

    def __repr__(self) -> str:
        return "<Memory recall embedding-generation proof>"


class _MemoryRecallProviderContext:
    """Narrow Memory-only provider context; no generic provider facilities."""

    __slots__ = (
        "__causal_exclusion_id",
        "__embedding_generation",
        "__embed_query",
        "__memory_scope_id",
        "__provider_database",
    )

    def __init__(
        self,
        *,
        controller: _MemoryRecallContextController,
        memory_scope_id: str,
        causal_exclusion_id: str,
    ) -> None:
        self.__memory_scope_id = memory_scope_id
        self.__causal_exclusion_id = causal_exclusion_id
        self.__provider_database = _MemoryRecallProviderDatabase(controller)
        self.__embed_query = _MemoryRecallEmbedQuery(controller)
        self.__embedding_generation = _MemoryRecallEmbeddingGeneration(controller)

    @property
    def memory_scope_id(self) -> str:
        return self.__memory_scope_id

    @property
    def causal_exclusion_id(self) -> str:
        return self.__causal_exclusion_id

    @property
    def provider_database(self) -> _MemoryRecallProviderDatabase:
        return self.__provider_database

    @property
    def embed_query(self) -> _MemoryRecallEmbedQuery:
        return self.__embed_query

    @property
    def embedding_generation(self) -> _MemoryRecallEmbeddingGeneration:
        return self.__embedding_generation

    def __repr__(self) -> str:
        return "<Memory recall provider context>"


class _MemoryRecallContextController:
    """Owner-thread callback lifetime and database/model exclusion fence."""

    __slots__ = (
        "_active",
        "_active_generation_confirmation_in_transaction",
        "_active_generation_confirmed_since_embedding",
        "_active_generation_confirmation_bound_to_embedding",
        "_active_generation_pin",
        "_app_home",
        "_child",
        "_command_origin",
        "_database_in_flight",
        "_embedding_attempt_count",
        "_embedding_in_flight",
        "_failure_state",
        "_fatal_base_exception",
        "_lock",
        "_mounted_runtime",
        "_outer_revalidation",
        "_owner_thread_id",
        "_input_owner",
        "_embedding_inputs",
        "_participant",
        "_plugin_source_roots",
        "_profile_revalidation",
        "_provider_database",
        "_runtime_scope",
        "_snapshot",
        "_text_inputs",
        "_vault",
    )

    def __init__(
        self,
        *,
        app_home: Path,
        plugin_source_roots: tuple[Path, ...],
        mounted_runtime: MountedPluginRuntime,
        participant: PreparedMemoryRecallParticipant,
        provider_database: _MemoryOperationDatabaseContext,
        child: _PresealedModelEmbeddingChild | None,
        active_generation_pin: _VolatileMemoryActiveGenerationPin | None,
        text_inputs: tuple[str, ...],
        command_origin: str,
        vault: SecretVault | None,
        outer_revalidation: Callable[[], str | None],
        profile_revalidation: Callable[[], str | None] | None = None,
        input_owner=None,
        embedding_inputs=None,
    ) -> None:
        if profile_revalidation is not None and not callable(profile_revalidation):
            raise ValueError(_RECALL_CONTEXT_UNAVAILABLE_REASON)
        self._active = True
        self._active_generation_confirmation_in_transaction = False
        self._active_generation_confirmed_since_embedding = False
        self._active_generation_confirmation_bound_to_embedding = False
        self._active_generation_pin = active_generation_pin
        self._app_home = app_home
        self._child = child
        self._command_origin = command_origin
        self._database_in_flight = False
        self._embedding_attempt_count = 0
        self._embedding_in_flight = False
        self._failure_state: str | None = None
        self._fatal_base_exception: BaseException | None = None
        self._lock = RLock()
        self._mounted_runtime = mounted_runtime
        self._outer_revalidation = outer_revalidation
        self._owner_thread_id = get_ident()
        self._participant = participant
        self._input_owner = input_owner
        self._embedding_inputs = embedding_inputs
        self._plugin_source_roots = plugin_source_roots
        self._profile_revalidation = profile_revalidation
        self._provider_database = provider_database
        runtime_scope = mounted_runtime.open_operation_scope()
        try:
            runtime_scope.ensure_active()
        except BaseException:
            runtime_scope.revoke()
            raise
        self._runtime_scope: PluginRuntimeOperationScope = runtime_scope
        self._snapshot: _MemoryRecallContextSnapshot | None = None
        self._text_inputs = text_inputs
        self._vault = vault

    @property
    def fatal_base_exception(self) -> BaseException | None:
        with self._lock:
            return self._fatal_base_exception

    def freeze(self) -> _MemoryRecallContextSnapshot:
        with self._lock:
            try:
                self._runtime_scope.ensure_active()
            except Exception:
                self._mark_failure_locked("unavailable")
            if self._active_generation_pin is not None and (
                self._embedding_attempt_count != 1
                or not self._active_generation_confirmed_since_embedding
            ):
                self._mark_failure_locked("provider_failed")
            self._active = False
            if self._snapshot is None:
                self._snapshot = _MemoryRecallContextSnapshot(
                    failure_state=self._failure_state,
                    embedding_attempt_count=self._embedding_attempt_count,
                    active_generation_confirmed=(
                        self._active_generation_pin is None
                        or self._active_generation_confirmed_since_embedding
                    ),
                )
            snapshot = self._snapshot
        self._runtime_scope.revoke()
        if type(self._active_generation_pin) is _VolatileMemoryActiveGenerationPin:
            self._active_generation_pin._revoke()
        return snapshot

    def interrupt(self) -> None:
        with self._lock:
            self._active = False
            if self._failure_state is None:
                self._failure_state = "provider_failed"
        self._runtime_scope.revoke()
        if type(self._active_generation_pin) is _VolatileMemoryActiveGenerationPin:
            self._active_generation_pin._revoke()

    def _with_transaction(
        self,
        *,
        args: tuple[object, ...],
        kwargs: dict[str, object],
    ) -> Any:
        with self._lock:
            if not self._active:
                raise _context_unavailable() from None
            if get_ident() != self._owner_thread_id:
                self._mark_failure_locked("provider_failed")
                raise _context_unavailable() from None
            if (
                len(args) != 1
                or kwargs
                or not callable(args[0])
                or inspect.iscoroutinefunction(args[0])
                or inspect.isasyncgenfunction(args[0])
                or self._failure_state is not None
                or self._database_in_flight
                or self._embedding_in_flight
            ):
                self._mark_failure_locked("provider_failed")
                raise _context_unavailable() from None
            work = args[0]
            self._database_in_flight = True
            self._active_generation_confirmation_in_transaction = False

        provider_work_failed = False

        def guarded_work(database: Any) -> Any:
            nonlocal provider_work_failed
            try:
                result = work(database)
            except Exception:
                provider_work_failed = True
                raise
            if inspect.isawaitable(result):
                provider_work_failed = True
                return result
            if inspect.isasyncgen(result):
                provider_work_failed = True
                raise _context_unavailable() from None
            with self._lock:
                if (
                    self._failure_state is not None
                    or not self._active
                    or (
                        self._active_generation_pin is not None
                        and not self._active_generation_confirmation_in_transaction
                    )
                ):
                    provider_work_failed = True
                    raise _context_unavailable() from None
            return result

        try:
            result = self._provider_database.with_transaction(guarded_work)
            with self._lock:
                if self._active_generation_pin is not None:
                    self._active_generation_confirmed_since_embedding = True
            return result
        except Exception:
            state = self._database_failure_state(provider_work_failed=provider_work_failed)
            with self._lock:
                self._mark_failure_locked(state)
            raise _context_unavailable() from None
        except BaseException as exc:
            with self._lock:
                self._record_fatal_locked(exc)
            raise
        finally:
            with self._lock:
                self._database_in_flight = False
                self._active_generation_confirmation_in_transaction = False

    def _active_generation_state(self) -> str:
        with self._lock:
            if (
                not self._active
                or get_ident() != self._owner_thread_id
                or self._failure_state is not None
                or self._active_generation_pin is None
            ):
                self._mark_failure_locked("provider_failed")
                raise _context_unavailable() from None
            return _MemoryActiveGenerationPinState.ACTIVE.value

    def _confirm_active_generation(
        self,
        *,
        generation_pin: object,
        embedding_provider_id: object,
        embedding_model_id: object,
        vector_space_schema_id: object,
        vector_space_digest: object,
    ) -> None:
        with self._lock:
            pin = self._active_generation_pin
            child = self._child
            if (
                not self._active
                or get_ident() != self._owner_thread_id
                or self._failure_state is not None
                or not self._database_in_flight
                or self._embedding_in_flight
                or self._active_generation_confirmation_in_transaction
                or type(pin) is not _VolatileMemoryActiveGenerationPin
                or type(child) is not _PresealedModelEmbeddingChild
            ):
                self._mark_failure_locked("provider_failed")
                raise _context_unavailable() from None
            binding = child.binding
            supplied = (
                generation_pin,
                embedding_provider_id,
                embedding_model_id,
                vector_space_schema_id,
                vector_space_digest,
            )
            if any(type(value) is not str for value in supplied):
                self._mark_failure_locked("provider_failed")
                raise _context_unavailable() from None
            try:
                matches = (
                    pin._matches_for_same_provider_context(generation_pin)
                    and embedding_provider_id == binding.provider_id
                    and embedding_model_id == binding.model_id
                    and vector_space_schema_id == MODEL_EMBED_VECTOR_SPACE_SCHEMA_ID
                    and vector_space_digest == binding.vector_space_digest
                )
            except Exception:
                matches = False
            if not matches:
                self._mark_failure_locked("unavailable")
                raise _context_unavailable() from None
            self._active_generation_confirmation_in_transaction = True

    def _database_failure_state(self, *, provider_work_failed: bool) -> str:
        try:
            self._runtime_scope.ensure_active()
        except Exception:
            return "unavailable"
        if self._profile_revalidation is not None:
            profile_state = _inspect_profile_revalidation(self._profile_revalidation)
            if profile_state is not _CurrentMemoryRecallState.READY:
                return (
                    "authority_denied"
                    if profile_state is _CurrentMemoryRecallState.DENIED
                    else "unavailable"
                )
            with self._lock:
                existing = self._failure_state
            if existing is not None:
                return existing
            return "provider_failed" if provider_work_failed else "unavailable"
        current = _inspect_current_participant(
            app_home=self._app_home,
            plugin_source_roots=self._plugin_source_roots,
            mounted_runtime=self._mounted_runtime,
            participant=self._participant,
            input_owner=self._input_owner,
        )
        if current.state is _CurrentMemoryRecallState.DENIED:
            return "authority_denied"
        if current.state is not _CurrentMemoryRecallState.READY:
            return "unavailable"
        with self._lock:
            existing = self._failure_state
        if existing is not None:
            return existing
        return "provider_failed" if provider_work_failed else "unavailable"

    def _embed_query(
        self,
        *,
        args: tuple[object, ...],
        kwargs: dict[str, object],
    ) -> Any:
        with self._lock:
            if not self._active:
                raise _context_unavailable() from None
            if get_ident() != self._owner_thread_id:
                self._mark_failure_locked("provider_failed")
                raise _context_unavailable() from None
            self._embedding_attempt_count = min(self._embedding_attempt_count + 1, 2)
            if (
                args
                or kwargs
                or self._embedding_attempt_count != 1
                or self._failure_state is not None
                or self._database_in_flight
                or self._embedding_in_flight
                or self._child is None
                or (
                    self._active_generation_pin is not None
                    and not self._active_generation_confirmed_since_embedding
                )
            ):
                self._mark_failure_locked("provider_failed")
                raise _context_unavailable() from None
            self._embedding_in_flight = True
            if self._active_generation_pin is not None:
                self._active_generation_confirmed_since_embedding = False
                self._active_generation_confirmation_bound_to_embedding = True

        try:
            result = _invoke_presealed_model_embedding(
                app_home=self._app_home,
                plugin_source_roots=self._plugin_source_roots,
                child=self._child,
                text_inputs=self._text_inputs,
                command_origin=self._command_origin,
                vault=self._vault,
                pre_provider_revalidation=(
                    _EmbeddingParentRead(
                        self._acquire_embedding_inputs,
                        before_read=lambda: self._revalidate_before_embedding_provider(
                            _defer_final_read=True
                        ),
                    )
                    if self._input_owner is not None
                    else self._revalidate_before_embedding_provider
                ),
                _mounted_runtime=self._mounted_runtime,
                _operation_inputs=(
                    None
                    if self._embedding_inputs is None
                    else replace(self._embedding_inputs, inspect_local=self._embedding_local_state)
                ),
            )
        except BaseException as exc:
            with self._lock:
                self._record_fatal_locked(exc)
            raise
        finally:
            with self._lock:
                self._embedding_in_flight = False
                self._active_generation_confirmation_bound_to_embedding = False

        with self._lock:
            if result.invocation_state != "succeeded":
                self._mark_failure_locked(_embedding_failure_state(result.invocation_state))
                raise _context_unavailable() from None
            if self._failure_state is not None or not self._active:
                raise _context_unavailable() from None
        try:
            self._runtime_scope.ensure_active()
        except Exception:
            with self._lock:
                self._mark_failure_locked("unavailable")
            raise _context_unavailable() from None
        return result.response

    def _embedding_local_state(self):
        try:
            self._runtime_scope.ensure_active()
            with self._lock:
                if (
                    self._active
                    and get_ident() == self._owner_thread_id
                    and self._failure_state is None
                    and not self._database_in_flight
                    and self._embedding_in_flight
                    and (
                        self._active_generation_pin is None
                        or self._active_generation_confirmation_bound_to_embedding
                    )
                ):
                    return None
                self._mark_failure_locked("unavailable")
        except Exception:
            pass
        return "unavailable"

    @contextmanager
    def _acquire_embedding_inputs(self):
        with self._input_owner.acquire() as (session, state):
            try:
                self._runtime_scope.ensure_active()
                with self._lock:
                    valid = (
                        self._active
                        and get_ident() == self._owner_thread_id
                        and self._failure_state is None
                        and not self._database_in_flight
                        and self._embedding_in_flight
                        and (
                            self._active_generation_pin is None
                            or self._active_generation_confirmation_bound_to_embedding
                        )
                    )
                    if not valid:
                        self._mark_failure_locked("unavailable")
            except Exception:
                valid = False
            yield session, state if state is not None else (None if valid else "unavailable")

    def _revalidate_before_embedding_provider(self, *, _defer_final_read=False) -> str | None:
        try:
            self._runtime_scope.ensure_active()
        except Exception:
            with self._lock:
                self._mark_failure_locked("unavailable")
            return "unavailable"
        with self._lock:
            if (
                not self._active
                or get_ident() != self._owner_thread_id
                or self._failure_state is not None
                or self._database_in_flight
                or not self._embedding_in_flight
                or (
                    self._active_generation_pin is not None
                    and not self._active_generation_confirmation_bound_to_embedding
                )
            ):
                self._mark_failure_locked("unavailable")
                return "unavailable"
        if self._profile_revalidation is not None:
            profile_state = _inspect_profile_revalidation(self._profile_revalidation)
            if profile_state is not _CurrentMemoryRecallState.READY:
                return (
                    _OUTER_AUTHORITY_DENIED
                    if profile_state is _CurrentMemoryRecallState.DENIED
                    else "unavailable"
                )
            try:
                self._runtime_scope.ensure_active()
            except Exception:
                with self._lock:
                    self._mark_failure_locked("unavailable")
                return "unavailable"
            with self._lock:
                if (
                    not self._active
                    or get_ident() != self._owner_thread_id
                    or self._failure_state is not None
                    or self._database_in_flight
                    or not self._embedding_in_flight
                    or (
                        self._active_generation_pin is not None
                        and not self._active_generation_confirmation_bound_to_embedding
                    )
                ):
                    self._mark_failure_locked("unavailable")
                    return "unavailable"
            return None
        current = _inspect_current_participant(
            app_home=self._app_home,
            plugin_source_roots=self._plugin_source_roots,
            mounted_runtime=self._mounted_runtime,
            participant=self._participant,
            input_owner=self._input_owner,
        )
        if current.state is not _CurrentMemoryRecallState.READY:
            return (
                _OUTER_AUTHORITY_DENIED
                if current.state is _CurrentMemoryRecallState.DENIED
                else "unavailable"
            )
        outer_state = _inspect_outer_revalidation(self._outer_revalidation)
        if outer_state is not _CurrentMemoryRecallState.READY:
            return (
                _OUTER_AUTHORITY_DENIED
                if outer_state is _CurrentMemoryRecallState.DENIED
                else "unavailable"
            )
        try:
            self._runtime_scope.ensure_active()
        except Exception:
            with self._lock:
                self._mark_failure_locked("unavailable")
            return "unavailable"
        if not _defer_final_read:
            final_grant = _inspect_current_memory_recall_authority(
                app_home=self._app_home,
                participant=current.participant,
                runtime_snapshot=self._mounted_runtime.loading_result,
            )
            if final_grant is not _MemoryOperationAuthorityInspectionState.READY:
                return (
                    _OUTER_AUTHORITY_DENIED
                    if final_grant is _MemoryOperationAuthorityInspectionState.DENIED
                    else "unavailable"
                )
        with self._lock:
            if (
                not self._active
                or get_ident() != self._owner_thread_id
                or self._failure_state is not None
                or self._database_in_flight
                or not self._embedding_in_flight
                or (
                    self._active_generation_pin is not None
                    and not self._active_generation_confirmation_bound_to_embedding
                )
            ):
                self._mark_failure_locked("unavailable")
                return "unavailable"
        return None

    def _mark_failure_locked(self, state: str) -> None:
        if not self._active or state not in _CONTEXT_FAILURE_PRECEDENCE:
            return
        existing = self._failure_state
        if (
            existing is None
            or _CONTEXT_FAILURE_PRECEDENCE[state] > _CONTEXT_FAILURE_PRECEDENCE[existing]
        ):
            self._failure_state = state

    def _record_fatal_locked(self, exc: BaseException) -> None:
        if self._fatal_base_exception is None:
            self._fatal_base_exception = exc
        self._mark_failure_locked("provider_failed")
        self._active = False

    def __repr__(self) -> str:
        return "<Memory recall context controller>"


_CONTEXT_FAILURE_PRECEDENCE = {
    "provider_failed": 1,
    "response_invalid": 2,
    "unavailable": 3,
    "authority_denied": 4,
    "outcome_unknown": 5,
}


def _inspect_current_participant(
    *,
    app_home: Path,
    plugin_source_roots: tuple[Path, ...],
    mounted_runtime: MountedPluginRuntime,
    participant: PreparedMemoryRecallParticipant,
    input_owner=None,
) -> _CurrentMemoryRecallParticipant:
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
            _resolve_memory_recall_execution_profile(participant=participant)
            if state is None:
                return _CurrentMemoryRecallParticipant(_CurrentMemoryRecallState.READY, participant)
            return _CurrentMemoryRecallParticipant(
                _CurrentMemoryRecallState.DENIED
                if state == "authority_denied"
                else _CurrentMemoryRecallState.UNAVAILABLE
            )
        authority = _MemoryAuthorityRead(
            app_home=app_home,
            runtime_snapshot=mounted_runtime.loading_result,
            participant=participant,
        )
        current = rederive_prepared_memory_recall_participant(
            home=app_home,
            plugin_source_roots=plugin_source_roots,
            runtime_snapshot=mounted_runtime.loading_result,
            prepared=participant,
            _read_current_facts=authority.acquire,
        )
        _resolve_memory_recall_execution_profile(participant=current)
    except Exception:
        return _CurrentMemoryRecallParticipant(_CurrentMemoryRecallState.UNAVAILABLE)
    if not _same_prepared_recall_participant(current, participant):
        return _CurrentMemoryRecallParticipant(_CurrentMemoryRecallState.DENIED)
    grant_state = authority.inspect(current)
    if grant_state is _MemoryOperationAuthorityInspectionState.DENIED:
        return _CurrentMemoryRecallParticipant(_CurrentMemoryRecallState.DENIED)
    if grant_state is not _MemoryOperationAuthorityInspectionState.READY:
        return _CurrentMemoryRecallParticipant(_CurrentMemoryRecallState.UNAVAILABLE)
    return _CurrentMemoryRecallParticipant(
        _CurrentMemoryRecallState.READY,
        participant=current,
    )


def _same_prepared_recall_participant(left: object, right: object) -> bool:
    if (
        type(left) is not PreparedMemoryRecallParticipant
        or type(right) is not PreparedMemoryRecallParticipant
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
) -> _CurrentMemoryRecallState:
    try:
        state = callback()
    except Exception:
        return _CurrentMemoryRecallState.UNAVAILABLE
    if inspect.isawaitable(state) or inspect.isgenerator(state):
        _close_escaped_callable_result(state)
        return _CurrentMemoryRecallState.UNAVAILABLE
    if state is None:
        return _CurrentMemoryRecallState.READY
    if type(state) is str and state == _OUTER_AUTHORITY_DENIED:
        return _CurrentMemoryRecallState.DENIED
    return _CurrentMemoryRecallState.UNAVAILABLE


def _inspect_profile_revalidation(
    callback: Callable[[], str | None],
) -> _CurrentMemoryRecallState:
    """Normalize one host-owned exact profile-currentness checkpoint."""

    return _inspect_outer_revalidation(callback)


def _embedding_failure_state(state: str) -> str:
    return {
        "authority_denied": "authority_denied",
        "unavailable": "unavailable",
        "request_invalid": "response_invalid",
        "provider_failed": "provider_failed",
        "response_invalid": "response_invalid",
        "outcome_unknown": "outcome_unknown",
    }.get(state, "unavailable")


def _close_escaped_callable_result(result: object) -> None:
    if not (inspect.isawaitable(result) or inspect.isgenerator(result)):
        return
    close = getattr(result, "close", None)
    if callable(close):
        try:
            close()
        except Exception:
            return


def _context_unavailable() -> _MemoryRecallContextUnavailable:
    return _MemoryRecallContextUnavailable(_RECALL_CONTEXT_UNAVAILABLE_REASON)
