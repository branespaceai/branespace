from __future__ import annotations

import math
import time
from collections.abc import Callable, Iterable
from contextlib import AbstractContextManager, nullcontext, suppress
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from threading import Event, Lock, Thread
from typing import Protocol

from branespace.app.services.extensions.runtime.mounted.mount import MountedPluginRuntime
from branespace.app.services.governance.capabilities.invocations.dtos import (
    CapabilityProviderInvocationResult,
)
from branespace.app.services.governance.capabilities.invocations.queries import (
    _invoke_provider_handler_membrane,
)
from branespace.bootstrap.home.paths import resolve_home
from branespace.kernel.domain.capabilities.capability_invocations import (
    CapabilityInvocationRequestEnvelope,
    CapabilityInvocationResponseEnvelope,
)
from branespace.kernel.domain.extensions.domain_record_authorities import (
    DomainRecordAuthorityKind,
)
from branespace.kernel.domain.extensions.relevance_declarations import (
    RelevanceQueryMode,
    RelevanceRouteKind,
)
from branespace.kernel.domain.relevance.query_v1 import (
    RELEVANCE_QUERY_CAPABILITY_NAME,
    RELEVANCE_QUERY_REQUIRED_RISK_CLASS,
    RelevanceQueryRequest,
    RelevanceQueryResponse,
    validate_relevance_query_response_for_request,
)
from branespace.kernel.ports.substrate.secrets import SecretVault

from ..runtime.context import (
    RELEVANCE_QUERY_OPERATION_BINDING_SCHEMA_ID,
    RelevanceQueryLocalExecutionBinding,
    RelevanceQueryOperationBindingContext,
    _RelevanceQueryCompletionEvidence,
)
from ..runtime.query_invocation import relevance_query_context_scope
from ..sources.connection_authority import bind_relevance_connection
from ..sources.query_access import RelevanceQuerySourceAccess, _ArchivedFocusRead
from ..sources.routes import (
    RelevanceRouteNoLongerCurrent,
    SealedRelevanceRoute,
    _relevance_provider_handler_for_invocation,
)
from .diagnostics import _RelevanceQueryTimings, report_query_deadline
from .response_validation import (
    RelevanceQueryOperationAuthority,
    RelevanceQueryResponseRevalidator,
    RelevanceQueryResponseValidation,
    RelevanceQueryValidation,
    validate_invocation_release,
)

_RELEVANCE_QUERY_INVOCATION_COMMAND = "kernel.relevance.query.invoke"
_RELEVANCE_QUERY_INVOCATION_ORIGIN = "kernel.relevance.coordinator"


class RelevanceQueryNonceConsumer(Protocol):
    def __call__(self, operation_nonce: str) -> bool: ...


class RelevanceQueryPreconditionRevalidator(Protocol):
    def __call__(
        self,
        request: RelevanceQueryRequest,
        sealed_route: SealedRelevanceRoute,
    ) -> bool: ...


class RelevanceQueryInvocationState(StrEnum):
    RESPONSE_ACCEPTED = "response_accepted"
    REQUEST_INVALID = "request_invalid"
    UNAVAILABLE = "unavailable"
    DEADLINE_EXCEEDED = "deadline_exceeded"
    PROVIDER_FAILED = "provider_failed"
    RESPONSE_INVALID = "response_invalid"


class RelevanceQueryInvocationReason(StrEnum):
    RESPONSE_ACCEPTED = "response_accepted"
    REQUEST_OR_ROUTE_INVALID = "request_or_route_invalid"
    INVOCATION_AUTHORITY_UNAVAILABLE = "invocation_authority_unavailable"
    MOUNTED_RUNTIME_UNAVAILABLE = "mounted_runtime_unavailable"
    ROUTE_NO_LONGER_CURRENT = "route_no_longer_current"
    GRANT_NO_LONGER_CURRENT = "grant_no_longer_current"
    FOCUS_ARCHIVED = "focus_archived"
    LOCAL_COMPLETION_UNCONFIRMED = "local_completion_unconfirmed"
    SOURCE_NO_LONGER_CURRENT = "source_no_longer_current"
    OPERATION_NONCE_UNAVAILABLE = "operation_nonce_unavailable"
    PROVIDER_INVOCATION_IN_FLIGHT = "provider_invocation_in_flight"
    DEADLINE_EXCEEDED = "deadline_exceeded"
    PROVIDER_FAILED = "provider_failed"
    PROVIDER_RESPONSE_INVALID = "provider_response_invalid"
    RESPONSE_REVALIDATION_UNAVAILABLE = "response_revalidation_unavailable"
    RESPONSE_LANE_UNAVAILABLE = "response_lane_unavailable"
    RESPONSE_EXECUTION_BINDING_UNAVAILABLE = "response_execution_binding_unavailable"
    RESPONSE_CLAIMS_UNAVAILABLE = "response_claims_unavailable"
    RESPONSE_AUTHORITY_READINESS_UNAVAILABLE = "response_authority_readiness_unavailable"


