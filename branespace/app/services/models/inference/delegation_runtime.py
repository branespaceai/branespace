from __future__ import annotations

from collections.abc import Callable, Mapping
from contextlib import closing
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from branespace.app.services.governance.capabilities.invocation_traces import (
    CapabilityProviderTracedInvocationResult,
)
from branespace.app.services.governance.capabilities.invocations import (
    CapabilityProviderInvocationResult,
)
from branespace.data_layer.sqlite.database.manager import (
    connect_existing_database,
    database_path,
)
from branespace.data_layer.sqlite.substrate.branes.store import SQLiteBraneStore
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.substrate.relations.store import SQLiteRelationStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.agents.runs.capability_invocation_traces import (
    CAPABILITY_INVOCATION_PROVIDER_ERROR_TYPE as PROVIDER_FAILED_ERROR_TYPE,
)
from branespace.kernel.domain.agents.runs.capability_invocation_traces import (
    CAPABILITY_INVOCATION_PROVIDER_FAILED_REASON as PROVIDER_FAILED_REASON,
)
from branespace.kernel.domain.agents.runs.capability_invocation_traces import (
    CAPABILITY_INVOCATION_TRACE_EVENT_SOURCE,
    CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,
    CapabilityInvocationTraceValidationError,
    parse_capability_invocation_trace_payload,
)
from branespace.kernel.domain.capabilities.provider_failures import (
    provider_failure_code_or_default,
)
from branespace.kernel.domain.models.model_inference import (
    MODEL_INFER_CAPABILITY_NAME,
    ModelInferenceContractValidationError,
    ModelInferenceRequest,
    selected_model_id,
)
from branespace.kernel.domain.models.model_inference_delegation import (
    MODEL_INFERENCE_DELEGATION_EVENT_SOURCE,
    MODEL_INFERENCE_DELEGATION_INTENT_EVENT_TYPE,
    ModelInferenceDelegationValidationError,
    model_inference_delegation_intent_payload,
    parse_model_inference_delegation_intent_payload,
)
from branespace.kernel.domain.substrate.branes import (
    RelationParticipant,
    RelationTargetType,
)
from branespace.kernel.domain.substrate.events import Event
from branespace.kernel.services.branes.service import BraneRegistryService

from .contracts import CORE_MODEL_INVOCATION_DELEGATED_MODEL_INFERENCE_RELATION_TYPE
from .dtos import BoundModelInferenceInvocationResult
from .invocation_events import (
    MODEL_DELEGATION_PROVENANCE_FAILED_REASON,
    ModelInvocationEventContext,
    record_model_invocation_terminal_event_in_current_transaction,
    record_terminal_event_best_effort,
    terminal_metadata_from_result,
)

BOUND_MODEL_INFERENCE_UNAVAILABLE_REASON = "bound model inference unavailable."
BOUND_MODEL_INFERENCE_FAILED_REASON = "bound model inference did not succeed."
DELEGATION_INTENT_EVENT_ROLE = "delegation_intent_event"
PARENT_MODEL_INVOCATION_EVENT_ROLE = "parent_model_invocation_event"
CHILD_MODEL_INFERENCE_TRACE_EVENT_ROLE = "child_model_inference_trace_event"


