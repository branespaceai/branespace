from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from branespace.app.services.extensions.runtime import PluginRuntimeLoadingResult
from branespace.app.services.governance.capabilities.invocation_preflights import (
    CAPABILITY_INVOCATION_COMMAND,
    LOCAL_HTTP_MODEL_INFERENCE_UNSUPPORTED_REASON,
    generic_capability_invocation_unsupported_reason,
)
from branespace.app.services.governance.capabilities.invocation_traces import (
    CapabilityProviderTracedInvocationResult,
    trace_capability_provider_invocation_result,
)
from branespace.app.services.governance.capabilities.invocations import (
    CapabilityProviderInvocationResult,
    PreparedCapabilityProviderInvocation,
    invoke_prepared_capability_provider,
    prepare_capability_provider_invocation,
)
from branespace.app.services.governance.local_access.command_idempotency import (
    CommandIdempotencyCommandError,
    complete_command_idempotency,
    fail_command_idempotency,
    reserve_command_idempotency,
)
from branespace.kernel.domain.capabilities.capability_invocations import (
    CapabilityInvocationRequestEnvelope,
    CapabilityInvocationResponseEnvelope,
)
from branespace.kernel.domain.governance.command_idempotency import (
    CommandIdempotencyRecord,
    CommandIdempotencyReservationResult,
    CommandIdempotencyReservationState,
    CommandIdempotencyScope,
    command_idempotency_request_digest,
)
from branespace.kernel.domain.governance.commands import LOCAL_HTTP_COMMAND_ORIGIN
from branespace.kernel.domain.models.model_inference import MODEL_INFER_CAPABILITY_NAME
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageProvider

from .dtos import (
    CapabilityInvocationEnvelopeMetadata,
    CapabilityInvocationResponseData,
    LocalHttpCapabilityInvocationResult,
)

IDEMPOTENCY_TTL = timedelta(hours=24)
PROVIDER_INVOCATION_FAILURE_CATEGORY = "provider_invocation"


def utc_now() -> datetime:
    return datetime.now(UTC)


def idempotency_timestamps(clock: Callable[[], datetime]) -> tuple[str, str]:
    now = clock()
    expires_at = now + IDEMPOTENCY_TTL
    return timestamp_string(now), timestamp_string(expires_at)


def timestamp_string(value: datetime) -> str:
    normalized = value.astimezone(UTC).replace(microsecond=0)
    return normalized.isoformat().replace("+00:00", "Z")