@dataclass(frozen=True, slots=True, repr=False)
class RelevanceQueryInvocationResult:
    state: RelevanceQueryInvocationState
    reason: RelevanceQueryInvocationReason
    response: RelevanceQueryResponse | None = None
    completion_proven: bool = False
    source_refresh_required: bool = False

    def __post_init__(self) -> None:
        if type(self.state) is not RelevanceQueryInvocationState:
            raise ValueError("state must be a relevance query invocation state.")
        if type(self.reason) is not RelevanceQueryInvocationReason:
            raise ValueError("reason must be a relevance query invocation reason.")
        if type(self.source_refresh_required) is not bool or (
            self.source_refresh_required
            and (
                self.state is not RelevanceQueryInvocationState.UNAVAILABLE
                or self.reason is not RelevanceQueryInvocationReason.SOURCE_NO_LONGER_CURRENT
                or self.completion_proven
            )
        ):
            raise ValueError("source refresh requires an undispatched stale-source observation.")
        if type(self.completion_proven) is not bool or (
            self.completion_proven
            and self.state
            not in (
                RelevanceQueryInvocationState.RESPONSE_ACCEPTED,
                RelevanceQueryInvocationState.UNAVAILABLE,
                RelevanceQueryInvocationState.DEADLINE_EXCEEDED,
            )
        ):
            raise ValueError("completion evidence requires settled relevance work.")
        accepted = self.state is RelevanceQueryInvocationState.RESPONSE_ACCEPTED
        if accepted != (type(self.response) is RelevanceQueryResponse):
            raise ValueError("only an accepted relevance invocation can expose a response.")
        if accepted and self.reason is not RelevanceQueryInvocationReason.RESPONSE_ACCEPTED:
            raise ValueError("an accepted relevance invocation has an invalid reason.")


class _DeadlineState(StrEnum):
    COMPLETED = "completed"
    BUSY = "busy"
    FAILED = "failed"
    TIMED_OUT = "timed_out"


@dataclass(frozen=True, slots=True)
class _DeadlineResult:
    state: _DeadlineState
    invocation: RelevanceQueryInvocationResult | None = None


class RelevanceProviderInvocationLane:
    """Bound caller wait time without pretending an in-process handler was cancelled."""

    __slots__ = ("_in_flight", "_lock")

    def __init__(self) -> None:
        self._lock = Lock()
        self._in_flight = False

    def has_active_work(self) -> bool:
        """Observe the provider lifetime, including after its caller timed out."""
        with self._lock:
            return self._in_flight

    def invoke(
        self,
        operation: Callable[[], RelevanceQueryInvocationResult],
        *,
        deadline_seconds: float,
    ) -> _DeadlineResult:
        _validate_wait_seconds(deadline_seconds)
        completion = Event()
        outcome: list[_DeadlineResult] = []
        with self._lock:
            if self._in_flight:
                return _DeadlineResult(state=_DeadlineState.BUSY)
            self._in_flight = True

        def run() -> None:
            try:
                result = operation()
                if type(result) is not RelevanceQueryInvocationResult:
                    raise TypeError
                outcome.append(
                    _DeadlineResult(
                        state=_DeadlineState.COMPLETED,
                        invocation=result,
                    )
                )
            except BaseException:
                outcome.append(_DeadlineResult(state=_DeadlineState.FAILED))
            finally:
                with self._lock:
                    self._in_flight = False
                completion.set()

        worker = Thread(
            target=run,
            name="branespace-relevance-provider-invocation",
            daemon=True,
        )
        try:
            worker.start()
        except Exception:
            with self._lock:
                self._in_flight = False
            return _DeadlineResult(state=_DeadlineState.FAILED)
        if not completion.wait(deadline_seconds):
            return _DeadlineResult(state=_DeadlineState.TIMED_OUT)
        if len(outcome) != 1:
            return _DeadlineResult(state=_DeadlineState.FAILED)
        return outcome[0]


@dataclass(frozen=True, slots=True)
class _InvocationPreparation:
    app_home: Path
    command_name: str
    command_origin: str
    command_allowed: bool
    command_reason: str
    caller_plugin_id: str
    capability_name: str
    requested_provider_id: str
    preparation_state: str


