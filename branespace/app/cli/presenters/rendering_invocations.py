from __future__ import annotations

import json

from branespace.app.cli.presenters.rendering_values import yes_no
from branespace.app.services.agents.conversations import (
    CapabilityInvocationTraceInspectResult,
    MessageCapabilityResultProvenanceRelationResult,
    MessageModelProvenanceRelationResult,
    ModelCapabilityRequestCausalityRelationResult,
    TerminalModelInvocationEventInspectResult,
    TurnStepChainInspectResult,
)
from branespace.app.services.governance.capabilities.invocation_traces import (
    CapabilityInvocationTraceListResult,
    CapabilityProviderTracedInvocationResult,
)
from branespace.app.services.governance.capabilities.invocations import (
    CapabilityProviderInvocationResult,
)
from branespace.kernel.domain.substrate.json_values import to_json_compatible


def model_capability_request_relation_payload(
    relation: ModelCapabilityRequestCausalityRelationResult,
) -> dict[str, object]:
    return {
        "relation_id": relation.relation_id,
        "relation_type": relation.relation_type,
        "source_event_id": relation.source_event_id,
        "created_at": relation.created_at,
        "model_invocation_event_id": relation.model_invocation_event_id,
        "capability_invocation_trace_event_id": relation.capability_invocation_trace_event_id,
        "relation_error": relation.relation_error,
        "model_invocation_event": terminal_model_invocation_event_payload(
            relation.model_invocation_event,
        ),
        "trace_event": capability_invocation_trace_event_payload(
            relation.trace_event,
        ),
    }


def print_turn_step_chain_inspect_result(result: TurnStepChainInspectResult) -> None:
    print(
        json.dumps(
            {
                "app_home": str(result.app_home),
                "database_error": result.database_error,
                "model_invocation_event_id": result.model_invocation_event_id,
                "capability_invocation_trace_event_id": (
                    result.capability_invocation_trace_event_id
                ),
                "capability_result_message_id": result.capability_result_message_id,
                "follow_up_model_invocation_event_id": (result.follow_up_model_invocation_event_id),
                "model_invocation_event": terminal_model_invocation_event_payload(
                    result.model_invocation_event,
                ),
                "trace_event": capability_invocation_trace_event_payload(
                    result.trace_event,
                ),
                "causality_relation_count": result.causality_relation_count,
                "causality_relations": [
                    model_capability_request_relation_payload(relation)
                    for relation in result.causality_relations
                ],
                "causality_diagnostic": result.causality_diagnostic,
                "capability_result_message_relation_ids": list(
                    result.capability_result_message_relation_ids
                ),
                "capability_result_message_ids": list(result.capability_result_message_ids),
                "capability_result_message_selected": (result.capability_result_message_selected),
                "capability_result_message_diagnostic": (
                    result.capability_result_message_diagnostic
                ),
                "follow_up_model_invocation_event": (
                    None
                    if result.follow_up_model_invocation_event is None
                    else terminal_model_invocation_event_payload(
                        result.follow_up_model_invocation_event,
                    )
                ),
                "follow_up_input_relation_ids": list(result.follow_up_input_relation_ids),
                "follow_up_input_message_ids": list(result.follow_up_input_message_ids),
                "follow_up_result_input_message_ids": list(
                    result.follow_up_result_input_message_ids,
                ),
                "follow_up_diagnostic": result.follow_up_diagnostic,
            },
            sort_keys=True,
            separators=(",", ":"),
        )
    )


def capability_result_provenance_relation_payload(
    relation: MessageCapabilityResultProvenanceRelationResult,
) -> dict[str, object]:
    return {
        "relation_id": relation.relation_id,
        "relation_type": relation.relation_type,
        "source_event_id": relation.source_event_id,
        "created_at": relation.created_at,
        "message_id": relation.message_id,
        "trace_event_id": relation.trace_event_id,
        "relation_error": relation.relation_error,
        "trace_event": capability_invocation_trace_event_payload(
            relation.trace_event,
        ),
    }


