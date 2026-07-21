from __future__ import annotations

import inspect
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
from threading import RLock, get_ident
from typing import Any
from uuid import UUID

from branespace.app.services.memory_operations.active_generation_pin_values import (
    _CertifiedUnpinnedMemoryObserveParticipant,
    _MaterializedMemoryObserveParticipant,
    _MemoryActiveGenerationPinState,
    _VolatileMemoryActiveGenerationPin,
    _VolatileMemorySemanticInvocationClaim,
)
from branespace.app.services.memory_operations.active_generation_pins import (
    _MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
    _MemoryObserveProfileLaneExecutionCustody,
)
from branespace.app.services.memory_operations.authority_checks import (
    _inspect_current_memory_observe_authority,
    _MemoryOperationAuthorityInspectionState,
)
from branespace.app.services.memory_operations.bindings import (
    MemoryDocumentEmbeddingDependency,
    MemoryRetentionInferenceDependency,
)
from branespace.app.services.memory_operations.database_facets import (
    _classify_memory_observe_database_snapshot,
    _MemoryObserveDatabaseEvidenceState,
    _MemoryOperationDatabaseContext,
    _MemoryOperationDatabaseFacetOperation,
    _open_memory_operation_database_facet,
    _prepare_memory_observe_database_facet,
)
from branespace.app.services.memory_operations.execution_profiles import (
    _resolve_memory_observe_execution_profile,
)
from branespace.app.services.memory_operations.invocation_events import (
    _ProvenMemoryOperationIntent,
    _record_memory_observe_persistence_denied_outcome,
    _record_memory_operation_intent,
    _record_memory_operation_outcome,
)
from branespace.app.services.memory_operations.observations import (
    _SealedMemoryObserveEnvelope,
)
from branespace.app.services.memory_operations.plans import (
    PreparedMemoryObserveParticipant,
    rederive_prepared_memory_observe_participant,
)
from branespace.app.services.memory_operations.profile_coordination import (
    _PreparedMemoryObserveProfileCoordination,
)
from branespace.app.services.memory_operations.profile_database_facets import (
    _open_memory_profile_operation_database_facet,
    _prepare_memory_observe_profile_database_facet,
)
from branespace.app.services.model_embedding.bound_invocations import (
    _BoundModelEmbeddingInvocationResult,
    _invoke_presealed_model_embedding,
    _PresealedModelEmbeddingChild,
)
from branespace.app.services.model_inference.bound_invocations import (
    _BoundModelInferenceInvocationResult,
    _invoke_presealed_model_inference,
    _PresealedModelInferenceChild,
)
from branespace.app.services.plugin_runtime import (
    MountedPluginRuntime,
    PluginRuntimeOperationScope,
)
from branespace.bootstrap.home.paths import resolve_home
from branespace.kernel.domain.commands import (
    LOCAL_CLI_COMMAND_ORIGIN,
    LOCAL_HTTP_COMMAND_ORIGIN,
)
from branespace.kernel.domain.memory_operation_invocations import (
    MEMORY_OBSERVE_SUCCEEDED_REASON,
    MEMORY_OPERATION_AUTHORITY_DENIED_REASON,
    MEMORY_OPERATION_PROVIDER_FAILED_REASON,
    MEMORY_OPERATION_PROVIDER_OUTCOME_UNKNOWN_REASON,
    MEMORY_OPERATION_RESPONSE_INVALID_REASON,
    MEMORY_OPERATION_REVALIDATION_UNAVAILABLE_REASON,
)
from branespace.kernel.domain.memory_operations import (
    MemoryObserveResponse,
)
from branespace.kernel.domain.model_embedding import (
    MODEL_EMBED_DOCUMENT_PURPOSE,
    MODEL_EMBED_VECTOR_SPACE_SCHEMA_ID,
)
from branespace.kernel.ports.secrets import SecretVault
from branespace.kernel.ports.transactions import TransactionOutcomeUnknownError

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


class _MemoryObserveEmbeddingGeneration:
    """Revocable same-provider confirmation surface for one generation pin."""

    __slots__ = ("__controller",)

    def __init__(self, controller: _MemoryObserveContextController) -> None:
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

    def __init__(self, controller: _MemoryObserveContextController) -> None:
        self.__controller = controller

    def with_transaction(self, *args: object, **kwargs: object) -> Any:
        return self.__controller._with_transaction(args=args, kwargs=kwargs)

    def __repr__(self) -> str:
        return "<Memory observe provider database>"


class _MemoryObserveInferRetention:
    """One-shot retention inference callback with a presealed model target."""

    __slots__ = ("__controller",)

    def __init__(self, controller: _MemoryObserveContextController) -> None:
        self.__controller = controller

    def __call__(self, *args: object, **kwargs: object) -> Any:
        return self.__controller._infer_retention(args=args, kwargs=kwargs)

    def __repr__(self) -> str:
        return "<Memory observe retention inference callback>"


class _MemoryObserveEmbedDocuments:
    """One-shot document embedding callback with a presealed vector space."""

    __slots__ = ("__controller",)

    def __init__(self, controller: _MemoryObserveContextController) -> None:
        self.__controller = controller

    def __call__(self, *args: object, **kwargs: object) -> Any:
        return self.__controller._embed_documents(args=args, kwargs=kwargs)

    def __repr__(self) -> str:
        return "<Memory observe document embedding callback>"