def invoke_relevance_query(
    *,
    app_home: Path,
    plugin_source_roots: Iterable[Path],
    mounted_runtime: MountedPluginRuntime,
    sealed_route: SealedRelevanceRoute,
    request: RelevanceQueryRequest,
    consume_operation_nonce: RelevanceQueryNonceConsumer | None,
    revalidate_grant: RelevanceQueryPreconditionRevalidator | None,
    revalidate_currentness: RelevanceQueryPreconditionRevalidator | None,
    revalidate_response: RelevanceQueryResponseRevalidator | None,
    vault: SecretVault | None = None,
    invocation_lane: RelevanceProviderInvocationLane | None,
    local_execution_binding: RelevanceQueryLocalExecutionBinding | None = None,
    now_unix_ms: Callable[[], int] | None = None,
    invocation_read_scope: Callable[[], AbstractContextManager] = nullcontext,
    validation: RelevanceQueryValidation | None = None,
) -> RelevanceQueryInvocationResult:
    """Invoke one sealed relevance route once through its mounted runtime membrane."""

    clock = now_unix_ms or _wall_clock_unix_ms
    if not all(
        callable(value)
        for value in (
            consume_operation_nonce,
            revalidate_grant,
            revalidate_currentness,
            revalidate_response,
            clock,
            invocation_read_scope,
        )
    ):
        return _result(
            RelevanceQueryInvocationState.UNAVAILABLE,
            RelevanceQueryInvocationReason.INVOCATION_AUTHORITY_UNAVAILABLE,
        )
    try:
        if (
            type(mounted_runtime) is not MountedPluginRuntime
            or type(sealed_route) is not SealedRelevanceRoute
            or type(request) is not RelevanceQueryRequest
        ):
            raise ValueError
        resolved_home, source_roots = _require_mounted_host(
            app_home=app_home,
            plugin_source_roots=plugin_source_roots,
            mounted_runtime=mounted_runtime,
        )
        _require_request_matches_sealed_route(request, sealed_route=sealed_route)
        remaining_seconds = _remaining_seconds(request, clock=clock)
    except RelevanceRouteNoLongerCurrent:
        return _result(
            RelevanceQueryInvocationState.UNAVAILABLE,
            RelevanceQueryInvocationReason.ROUTE_NO_LONGER_CURRENT,
        )
    except Exception:
        return _result(
            RelevanceQueryInvocationState.REQUEST_INVALID,
            RelevanceQueryInvocationReason.REQUEST_OR_ROUTE_INVALID,
        )
    if remaining_seconds <= 0:
        report_query_deadline(request.operation_id, stage="before_invocation")
        return _result(
            RelevanceQueryInvocationState.DEADLINE_EXCEEDED,
            RelevanceQueryInvocationReason.DEADLINE_EXCEEDED,
        )
    if type(invocation_lane) is not RelevanceProviderInvocationLane:
        return _result(
            RelevanceQueryInvocationState.UNAVAILABLE,
            RelevanceQueryInvocationReason.INVOCATION_AUTHORITY_UNAVAILABLE,
        )
    timings = _RelevanceQueryTimings()
    deadline_result = invocation_lane.invoke(
        lambda: _invoke_in_mounted_scope(
            app_home=resolved_home,
            plugin_source_roots=source_roots,
            mounted_runtime=mounted_runtime,
            sealed_route=sealed_route,
            request=request,
            consume_operation_nonce=consume_operation_nonce,
            revalidate_grant=revalidate_grant,
            revalidate_currentness=revalidate_currentness,
            revalidate_response=revalidate_response,
            vault=vault,
            local_execution_binding=local_execution_binding,
            clock=clock,
            timings=timings,
            invocation_read_scope=invocation_read_scope,
            validation=validation,
        ),
        deadline_seconds=remaining_seconds,
    )
    if deadline_result.state is _DeadlineState.BUSY:
        return _result(
            RelevanceQueryInvocationState.UNAVAILABLE,
            RelevanceQueryInvocationReason.PROVIDER_INVOCATION_IN_FLIGHT,
        )
    if deadline_result.state is _DeadlineState.TIMED_OUT:
        report_query_deadline(
            request.operation_id,
            stage="caller_wait",
            wait_seconds=remaining_seconds,
            timings=timings,
        )
        return _result(
            RelevanceQueryInvocationState.DEADLINE_EXCEEDED,
            RelevanceQueryInvocationReason.DEADLINE_EXCEEDED,
        )
    if (
        deadline_result.state is not _DeadlineState.COMPLETED
        or type(deadline_result.invocation) is not RelevanceQueryInvocationResult
    ):
        return _result(
            RelevanceQueryInvocationState.UNAVAILABLE,
            RelevanceQueryInvocationReason.MOUNTED_RUNTIME_UNAVAILABLE,
        )
    if deadline_result.invocation.state is RelevanceQueryInvocationState.DEADLINE_EXCEEDED:
        report_query_deadline(request.operation_id, stage="provider_scope", timings=timings)
    return deadline_result.invocation