def provenance_relation_payload(
    relation: MessageModelProvenanceRelationResult,
) -> dict[str, object]:
    return {
        "relation_id": relation.relation_id,
        "relation_type": relation.relation_type,
        "source_event_id": relation.source_event_id,
        "created_at": relation.created_at,
        "message_id": relation.message_id,
        "terminal_event_id": relation.terminal_event_id,
        "relation_error": relation.relation_error,
        "terminal_event": terminal_model_invocation_event_payload(
            relation.terminal_event,
        ),
    }


def capability_invocation_trace_event_payload(
    event: CapabilityInvocationTraceInspectResult,
) -> dict[str, object]:
    return {
        "event_id": event.event_id,
        "found": event.found,
        "event_type": event.event_type,
        "sequence": event.sequence,
        "created_at": event.created_at,
        "invocation_id": event.invocation_id,
        "command_name": event.command_name,
        "command_origin": event.command_origin,
        "caller_plugin_id": event.caller_plugin_id,
        "capability_name": event.capability_name,
        "requested_provider_id": event.requested_provider_id,
        "selected_provider_id": event.selected_provider_id,
        "selected_provider_plugin_id": event.selected_provider_plugin_id,
        "selected_capability_name": event.selected_capability_name,
        "selected_risk_class": event.selected_risk_class,
        "invocation_state": event.invocation_state,
        "invocation_reason": event.invocation_reason,
        "provider_error_type": event.provider_error_type,
        "provider_error_reason": event.provider_error_reason,
        "response_error": event.response_error,
        "payload_persisted": event.payload_persisted,
        "response_data_persisted": event.response_data_persisted,
        "event_error": event.event_error,
    }


def terminal_model_invocation_event_payload(
    event: TerminalModelInvocationEventInspectResult,
) -> dict[str, object]:
    return {
        "event_id": event.event_id,
        "found": event.found,
        "event_type": event.event_type,
        "sequence": event.sequence,
        "created_at": event.created_at,
        "terminal_state": event.terminal_state,
        "caller_plugin_id": event.caller_plugin_id,
        "selected_provider_id": event.selected_provider_id,
        "selected_provider_plugin_id": event.selected_provider_plugin_id,
        "selected_model_id": event.selected_model_id,
        "request_schema_id": event.request_schema_id,
        "response_schema_id": event.response_schema_id,
        "provider_class": event.provider_class,
        "data_egress_class": event.data_egress_class,
        "connection_type_id": event.connection_type_id,
        "authority_scope_schema_id": event.authority_scope_schema_id,
        "authority_scope_digest": event.authority_scope_digest,
        "terminal_reason": event.terminal_reason,
        "event_error": event.event_error,
    }


def print_capability_provider_traced_invocation_result(
    result: CapabilityProviderTracedInvocationResult,
) -> None:
    print_capability_provider_invocation_result(result.invocation_result)
    print(f"trace_state: {result.trace_state}")
    print(f"trace_reason: {result.trace_reason}")
    print(f"trace_event_id: {result.trace_event_id or 'none'}")
    print(f"trace_event_sequence: {result.trace_event_sequence or 'none'}")


