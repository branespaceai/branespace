from __future__ import annotations

from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

from branespace.app.services.local_http_capability_invocations import (
    CapabilityInvocationEnvelopeMetadata,
    CapabilityInvocationResponseData,
    LocalHttpCapabilityInvocationResult,
    invoke_capability_from_local_http,
)
from branespace.app.services.plugin_runtime import PluginRuntimeLoadingResult
from branespace.surfaces.http.contracts.capability_invocations import (
    CapabilityInvocationCommandProjection,
    CapabilityInvocationEnvelopeMetadataProjection,
    CapabilityInvocationResponseDataProjection,
)


class AppCapabilityInvocationCommand:
    def __init__(
        self,
        *,
        app_home: Path,
        plugin_source_roots: Iterable[str | Path],
        runtime_loading_result: PluginRuntimeLoadingResult,
    ) -> None:
        self._app_home = app_home
        self._plugin_source_roots = tuple(Path(root) for root in plugin_source_roots)
        self._runtime_loading_result = runtime_loading_result

    def invoke(
        self,
        *,
        authority_scope: str,
        idempotency_key: str,
        caller_plugin_id: str,
        capability_name: str,
        provider_id: str | None,
        payload: Mapping[str, Any],
    ) -> CapabilityInvocationCommandProjection:
        return capability_invocation_command_projection_from_result(
            invoke_capability_from_local_http(
                home=self._app_home,
                authority_scope=authority_scope,
                idempotency_key=idempotency_key,
                caller_plugin_id=caller_plugin_id,
                capability_name=capability_name,
                provider_id=provider_id,
                payload=payload,
                plugin_source_roots=self._plugin_source_roots,
                runtime_loading_result=self._runtime_loading_result,
            )
        )


def capability_invocation_command_projection_from_result(
    result: LocalHttpCapabilityInvocationResult,
) -> CapabilityInvocationCommandProjection:
    return CapabilityInvocationCommandProjection(
        command_name=result.command_name,
        command_origin=result.command_origin,
        caller_plugin_id=result.caller_plugin_id,
        capability_name=result.capability_name,
        requested_provider_id=result.requested_provider_id,
        result_state=result.result_state,
        result_reason=result.result_reason,
        idempotency_state=result.idempotency_state,
        idempotency_reason=result.idempotency_reason,
        idempotency_record_state=result.idempotency_record_state,
        idempotency_failure_category=result.idempotency_failure_category,
        idempotency_failure_reason=result.idempotency_failure_reason,
        invocation_state=result.invocation_state,
        invocation_reason=result.invocation_reason,
        request_envelope=capability_invocation_envelope_metadata_projection(
            result.request_envelope
        ),
        response_envelope=capability_invocation_response_data_projection(result.response_envelope),
        trace_state=result.trace_state,
        trace_reason=result.trace_reason,
        trace_event_id=result.trace_event_id,
        trace_event_sequence=result.trace_event_sequence,
    )


def capability_invocation_envelope_metadata_projection(
    metadata: CapabilityInvocationEnvelopeMetadata | None,
) -> CapabilityInvocationEnvelopeMetadataProjection | None:
    if metadata is None:
        return None
    return CapabilityInvocationEnvelopeMetadataProjection(
        invocation_id=metadata.invocation_id,
        selected_provider_id=metadata.selected_provider_id,
        selected_provider_plugin_id=metadata.selected_provider_plugin_id,
        selected_capability_name=metadata.selected_capability_name,
        selected_risk_class=metadata.selected_risk_class,
    )


def capability_invocation_response_data_projection(
    response: CapabilityInvocationResponseData | None,
) -> CapabilityInvocationResponseDataProjection | None:
    if response is None:
        return None
    return CapabilityInvocationResponseDataProjection(
        invocation_id=response.invocation_id,
        provider_id=response.provider_id,
        provider_plugin_id=response.provider_plugin_id,
        capability_name=response.capability_name,
        data=response.data,
    )