def _invoke_in_mounted_scope(
    *,
    app_home: Path,
    plugin_source_roots: tuple[Path, ...],
    mounted_runtime: MountedPluginRuntime,
    sealed_route: SealedRelevanceRoute,
    request: RelevanceQueryRequest,
    consume_operation_nonce: RelevanceQueryNonceConsumer,
    revalidate_grant: RelevanceQueryPreconditionRevalidator,
    revalidate_currentness: RelevanceQueryPreconditionRevalidator,
    revalidate_response: RelevanceQueryResponseRevalidator,
    vault: SecretVault | None,
    local_execution_binding: RelevanceQueryLocalExecutionBinding | None,
    clock: Callable[[], int],
    timings: _RelevanceQueryTimings,
    invocation_read_scope: Callable[[], AbstractContextManager],
    validation: RelevanceQueryValidation | None,
) -> RelevanceQueryInvocationResult:
    try:
        operation_scope = mounted_runtime.open_operation_scope()
    except BaseException:
        return _result(
            RelevanceQueryInvocationState.UNAVAILABLE,
            RelevanceQueryInvocationReason.MOUNTED_RUNTIME_UNAVAILABLE,
        )
    try:
        with (
            invocation_read_scope(),
            nullcontext()
            if local_execution_binding is None
            else local_execution_binding.invocation_read_scope(),
        ):
            invocation = operation_scope._run_while_active(
                lambda: _invoke_while_mounted(
                    app_home=app_home,
                    plugin_source_roots=plugin_source_roots,
                    mounted_runtime=mounted_runtime,
                    sealed_route=sealed_route,
                    request=request,
                    consume_operation_nonce=consume_operation_nonce,
                    revalidate_grant=revalidate_grant,
                    revalidate_currentness=revalidate_currentness,
                    revalidate_response=revalidate_response,
                    vault=vault,
                    local_execution_binding=local_execution_binding,
                    clock=clock,
                    timings=timings,
                    validation=validation,
                )
            )
        if type(invocation) is not RelevanceQueryInvocationResult:
            raise TypeError
        return invocation
    except BaseException:
        return _result(
            RelevanceQueryInvocationState.UNAVAILABLE,
            RelevanceQueryInvocationReason.MOUNTED_RUNTIME_UNAVAILABLE,
        )
    finally:
        with suppress(BaseException):
            operation_scope.revoke()


