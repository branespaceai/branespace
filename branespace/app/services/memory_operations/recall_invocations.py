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

from branespace.app.services.memory_operations.authority_checks import (
    _inspect_current_memory_recall_authority,
    _MemoryOperationAuthorityInspectionState,
)
from branespace.app.services.memory_operations.bindings import (
    MemoryQueryEmbeddingDependency,
)
from branespace.app.services.memory_operations.database_facets import (
    _classify_memory_recall_database_snapshot,
    _MemoryOperationDatabaseContext,
    _MemoryOperationDatabaseFacetOperation,
    _MemoryRecallDatabaseEvidenceState,
    _open_memory_operation_database_facet,
    _prepare_memory_recall_database_facet,
)
from branespace.app.services.memory_operations.execution_profiles import (
    _resolve_memory_recall_execution_profile,
)
from branespace.app.services.memory_operations.invocation_events import (
    _ProvenMemoryOperationIntent,
    _record_memory_operation_intent,
    _record_memory_operation_outcome,
)
from branespace.app.services.memory_operations.plans import (
    PreparedMemoryRecallParticipant,
    rederive_prepared_memory_recall_participant,
)
from branespace.app.services.model_embedding.bound_invocations import (
    _invoke_presealed_model_embedding,
    _PresealedModelEmbeddingChild,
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
    MEMORY_OPERATION_AUTHORITY_DENIED_REASON,
    MEMORY_OPERATION_PROVIDER_FAILED_REASON,
    MEMORY_OPERATION_PROVIDER_OUTCOME_UNKNOWN_REASON,
    MEMORY_OPERATION_RESPONSE_INVALID_REASON,
    MEMORY_OPERATION_REVALIDATION_UNAVAILABLE_REASON,
    MEMORY_RECALL_REVEAL_DENIED_REASON,
    MEMORY_RECALL_SUCCEEDED_REASON,
)
from branespace.kernel.domain.memory_operations import (
    MEMORY_OPERATION_SCHEMA_VERSION,
    MemoryRecallRequest,
    MemoryRecallResponse,
)
from branespace.kernel.domain.model_embedding import MODEL_EMBED_QUERY_PURPOSE
from branespace.kernel.ports.secrets import SecretVault
from branespace.kernel.ports.transactions import TransactionOutcomeUnknownError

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

    def __post_init__(self) -> None:
        if (
            (self.failure_state is not None and self.failure_state not in _RESULT_REASONS)
            or self.failure_state in {"succeeded", "request_invalid", "reveal_denied"}
            or type(self.embedding_attempt_count) is not int
            or self.embedding_attempt_count < 0
            or self.embedding_attempt_count > 2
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


class _MemoryRecallProviderContext:
    """Narrow Memory-only provider context; no generic provider facilities."""

    __slots__ = (
        "__causal_exclusion_id",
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

    def __repr__(self) -> str:
        return "<Memory recall provider context>"


class _MemoryRecallContextController:
    """Owner-thread callback lifetime and database/model exclusion fence."""

    __slots__ = (
        "_active",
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
        "_participant",
        "_plugin_source_roots",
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
        text_inputs: tuple[str, ...],
        command_origin: str,
        vault: SecretVault | None,
        outer_revalidation: Callable[[], str | None],
    ) -> None:
        self._active = True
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
        self._plugin_source_roots = plugin_source_roots
        self._provider_database = provider_database
        self._runtime_scope: PluginRuntimeOperationScope = mounted_runtime.open_operation_scope()
        self._runtime_scope.ensure_active()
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
            self._active = False
            if self._snapshot is None:
                self._snapshot = _MemoryRecallContextSnapshot(
                    failure_state=self._failure_state,
                    embedding_attempt_count=self._embedding_attempt_count,
                )
            snapshot = self._snapshot
        self._runtime_scope.revoke()
        return snapshot

    def interrupt(self) -> None:
        with self._lock:
            self._active = False
            if self._failure_state is None:
                self._failure_state = "provider_failed"
        self._runtime_scope.revoke()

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
                if self._failure_state is not None or not self._active:
                    provider_work_failed = True
                    raise _context_unavailable() from None
            return result

        try:
            return self._provider_database.with_transaction(guarded_work)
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

    def _database_failure_state(self, *, provider_work_failed: bool) -> str:
        try:
            self._runtime_scope.ensure_active()
        except Exception:
            return "unavailable"
        current = _inspect_current_participant(
            app_home=self._app_home,
            plugin_source_roots=self._plugin_source_roots,
            mounted_runtime=self._mounted_runtime,
            participant=self._participant,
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
            ):
                self._mark_failure_locked("provider_failed")
                raise _context_unavailable() from None
            self._embedding_in_flight = True

        try:
            result = _invoke_presealed_model_embedding(
                app_home=self._app_home,
                plugin_source_roots=self._plugin_source_roots,
                child=self._child,
                text_inputs=self._text_inputs,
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
                self._embedding_in_flight = False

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

    def _revalidate_before_embedding_provider(self) -> str | None:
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
            ):
                self._mark_failure_locked("unavailable")
                return "unavailable"
        current = _inspect_current_participant(
            app_home=self._app_home,
            plugin_source_roots=self._plugin_source_roots,
            mounted_runtime=self._mounted_runtime,
            participant=self._participant,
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
        final_grant = _inspect_current_memory_recall_authority(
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
                or self._database_in_flight
                or not self._embedding_in_flight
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


def _invoke_memory_recall_participant(
    *,
    app_home: Path,
    plugin_source_roots: tuple[Path, ...],
    mounted_runtime: MountedPluginRuntime,
    participant: PreparedMemoryRecallParticipant,
    text_inputs: tuple[str, ...],
    operation_id: str,
    parent_operation_id: str,
    command_origin: str,
    vault: SecretVault | None,
    revalidate_outer_flow: Callable[[], str | None],
) -> _MemoryRecallParticipantInvocationResult:
    """Run one exact recall lane without exposing routing or generic invocation."""

    try:
        resolved_home, source_roots = _validate_structural_inputs(
            app_home=app_home,
            plugin_source_roots=plugin_source_roots,
            mounted_runtime=mounted_runtime,
            participant=participant,
            text_inputs=text_inputs,
            operation_id=operation_id,
            parent_operation_id=parent_operation_id,
            command_origin=command_origin,
            revalidate_outer_flow=revalidate_outer_flow,
        )
    except Exception:
        return _result("unavailable")

    current = _inspect_current_participant(
        app_home=resolved_home,
        plugin_source_roots=source_roots,
        mounted_runtime=mounted_runtime,
        participant=participant,
    )
    if current.state is not _CurrentMemoryRecallState.READY:
        return _result(
            "authority_denied"
            if current.state is _CurrentMemoryRecallState.DENIED
            else "unavailable"
        )
    current_participant = current.participant
    if type(current_participant) is not PreparedMemoryRecallParticipant:
        return _result("unavailable")

    outer_state = _inspect_outer_revalidation(revalidate_outer_flow)
    if outer_state is not _CurrentMemoryRecallState.READY:
        return _result(
            "authority_denied" if outer_state is _CurrentMemoryRecallState.DENIED else "unavailable"
        )

    try:
        prepared_database = _prepare_memory_recall_database_facet(
            home=resolved_home,
            plugin_source_roots=source_roots,
            mounted_runtime=mounted_runtime,
            participant=current_participant,
        )
        _resolve_memory_recall_execution_profile(participant=current_participant)
    except Exception:
        return _result("unavailable")

    try:
        request = _host_authored_request(text_inputs)
    except Exception:
        return _result("request_invalid")
    try:
        child = _query_embedding_child(current_participant)
    except Exception:
        return _result("unavailable")

    try:
        intent = _record_memory_operation_intent(
            app_home=resolved_home,
            operation_id=operation_id,
            parent_operation_id=parent_operation_id,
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
        return _record_terminal_result(
            intent=intent,
            state=state,
        )
    except BaseException:
        raise

    controller: _MemoryRecallContextController | None = None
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

        controller = _MemoryRecallContextController(
            app_home=resolved_home,
            plugin_source_roots=source_roots,
            mounted_runtime=mounted_runtime,
            participant=provider_participant,
            provider_database=operation.provider_context,
            child=child,
            text_inputs=request.text_inputs,
            command_origin=command_origin,
            vault=vault,
            outer_revalidation=revalidate_outer_flow,
        )
        provider_context = _MemoryRecallProviderContext(
            controller=controller,
            memory_scope_id=provider_participant.selection.memory_scope.memory_scope_id,
            causal_exclusion_id=parent_operation_id,
        )
        handler_failed = False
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

        context_snapshot = controller.freeze()
        try:
            database_snapshot = operation.freeze_and_revoke()
        except Exception:
            database_snapshot = None
        except BaseException:
            _interrupt_no_raise(controller, operation)
            raise

        database_evidence = _classify_memory_recall_database_snapshot(database_snapshot)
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
            return _record_terminal_result(intent=intent, state="response_invalid")
        if response.text_items and database_evidence.session_count == 0:
            return _record_terminal_result(intent=intent, state="response_invalid")

        reveal_state = _final_reveal_state(
            app_home=resolved_home,
            plugin_source_roots=source_roots,
            mounted_runtime=mounted_runtime,
            participant=provider_participant,
            revalidate_outer_flow=revalidate_outer_flow,
        )
        if reveal_state is not None:
            return _record_terminal_result(intent=intent, state=reveal_state)
        return _record_terminal_result(
            intent=intent,
            state="succeeded",
            response=response,
        )
    except Exception:
        _interrupt_no_raise(controller, operation)
        return _record_terminal_result(intent=intent, state="unavailable")
    except BaseException:
        _interrupt_no_raise(controller, operation)
        raise


def _validate_structural_inputs(
    *,
    app_home: Path,
    plugin_source_roots: tuple[Path, ...],
    mounted_runtime: MountedPluginRuntime,
    participant: PreparedMemoryRecallParticipant,
    text_inputs: tuple[str, ...],
    operation_id: str,
    parent_operation_id: str,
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
        or type(participant) is not PreparedMemoryRecallParticipant
        or type(text_inputs) is not tuple
        or type(command_origin) is not str
        or command_origin not in _COMMAND_ORIGINS
        or not callable(revalidate_outer_flow)
    ):
        raise ValueError
    for value in (operation_id, parent_operation_id):
        if type(value) is not str or str(UUID(value)) != value:
            raise ValueError
    return resolved_home, tuple(Path(root) for root in plugin_source_roots)


def _inspect_current_participant(
    *,
    app_home: Path,
    plugin_source_roots: tuple[Path, ...],
    mounted_runtime: MountedPluginRuntime,
    participant: PreparedMemoryRecallParticipant,
) -> _CurrentMemoryRecallParticipant:
    try:
        if type(mounted_runtime) is not MountedPluginRuntime:
            raise ValueError
        current = rederive_prepared_memory_recall_participant(
            home=app_home,
            plugin_source_roots=plugin_source_roots,
            runtime_snapshot=mounted_runtime.loading_result,
            prepared=participant,
        )
        _resolve_memory_recall_execution_profile(participant=current)
    except Exception:
        return _CurrentMemoryRecallParticipant(_CurrentMemoryRecallState.UNAVAILABLE)
    if current != participant:
        return _CurrentMemoryRecallParticipant(_CurrentMemoryRecallState.DENIED)
    grant_state = _inspect_current_memory_recall_authority(
        app_home=app_home,
        participant=current,
    )
    if grant_state is _MemoryOperationAuthorityInspectionState.DENIED:
        return _CurrentMemoryRecallParticipant(_CurrentMemoryRecallState.DENIED)
    if grant_state is not _MemoryOperationAuthorityInspectionState.READY:
        return _CurrentMemoryRecallParticipant(_CurrentMemoryRecallState.UNAVAILABLE)
    return _CurrentMemoryRecallParticipant(
        _CurrentMemoryRecallState.READY,
        participant=current,
    )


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


def _host_authored_request(text_inputs: tuple[str, ...]) -> MemoryRecallRequest:
    if type(text_inputs) is not tuple:
        raise ValueError
    return MemoryRecallRequest.from_payload(
        {
            "schema_version": MEMORY_OPERATION_SCHEMA_VERSION,
            "input": [{"type": "text", "text": text} for text in text_inputs],
        }
    )


def _query_embedding_child(
    participant: PreparedMemoryRecallParticipant,
) -> _PresealedModelEmbeddingChild | None:
    dependency = participant.selection.dependency.query_embedding
    if dependency is None:
        return None
    if type(dependency) is not MemoryQueryEmbeddingDependency:
        raise ValueError
    return _PresealedModelEmbeddingChild(
        binding=dependency.binding,
        authority_scope=dependency.authority_scope,
        purpose=MODEL_EMBED_QUERY_PURPOSE,
    )


def _pre_handler_gate(
    *,
    app_home: Path,
    plugin_source_roots: tuple[Path, ...],
    mounted_runtime: MountedPluginRuntime,
    participant: PreparedMemoryRecallParticipant,
    operation_participant: PreparedMemoryRecallParticipant,
    revalidate_outer_flow: Callable[[], str | None],
) -> str | None:
    if type(operation_participant) is not PreparedMemoryRecallParticipant:
        return "unavailable"
    if operation_participant != participant:
        return "authority_denied"
    current = _inspect_current_participant(
        app_home=app_home,
        plugin_source_roots=plugin_source_roots,
        mounted_runtime=mounted_runtime,
        participant=operation_participant,
    )
    if current.state is _CurrentMemoryRecallState.DENIED:
        return "authority_denied"
    if current.state is not _CurrentMemoryRecallState.READY:
        return "unavailable"
    outer_state = _inspect_outer_revalidation(revalidate_outer_flow)
    if outer_state is _CurrentMemoryRecallState.DENIED:
        return "authority_denied"
    if outer_state is not _CurrentMemoryRecallState.READY:
        return "unavailable"
    final_grant = _inspect_current_memory_recall_authority(
        app_home=app_home,
        participant=current.participant,
    )
    if final_grant is _MemoryOperationAuthorityInspectionState.DENIED:
        return "authority_denied"
    if final_grant is not _MemoryOperationAuthorityInspectionState.READY:
        return "unavailable"
    return None


def _final_reveal_state(
    *,
    app_home: Path,
    plugin_source_roots: tuple[Path, ...],
    mounted_runtime: MountedPluginRuntime,
    participant: PreparedMemoryRecallParticipant,
    revalidate_outer_flow: Callable[[], str | None],
) -> str | None:
    reveal_scope: PluginRuntimeOperationScope | None = None
    try:
        reveal_scope = mounted_runtime.open_operation_scope()
        reveal_scope.ensure_active()
    except Exception:
        if reveal_scope is not None:
            reveal_scope.revoke()
        return "unavailable"
    try:
        current = _inspect_current_participant(
            app_home=app_home,
            plugin_source_roots=plugin_source_roots,
            mounted_runtime=mounted_runtime,
            participant=participant,
        )
        if current.state is _CurrentMemoryRecallState.DENIED:
            return "reveal_denied"
        if current.state is not _CurrentMemoryRecallState.READY:
            return "unavailable"
        outer_state = _inspect_outer_revalidation(revalidate_outer_flow)
        if outer_state is _CurrentMemoryRecallState.DENIED:
            return "reveal_denied"
        if outer_state is not _CurrentMemoryRecallState.READY:
            return "unavailable"
        try:
            reveal_scope.ensure_active()
        except Exception:
            return "unavailable"
        final_grant = _inspect_current_memory_recall_authority(
            app_home=app_home,
            participant=current.participant,
        )
        if final_grant is _MemoryOperationAuthorityInspectionState.DENIED:
            return "reveal_denied"
        if final_grant is not _MemoryOperationAuthorityInspectionState.READY:
            return "unavailable"
        try:
            reveal_scope.ensure_active()
        except Exception:
            return "unavailable"
        return None
    finally:
        reveal_scope.revoke()


def _post_intent_current_failure_state(
    *,
    app_home: Path,
    plugin_source_roots: tuple[Path, ...],
    mounted_runtime: MountedPluginRuntime,
    participant: PreparedMemoryRecallParticipant,
) -> str:
    current = _inspect_current_participant(
        app_home=app_home,
        plugin_source_roots=plugin_source_roots,
        mounted_runtime=mounted_runtime,
        participant=participant,
    )
    return (
        "authority_denied" if current.state is _CurrentMemoryRecallState.DENIED else "unavailable"
    )


def _provider_attempt_state(
    *,
    handler_failed: bool,
    raw_response: object,
    context_snapshot: _MemoryRecallContextSnapshot,
    database_state: _MemoryRecallDatabaseEvidenceState,
) -> str | None:
    if database_state is _MemoryRecallDatabaseEvidenceState.OUTCOME_UNKNOWN:
        return "outcome_unknown"
    if context_snapshot.failure_state is not None:
        return context_snapshot.failure_state
    if database_state is not _MemoryRecallDatabaseEvidenceState.READY:
        return "provider_failed" if handler_failed else "unavailable"
    if handler_failed:
        return "provider_failed"
    if (
        inspect.isawaitable(raw_response)
        or inspect.isgenerator(raw_response)
        or inspect.isasyncgen(raw_response)
    ):
        return "provider_failed"
    return None


def _validated_response(raw_response: object) -> MemoryRecallResponse:
    if type(raw_response) is MemoryRecallResponse:
        return MemoryRecallResponse.from_payload(raw_response.payload)
    return MemoryRecallResponse.from_payload(raw_response)


def _embedding_failure_state(state: str) -> str:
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
    response: MemoryRecallResponse | None = None,
) -> _MemoryRecallParticipantInvocationResult:
    outcome_state, outcome_reason, item_count = _terminal_fact(state, response=response)
    try:
        _record_memory_operation_outcome(
            intent=intent,
            outcome_state=outcome_state,
            outcome_reason=outcome_reason,
            recall_item_count=item_count,
            observe_disposition=None,
        )
    except TransactionOutcomeUnknownError:
        return _result("outcome_unknown")
    except Exception:
        return _result("unavailable")
    return _result(state, response=response if state == "succeeded" else None)


def _terminal_fact(
    state: str,
    *,
    response: MemoryRecallResponse | None,
) -> tuple[str, str, int | None]:
    if state == "succeeded" and type(response) is MemoryRecallResponse:
        return "success", MEMORY_RECALL_SUCCEEDED_REASON, len(response.text_items)
    if response is not None:
        raise ValueError(_RECALL_UNAVAILABLE_REASON)
    if state == "authority_denied":
        return "failed", MEMORY_OPERATION_AUTHORITY_DENIED_REASON, None
    if state == "unavailable":
        return "failed", MEMORY_OPERATION_REVALIDATION_UNAVAILABLE_REASON, None
    if state == "provider_failed":
        return "failed", MEMORY_OPERATION_PROVIDER_FAILED_REASON, None
    if state == "response_invalid":
        return "failed", MEMORY_OPERATION_RESPONSE_INVALID_REASON, None
    if state == "reveal_denied":
        return "failed", MEMORY_RECALL_REVEAL_DENIED_REASON, None
    if state == "outcome_unknown":
        return "outcome_unknown", MEMORY_OPERATION_PROVIDER_OUTCOME_UNKNOWN_REASON, None
    raise ValueError(_RECALL_UNAVAILABLE_REASON)


def _close_escaped_callable_result(result: object) -> None:
    if not (inspect.isawaitable(result) or inspect.isgenerator(result)):
        return
    close = getattr(result, "close", None)
    if callable(close):
        try:
            close()
        except Exception:
            return


def _freeze_database_after_gate(operation: _MemoryOperationDatabaseFacetOperation) -> None:
    try:
        operation.freeze_and_revoke()
    except Exception:
        return


def _interrupt_no_raise(
    controller: _MemoryRecallContextController | None,
    operation: _MemoryOperationDatabaseFacetOperation,
) -> None:
    if controller is not None:
        with suppress(BaseException):
            controller.interrupt()
    try:
        operation.interrupt_and_revoke()
    except BaseException:
        return


def _context_unavailable() -> _MemoryRecallContextUnavailable:
    return _MemoryRecallContextUnavailable(_RECALL_CONTEXT_UNAVAILABLE_REASON)


def _result(
    state: str,
    *,
    response: MemoryRecallResponse | None = None,
) -> _MemoryRecallParticipantInvocationResult:
    return _MemoryRecallParticipantInvocationResult(
        invocation_state=state,
        invocation_reason=_RESULT_REASONS[state],
        response=response,
    )