@dataclass
class CompositeModelDelegationController:
    app_home: Path
    parent_invocation_id: str
    original_caller_plugin_id: str
    delegator_plugin_id: str
    primary_provider_id: str
    primary_provider_plugin_id: str
    downstream_provider_id: str
    downstream_provider_plugin_id: str
    selected_model_id: str
    execution_profile: str
    binding_digest: str
    _invoke_child: Callable[[Any], CapabilityProviderTracedInvocationResult]
    call_count: int = 0
    violated: bool = False
    intent_event_id: str | None = None
    child_trace_event_id: str | None = None
    child_trace: CapabilityProviderTracedInvocationResult | None = None

    def invoke(self, payload: Any) -> BoundModelInferenceInvocationResult:
        self.call_count += 1
        if self.call_count != 1:
            self.violated = True
            return bound_model_inference_unavailable_result()

        try:
            request = ModelInferenceRequest.from_payload(payload)
        except ModelInferenceContractValidationError:
            self.violated = True
            return bound_model_inference_unavailable_result()
        if selected_model_id(request.payload) != self.selected_model_id:
            self.violated = True
            return bound_model_inference_unavailable_result()

        try:
            intent = record_delegation_intent_event(
                app_home=self.app_home,
                parent_invocation_id=self.parent_invocation_id,
                original_caller_plugin_id=self.original_caller_plugin_id,
                delegator_plugin_id=self.delegator_plugin_id,
                primary_provider_id=self.primary_provider_id,
                primary_provider_plugin_id=self.primary_provider_plugin_id,
                downstream_provider_id=self.downstream_provider_id,
                downstream_provider_plugin_id=self.downstream_provider_plugin_id,
                selected_model_id=self.selected_model_id,
                execution_profile=self.execution_profile,
                binding_digest=self.binding_digest,
            )
        except Exception:
            self.violated = True
            return bound_model_inference_unavailable_result()

        self.intent_event_id = intent.id
        try:
            traced = self._invoke_child(payload)
        except Exception:
            self.violated = True
            return bound_model_inference_unavailable_result()
        self.child_trace = traced
        self.child_trace_event_id = traced.trace_event_id
        return bound_model_inference_result_from_trace(traced)

    @property
    def has_complete_provenance(self) -> bool:
        return (
            not self.violated
            and self.call_count == 1
            and self.intent_event_id is not None
            and self.child_trace_event_id is not None
            and self.child_trace is not None
        )

    @property
    def child_succeeded(self) -> bool:
        return (
            self.child_trace is not None
            and self.child_trace.trace_state == "recorded"
            and self.child_trace.invocation_result.invocation_state == "succeeded"
        )


def record_delegation_intent_event(
    *,
    app_home: Path,
    parent_invocation_id: str,
    original_caller_plugin_id: str,
    delegator_plugin_id: str,
    primary_provider_id: str,
    primary_provider_plugin_id: str,
    downstream_provider_id: str,
    downstream_provider_plugin_id: str,
    selected_model_id: str,
    execution_profile: str,
    binding_digest: str,
) -> Event:
    payload = model_inference_delegation_intent_payload(
        parent_invocation_id=parent_invocation_id,
        original_caller_plugin_id=original_caller_plugin_id,
        delegator_plugin_id=delegator_plugin_id,
        primary_provider_id=primary_provider_id,
        primary_provider_plugin_id=primary_provider_plugin_id,
        downstream_provider_id=downstream_provider_id,
        downstream_provider_plugin_id=downstream_provider_plugin_id,
        selected_model_id=selected_model_id,
        execution_profile=execution_profile,
        binding_digest=binding_digest,
    )
    with closing(connect_existing_database(database_path(app_home))) as connection:
        return SQLiteEventStore(connection).append(
            event_type=MODEL_INFERENCE_DELEGATION_INTENT_EVENT_TYPE,
            actor_id=original_caller_plugin_id,
            source=MODEL_INFERENCE_DELEGATION_EVENT_SOURCE,
            payload=payload,
        )


def finalize_composite_model_delegation(
    *,
    controller: CompositeModelDelegationController,
    context: ModelInvocationEventContext,
    result: CapabilityProviderInvocationResult,
) -> CapabilityProviderInvocationResult:
    if not controller.has_complete_provenance:
        return fail_composite_model_delegation(context=context, result=result)

    terminal_result = result
    if result.invocation_state == "succeeded" and not controller.child_succeeded:
        terminal_result = replace(
            result,
            invocation_state="provider_failed",
            invocation_reason=BOUND_MODEL_INFERENCE_FAILED_REASON,
            response_envelope=None,
            provider_error_type=PROVIDER_FAILED_ERROR_TYPE,
            provider_error_reason=provider_failure_code_or_default(None),
            response_error=None,
        )

    try:
        with closing(connect_existing_database(database_path(controller.app_home))) as connection:
            events = SQLiteEventStore(connection)
            relations = SQLiteRelationStore(connection)
            transactions = SQLiteUnitOfWork(connection)
            registry = BraneRegistryService(
                branes=SQLiteBraneStore(connection),
                relations=relations,
                events=events,
                transactions=transactions,
            )
            with transactions.transaction() as scope:
                intent = require_delegation_intent_event(
                    events=events,
                    event_id=controller.intent_event_id,
                    controller=controller,
                )
                child_trace = require_child_trace_event(
                    events=events,
                    event_id=controller.child_trace_event_id,
                    controller=controller,
                )
                if intent.sequence >= child_trace.sequence:
                    raise ModelInferenceDelegationValidationError(
                        "delegation intent must precede child trace."
                    )

                metadata = terminal_metadata_from_result(terminal_result)
                parent_event = record_model_invocation_terminal_event_in_current_transaction(
                    events=events,
                    context=context,
                    terminal_state=metadata.terminal_state,
                    terminal_reason=metadata.terminal_reason,
                    provider_error_type=metadata.provider_error_type,
                    provider_error_reason=metadata.provider_error_reason,
                    response_error=metadata.response_error,
                )
                if parent_event.sequence <= child_trace.sequence:
                    raise ModelInferenceDelegationValidationError(
                        "parent terminal event must follow child trace."
                    )
                if events.get_event(parent_event.id) != parent_event:
                    raise ModelInferenceDelegationValidationError(
                        "parent terminal event unavailable."
                    )

                participants = delegated_model_inference_relation_participants(
                    parent_model_invocation_event_id=parent_event.id,
                    child_model_inference_trace_event_id=child_trace.id,
                    delegation_intent_event_id=intent.id,
                )
                if (
                    relations.find_relation_by_type_and_participants(
                        relation_type=(
                            CORE_MODEL_INVOCATION_DELEGATED_MODEL_INFERENCE_RELATION_TYPE
                        ),
                        participants=participants,
                    )
                    is not None
                ):
                    raise ModelInferenceDelegationValidationError(
                        "delegation relation already exists."
                    )
                registry.create_relation_in_current_transaction(
                    scope=scope,
                    relation_type=(CORE_MODEL_INVOCATION_DELEGATED_MODEL_INFERENCE_RELATION_TYPE),
                    participants=participants,
                    actor_id=context.caller_plugin_id,
                )
    except Exception:
        return fail_composite_model_delegation(context=context, result=terminal_result)
    return terminal_result