def _invoke_while_mounted(
    *,
    app_home: Path,
    plugin_source_roots: tuple[Path, ...],
    mounted_runtime: MountedPluginRuntime,
    sealed_route: SealedRelevanceRoute,
    request: RelevanceQueryRequest,
    consume_operation_nonce: RelevanceQueryNonceConsumer,
    revalidate_grant: RelevanceQueryPreconditionRevalidator,
    revalidate_currentness: RelevanceQueryPreconditionRevalidator,
    revalidate_response: RelevanceQueryResponseRevalidator,
    vault: SecretVault | None,
    local_execution_binding: RelevanceQueryLocalExecutionBinding | None,
    clock: Callable[[], int],
    timings: _RelevanceQueryTimings,
    validation: RelevanceQueryValidation | None,
) -> RelevanceQueryInvocationResult:
    completion = _RelevanceQueryCompletionEvidence()
    pre_dispatch_failure: list[RelevanceQueryInvocationReason] = []
    nonce_consumed = False

    def unavailable(reason: RelevanceQueryInvocationReason) -> bool:
        if not nonce_consumed:
            pre_dispatch_failure.append(reason)
        return False

    try:
        handler = _relevance_provider_handler_for_invocation(
            sealed_route,
            mounted_runtime=mounted_runtime,
        )
        _require_request_matches_sealed_route(request, sealed_route=sealed_route)
        preparation, envelope = _invocation_envelope(
            app_home=app_home,
            request=request,
            sealed_route=sealed_route,
        )
        operation_binding_context = _operation_binding_context(
            request=request,
            sealed_route=sealed_route,
        )
        connection = request.payload["route"]["connection"]

        def check_local_authority() -> bool:
            if _deadline_expired(request, clock=clock):
                return unavailable(RelevanceQueryInvocationReason.DEADLINE_EXCEEDED)
            try:
                current_handler = _relevance_provider_handler_for_invocation(
                    sealed_route,
                    mounted_runtime=mounted_runtime,
                )
                if current_handler is not handler:
                    raise RelevanceRouteNoLongerCurrent
            except BaseException:
                return unavailable(RelevanceQueryInvocationReason.ROUTE_NO_LONGER_CURRENT)
            return True

        def check_operation_authority(storage=None) -> bool:
            if not check_local_authority():
                return False
            current = (
                validation.grant(request, sealed_route, storage)
                if storage is not None and validation is not None
                else _callback_succeeds(revalidate_grant, request, sealed_route)
            )
            if not current:
                return unavailable(RelevanceQueryInvocationReason.GRANT_NO_LONGER_CURRENT)
            return not _deadline_expired(request, clock=clock)

        def timed_authority(storage=None):
            return timings.invoke("query_authority", check_operation_authority, storage)

        operation_authority_guard = (
            timed_authority
            if validation is None
            else RelevanceQueryOperationAuthority(timed_authority, check_local_authority)
        )

        storage_provider, validate_connection = bind_relevance_connection(
            mounted_runtime,
            app_home,
            expected_digest=connection.get("binding_digest"),
            require_authority=operation_authority_guard,
        )
        source_access = None
        local_completion = (
            completion
            if local_execution_binding is not None
            and sealed_route.provider.route_kind is RelevanceRouteKind.HOST_LOCAL_PROJECTION
            and sealed_route.provider.connection_type_id is None
            and operation_binding_context.connection_type_id is None
            else None
        )
        archive_stop = object() if local_completion is not None else None
        if request.payload["query"].get("material_class") == "conversation.message_references":
            source_access = RelevanceQuerySourceAccess(
                storage_provider=storage_provider,
                app_home=app_home,
                mounted_runtime=mounted_runtime,
                focus=request.payload["focus"],
                query=request.payload["query"],
                require_authority=operation_authority_guard,
                target_authority_id=request.payload["route"]["authority_id"],
                archive_stop=archive_stop,
            )
        context_scope = relevance_query_context_scope(
            operation_binding_context=operation_binding_context,
            local_execution_binding=local_execution_binding,
            query_text_inputs=_authority_query_text_inputs(request),
            source_access=source_access,
            operation_authority_guard=operation_authority_guard,
            completion=local_completion,
            timings=timings,
        )
    except Exception:
        return _result(
            RelevanceQueryInvocationState.UNAVAILABLE,
            RelevanceQueryInvocationReason.ROUTE_NO_LONGER_CURRENT,
        )

    def stale_source() -> str:
        if source_access is not None and _callback_succeeds(source_access.focus_is_archived):
            pre_dispatch_failure.append(RelevanceQueryInvocationReason.FOCUS_ARCHIVED)
            return "superseded"
        pre_dispatch_failure.append(RelevanceQueryInvocationReason.SOURCE_NO_LONGER_CURRENT)
        return "unavailable"

    def pre_handler_check() -> str | None:
        nonlocal nonce_consumed
        if _deadline_expired(request, clock=clock):
            pre_dispatch_failure.append(RelevanceQueryInvocationReason.DEADLINE_EXCEEDED)
            return "unavailable"
        try:
            current_handler = _relevance_provider_handler_for_invocation(
                sealed_route,
                mounted_runtime=mounted_runtime,
            )
            if current_handler is not handler:
                raise RelevanceRouteNoLongerCurrent
        except BaseException:
            pre_dispatch_failure.append(RelevanceQueryInvocationReason.ROUTE_NO_LONGER_CURRENT)
            return "unavailable"
        if validation is not None:
            checked = validation.check(request, sealed_route)
            if checked is RelevanceQueryResponseValidation.GRANT_UNAVAILABLE:
                pre_dispatch_failure.append(RelevanceQueryInvocationReason.GRANT_NO_LONGER_CURRENT)
                return "authority_denied"
            if checked is RelevanceQueryResponseValidation.LANE_UNAVAILABLE:
                return stale_source()
            if checked is not RelevanceQueryResponseValidation.CURRENT:
                pre_dispatch_failure.append(RelevanceQueryInvocationReason.SOURCE_NO_LONGER_CURRENT)
                return "unavailable"
        else:
            if not _callback_succeeds(revalidate_currentness, request, sealed_route):
                return stale_source()
            if not _callback_succeeds(revalidate_grant, request, sealed_route):
                pre_dispatch_failure.append(RelevanceQueryInvocationReason.GRANT_NO_LONGER_CURRENT)
                return "authority_denied"
        if nonce_consumed or not _callback_succeeds(
            consume_operation_nonce,
            request.operation_seal.operation_nonce,
        ):
            pre_dispatch_failure.append(RelevanceQueryInvocationReason.OPERATION_NONCE_UNAVAILABLE)
            return "unavailable"
        nonce_consumed = True
        timings.set_phase("provider_handler")
        return None

    try:
        invocation = _invoke_provider_handler_membrane(
            preparation=preparation,
            request_envelope=envelope,
            handler_ref=handler,
            _provider_context_scope=context_scope,
            pre_handler_check=pre_handler_check,
            plugin_source_roots=plugin_source_roots,
            storage_provider=storage_provider,
            connection_record_validator=validate_connection,
            vault=vault,
            operation_binding_context=operation_binding_context,
            enforce_bound_connection_type=True,
            bound_connection_type_id=sealed_route.provider.connection_type_id,
            operation_authority_guard=operation_authority_guard,
        )
    except _ArchivedFocusRead as stop:
        if (
            archive_stop is not None
            and stop.key is archive_stop
            and nonce_consumed
            and completion._local_work_settled
            and not _deadline_expired(request, clock=clock)
        ):
            return _result(
                RelevanceQueryInvocationState.UNAVAILABLE,
                RelevanceQueryInvocationReason.FOCUS_ARCHIVED,
                completion_proven=True,
            )
        return _result(
            RelevanceQueryInvocationState.PROVIDER_FAILED,
            RelevanceQueryInvocationReason.LOCAL_COMPLETION_UNCONFIRMED,
        )
    timings.set_phase("response_validation")
    if pre_dispatch_failure:
        reason = pre_dispatch_failure[0]
        return _result(
            (
                RelevanceQueryInvocationState.DEADLINE_EXCEEDED
                if reason is RelevanceQueryInvocationReason.DEADLINE_EXCEEDED
                else RelevanceQueryInvocationState.UNAVAILABLE
            ),
            reason,
            source_refresh_required=(
                reason is RelevanceQueryInvocationReason.SOURCE_NO_LONGER_CURRENT
                and not nonce_consumed
            ),
        )
    if invocation.invocation_state != "succeeded":
        response_invalid = invocation.invocation_state == "response_invalid"
        return _result(
            (
                RelevanceQueryInvocationState.RESPONSE_INVALID
                if response_invalid
                else RelevanceQueryInvocationState.PROVIDER_FAILED
            ),
            (
                RelevanceQueryInvocationReason.PROVIDER_RESPONSE_INVALID
                if response_invalid
                else RelevanceQueryInvocationReason.PROVIDER_FAILED
            ),
        )
    try:
        response = _typed_response(
            invocation,
            request=request,
            sealed_route=sealed_route,
        )
    except Exception:
        return _result(
            RelevanceQueryInvocationState.RESPONSE_INVALID,
            RelevanceQueryInvocationReason.PROVIDER_RESPONSE_INVALID,
        )
    # A normal provider return and closed local context can prove child
    # settlement even when the release deadline has passed.
    completion_proven = completion._local_work_settled
    reason = validate_invocation_release(
        request,
        response,
        sealed_route,
        deadline_expired=lambda: _deadline_expired(request, clock=clock),
        handler_is_current=(
            operation_authority_guard.local
            if type(operation_authority_guard) is RelevanceQueryOperationAuthority
            else check_local_authority
        ),
        revalidate_currentness=revalidate_currentness,
        revalidate_grant=revalidate_grant,
        revalidate_response=revalidate_response,
        validation=validation,
    )
    if reason is not None:
        if (
            reason in ("response_lane_unavailable", "source_no_longer_current")
            and completion_proven
            and source_access is not None
            and _callback_succeeds(source_access.focus_is_archived)
            and not _deadline_expired(request, clock=clock)
        ):
            return _result(
                RelevanceQueryInvocationState.UNAVAILABLE,
                RelevanceQueryInvocationReason.FOCUS_ARCHIVED,
                completion_proven=True,
            )
        return _result(
            (
                RelevanceQueryInvocationState.DEADLINE_EXCEEDED
                if reason == "deadline_exceeded"
                else RelevanceQueryInvocationState.UNAVAILABLE
            ),
            RelevanceQueryInvocationReason(reason),
            completion_proven=completion_proven,
        )
    return _result(
        RelevanceQueryInvocationState.RESPONSE_ACCEPTED,
        RelevanceQueryInvocationReason.RESPONSE_ACCEPTED,
        response=response,
        completion_proven=completion_proven,
    )