class _MemoryObserveProviderContext:
    """Narrow Memory-only context with no generic provider facilities."""

    __slots__ = (
        "__causal_exclusion_id",
        "__embed_documents",
        "__embedding_generation",
        "__infer_retention",
        "__memory_scope_id",
        "__observation_id",
        "__operation_binding_digest",
        "__provider_database",
    )

    def __init__(
        self,
        *,
        controller: _MemoryObserveContextController,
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
        self.__infer_retention = _MemoryObserveInferRetention(controller)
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
    def infer_retention(self) -> _MemoryObserveInferRetention:
        return self.__infer_retention

    @property
    def embed_documents(self) -> _MemoryObserveEmbedDocuments:
        return self.__embed_documents

    @property
    def embedding_generation(self) -> _MemoryObserveEmbeddingGeneration:
        return self.__embedding_generation

    def __repr__(self) -> str:
        return "<Memory observe provider context>"


class _MemoryObserveContextController:
    """Owner-thread lifetime and database/model exclusion fence."""

    __slots__ = (
        "_active",
        "_app_home",
        "_command_origin",
        "_database_in_flight",
        "_database_generation_confirmation",
        "_database_generation_establishment",
        "_database_operation",
        "_document_embedding_attempt_count",
        "_document_embedding_child",
        "_document_embedding_in_flight",
        "_document_embedding_succeeded",
        "_embedding_generation_enforced",
        "_embedding_generation_pin_state",
        "_generation_confirmation_available",
        "_generation_confirmed_after_embedding",
        "_failure_state",
        "_fatal_base_exception",
        "_lock",
        "_mounted_runtime",
        "_outer_revalidation",
        "_owner_thread_id",
        "_participant",
        "_plugin_source_roots",
        "_profile_revalidation",
        "_provider_database",
        "_active_generation_pin",
        "_desired_embedding_revision",
        "_retention_inference_attempt_count",
        "_retention_inference_child",
        "_retention_inference_in_flight",
        "_runtime_scope",
        "_snapshot",
        "_vault",
    )

    def __init__(
        self,
        *,
        app_home: Path,
        plugin_source_roots: tuple[Path, ...],
        mounted_runtime: MountedPluginRuntime,
        participant: PreparedMemoryObserveParticipant,
        database_operation: _MemoryOperationDatabaseFacetOperation,
        provider_database: _MemoryOperationDatabaseContext,
        retention_inference_child: _PresealedModelInferenceChild | None,
        document_embedding_child: _PresealedModelEmbeddingChild | None,
        embedding_generation_pin_state: _MemoryActiveGenerationPinState | None,
        active_generation_pin: _VolatileMemoryActiveGenerationPin | None,
        command_origin: str,
        vault: SecretVault | None,
        outer_revalidation: Callable[[], str | None],
        profile_revalidation: Callable[[], str | None] | None = None,
    ) -> None:
        if profile_revalidation is not None and not callable(profile_revalidation):
            raise ValueError(_OBSERVE_CONTEXT_UNAVAILABLE_REASON)
        self._active = True
        self._app_home = app_home
        self._command_origin = command_origin
        self._database_in_flight = False
        self._database_generation_confirmation = False
        self._database_generation_establishment = False
        self._database_operation = database_operation
        self._document_embedding_attempt_count = 0
        self._document_embedding_child = document_embedding_child
        self._document_embedding_in_flight = False
        self._document_embedding_succeeded = False
        self._embedding_generation_enforced = embedding_generation_pin_state is not None
        self._embedding_generation_pin_state = embedding_generation_pin_state
        self._generation_confirmation_available = False
        self._generation_confirmed_after_embedding = False
        self._failure_state: str | None = None
        self._fatal_base_exception: BaseException | None = None
        self._lock = RLock()
        self._mounted_runtime = mounted_runtime
        self._outer_revalidation = outer_revalidation
        self._owner_thread_id = get_ident()
        self._participant = participant
        self._plugin_source_roots = plugin_source_roots
        self._profile_revalidation = profile_revalidation
        self._provider_database = provider_database
        self._active_generation_pin = active_generation_pin
        self._desired_embedding_revision = (
            participant.selection.dependency.desired_embedding_settings_revision
        )
        self._retention_inference_attempt_count = 0
        self._retention_inference_child = retention_inference_child
        self._retention_inference_in_flight = False
        self._validate_embedding_generation_inputs()
        runtime_scope = mounted_runtime.open_operation_scope()
        try:
            runtime_scope.ensure_active()
        except BaseException:
            runtime_scope.revoke()
            raise
        self._runtime_scope: PluginRuntimeOperationScope = runtime_scope
        self._snapshot: _MemoryObserveContextSnapshot | None = None
        self._vault = vault

    @property
    def fatal_base_exception(self) -> BaseException | None:
        with self._lock:
            return self._fatal_base_exception

    def _validate_embedding_generation_inputs(self) -> None:
        state = self._embedding_generation_pin_state
        active_pin = self._active_generation_pin
        revision = self._desired_embedding_revision
        if not self._embedding_generation_enforced:
            if state is not None or active_pin is not None:
                raise ValueError(_OBSERVE_CONTEXT_UNAVAILABLE_REASON)
            return
        if self._document_embedding_child is None or type(state) is not (
            _MemoryActiveGenerationPinState
        ):
            raise ValueError(_OBSERVE_CONTEXT_UNAVAILABLE_REASON)
        if state is _MemoryActiveGenerationPinState.ACTIVE:
            if type(active_pin) is not _VolatileMemoryActiveGenerationPin or revision is not None:
                raise ValueError(_OBSERVE_CONTEXT_UNAVAILABLE_REASON)
            return
        if active_pin is not None or type(revision) is not str:
            raise ValueError(_OBSERVE_CONTEXT_UNAVAILABLE_REASON)

    def _embedding_generation_state(self) -> str:
        with self._lock:
            self._require_embedding_generation_access_locked(database_required=False)
            state = self._embedding_generation_pin_state
            if type(state) is not _MemoryActiveGenerationPinState:
                self._mark_failure_locked("unavailable")
                raise _context_unavailable() from None
            return state.value

    def _desired_embedding_settings_revision(self) -> str | None:
        with self._lock:
            self._require_embedding_generation_access_locked(database_required=False)
            return self._desired_embedding_revision

    def _confirm_current_embedding_generation(
        self,
        *,
        generation_pin: object,
        embedding_provider_id: object,
        embedding_model_id: object,
        vector_space_schema_id: object,
        vector_space_digest: object,
    ) -> None:
        with self._lock:
            self._require_embedding_generation_access_locked(database_required=True)
            state = self._embedding_generation_pin_state
            if (
                state
                not in (
                    _MemoryActiveGenerationPinState.ACTIVE,
                    _MemoryActiveGenerationPinState.EMPTY,
                )
                or self._database_generation_confirmation
                or self._database_generation_establishment
                or (
                    state is _MemoryActiveGenerationPinState.EMPTY
                    and self._document_embedding_succeeded
                )
            ):
                self._mark_failure_locked("provider_failed")
                raise _context_unavailable() from None
            supplied = (
                generation_pin,
                embedding_provider_id,
                embedding_model_id,
                vector_space_schema_id,
                vector_space_digest,
            )
            if state is _MemoryActiveGenerationPinState.EMPTY:
                if all(value is None for value in supplied):
                    self._database_generation_confirmation = True
                    return
                if all(type(value) is str for value in supplied):
                    self._mark_failure_locked("unavailable")
                else:
                    self._mark_failure_locked("provider_failed")
                raise _context_unavailable() from None
            if any(type(value) is not str for value in supplied):
                self._mark_failure_locked("provider_failed")
                raise _context_unavailable() from None
            if not self._embedding_target_matches_locked(
                embedding_provider_id=embedding_provider_id,
                embedding_model_id=embedding_model_id,
                vector_space_schema_id=vector_space_schema_id,
                vector_space_digest=vector_space_digest,
            ):
                self._mark_failure_locked("unavailable")
                raise _context_unavailable() from None
            active_pin = self._active_generation_pin
            try:
                pin_matches = (
                    type(active_pin) is _VolatileMemoryActiveGenerationPin
                    and active_pin._matches_for_same_provider_context(generation_pin)
                )
            except Exception:
                self._mark_failure_locked("unavailable")
                raise _context_unavailable() from None
            if not pin_matches:
                self._mark_failure_locked("unavailable")
                raise _context_unavailable() from None
            self._database_generation_confirmation = True

    def _confirm_established_embedding_generation(
        self,
        *,
        generation_pin: str,
        embedding_provider_id: str,
        embedding_model_id: str,
        vector_space_schema_id: str,
        vector_space_digest: str,
        desired_embedding_settings_revision: str,
    ) -> None:
        with self._lock:
            self._require_embedding_generation_access_locked(database_required=True)
            if (
                self._embedding_generation_pin_state is not _MemoryActiveGenerationPinState.EMPTY
                or not self._document_embedding_succeeded
                or self._database_generation_confirmation
                or self._database_generation_establishment
                or not _is_valid_opaque_generation_pin(generation_pin)
                or type(desired_embedding_settings_revision) is not str
                or desired_embedding_settings_revision != self._desired_embedding_revision
                or not self._embedding_target_matches_locked(
                    embedding_provider_id=embedding_provider_id,
                    embedding_model_id=embedding_model_id,
                    vector_space_schema_id=vector_space_schema_id,
                    vector_space_digest=vector_space_digest,
                )
            ):
                self._mark_failure_locked("provider_failed")
                raise _context_unavailable() from None
            self._database_generation_establishment = True

    def _require_embedding_generation_access_locked(
        self,
        *,
        database_required: bool,
    ) -> None:
        if not self._active:
            raise _context_unavailable() from None
        if (
            get_ident() != self._owner_thread_id
            or self._failure_state is not None
            or not self._embedding_generation_enforced
            or (database_required and not self._database_in_flight)
        ):
            self._mark_failure_locked("provider_failed")
            raise _context_unavailable() from None

    def _embedding_target_matches_locked(
        self,
        *,
        embedding_provider_id: object,
        embedding_model_id: object,
        vector_space_schema_id: object,
        vector_space_digest: object,
    ) -> bool:
        child = self._document_embedding_child
        if child is None:
            return False
        binding = child.binding
        return (
            type(embedding_provider_id) is str
            and embedding_provider_id == binding.provider_id
            and type(embedding_model_id) is str
            and embedding_model_id == binding.model_id
            and type(vector_space_schema_id) is str
            and vector_space_schema_id == MODEL_EMBED_VECTOR_SPACE_SCHEMA_ID
            and type(vector_space_digest) is str
            and vector_space_digest == binding.vector_space_digest
        )

    def freeze(self) -> _MemoryObserveContextSnapshot:
        with self._lock:
            try:
                self._runtime_scope.ensure_active()
            except Exception:
                self._mark_failure_locked("unavailable")
            if (
                self._embedding_generation_enforced
                and self._embedding_generation_pin_state is _MemoryActiveGenerationPinState.ACTIVE
                and self._document_embedding_succeeded
                and not self._generation_confirmed_after_embedding
            ):
                self._mark_failure_locked("provider_failed")
            self._active = False
            if self._snapshot is None:
                self._snapshot = _MemoryObserveContextSnapshot(
                    failure_state=self._failure_state,
                    retention_inference_attempt_count=(self._retention_inference_attempt_count),
                    document_embedding_attempt_count=(self._document_embedding_attempt_count),
                    embedding_generation_state=(
                        self._embedding_generation_pin_state.value
                        if self._embedding_generation_enforced
                        and type(self._embedding_generation_pin_state)
                        is _MemoryActiveGenerationPinState
                        else None
                    ),
                    document_embedding_succeeded=(
                        self._document_embedding_succeeded
                        if self._embedding_generation_enforced
                        else False
                    ),
                    generation_confirmed_after_embedding=(
                        self._generation_confirmed_after_embedding
                        if self._embedding_generation_enforced
                        else False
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
                or self._retention_inference_in_flight
                or self._document_embedding_in_flight
            ):
                self._mark_failure_locked("provider_failed")
                raise _context_unavailable() from None
            work = args[0]
            self._database_in_flight = True
            self._database_generation_confirmation = False
            self._database_generation_establishment = False

        provider_work_failed = False
        transaction_confirmed = False
        transaction_established = False

        def guarded_work(database: Any) -> Any:
            nonlocal provider_work_failed, transaction_confirmed, transaction_established
            try:
                result = work(database)
            except Exception:
                provider_work_failed = True
                raise
            if (
                inspect.isawaitable(result)
                or inspect.isgenerator(result)
                or inspect.isasyncgen(result)
            ):
                provider_work_failed = True
                _close_escaped_callable_result(result)
                raise _context_unavailable() from None
            with self._lock:
                if self._failure_state is not None or not self._active:
                    provider_work_failed = True
                    raise _context_unavailable() from None
                if self._embedding_generation_enforced:
                    if (
                        self._embedding_generation_pin_state
                        is _MemoryActiveGenerationPinState.ACTIVE
                        and not self._database_generation_confirmation
                    ) or (
                        self._embedding_generation_pin_state
                        is _MemoryActiveGenerationPinState.EMPTY
                        and (
                            (
                                self._document_embedding_succeeded
                                and not self._database_generation_establishment
                            )
                            or (
                                not self._document_embedding_succeeded
                                and not self._database_generation_confirmation
                            )
                        )
                    ):
                        provider_work_failed = True
                        self._mark_failure_locked("provider_failed")
                        raise _context_unavailable() from None
                    transaction_confirmed = self._database_generation_confirmation
                    transaction_established = self._database_generation_establishment
            return result

        try:
            gate_state = self._revalidate_before_database_transaction()
            if gate_state is not None:
                with self._lock:
                    self._mark_failure_locked(gate_state)
                raise _context_unavailable() from None
            result = self._provider_database.with_transaction(guarded_work)
            with self._lock:
                if self._embedding_generation_enforced and transaction_confirmed:
                    self._generation_confirmation_available = True
                    if (
                        self._embedding_generation_pin_state
                        is _MemoryActiveGenerationPinState.ACTIVE
                        and self._document_embedding_succeeded
                    ):
                        self._generation_confirmed_after_embedding = True
                elif (
                    self._embedding_generation_enforced
                    and self._embedding_generation_pin_state
                    is _MemoryActiveGenerationPinState.EMPTY
                    and transaction_established
                ):
                    self._generation_confirmed_after_embedding = True
            return result
        except _MemoryObserveContextUnavailable:
            raise
        except Exception:
            try:
                state = self._database_failure_state(provider_work_failed=provider_work_failed)
            except Exception:
                state = "unavailable"
            except BaseException as exc:
                with self._lock:
                    self._record_fatal_locked(exc)
                raise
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
                self._database_generation_confirmation = False
                self._database_generation_establishment = False

    def _infer_retention(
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
            self._retention_inference_attempt_count = min(
                self._retention_inference_attempt_count + 1,
                2,
            )
            if (
                args
                or set(kwargs) not in ({"text_inputs"}, {"text_inputs", "max_output_tokens"})
                or self._retention_inference_attempt_count != 1
                or self._failure_state is not None
                or self._database_in_flight
                or self._retention_inference_in_flight
                or self._document_embedding_in_flight
                or self._retention_inference_child is None
            ):
                self._mark_failure_locked("provider_failed")
                raise _context_unavailable() from None
            text_inputs = kwargs["text_inputs"]
            max_output_tokens = kwargs.get("max_output_tokens")
            if self._embedding_generation_enforced:
                self._generation_confirmation_available = False
            self._retention_inference_in_flight = True

        try:
            result = _invoke_presealed_model_inference(
                app_home=self._app_home,
                plugin_source_roots=self._plugin_source_roots,
                child=self._retention_inference_child,
                text_inputs=text_inputs,
                max_output_tokens=max_output_tokens,
                command_origin=self._command_origin,
                vault=self._vault,
                pre_provider_revalidation=self._revalidate_before_retention_provider,
            )
        except BaseException as exc:
            with self._lock:
                self._record_fatal_locked(exc)
            raise
        finally:
            with self._lock:
                self._retention_inference_in_flight = False

        return self._require_successful_child_result(
            result,
            expected_type=_BoundModelInferenceInvocationResult,
        )

    def _embed_documents(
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
            self._document_embedding_attempt_count = min(
                self._document_embedding_attempt_count + 1,
                2,
            )
            if (
                args
                or set(kwargs) != {"text_inputs"}
                or self._document_embedding_attempt_count != 1
                or self._failure_state is not None
                or self._database_in_flight
                or self._retention_inference_in_flight
                or self._document_embedding_in_flight
                or self._document_embedding_child is None
                or (
                    self._embedding_generation_enforced
                    and not self._generation_confirmation_available
                )
            ):
                self._mark_failure_locked("provider_failed")
                raise _context_unavailable() from None
            text_inputs = kwargs["text_inputs"]
            if self._embedding_generation_enforced:
                self._generation_confirmation_available = False
            self._document_embedding_in_flight = True

        try:
            result = _invoke_presealed_model_embedding(
                app_home=self._app_home,
                plugin_source_roots=self._plugin_source_roots,
                child=self._document_embedding_child,
                text_inputs=text_inputs,
                command_origin=self._command_origin,
                vault=self._vault,
                pre_provider_revalidation=self._revalidate_before_embedding_provider,
            )
        except BaseException as exc:
            with self._lock:
                self._record_fatal_locked(exc)
            raise
        finally:
            with self._lock:
                self._document_embedding_in_flight = False

        response = self._require_successful_child_result(
            result,
            expected_type=_BoundModelEmbeddingInvocationResult,
        )
        with self._lock:
            if self._failure_state is not None or not self._active:
                raise _context_unavailable() from None
            if self._embedding_generation_enforced:
                self._document_embedding_succeeded = True
                self._generation_confirmed_after_embedding = False
        return response

    def _require_successful_child_result(
        self,
        result: Any,
        *,
        expected_type: type[_BoundModelInferenceInvocationResult]
        | type[_BoundModelEmbeddingInvocationResult],
    ) -> Any:
        with self._lock:
            try:
                if type(result) is not expected_type:
                    raise ValueError
                result.__post_init__()
                state = result.invocation_state
                response = result.response
            except Exception:
                self._mark_failure_locked("unavailable")
                raise _context_unavailable() from None
            if state != "succeeded" or response is None:
                self._mark_failure_locked(
                    _child_failure_state(state if type(state) is str else "unavailable")
                )
                raise _context_unavailable() from None
            if self._failure_state is not None or not self._active:
                raise _context_unavailable() from None
        try:
            self._runtime_scope.ensure_active()
        except Exception:
            with self._lock:
                self._mark_failure_locked("unavailable")
            raise _context_unavailable() from None
        return response

    def _revalidate_before_database_transaction(self) -> str | None:
        return self._revalidate_current_operation(expected_activity="database")

    def _revalidate_before_retention_provider(self) -> str | None:
        return self._revalidate_current_operation(expected_activity="retention_inference")

    def _revalidate_before_embedding_provider(self) -> str | None:
        return self._revalidate_current_operation(expected_activity="document_embedding")

    def _revalidate_current_operation(self, *, expected_activity: str) -> str | None:
        try:
            self._runtime_scope.ensure_active()
        except Exception:
            with self._lock:
                self._mark_failure_locked("unavailable")
            return "unavailable"
        with self._lock:
            activity_matches = {
                "database": (
                    self._database_in_flight
                    and not self._retention_inference_in_flight
                    and not self._document_embedding_in_flight
                ),
                "retention_inference": (
                    not self._database_in_flight
                    and self._retention_inference_in_flight
                    and not self._document_embedding_in_flight
                ),
                "document_embedding": (
                    not self._database_in_flight
                    and not self._retention_inference_in_flight
                    and self._document_embedding_in_flight
                ),
            }.get(expected_activity, False)
            if (
                not self._active
                or get_ident() != self._owner_thread_id
                or self._failure_state is not None
                or not activity_matches
            ):
                self._mark_failure_locked("unavailable")
                return "unavailable"

        if self._profile_revalidation is not None:
            profile_state = _inspect_profile_revalidation(self._profile_revalidation)
            if profile_state is not _CurrentMemoryObserveState.READY:
                return (
                    _OUTER_AUTHORITY_DENIED
                    if profile_state is _CurrentMemoryObserveState.DENIED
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
                ):
                    self._mark_failure_locked("unavailable")
                    return "unavailable"
            return None

        current = _inspect_current_participant(
            app_home=self._app_home,
            plugin_source_roots=self._plugin_source_roots,
            mounted_runtime=self._mounted_runtime,
            participant=self._participant,
        )
        if current.state is not _CurrentMemoryObserveState.READY:
            return (
                _OUTER_AUTHORITY_DENIED
                if current.state is _CurrentMemoryObserveState.DENIED
                else "unavailable"
            )
        try:
            operation_participant = self._database_operation.participant
        except Exception:
            return "unavailable"
        if not _same_prepared_observe_participant(
            operation_participant,
            current.participant,
        ):
            return _OUTER_AUTHORITY_DENIED

        outer_state = _inspect_outer_revalidation(self._outer_revalidation)
        if outer_state is not _CurrentMemoryObserveState.READY:
            return (
                _OUTER_AUTHORITY_DENIED
                if outer_state is _CurrentMemoryObserveState.DENIED
                else "unavailable"
            )
        current = _inspect_current_participant(
            app_home=self._app_home,
            plugin_source_roots=self._plugin_source_roots,
            mounted_runtime=self._mounted_runtime,
            participant=self._participant,
        )
        if current.state is not _CurrentMemoryObserveState.READY:
            return (
                _OUTER_AUTHORITY_DENIED
                if current.state is _CurrentMemoryObserveState.DENIED
                else "unavailable"
            )
        try:
            operation_participant = self._database_operation.participant
        except Exception:
            return "unavailable"
        if not _same_prepared_observe_participant(
            operation_participant,
            current.participant,
        ):
            return _OUTER_AUTHORITY_DENIED
        try:
            self._runtime_scope.ensure_active()
        except Exception:
            with self._lock:
                self._mark_failure_locked("unavailable")
            return "unavailable"
        final_grant = _inspect_current_memory_observe_authority(
            app_home=self._app_home,
            participant=current.participant,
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
            ):
                self._mark_failure_locked("unavailable")
                return "unavailable"
        return None

    def _database_failure_state(self, *, provider_work_failed: bool) -> str:
        with self._lock:
            existing = self._failure_state
        if existing is not None:
            return existing
        try:
            self._runtime_scope.ensure_active()
        except Exception:
            return "unavailable"
        if self._profile_revalidation is not None:
            profile_state = _inspect_profile_revalidation(self._profile_revalidation)
            if profile_state is _CurrentMemoryObserveState.DENIED:
                return "authority_denied"
            if profile_state is not _CurrentMemoryObserveState.READY:
                return "unavailable"
            return "provider_failed" if provider_work_failed else "unavailable"
        current = _inspect_current_participant(
            app_home=self._app_home,
            plugin_source_roots=self._plugin_source_roots,
            mounted_runtime=self._mounted_runtime,
            participant=self._participant,
        )
        if current.state is _CurrentMemoryObserveState.DENIED:
            return "authority_denied"
        if current.state is not _CurrentMemoryObserveState.READY:
            return "unavailable"
        outer_state = _inspect_outer_revalidation(self._outer_revalidation)
        if outer_state is _CurrentMemoryObserveState.DENIED:
            return "authority_denied"
        if outer_state is not _CurrentMemoryObserveState.READY:
            return "unavailable"
        current = _inspect_current_participant(
            app_home=self._app_home,
            plugin_source_roots=self._plugin_source_roots,
            mounted_runtime=self._mounted_runtime,
            participant=self._participant,
        )
        if current.state is _CurrentMemoryObserveState.DENIED:
            return "authority_denied"
        if current.state is not _CurrentMemoryObserveState.READY:
            return "unavailable"
        final_grant = _inspect_current_memory_observe_authority(
            app_home=self._app_home,
            participant=current.participant,
        )
        if final_grant is _MemoryOperationAuthorityInspectionState.DENIED:
            return "authority_denied"
        if final_grant is not _MemoryOperationAuthorityInspectionState.READY:
            return "unavailable"
        return "provider_failed" if provider_work_failed else "unavailable"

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
        return "<Memory observe context controller>"


_CONTEXT_FAILURE_PRECEDENCE = {
    "provider_failed": 1,
    "response_invalid": 2,
    "unavailable": 3,
    "authority_denied": 4,
    "outcome_unknown": 5,
}


def _invoke_memory_observe_participant(
    *,
    app_home: Path,
    plugin_source_roots: tuple[Path, ...],
    mounted_runtime: MountedPluginRuntime,
    participant: _MaterializedMemoryObserveParticipant | _CertifiedUnpinnedMemoryObserveParticipant,
    envelope: _SealedMemoryObserveEnvelope,
    operation_id: str,
    command_origin: str,
    vault: SecretVault | None,
    revalidate_outer_flow: Callable[[], str | None],
) -> _MemoryObserveParticipantInvocationResult:
    """Run one exact observe lane without exposing routing or private storage."""

    materialized = (
        participant if type(participant) is _MaterializedMemoryObserveParticipant else None
    )
    certified_unpinned = (
        participant if type(participant) is _CertifiedUnpinnedMemoryObserveParticipant else None
    )
    exact_participant: PreparedMemoryObserveParticipant | None = None
    try:
        if certified_unpinned is not None:
            certified_unpinned.__post_init__()
            if certified_unpinned.operation_nonce != operation_id:
                return _result("unavailable")
            certified_unpinned._claim._claim_for_semantic_invocation()
            exact_participant = certified_unpinned.participant
        elif materialized is not None:
            materialized.__post_init__()
            if materialized.operation_nonce != operation_id:
                return _result("unavailable")
            materialized._claim._claim_for_semantic_invocation()
            exact_participant = materialized.participant
        else:
            return _result("unavailable")
        return _run_memory_observe_participant(
            app_home=app_home,
            plugin_source_roots=plugin_source_roots,
            mounted_runtime=mounted_runtime,
            participant=exact_participant,
            materialized=materialized,
            envelope=envelope,
            operation_id=operation_id,
            command_origin=command_origin,
            vault=vault,
            revalidate_outer_flow=revalidate_outer_flow,
        )
    except Exception:
        return _result("unavailable")
    finally:
        _revoke_admitted_observe_no_raise(
            materialized if materialized is not None else certified_unpinned
        )


def _invoke_memory_observe_profile_participant(
    *,
    app_home: Path,
    plugin_source_roots: tuple[Path, ...],
    mounted_runtime: MountedPluginRuntime,
    prepared_owner: _PreparedMemoryObserveProfileCoordination,
    lane_custody: _MemoryObserveProfileLaneExecutionCustody,
    participant: PreparedMemoryObserveParticipant,
    operation_id: str,
    envelope: _SealedMemoryObserveEnvelope,
    command_origin: str,
    vault: SecretVault | None,
    revalidate_outer_flow: Callable[[], str | None],
) -> _MemoryObserveParticipantInvocationResult:
    """Consume one exact profile Observe lane through its capsule custody."""

    invocation_taken = False
    result = _result("unavailable")
    try:
        if (
            type(prepared_owner) is not _PreparedMemoryObserveProfileCoordination
            or type(lane_custody) is not _MemoryObserveProfileLaneExecutionCustody
            or type(participant) is not PreparedMemoryObserveParticipant
        ):
            raise ValueError
        resolved_home, source_roots = _validate_structural_inputs(
            app_home=app_home,
            plugin_source_roots=plugin_source_roots,
            mounted_runtime=mounted_runtime,
            participant=participant,
            envelope=envelope,
            operation_id=operation_id,
            command_origin=command_origin,
            revalidate_outer_flow=revalidate_outer_flow,
        )
        execution_profile = _resolve_memory_observe_execution_profile(
            participant=participant,
        )

        if not execution_profile.persistence_admitted:
            lane_custody._take_persistence_denied_outcome_for_profile_fanout(
                _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                prepared_owner=prepared_owner,
                participant=participant,
                operation_nonce=operation_id,
            )
            invocation_taken = True
            lane_custody._revalidate_claimed_persistence_denied_host(
                _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                prepared_owner=prepared_owner,
                app_home=resolved_home,
                plugin_source_roots=source_roots,
                mounted_runtime=mounted_runtime,
            )
            try:
                _record_memory_observe_persistence_denied_outcome(
                    app_home=resolved_home,
                    operation_id=operation_id,
                    parent_operation_id=envelope.causal_exclusion_id,
                    participant=participant,
                )
            except TransactionOutcomeUnknownError:
                result = _result("outcome_unknown")
            except Exception:
                result = _result("unavailable")
            else:
                result = _result("persistence_denied")
        else:
            admitted_lane = lane_custody._take_semantic_effect_for_profile_fanout(
                _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                prepared_owner=prepared_owner,
                participant=participant,
                operation_nonce=operation_id,
            )
            invocation_taken = True
            if (
                type(admitted_lane)
                not in (
                    _MaterializedMemoryObserveParticipant,
                    _CertifiedUnpinnedMemoryObserveParticipant,
                )
                or admitted_lane.participant is not participant
                or admitted_lane.operation_nonce != operation_id
            ):
                raise ValueError

            def profile_revalidation() -> str | None:
                return _revalidate_memory_observe_profile_lane(
                    app_home=app_home,
                    plugin_source_roots=plugin_source_roots,
                    mounted_runtime=mounted_runtime,
                    prepared_owner=prepared_owner,
                    lane_custody=lane_custody,
                    participant=participant,
                    revalidate_outer_flow=revalidate_outer_flow,
                )

            result = _run_memory_observe_profile_participant(
                app_home=app_home,
                plugin_source_roots=plugin_source_roots,
                mounted_runtime=mounted_runtime,
                prepared_owner=prepared_owner,
                lane_custody=lane_custody,
                admitted_lane=admitted_lane,
                participant=participant,
                envelope=envelope,
                operation_id=operation_id,
                command_origin=command_origin,
                vault=vault,
                revalidate_outer_flow=revalidate_outer_flow,
                profile_revalidation=profile_revalidation,
            )
    except Exception:
        result = _result("unavailable")
    except BaseException:
        if invocation_taken:
            with suppress(BaseException):
                lane_custody._release_after_invocation(
                    _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                    prepared_owner=prepared_owner,
                )
        raise

    if invocation_taken:
        try:
            lane_custody._release_after_invocation(
                _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
                prepared_owner=prepared_owner,
            )
        except Exception:
            if result.invocation_state == "outcome_unknown":
                return result
            return _result("unavailable")
    return result


def _run_memory_observe_profile_participant(
    *,
    app_home: Path,
    plugin_source_roots: tuple[Path, ...],
    mounted_runtime: MountedPluginRuntime,
    prepared_owner: _PreparedMemoryObserveProfileCoordination,
    lane_custody: _MemoryObserveProfileLaneExecutionCustody,
    admitted_lane: _MaterializedMemoryObserveParticipant
    | _CertifiedUnpinnedMemoryObserveParticipant,
    participant: PreparedMemoryObserveParticipant,
    envelope: _SealedMemoryObserveEnvelope,
    operation_id: str,
    command_origin: str,
    vault: SecretVault | None,
    revalidate_outer_flow: Callable[[], str | None],
    profile_revalidation: Callable[[], str | None],
) -> _MemoryObserveParticipantInvocationResult:
    """Run one claimed profile Observe effect without generic rederivation."""

    try:
        resolved_home, source_roots = _validate_structural_inputs(
            app_home=app_home,
            plugin_source_roots=plugin_source_roots,
            mounted_runtime=mounted_runtime,
            participant=participant,
            envelope=envelope,
            operation_id=operation_id,
            command_origin=command_origin,
            revalidate_outer_flow=revalidate_outer_flow,
        )
        if (
            type(prepared_owner) is not _PreparedMemoryObserveProfileCoordination
            or type(lane_custody) is not _MemoryObserveProfileLaneExecutionCustody
            or type(admitted_lane)
            not in (
                _MaterializedMemoryObserveParticipant,
                _CertifiedUnpinnedMemoryObserveParticipant,
            )
            or admitted_lane.participant is not participant
            or admitted_lane.operation_nonce != operation_id
            or not callable(profile_revalidation)
            or not _resolve_memory_observe_execution_profile(
                participant=participant
            ).persistence_admitted
        ):
            raise ValueError
    except Exception:
        return _result("unavailable")

    initial_state = _inspect_profile_revalidation(profile_revalidation)
    if initial_state is not _CurrentMemoryObserveState.READY:
        return _result(
            "authority_denied"
            if initial_state is _CurrentMemoryObserveState.DENIED
            else "unavailable"
        )

    materialized = (
        admitted_lane if type(admitted_lane) is _MaterializedMemoryObserveParticipant else None
    )
    try:
        prepared_database = _prepare_memory_observe_profile_database_facet(
            prepared_owner=prepared_owner,
            lane_custody=lane_custody,
            admitted_lane=admitted_lane,
        )
        retention_inference_child = _retention_inference_child(participant)
        document_embedding_child = _document_embedding_child(participant)
    except Exception:
        return _result("unavailable")

    try:
        intent = _record_memory_operation_intent(
            app_home=resolved_home,
            operation_id=operation_id,
            parent_operation_id=envelope.causal_exclusion_id,
            participant=participant,
        )
    except TransactionOutcomeUnknownError:
        return _result("outcome_unknown")
    except Exception:
        return _result("unavailable")

    try:
        operation = _open_memory_profile_operation_database_facet(prepared_database)
        operation.__enter__()
    except Exception:
        return _record_terminal_result(
            intent=intent,
            state=_profile_revalidation_result_state(profile_revalidation) or "unavailable",
        )
    except BaseException:
        raise

    controller: _MemoryObserveContextController | None = None
    handler_entered = False
    try:
        gate_state = _profile_revalidation_result_state(profile_revalidation)
        if gate_state is not None:
            _freeze_database_after_gate(operation)
            return _record_terminal_result(intent=intent, state=gate_state)

        controller = _MemoryObserveContextController(
            app_home=resolved_home,
            plugin_source_roots=source_roots,
            mounted_runtime=mounted_runtime,
            participant=participant,
            database_operation=operation,
            provider_database=operation.provider_context,
            retention_inference_child=retention_inference_child,
            document_embedding_child=document_embedding_child,
            embedding_generation_pin_state=(
                materialized.pin_state if materialized is not None else None
            ),
            active_generation_pin=(materialized._active_pin if materialized is not None else None),
            command_origin=command_origin,
            vault=vault,
            outer_revalidation=revalidate_outer_flow,
            profile_revalidation=profile_revalidation,
        )
        provider_context = _MemoryObserveProviderContext(
            controller=controller,
            memory_scope_id=participant.selection.memory_scope.memory_scope_id,
            causal_exclusion_id=envelope.causal_exclusion_id,
            observation_id=envelope.observation_id,
            operation_binding_digest=participant.binding.digest,
        )
        handler_failed = False
        handler_entered = True
        try:
            raw_response = participant.handler.handler(envelope.request, provider_context)
        except Exception:
            handler_failed = True
            raw_response = None
        except BaseException:
            _interrupt_no_raise(controller, operation)
            raise

        fatal = controller.fatal_base_exception
        if fatal is not None:
            _interrupt_no_raise(controller, operation)
            raise fatal

        try:
            context_snapshot = controller.freeze()
        except Exception:
            context_snapshot = _MemoryObserveContextSnapshot(
                failure_state="provider_failed",
                retention_inference_attempt_count=0,
                document_embedding_attempt_count=0,
                embedding_generation_state=(
                    materialized.pin_state.value if materialized is not None else None
                ),
                document_embedding_succeeded=False,
                generation_confirmed_after_embedding=False,
            )
            with suppress(BaseException):
                controller.interrupt()
        except BaseException:
            _interrupt_no_raise(controller, operation)
            raise

        try:
            database_snapshot = operation.freeze_and_revoke()
        except Exception:
            _interrupt_no_raise(controller, operation)
            _close_escaped_callable_result(raw_response)
            return _record_terminal_result(intent=intent, state="outcome_unknown")
        except BaseException:
            _interrupt_no_raise(controller, operation)
            raise

        database_evidence = _classify_memory_observe_database_snapshot(database_snapshot)
        state = _provider_attempt_state(
            handler_failed=handler_failed,
            raw_response=raw_response,
            context_snapshot=context_snapshot,
            database_state=database_evidence.state,
        )
        if state is not None:
            _close_escaped_callable_result(raw_response)
            return _record_terminal_result(intent=intent, state=state)

        try:
            response = _validated_response(raw_response)
        except Exception:
            return _record_terminal_result(
                intent=intent,
                state=(
                    "outcome_unknown"
                    if database_evidence.state is _MemoryObserveDatabaseEvidenceState.READY
                    else "response_invalid"
                ),
            )
        generation_state = _embedding_generation_completion_state(
            response=response,
            context_snapshot=context_snapshot,
            database_state=database_evidence.state,
        )
        if generation_state is not None:
            return _record_terminal_result(intent=intent, state=generation_state)
        if database_evidence.state is not _MemoryObserveDatabaseEvidenceState.READY:
            return _record_terminal_result(intent=intent, state="response_invalid")
        return _record_terminal_result(intent=intent, state="succeeded", response=response)
    except Exception:
        _interrupt_no_raise(controller, operation)
        return _record_terminal_result(
            intent=intent,
            state="outcome_unknown" if handler_entered else "unavailable",
        )
    except BaseException:
        _interrupt_no_raise(controller, operation)
        raise


def _run_memory_observe_participant(
    *,
    app_home: Path,
    plugin_source_roots: tuple[Path, ...],
    mounted_runtime: MountedPluginRuntime,
    participant: PreparedMemoryObserveParticipant,
    materialized: _MaterializedMemoryObserveParticipant | None,
    envelope: _SealedMemoryObserveEnvelope,
    operation_id: str,
    command_origin: str,
    vault: SecretVault | None,
    revalidate_outer_flow: Callable[[], str | None],
) -> _MemoryObserveParticipantInvocationResult:
    """Execute one claimed materialized lane or the retained legacy proof lane."""

    try:
        resolved_home, source_roots = _validate_structural_inputs(
            app_home=app_home,
            plugin_source_roots=plugin_source_roots,
            mounted_runtime=mounted_runtime,
            participant=participant,
            envelope=envelope,
            operation_id=operation_id,
            command_origin=command_origin,
            revalidate_outer_flow=revalidate_outer_flow,
        )
        execution_profile = _resolve_memory_observe_execution_profile(
            participant=participant,
        )
    except Exception:
        return _result("unavailable")

    if not execution_profile.persistence_admitted:
        try:
            _record_memory_observe_persistence_denied_outcome(
                app_home=resolved_home,
                operation_id=operation_id,
                parent_operation_id=envelope.causal_exclusion_id,
                participant=participant,
            )
        except TransactionOutcomeUnknownError:
            return _result("outcome_unknown")
        except Exception:
            return _result("unavailable")
        return _result("persistence_denied")

    current = _inspect_current_participant(
        app_home=resolved_home,
        plugin_source_roots=source_roots,
        mounted_runtime=mounted_runtime,
        participant=participant,
    )
    if current.state is not _CurrentMemoryObserveState.READY:
        return _result(
            "authority_denied"
            if current.state is _CurrentMemoryObserveState.DENIED
            else "unavailable"
        )
    current_participant = current.participant
    if type(current_participant) is not PreparedMemoryObserveParticipant:
        return _result("unavailable")

    outer_state = _inspect_outer_revalidation(revalidate_outer_flow)
    if outer_state is not _CurrentMemoryObserveState.READY:
        return _result(
            "authority_denied"
            if outer_state is _CurrentMemoryObserveState.DENIED
            else "unavailable"
        )

    try:
        prepared_database = _prepare_memory_observe_database_facet(
            home=resolved_home,
            plugin_source_roots=source_roots,
            mounted_runtime=mounted_runtime,
            participant=current_participant,
        )
        _resolve_memory_observe_execution_profile(participant=current_participant)
    except Exception:
        return _result("unavailable")

    request = envelope.request
    try:
        retention_inference_child = _retention_inference_child(current_participant)
        document_embedding_child = _document_embedding_child(current_participant)
    except Exception:
        return _result("unavailable")

    try:
        intent = _record_memory_operation_intent(
            app_home=resolved_home,
            operation_id=operation_id,
            parent_operation_id=envelope.causal_exclusion_id,
            participant=current_participant,
        )
    except TransactionOutcomeUnknownError:
        return _result("outcome_unknown")
    except Exception:
        return _result("unavailable")

    try:
        operation = _open_memory_operation_database_facet(prepared_database)
        operation.__enter__()
    except Exception:
        state = _post_intent_current_failure_state(
            app_home=resolved_home,
            plugin_source_roots=source_roots,
            mounted_runtime=mounted_runtime,
            participant=current_participant,
        )
        return _record_terminal_result(intent=intent, state=state)
    except BaseException:
        raise

    controller: _MemoryObserveContextController | None = None
    handler_entered = False
    try:
        provider_participant = operation.participant
        gate_state = _pre_handler_gate(
            app_home=resolved_home,
            plugin_source_roots=source_roots,
            mounted_runtime=mounted_runtime,
            participant=current_participant,
            operation_participant=provider_participant,
            revalidate_outer_flow=revalidate_outer_flow,
        )
        if gate_state is not None:
            _freeze_database_after_gate(operation)
            return _record_terminal_result(intent=intent, state=gate_state)

        controller = _MemoryObserveContextController(
            app_home=resolved_home,
            plugin_source_roots=source_roots,
            mounted_runtime=mounted_runtime,
            participant=provider_participant,
            database_operation=operation,
            provider_database=operation.provider_context,
            retention_inference_child=retention_inference_child,
            document_embedding_child=document_embedding_child,
            embedding_generation_pin_state=(
                materialized.pin_state if materialized is not None else None
            ),
            active_generation_pin=(materialized._active_pin if materialized is not None else None),
            command_origin=command_origin,
            vault=vault,
            outer_revalidation=revalidate_outer_flow,
        )
        provider_context = _MemoryObserveProviderContext(
            controller=controller,
            memory_scope_id=provider_participant.selection.memory_scope.memory_scope_id,
            causal_exclusion_id=envelope.causal_exclusion_id,
            observation_id=envelope.observation_id,
            operation_binding_digest=provider_participant.binding.digest,
        )
        handler_failed = False
        handler_entered = True
        try:
            raw_response = provider_participant.handler.handler(request, provider_context)
        except Exception:
            handler_failed = True
            raw_response = None
        except BaseException:
            _interrupt_no_raise(controller, operation)
            raise

        fatal = controller.fatal_base_exception
        if fatal is not None:
            _interrupt_no_raise(controller, operation)
            raise fatal

        try:
            context_snapshot = controller.freeze()
        except Exception:
            context_snapshot = _MemoryObserveContextSnapshot(
                failure_state="provider_failed",
                retention_inference_attempt_count=0,
                document_embedding_attempt_count=0,
                embedding_generation_state=(
                    materialized.pin_state.value if materialized is not None else None
                ),
                document_embedding_succeeded=False,
                generation_confirmed_after_embedding=False,
            )
            with suppress(BaseException):
                controller.interrupt()
        except BaseException:
            _interrupt_no_raise(controller, operation)
            raise

        try:
            database_snapshot = operation.freeze_and_revoke()
        except Exception:
            _interrupt_no_raise(controller, operation)
            _close_escaped_callable_result(raw_response)
            return _record_terminal_result(intent=intent, state="outcome_unknown")
        except BaseException:
            _interrupt_no_raise(controller, operation)
            raise

        database_evidence = _classify_memory_observe_database_snapshot(database_snapshot)
        state = _provider_attempt_state(
            handler_failed=handler_failed,
            raw_response=raw_response,
            context_snapshot=context_snapshot,
            database_state=database_evidence.state,
        )
        if state is not None:
            _close_escaped_callable_result(raw_response)
            return _record_terminal_result(intent=intent, state=state)

        try:
            response = _validated_response(raw_response)
        except Exception:
            return _record_terminal_result(
                intent=intent,
                state=(
                    "outcome_unknown"
                    if database_evidence.state is _MemoryObserveDatabaseEvidenceState.READY
                    else "response_invalid"
                ),
            )
        generation_state = _embedding_generation_completion_state(
            response=response,
            context_snapshot=context_snapshot,
            database_state=database_evidence.state,
        )
        if generation_state is not None:
            return _record_terminal_result(intent=intent, state=generation_state)
        if database_evidence.state is not _MemoryObserveDatabaseEvidenceState.READY:
            return _record_terminal_result(intent=intent, state="response_invalid")
        return _record_terminal_result(
            intent=intent,
            state="succeeded",
            response=response,
        )
    except Exception:
        _interrupt_no_raise(controller, operation)
        return _record_terminal_result(
            intent=intent,
            state="outcome_unknown" if handler_entered else "unavailable",
        )
    except BaseException:
        _interrupt_no_raise(controller, operation)
        raise


def _validate_structural_inputs(
    *,
    app_home: Path,
    plugin_source_roots: tuple[Path, ...],
    mounted_runtime: MountedPluginRuntime,
    participant: PreparedMemoryObserveParticipant,
    envelope: _SealedMemoryObserveEnvelope,
    operation_id: str,
    command_origin: str,
    revalidate_outer_flow: Callable[[], str | None],
) -> tuple[Path, tuple[Path, ...]]:
    if not isinstance(app_home, Path):
        raise ValueError
    resolved_home = resolve_home(app_home)
    if (
        type(plugin_source_roots) is not tuple
        or any(not isinstance(root, Path) or not root.is_dir() for root in plugin_source_roots)
        or type(mounted_runtime) is not MountedPluginRuntime
        or type(participant) is not PreparedMemoryObserveParticipant
        or type(envelope) is not _SealedMemoryObserveEnvelope
        or type(command_origin) is not str
        or command_origin not in _COMMAND_ORIGINS
        or not callable(revalidate_outer_flow)
    ):
        raise ValueError
    envelope.__post_init__()
    if type(operation_id) is not str or str(UUID(operation_id)) != operation_id:
        raise ValueError
    return resolved_home, tuple(Path(root) for root in plugin_source_roots)


def _inspect_current_participant(
    *,
    app_home: Path,
    plugin_source_roots: tuple[Path, ...],
    mounted_runtime: MountedPluginRuntime,
    participant: PreparedMemoryObserveParticipant,
) -> _CurrentMemoryObserveParticipant:
    try:
        if type(mounted_runtime) is not MountedPluginRuntime:
            raise ValueError
        current = rederive_prepared_memory_observe_participant(
            home=app_home,
            plugin_source_roots=plugin_source_roots,
            runtime_snapshot=mounted_runtime.loading_result,
            prepared=participant,
        )
        profile = _resolve_memory_observe_execution_profile(participant=current)
        if not profile.persistence_admitted:
            raise ValueError
    except Exception:
        return _CurrentMemoryObserveParticipant(_CurrentMemoryObserveState.UNAVAILABLE)
    if not _same_prepared_observe_participant(current, participant):
        return _CurrentMemoryObserveParticipant(_CurrentMemoryObserveState.DENIED)
    grant_state = _inspect_current_memory_observe_authority(
        app_home=app_home,
        participant=current,
    )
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


def _revalidate_memory_observe_profile_lane(
    *,
    app_home: Path,
    plugin_source_roots: tuple[Path, ...],
    mounted_runtime: MountedPluginRuntime,
    prepared_owner: _PreparedMemoryObserveProfileCoordination,
    lane_custody: _MemoryObserveProfileLaneExecutionCustody,
    participant: PreparedMemoryObserveParticipant,
    revalidate_outer_flow: Callable[[], str | None],
) -> str | None:
    """Recheck one exact profile lane, its grant, and the owning agent flow."""

    try:
        lane_custody._revalidate_claimed_semantic_currentness(
            _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
            prepared_owner=prepared_owner,
            app_home=app_home,
            plugin_source_roots=plugin_source_roots,
            mounted_runtime=mounted_runtime,
        )
    except Exception:
        return "unavailable"
    grant_state = _inspect_current_memory_observe_authority(
        app_home=app_home,
        participant=participant,
    )
    if grant_state is _MemoryOperationAuthorityInspectionState.DENIED:
        return _OUTER_AUTHORITY_DENIED
    if grant_state is not _MemoryOperationAuthorityInspectionState.READY:
        return "unavailable"
    outer_state = _inspect_outer_revalidation(revalidate_outer_flow)
    if outer_state is _CurrentMemoryObserveState.DENIED:
        return _OUTER_AUTHORITY_DENIED
    if outer_state is not _CurrentMemoryObserveState.READY:
        return "unavailable"
    try:
        lane_custody._revalidate_claimed_semantic_currentness(
            _guard=_MEMORY_PROFILE_LANE_EXECUTION_CUSTODY_GUARD,
            prepared_owner=prepared_owner,
            app_home=app_home,
            plugin_source_roots=plugin_source_roots,
            mounted_runtime=mounted_runtime,
        )
    except Exception:
        return "unavailable"
    final_grant = _inspect_current_memory_observe_authority(
        app_home=app_home,
        participant=participant,
    )
    if final_grant is _MemoryOperationAuthorityInspectionState.DENIED:
        return _OUTER_AUTHORITY_DENIED
    if final_grant is not _MemoryOperationAuthorityInspectionState.READY:
        return "unavailable"
    return None


def _profile_revalidation_result_state(
    callback: Callable[[], str | None],
) -> str | None:
    state = _inspect_profile_revalidation(callback)
    if state is _CurrentMemoryObserveState.READY:
        return None
    if state is _CurrentMemoryObserveState.DENIED:
        return "authority_denied"
    return "unavailable"


def _retention_inference_child(
    participant: PreparedMemoryObserveParticipant,
) -> _PresealedModelInferenceChild | None:
    dependency = participant.selection.dependency.retention_inference
    if dependency is None:
        return None
    if type(dependency) is not MemoryRetentionInferenceDependency:
        raise ValueError
    return _PresealedModelInferenceChild(
        caller_activation=dependency.caller_activation,
        provider=dependency.provider,
        provider_activation=dependency.provider_activation,
        provider_contract=dependency.provider_contract,
        authority_scope=dependency.authority_scope,
        binding_context=dependency.binding_context,
    )


def _document_embedding_child(
    participant: PreparedMemoryObserveParticipant,
) -> _PresealedModelEmbeddingChild | None:
    dependency = participant.selection.dependency.document_embedding
    if dependency is None:
        return None
    if type(dependency) is not MemoryDocumentEmbeddingDependency:
        raise ValueError
    return _PresealedModelEmbeddingChild(
        binding=dependency.binding,
        authority_scope=dependency.authority_scope,
        purpose=MODEL_EMBED_DOCUMENT_PURPOSE,
    )


def _pre_handler_gate(
    *,
    app_home: Path,
    plugin_source_roots: tuple[Path, ...],
    mounted_runtime: MountedPluginRuntime,
    participant: PreparedMemoryObserveParticipant,
    operation_participant: PreparedMemoryObserveParticipant,
    revalidate_outer_flow: Callable[[], str | None],
) -> str | None:
    if type(operation_participant) is not PreparedMemoryObserveParticipant:
        return "unavailable"
    if not _same_prepared_observe_participant(operation_participant, participant):
        return "authority_denied"
    current = _inspect_current_participant(
        app_home=app_home,
        plugin_source_roots=plugin_source_roots,
        mounted_runtime=mounted_runtime,
        participant=operation_participant,
    )
    if current.state is _CurrentMemoryObserveState.DENIED:
        return "authority_denied"
    if current.state is not _CurrentMemoryObserveState.READY:
        return "unavailable"
    outer_state = _inspect_outer_revalidation(revalidate_outer_flow)
    if outer_state is _CurrentMemoryObserveState.DENIED:
        return "authority_denied"
    if outer_state is not _CurrentMemoryObserveState.READY:
        return "unavailable"
    current = _inspect_current_participant(
        app_home=app_home,
        plugin_source_roots=plugin_source_roots,
        mounted_runtime=mounted_runtime,
        participant=operation_participant,
    )
    if current.state is _CurrentMemoryObserveState.DENIED:
        return "authority_denied"
    if current.state is not _CurrentMemoryObserveState.READY:
        return "unavailable"
    if not _same_prepared_observe_participant(
        current.participant,
        operation_participant,
    ) or not _same_prepared_observe_participant(current.participant, participant):
        return "authority_denied"
    final_grant = _inspect_current_memory_observe_authority(
        app_home=app_home,
        participant=current.participant,
    )
    if final_grant is _MemoryOperationAuthorityInspectionState.DENIED:
        return "authority_denied"
    if final_grant is not _MemoryOperationAuthorityInspectionState.READY:
        return "unavailable"
    return None


def _post_intent_current_failure_state(
    *,
    app_home: Path,
    plugin_source_roots: tuple[Path, ...],
    mounted_runtime: MountedPluginRuntime,
    participant: PreparedMemoryObserveParticipant,
) -> str:
    current = _inspect_current_participant(
        app_home=app_home,
        plugin_source_roots=plugin_source_roots,
        mounted_runtime=mounted_runtime,
        participant=participant,
    )
    return (
        "authority_denied" if current.state is _CurrentMemoryObserveState.DENIED else "unavailable"
    )


def _provider_attempt_state(
    *,
    handler_failed: bool,
    raw_response: object,
    context_snapshot: _MemoryObserveContextSnapshot,
    database_state: _MemoryObserveDatabaseEvidenceState,
) -> str | None:
    if database_state is _MemoryObserveDatabaseEvidenceState.OUTCOME_UNKNOWN:
        return "outcome_unknown"
    escaped = (
        inspect.isawaitable(raw_response)
        or inspect.isgenerator(raw_response)
        or inspect.isasyncgen(raw_response)
    )
    if database_state is _MemoryObserveDatabaseEvidenceState.READY and (
        context_snapshot.failure_state is not None or handler_failed or escaped
    ):
        return "outcome_unknown"
    if context_snapshot.failure_state is not None:
        return context_snapshot.failure_state
    if handler_failed or escaped:
        return "provider_failed"
    return None


def _embedding_generation_completion_state(
    *,
    response: MemoryObserveResponse,
    context_snapshot: _MemoryObserveContextSnapshot,
    database_state: _MemoryObserveDatabaseEvidenceState,
) -> str | None:
    if (
        context_snapshot.embedding_generation_state is not None
        and response.disposition == "retained"
        and (
            context_snapshot.document_embedding_attempt_count != 1
            or not context_snapshot.document_embedding_succeeded
            or not context_snapshot.generation_confirmed_after_embedding
        )
    ):
        return (
            "outcome_unknown"
            if database_state is _MemoryObserveDatabaseEvidenceState.READY
            else "provider_failed"
        )
    return None


def _validated_response(raw_response: object) -> MemoryObserveResponse:
    if type(raw_response) is MemoryObserveResponse:
        return MemoryObserveResponse.from_payload(raw_response.payload)
    return MemoryObserveResponse.from_payload(raw_response)


def _child_failure_state(state: str) -> str:
    return {
        "authority_denied": "authority_denied",
        "unavailable": "unavailable",
        "request_invalid": "response_invalid",
        "provider_failed": "provider_failed",
        "response_invalid": "response_invalid",
        "outcome_unknown": "outcome_unknown",
    }.get(state, "unavailable")


def _record_terminal_result(
    *,
    intent: _ProvenMemoryOperationIntent,
    state: str,
    response: MemoryObserveResponse | None = None,
) -> _MemoryObserveParticipantInvocationResult:
    outcome_state, outcome_reason, disposition = _terminal_fact(state, response=response)
    try:
        _record_memory_operation_outcome(
            intent=intent,
            outcome_state=outcome_state,
            outcome_reason=outcome_reason,
            recall_item_count=None,
            observe_disposition=disposition,
        )
    except TransactionOutcomeUnknownError:
        return _result("outcome_unknown")
    except Exception:
        return _result(
            "outcome_unknown" if state in {"succeeded", "outcome_unknown"} else "unavailable"
        )
    return _result(state, response=response if state == "succeeded" else None)


def _terminal_fact(
    state: str,
    *,
    response: MemoryObserveResponse | None,
) -> tuple[str, str, str | None]:
    if state == "succeeded" and type(response) is MemoryObserveResponse:
        return "success", MEMORY_OBSERVE_SUCCEEDED_REASON, response.disposition
    if response is not None:
        raise ValueError(_OBSERVE_UNAVAILABLE_REASON)
    if state == "authority_denied":
        return "failed", MEMORY_OPERATION_AUTHORITY_DENIED_REASON, None
    if state == "unavailable":
        return "failed", MEMORY_OPERATION_REVALIDATION_UNAVAILABLE_REASON, None
    if state == "provider_failed":
        return "failed", MEMORY_OPERATION_PROVIDER_FAILED_REASON, None
    if state == "response_invalid":
        return "failed", MEMORY_OPERATION_RESPONSE_INVALID_REASON, None
    if state == "outcome_unknown":
        return "outcome_unknown", MEMORY_OPERATION_PROVIDER_OUTCOME_UNKNOWN_REASON, None
    raise ValueError(_OBSERVE_UNAVAILABLE_REASON)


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


def _revoke_admitted_observe_no_raise(
    admitted: _MaterializedMemoryObserveParticipant
    | _CertifiedUnpinnedMemoryObserveParticipant
    | None,
) -> None:
    if type(admitted) not in (
        _MaterializedMemoryObserveParticipant,
        _CertifiedUnpinnedMemoryObserveParticipant,
    ):
        return
    try:
        active_pin = object.__getattribute__(admitted, "_active_pin")
    except BaseException:
        active_pin = None
    if type(active_pin) is _VolatileMemoryActiveGenerationPin:
        with suppress(BaseException):
            active_pin._revoke()
    try:
        claim = object.__getattribute__(admitted, "_claim")
    except BaseException:
        claim = None
    if type(claim) is _VolatileMemorySemanticInvocationClaim:
        with suppress(BaseException):
            claim._revoke()


def _freeze_database_after_gate(operation: _MemoryOperationDatabaseFacetOperation) -> None:
    try:
        operation.freeze_and_revoke()
    except Exception:
        return


def _interrupt_no_raise(
    controller: _MemoryObserveContextController | None,
    operation: _MemoryOperationDatabaseFacetOperation,
) -> None:
    if controller is not None:
        with suppress(BaseException):
            controller.interrupt()
    try:
        operation.interrupt_and_revoke()
    except BaseException:
        return


def _context_unavailable() -> _MemoryObserveContextUnavailable:
    return _MemoryObserveContextUnavailable(_OBSERVE_CONTEXT_UNAVAILABLE_REASON)


def _result(
    state: str,
    *,
    response: MemoryObserveResponse | None = None,
) -> _MemoryObserveParticipantInvocationResult:
    return _MemoryObserveParticipantInvocationResult(
        invocation_state=state,
        invocation_reason=_RESULT_REASONS[state],
        response=response,
    )