def fail_composite_model_delegation(
    *,
    context: ModelInvocationEventContext,
    result: CapabilityProviderInvocationResult,
) -> CapabilityProviderInvocationResult:
    failed = replace(
        result,
        invocation_state="provider_failed",
        invocation_reason=PROVIDER_FAILED_REASON,
        response_envelope=None,
        provider_error_type=PROVIDER_FAILED_ERROR_TYPE,
        provider_error_reason=provider_failure_code_or_default(result.provider_error_reason),
        response_error=None,
    )
    record_terminal_event_best_effort(
        app_home=context_app_home(result, context),
        context=context,
        result=failed,
        terminal_reason=MODEL_DELEGATION_PROVENANCE_FAILED_REASON,
    )
    return failed


def context_app_home(
    result: CapabilityProviderInvocationResult,
    _context: ModelInvocationEventContext,
) -> Path:
    if result.app_home is None:
        raise ValueError("model invocation result is missing app_home.")
    return result.app_home


def require_delegation_intent_event(
    *,
    events: SQLiteEventStore,
    event_id: str | None,
    controller: CompositeModelDelegationController,
) -> Event:
    if event_id is None:
        raise ModelInferenceDelegationValidationError("delegation intent event missing.")
    event = events.get_event(event_id)
    if event is None:
        raise ModelInferenceDelegationValidationError("delegation intent event not found.")
    if event.event_type != MODEL_INFERENCE_DELEGATION_INTENT_EVENT_TYPE:
        raise ModelInferenceDelegationValidationError("delegation intent event type is invalid.")
    if event.source != MODEL_INFERENCE_DELEGATION_EVENT_SOURCE:
        raise ModelInferenceDelegationValidationError("delegation intent event source is invalid.")
    if event.actor_id != controller.original_caller_plugin_id:
        raise ModelInferenceDelegationValidationError("delegation intent actor is invalid.")
    payload = parse_model_inference_delegation_intent_payload(event.payload)
    expected = model_inference_delegation_intent_payload(
        parent_invocation_id=controller.parent_invocation_id,
        original_caller_plugin_id=controller.original_caller_plugin_id,
        delegator_plugin_id=controller.delegator_plugin_id,
        primary_provider_id=controller.primary_provider_id,
        primary_provider_plugin_id=controller.primary_provider_plugin_id,
        downstream_provider_id=controller.downstream_provider_id,
        downstream_provider_plugin_id=controller.downstream_provider_plugin_id,
        selected_model_id=controller.selected_model_id,
        execution_profile=controller.execution_profile,
        binding_digest=controller.binding_digest,
    )
    if payload != expected:
        raise ModelInferenceDelegationValidationError(
            "delegation intent event does not match operation binding."
        )
    return event