def _operation_binding_context(
    *,
    request: RelevanceQueryRequest,
    sealed_route: SealedRelevanceRoute,
) -> RelevanceQueryOperationBindingContext:
    dataset = sealed_route.dataset
    provider = sealed_route.provider
    route = request.payload["route"]
    connection = route["connection"]
    return RelevanceQueryOperationBindingContext(
        schema_id=RELEVANCE_QUERY_OPERATION_BINDING_SCHEMA_ID,
        schema_version=1,
        operation_id=request.operation_id,
        caller_plugin_id=request.payload["caller"]["plugin_id"],
        purpose_id=request.payload["caller"]["purpose_id"],
        deadline_unix_ms=request.payload["deadline_unix_ms"],
        request_digest=request.operation_seal.payload["request_digest"],
        route_digest=route["route_digest"],
        authority_scope_digest=route["authority_scope_digest"],
        source_plugin_id=dataset.source_plugin_id,
        authority_kind=dataset.authority_mode.kind.value,
        authority_mode_id=dataset.authority_mode.id,
        authority_id=f"{dataset.source_plugin_id}/{dataset.authority_mode.id}",
        authority_binding_digest=route["authority_binding_digest"],
        privacy_scope_digest=route["privacy_scope_digest"],
        tenant_scope_digest=route["tenant_scope_digest"],
        route_kind=provider.route_kind.value,
        query_mode=provider.query_mode.value,
        provider_id=provider.provider_id,
        provider_plugin_id=provider.provider_plugin_id,
        provider_runtime_artifact_digest=provider.provider_runtime_artifact_digest,
        contract_id=sealed_route.contract_id,
        contract_digest=sealed_route.contract_digest,
        destination_id=provider.destination_id,
        data_egress_class=provider.data_egress_class,
        connection_type_id=provider.connection_type_id,
        connection_binding_digest=(
            connection["binding_digest"] if connection["kind"] == "bound" else None
        ),
        vector_space_digest=provider.vector_space_digest,
        settings_revision=sealed_route.settings_revision,
        corpus_id=route["corpus_id"],
        corpus_revision=route["corpus_revision"],
    )