def print_capability_invocation_trace_list_result(
    result: CapabilityInvocationTraceListResult,
) -> None:
    print(f"Branespace home: {result.app_home}")
    print(f"Capability invocation traces: {len(result.traces)}")
    print(f"database_error: {result.database_error or 'none'}")
    print(f"after_sequence: {result.after_sequence}")
    print(f"limit: {result.limit}")
    print(f"returned_count: {result.returned_count}")
    print(f"invalid_trace_count: {result.invalid_trace_count}")
    if result.traces:
        print("traces:")
        for trace in result.traces:
            print(f"  - sequence: {trace.sequence}")
            print(f"    event_id: {trace.event_id}")
            print(f"    actor_id: {trace.actor_id or 'none'}")
            print(f"    source: {trace.source}")
            print(f"    created_at: {trace.created_at}")
            print(f"    schema_version: {trace.schema_version}")
            print(f"    invocation_id: {trace.invocation_id or 'none'}")
            print(f"    command_name: {trace.command_name}")
            print(f"    command_origin: {trace.command_origin}")
            if trace.caller_plugin_id is not None:
                print(f"    caller_plugin_id: {trace.caller_plugin_id}")
            else:
                assert trace.initiator is not None
                print(f"    initiator: {json.dumps(dict(trace.initiator), sort_keys=True)}")
            print(f"    capability: {trace.capability_name}")
            print(f"    requested_provider_id: {trace.requested_provider_id or 'none'}")
            print(f"    selected_provider_id: {trace.selected_provider_id or 'none'}")
            print(f"    selected_provider_plugin_id: {trace.selected_provider_plugin_id or 'none'}")
            print(f"    selected_capability: {trace.selected_capability_name or 'none'}")
            print(f"    selected_risk_class: {trace.selected_risk_class or 'none'}")
            print(f"    invocation_state: {trace.invocation_state}")
            print(f"    invocation_reason: {trace.invocation_reason}")
            print(f"    provider_error_type: {trace.provider_error_type or 'none'}")
            print(f"    provider_error_reason: {trace.provider_error_reason or 'none'}")
            print(f"    response_error: {trace.response_error or 'none'}")
            print(f"    payload_persisted: {yes_no(trace.payload_persisted)}")
            print(f"    response_data_persisted: {yes_no(trace.response_data_persisted)}")
    else:
        print("traces: none")
    if result.invalid_traces:
        print("invalid_traces:")
        for invalid_trace in result.invalid_traces:
            print(f"  - sequence: {invalid_trace.sequence}")
            print(f"    event_id: {invalid_trace.event_id}")
            print(f"    created_at: {invalid_trace.created_at}")
            print(f"    error: {invalid_trace.error}")
    else:
        print("invalid_traces: none")


def print_capability_provider_invocation_result(
    result: CapabilityProviderInvocationResult,
) -> None:
    print(f"Branespace home: {result.app_home or 'none'}")
    print(f"Capability invocation: {result.invocation_state}")
    print(f"reason: {result.invocation_reason}")
    print(f"command_name: {result.command_name}")
    print(f"command_origin: {result.command_origin}")
    print(f"command_allowed: {yes_no(result.command_allowed)}")
    print(f"command_reason: {result.command_reason}")
    print(f"caller_plugin_id: {result.caller_plugin_id}")
    print(f"capability: {result.capability_name}")
    print(f"requested_provider_id: {result.requested_provider_id or 'none'}")
    selected = capability_invocation_selected_metadata(result)
    print(f"selected_provider_id: {selected['selected_provider_id'] or 'none'}")
    print(f"selected_provider_plugin_id: {selected['selected_provider_plugin_id'] or 'none'}")
    print(f"selected_capability: {selected['selected_capability_name'] or 'none'}")
    print(f"selected_risk_class: {selected['selected_risk_class'] or 'none'}")
    print(f"provider_error_type: {result.provider_error_type or 'none'}")
    print(f"provider_error_reason: {result.provider_error_reason or 'none'}")
    print(f"response_error: {result.response_error or 'none'}")
    print(f"response_data_json: {response_data_json(result)}")


def capability_invocation_selected_metadata(
    result: CapabilityProviderInvocationResult,
) -> dict[str, str | None]:
    request = result.request_envelope
    if request is not None:
        return {
            "selected_provider_id": getattr(request, "selected_provider_id", None),
            "selected_provider_plugin_id": getattr(
                request,
                "selected_provider_plugin_id",
                None,
            ),
            "selected_capability_name": getattr(request, "selected_capability_name", None),
            "selected_risk_class": getattr(request, "selected_risk_class", None),
        }

    preflight = getattr(result.preparation, "preflight", None)
    return {
        "selected_provider_id": getattr(preflight, "selected_provider_id", None),
        "selected_provider_plugin_id": getattr(
            preflight,
            "selected_provider_plugin_id",
            None,
        ),
        "selected_capability_name": getattr(preflight, "selected_capability_name", None),
        "selected_risk_class": getattr(preflight, "selected_risk_class", None),
    }


def response_data_json(result: CapabilityProviderInvocationResult) -> str:
    if result.response_envelope is None:
        return "none"
    data = to_json_compatible(result.response_envelope.data)
    return json.dumps(data, sort_keys=True, separators=(",", ":"))