def require_child_trace_event(
    *,
    events: SQLiteEventStore,
    event_id: str | None,
    controller: CompositeModelDelegationController,
) -> Event:
    if event_id is None:
        raise ModelInferenceDelegationValidationError("child trace event missing.")
    event = events.get_event(event_id)
    if event is None:
        raise ModelInferenceDelegationValidationError("child trace event not found.")
    if event.event_type != CAPABILITY_INVOCATION_TRACED_EVENT_TYPE:
        raise ModelInferenceDelegationValidationError("child trace event type is invalid.")
    if event.source != CAPABILITY_INVOCATION_TRACE_EVENT_SOURCE:
        raise ModelInferenceDelegationValidationError("child trace event source is invalid.")
    if event.actor_id != controller.delegator_plugin_id:
        raise ModelInferenceDelegationValidationError("child trace actor is invalid.")
    traced = controller.child_trace
    if traced is None or traced.trace_state != "recorded":
        raise ModelInferenceDelegationValidationError("child trace result is not durably recorded.")
    if traced.trace_event_id != event.id or traced.trace_event_sequence != event.sequence:
        raise ModelInferenceDelegationValidationError(
            "child trace result does not match durable event identity."
        )
    try:
        payload = parse_capability_invocation_trace_payload(event.payload)
    except CapabilityInvocationTraceValidationError as exc:
        raise ModelInferenceDelegationValidationError(
            "child trace event payload is invalid."
        ) from exc
    expected_fields: Mapping[str, Any] = {
        "caller_plugin_id": controller.delegator_plugin_id,
        "capability_name": MODEL_INFER_CAPABILITY_NAME,
        "requested_provider_id": controller.downstream_provider_id,
        "selected_provider_id": controller.downstream_provider_id,
        "selected_provider_plugin_id": controller.downstream_provider_plugin_id,
        "selected_capability_name": MODEL_INFER_CAPABILITY_NAME,
        "invocation_state": traced.invocation_result.invocation_state,
        "payload_persisted": False,
        "response_data_persisted": False,
    }
    if any(payload[field] != value for field, value in expected_fields.items()):
        raise ModelInferenceDelegationValidationError(
            "child trace event does not match operation binding."
        )
    return event


def delegated_model_inference_relation_participants(
    *,
    parent_model_invocation_event_id: str,
    child_model_inference_trace_event_id: str,
    delegation_intent_event_id: str,
) -> tuple[RelationParticipant, RelationParticipant, RelationParticipant]:
    return (
        RelationParticipant(
            role=PARENT_MODEL_INVOCATION_EVENT_ROLE,
            target_type=RelationTargetType.EVENT,
            target_id=parent_model_invocation_event_id,
            position=1,
        ),
        RelationParticipant(
            role=CHILD_MODEL_INFERENCE_TRACE_EVENT_ROLE,
            target_type=RelationTargetType.EVENT,
            target_id=child_model_inference_trace_event_id,
            position=2,
        ),
        RelationParticipant(
            role=DELEGATION_INTENT_EVENT_ROLE,
            target_type=RelationTargetType.EVENT,
            target_id=delegation_intent_event_id,
            position=3,
        ),
    )


def bound_model_inference_unavailable_result() -> BoundModelInferenceInvocationResult:
    return BoundModelInferenceInvocationResult(
        invocation_state="unavailable",
        invocation_reason=BOUND_MODEL_INFERENCE_UNAVAILABLE_REASON,
        response_envelope=None,
        provider_error_type=None,
        provider_error_reason=None,
        response_error=None,
        trace_state="failed",
        trace_reason=BOUND_MODEL_INFERENCE_UNAVAILABLE_REASON,
        trace_event_id=None,
        trace_event_sequence=None,
    )


def bound_model_inference_result_from_trace(
    traced: CapabilityProviderTracedInvocationResult,
) -> BoundModelInferenceInvocationResult:
    invocation = traced.invocation_result
    response_envelope = (
        invocation.response_envelope if invocation.invocation_state == "succeeded" else None
    )
    return BoundModelInferenceInvocationResult(
        invocation_state=invocation.invocation_state,
        invocation_reason=invocation.invocation_reason,
        response_envelope=response_envelope,
        provider_error_type=invocation.provider_error_type,
        provider_error_reason=invocation.provider_error_reason,
        response_error=invocation.response_error,
        trace_state=traced.trace_state,
        trace_reason=traced.trace_reason,
        trace_event_id=traced.trace_event_id,
        trace_event_sequence=traced.trace_event_sequence,
    )