def _authority_query_text_inputs(
    request: RelevanceQueryRequest,
) -> tuple[str, ...]:
    if request.request_mode != "authority_query":
        return ()
    query = request.payload["query"]
    return tuple(item["text"] for item in query.get("items", ()))


def _require_mounted_host(
    *,
    app_home: Path,
    plugin_source_roots: Iterable[Path],
    mounted_runtime: MountedPluginRuntime,
) -> tuple[Path, tuple[Path, ...]]:
    if not isinstance(app_home, Path) or isinstance(plugin_source_roots, str | bytes | Path):
        raise ValueError
    resolved_home = resolve_home(app_home)
    roots = tuple(Path(root).expanduser().resolve() for root in plugin_source_roots)
    if (
        mounted_runtime.loading_result_for_host(
            app_home=resolved_home,
            source_roots=roots,
        )
        is not mounted_runtime.loading_result
    ):
        raise ValueError
    return resolved_home, roots


def _require_request_matches_sealed_route(
    request: RelevanceQueryRequest,
    *,
    sealed_route: SealedRelevanceRoute,
) -> None:
    route = request.payload["route"]
    dataset = sealed_route.dataset
    provider = sealed_route.provider
    authority_kind = dataset.authority_mode.kind
    if authority_kind is DomainRecordAuthorityKind.PLUGIN_LOCAL_PROVIDER:
        raise ValueError
    if not (
        (
            authority_kind is DomainRecordAuthorityKind.CORE_LOCAL
            and provider.route_kind is RelevanceRouteKind.HOST_LOCAL_PROJECTION
        )
        or (
            authority_kind is DomainRecordAuthorityKind.EXTERNAL_PROVIDER
            and provider.route_kind is RelevanceRouteKind.AUTHORITY_LOCAL_PROVIDER
        )
    ):
        raise ValueError
    expected_settings: dict[str, object] = (
        {"kind": "none"}
        if sealed_route.settings_revision is None
        else {"kind": "revision", "revision": sealed_route.settings_revision}
    )
    expected_source_runtime: dict[str, object] = (
        {"kind": "none"}
        if sealed_route.source_runtime_artifact_revision is None
        else {
            "kind": "artifact",
            "artifact_digest": sealed_route.source_runtime_artifact_revision,
        }
    )
    expected_connection_kind = (
        "bound" if authority_kind is DomainRecordAuthorityKind.EXTERNAL_PROVIDER else "none"
    )
    exact_fields = {
        "route_kind": provider.route_kind.value,
        "source_plugin_id": dataset.source_plugin_id,
        "source_plugin_version": sealed_route.source_plugin_version,
        "source_manifest_digest": sealed_route.source_manifest_digest,
        "authority_kind": authority_kind.value,
        "authority_mode_id": dataset.authority_mode.id,
        "authority_id": f"{dataset.source_plugin_id}/{dataset.authority_mode.id}",
        "query_mode": provider.query_mode.value,
        "provider_id": provider.provider_id,
        "provider_plugin_id": provider.provider_plugin_id,
        "provider_class": provider.provider_class,
        "provider_plugin_version": provider.provider_plugin_version,
        "provider_manifest_digest": provider.provider_manifest_digest,
        "provider_runtime_artifact_digest": provider.provider_runtime_artifact_digest,
        "contract_id": sealed_route.contract_id,
        "contract_digest": sealed_route.contract_digest,
    }
    if any(route[field_name] != expected for field_name, expected in exact_fields.items()):
        raise ValueError
    if (
        route["source_runtime"] != expected_source_runtime
        or route["settings"] != expected_settings
        or route["connection"]["kind"] != expected_connection_kind
    ):
        raise ValueError
    if route["destination"] != {
        "destination_id": provider.destination_id,
        "egress_class": provider.data_egress_class,
    }:
        raise ValueError
    if provider.query_mode is RelevanceQueryMode.HOST_VECTOR:
        if route["query_space"] != {
            "kind": "vector_space",
            "vector_space_digest": provider.vector_space_digest,
        }:
            raise ValueError
    elif route["query_space"] != {"kind": "provider_private"}:
        raise ValueError