def invoke_capability_from_local_http(
    *,
    home: Path | None,
    authority_scope: str,
    idempotency_key: str,
    caller_plugin_id: str,
    capability_name: str,
    payload: Any,
    provider_id: str | None = None,
    plugin_source_roots: Iterable[Path] = (),
    clock: Callable[[], datetime] = utc_now,
    runtime_loading_result: PluginRuntimeLoadingResult | None = None,
    storage_provider: ConversationStorageProvider,
    invoke: Callable[[PreparedCapabilityProviderInvocation], CapabilityProviderInvocationResult]
    | None = None,
) -> LocalHttpCapabilityInvocationResult:
    unsupported_reason = generic_capability_invocation_unsupported_reason(capability_name)
    if unsupported_reason is not None:
        return LocalHttpCapabilityInvocationResult(
            command_name=CAPABILITY_INVOCATION_COMMAND,
            command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
            caller_plugin_id=caller_plugin_id,
            capability_name=capability_name,
            requested_provider_id=provider_id,
            result_state="command_denied",
            result_reason=unsupported_reason,
            idempotency_state=None,
            idempotency_reason=None,
            idempotency_record_state=None,
            idempotency_failure_category=None,
            idempotency_failure_reason=None,
            invocation_state=None,
            invocation_reason=None,
            request_envelope=None,
            response_envelope=None,
            trace_state=None,
            trace_reason=None,
            trace_event_id=None,
            trace_event_sequence=None,
        )

    if capability_name == MODEL_INFER_CAPABILITY_NAME:
        return LocalHttpCapabilityInvocationResult(
            command_name=CAPABILITY_INVOCATION_COMMAND,
            command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
            caller_plugin_id=caller_plugin_id,
            capability_name=capability_name,
            requested_provider_id=provider_id,
            result_state="command_denied",
            result_reason=LOCAL_HTTP_MODEL_INFERENCE_UNSUPPORTED_REASON,
            idempotency_state=None,
            idempotency_reason=None,
            idempotency_record_state=None,
            idempotency_failure_category=None,
            idempotency_failure_reason=None,
            invocation_state=None,
            invocation_reason=None,
            request_envelope=None,
            response_envelope=None,
            trace_state=None,
            trace_reason=None,
            trace_event_id=None,
            trace_event_sequence=None,
        )

    if storage_provider is None:
        raise TypeError("A composed storage interface is required.")
    prepared = prepare_local_http_capability_provider_invocation(
        home=home,
        caller_plugin_id=caller_plugin_id,
        capability_name=capability_name,
        payload=payload,
        provider_id=provider_id,
        plugin_source_roots=plugin_source_roots,
        runtime_loading_result=runtime_loading_result,
        storage_provider=storage_provider,
    )
    preparation = prepared.preparation
    if preparation.preparation_state != "ready":
        return result_from_preparation(preparation=preparation)

    request = prepared.request_envelope
    if not isinstance(request, CapabilityInvocationRequestEnvelope):
        return LocalHttpCapabilityInvocationResult(
            command_name=preparation.command_name,
            command_origin=preparation.command_origin,
            caller_plugin_id=preparation.caller_plugin_id,
            capability_name=preparation.capability_name,
            requested_provider_id=preparation.requested_provider_id,
            result_state="handler_missing",
            result_reason="prepared invocation did not include a request envelope.",
            idempotency_state=None,
            idempotency_reason=None,
            idempotency_record_state=None,
            idempotency_failure_category=None,
            idempotency_failure_reason=None,
            invocation_state=None,
            invocation_reason=None,
            request_envelope=None,
            response_envelope=None,
            trace_state=None,
            trace_reason=None,
            trace_event_id=None,
            trace_event_sequence=None,
        )

    scope = CommandIdempotencyScope(
        command_name=request.command_name,
        command_origin=request.command_origin,
        authority_scope=authority_scope,
        caller_plugin_id=request.caller_plugin_id,
        capability_name=request.capability_name,
        requested_provider_id=request.requested_provider_id,
    )
    request_digest = command_idempotency_request_digest(
        scope=scope,
        payload=request.payload,
    )
    publication = getattr(prepared.runtime_loading_result, "_publication_metadata", None)
    history = getattr(publication, "history", None)
    if history is None or prepared._storage_provider is not storage_provider:
        raise CommandIdempotencyCommandError("Prepared command storage is unavailable.")
    now, expires_at = idempotency_timestamps(clock)
    reservation = reserve_command_idempotency(
        scope=scope,
        idempotency_key=idempotency_key,
        request_digest=request_digest,
        selected_provider_id=request.selected_provider_id,
        invocation_id=request.invocation_id,
        now=now,
        expires_at=expires_at,
        storage_provider=storage_provider,
        expected_history=history,
    )

    if reservation.state is CommandIdempotencyReservationState.RESERVED:
        return invoke_reserved_provider(
            prepared=prepared,
            scope=scope,
            idempotency_key=idempotency_key,
            clock=clock,
            reservation=reservation,
            invoke=invoke,
        )

    return result_from_duplicate_or_conflict(
        preparation=preparation,
        reservation=reservation,
    )