def _invocation_envelope(
    *,
    app_home: Path,
    request: RelevanceQueryRequest,
    sealed_route: SealedRelevanceRoute,
) -> tuple[_InvocationPreparation, CapabilityInvocationRequestEnvelope]:
    caller_plugin_id = request.payload["caller"]["plugin_id"]
    provider = sealed_route.provider
    preparation = _InvocationPreparation(
        app_home=app_home,
        command_name=_RELEVANCE_QUERY_INVOCATION_COMMAND,
        command_origin=_RELEVANCE_QUERY_INVOCATION_ORIGIN,
        command_allowed=True,
        command_reason="specialized relevance query authority admitted.",
        caller_plugin_id=caller_plugin_id,
        capability_name=RELEVANCE_QUERY_CAPABILITY_NAME,
        requested_provider_id=provider.provider_id,
        preparation_state="ready",
    )
    envelope = CapabilityInvocationRequestEnvelope(
        invocation_id=request.operation_id,
        command_name=preparation.command_name,
        command_origin=preparation.command_origin,
        caller_plugin_id=caller_plugin_id,
        capability_name=RELEVANCE_QUERY_CAPABILITY_NAME,
        requested_provider_id=provider.provider_id,
        selected_provider_id=provider.provider_id,
        selected_provider_plugin_id=provider.provider_plugin_id,
        selected_capability_name=RELEVANCE_QUERY_CAPABILITY_NAME,
        selected_risk_class=RELEVANCE_QUERY_REQUIRED_RISK_CLASS.value,
        payload=request.payload,
    )
    return preparation, envelope


def _typed_response(
    invocation: CapabilityProviderInvocationResult,
    *,
    request: RelevanceQueryRequest,
    sealed_route: SealedRelevanceRoute,
) -> RelevanceQueryResponse:
    envelope = invocation.response_envelope
    provider = sealed_route.provider
    if (
        type(envelope) is not CapabilityInvocationResponseEnvelope
        or envelope.invocation_id != request.operation_id
        or envelope.provider_id != provider.provider_id
        or envelope.provider_plugin_id != provider.provider_plugin_id
        or envelope.capability_name != RELEVANCE_QUERY_CAPABILITY_NAME
    ):
        raise ValueError
    response = RelevanceQueryResponse.from_payload(envelope.data)
    validate_relevance_query_response_for_request(request, response)
    return response


def _callback_succeeds(callback: Callable[..., bool], *args: object) -> bool:
    try:
        return callback(*args) is True
    except BaseException:
        return False


def _remaining_seconds(
    request: RelevanceQueryRequest,
    *,
    clock: Callable[[], int],
) -> float:
    now = clock()
    if type(now) is not int:
        raise ValueError
    return (request.payload["deadline_unix_ms"] - now) / 1000.0


def _deadline_expired(
    request: RelevanceQueryRequest,
    *,
    clock: Callable[[], int],
) -> bool:
    try:
        now = clock()
        return type(now) is not int or now >= request.payload["deadline_unix_ms"]
    except BaseException:
        return True


def _wall_clock_unix_ms() -> int:
    return time.time_ns() // 1_000_000


def _validate_wait_seconds(value: float) -> None:
    if type(value) not in {float, int} or isinstance(value, bool):
        raise ValueError("deadline_seconds must be a finite positive number.")
    numeric = float(value)
    if not math.isfinite(numeric) or numeric <= 0:
        raise ValueError("deadline_seconds must be a finite positive number.")


def _result(
    state: RelevanceQueryInvocationState,
    reason: RelevanceQueryInvocationReason,
    *,
    response: RelevanceQueryResponse | None = None,
    completion_proven: bool = False,
    source_refresh_required: bool = False,
) -> RelevanceQueryInvocationResult:
    return RelevanceQueryInvocationResult(
        state=state,
        reason=reason,
        response=response,
        completion_proven=completion_proven,
        source_refresh_required=source_refresh_required,
    )


__all__ = (
    "RelevanceProviderInvocationLane",
    "RelevanceQueryInvocationReason",
    "RelevanceQueryInvocationResult",
    "RelevanceQueryInvocationState",
    "RelevanceQueryNonceConsumer",
    "RelevanceQueryPreconditionRevalidator",
    "RelevanceQueryResponseRevalidator",
    "RelevanceQueryResponseValidation",
    "invoke_relevance_query",
)