def prepare_local_http_capability_provider_invocation(
    *,
    home: Path | None,
    caller_plugin_id: str,
    capability_name: str,
    payload: Any,
    provider_id: str | None,
    plugin_source_roots: Iterable[Path],
    runtime_loading_result: PluginRuntimeLoadingResult | None = None,
    storage_provider: ConversationStorageProvider,
) -> PreparedCapabilityProviderInvocation:
    if storage_provider is None:
        raise TypeError("A composed storage interface is required.")
    if capability_name == MODEL_INFER_CAPABILITY_NAME:
        from branespace.app.services.models.inference import (
            prepare_model_inference_provider_invocation,
        )

        return prepare_model_inference_provider_invocation(
            home=home,
            caller_plugin_id=caller_plugin_id,
            command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
            payload=payload,
            provider_id=provider_id,
            plugin_source_roots=plugin_source_roots,
            runtime_loading_result=runtime_loading_result,
            storage_provider=storage_provider,
        )

    return prepare_capability_provider_invocation(
        home=home,
        caller_plugin_id=caller_plugin_id,
        capability_name=capability_name,
        command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
        payload=payload,
        provider_id=provider_id,
        plugin_source_roots=plugin_source_roots,
        runtime_loading_result=runtime_loading_result,
        storage_provider=storage_provider,
    )


def invoke_reserved_provider(
    *,
    prepared: Any,
    scope: CommandIdempotencyScope,
    idempotency_key: str,
    clock: Callable[[], datetime],
    reservation: CommandIdempotencyReservationResult,
    invoke: Callable[[PreparedCapabilityProviderInvocation], CapabilityProviderInvocationResult]
    | None = None,
) -> LocalHttpCapabilityInvocationResult:
    invocation_result = (invoke or invoke_prepared_capability_provider)(prepared)
    publication = getattr(prepared.runtime_loading_result, "_publication_metadata", None)
    invocation_result = replace(
        invocation_result,
        _storage_provider=prepared._storage_provider,
        _storage_history=getattr(publication, "history", None),
    )
    traced = trace_capability_provider_invocation_result(invocation_result)
    final_record = finalize_idempotency(
        invocation_result=invocation_result,
        traced=traced,
        expected_reservation=reservation.record,
        scope=scope,
        idempotency_key=idempotency_key,
        now=timestamp_string(clock()),
    )

    succeeded = invocation_result.invocation_state == "succeeded"
    return LocalHttpCapabilityInvocationResult(
        command_name=invocation_result.command_name,
        command_origin=invocation_result.command_origin,
        caller_plugin_id=invocation_result.caller_plugin_id,
        capability_name=invocation_result.capability_name,
        requested_provider_id=invocation_result.requested_provider_id,
        result_state="completed" if succeeded else "failed",
        result_reason=invocation_result.invocation_reason,
        idempotency_state=reservation.state.value,
        idempotency_reason=reservation.reason,
        idempotency_record_state=final_record.state.value,
        idempotency_failure_category=final_record.failure_category,
        idempotency_failure_reason=final_record.failure_reason,
        invocation_state=invocation_result.invocation_state,
        invocation_reason=invocation_result.invocation_reason,
        request_envelope=request_metadata_from_invocation(invocation_result),
        response_envelope=response_data_from_invocation(invocation_result) if succeeded else None,
        trace_state=traced.trace_state,
        trace_reason=traced.trace_reason,
        trace_event_id=traced.trace_event_id,
        trace_event_sequence=traced.trace_event_sequence,
    )


def finalize_idempotency(
    *,
    invocation_result: CapabilityProviderInvocationResult,
    traced: CapabilityProviderTracedInvocationResult,
    expected_reservation: CommandIdempotencyRecord,
    scope: CommandIdempotencyScope,
    idempotency_key: str,
    now: str,
) -> CommandIdempotencyRecord:
    request = invocation_result.request_envelope
    selected_provider_id = (
        request.selected_provider_id
        if isinstance(request, CapabilityInvocationRequestEnvelope)
        else None
    )
    invocation_id = (
        request.invocation_id if isinstance(request, CapabilityInvocationRequestEnvelope) else None
    )
    if invocation_result.invocation_state == "succeeded":
        return complete_command_idempotency(
            storage_provider=invocation_result._storage_provider,
            expected_history=invocation_result._storage_history,
            expected_reservation=expected_reservation,
            scope=scope,
            idempotency_key=idempotency_key,
            selected_provider_id=selected_provider_id,
            invocation_id=invocation_id,
            trace_event_id=traced.trace_event_id,
            trace_event_sequence=traced.trace_event_sequence,
            now=now,
        )

    return fail_command_idempotency(
        storage_provider=invocation_result._storage_provider,
        expected_history=invocation_result._storage_history,
        expected_reservation=expected_reservation,
        scope=scope,
        idempotency_key=idempotency_key,
        selected_provider_id=selected_provider_id,
        invocation_id=invocation_id,
        trace_event_id=traced.trace_event_id,
        trace_event_sequence=traced.trace_event_sequence,
        failure_category=PROVIDER_INVOCATION_FAILURE_CATEGORY,
        failure_reason=invocation_result.invocation_state,
        now=now,
    )


def result_from_preparation(*, preparation: Any) -> LocalHttpCapabilityInvocationResult:
    return LocalHttpCapabilityInvocationResult(
        command_name=preparation.command_name,
        command_origin=preparation.command_origin,
        caller_plugin_id=preparation.caller_plugin_id,
        capability_name=preparation.capability_name,
        requested_provider_id=preparation.requested_provider_id,
        result_state=preparation.preparation_state,
        result_reason=preparation.preparation_reason,
        idempotency_state=None,
        idempotency_reason=None,
        idempotency_record_state=None,
        idempotency_failure_category=None,
        idempotency_failure_reason=None,
        invocation_state=None,
        invocation_reason=None,
        request_envelope=None,
        response_envelope=None,
        trace_state=None,
        trace_reason=None,
        trace_event_id=None,
        trace_event_sequence=None,
    )


def result_from_duplicate_or_conflict(
    *,
    preparation: Any,
    reservation: CommandIdempotencyReservationResult,
) -> LocalHttpCapabilityInvocationResult:
    record = reservation.record
    result_state = (
        "idempotency_conflict"
        if reservation.state is CommandIdempotencyReservationState.CONFLICT
        else reservation.state.value
    )
    return LocalHttpCapabilityInvocationResult(
        command_name=preparation.command_name,
        command_origin=preparation.command_origin,
        caller_plugin_id=preparation.caller_plugin_id,
        capability_name=preparation.capability_name,
        requested_provider_id=preparation.requested_provider_id,
        result_state=result_state,
        result_reason=reservation.reason,
        idempotency_state=reservation.state.value,
        idempotency_reason=reservation.reason,
        idempotency_record_state=record.state.value if record is not None else None,
        idempotency_failure_category=record.failure_category if record is not None else None,
        idempotency_failure_reason=record.failure_reason if record is not None else None,
        invocation_state=None,
        invocation_reason=None,
        request_envelope=None,
        response_envelope=None,
        trace_state=None,
        trace_reason=None,
        trace_event_id=None,
        trace_event_sequence=None,
    )


def request_metadata_from_invocation(
    invocation_result: CapabilityProviderInvocationResult,
) -> CapabilityInvocationEnvelopeMetadata | None:
    request = invocation_result.request_envelope
    if not isinstance(request, CapabilityInvocationRequestEnvelope):
        return None
    return CapabilityInvocationEnvelopeMetadata(
        invocation_id=request.invocation_id,
        selected_provider_id=request.selected_provider_id,
        selected_provider_plugin_id=request.selected_provider_plugin_id,
        selected_capability_name=request.selected_capability_name,
        selected_risk_class=request.selected_risk_class,
    )


def response_data_from_invocation(
    invocation_result: CapabilityProviderInvocationResult,
) -> CapabilityInvocationResponseData | None:
    response = invocation_result.response_envelope
    if not isinstance(response, CapabilityInvocationResponseEnvelope):
        return None
    return CapabilityInvocationResponseData(
        invocation_id=response.invocation_id,
        provider_id=response.provider_id,
        provider_plugin_id=response.provider_plugin_id,
        capability_name=response.capability_name,
        data=response.data,
    )
