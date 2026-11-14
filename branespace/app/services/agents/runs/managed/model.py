"""Closed managed model-dispatch and prior-attempt evidence phases.

Every return is tentative until the caller's commit succeeds. No method here
opens a connection, retries a provider, or grants evidence authority from a UUID.
"""

import hashlib
import json

from branespace.app.services.agents.runs.core.context import AgentRunBoundModelAttemptResult
from branespace.app.services.agents.runs.core.model_child import (
    append_model_intent_in_current_transaction,
    append_model_started_in_current_transaction,
    append_model_terminal_and_trace_in_current_transaction,
    bound_provider_result,
    incomplete_attempt,
)
from branespace.app.services.agents.runs.managed.operation import (
    ManagedModelAttemptOwner,
    read_managed_operation,
)
from branespace.app.services.agents.runs.managed.turns import (
    ManagedTurnUnavailable,
    node_registry,
    require_model_authority,
)
from branespace.app.services.agents.sessions.personal.artifacts import require_private_attachments
from branespace.app.services.governance.capabilities.invocations.dtos import (
    CapabilityProviderInvocationResult,
)
from branespace.app.services.models.inference.invocation_events import ModelInvocationEventContext
from branespace.kernel.domain.agents.runs.agent_run_primitives import (
    AGENT_RUN_MODEL_INFERENCE_INTENT_EVENT_TYPE,
    AGENT_RUN_SINGLE_MOVE_CONTEXTUAL_EXECUTION_PROFILE,
)
from branespace.kernel.domain.capabilities.capability_invocations import (
    CapabilityInvocationRequestEnvelope,
)
from branespace.kernel.domain.models.model_inference import (
    MODEL_INFER_REQUEST_SCHEMA_ID,
    ModelInferenceRequest,
    selected_model_id,
)
from branespace.kernel.domain.models.model_inference_contextual import (
    MODEL_INFER_CONTEXTUAL_REQUEST_SCHEMA_ID,
    ContextualModelInferenceRequest,
)
from branespace.kernel.domain.models.model_invocations import (
    MODEL_INVOCATION_COMPLETED_EVENT_TYPE,
    MODEL_INVOCATION_FAILED_EVENT_TYPE,
    MODEL_INVOCATION_RESPONSE_INVALID_EVENT_TYPE,
)
from branespace.kernel.domain.substrate.json_values import to_json_compatible
from branespace.kernel.ports.substrate.events import EventReadWindow
from branespace.kernel.services.agent_runs.event_candidates import read_windows

_DISPATCH = "kernel.agent_run.managed_model_dispatch"
_OBSERVED = "kernel.agent_run.managed_model_observed"
_SOURCE = "kernel.agent_runs"
_TERMINALS = (
    MODEL_INVOCATION_COMPLETED_EVENT_TYPE,
    MODEL_INVOCATION_FAILED_EVENT_TYPE,
    MODEL_INVOCATION_RESPONSE_INVALID_EVENT_TYPE,
)


def request_digest(request):
    return (
        "sha256:"
        + hashlib.sha256(
            json.dumps(
                {
                    name: to_json_compatible(getattr(request, name))
                    for name in request.__dataclass_fields__
                },
                sort_keys=True,
                separators=(",", ":"),
                ensure_ascii=True,
            ).encode()
        ).hexdigest()
    )


def model_context(operation, request):
    """Rebuild provider risk and scope from canonical registration, never the node label."""
    facts = operation.facts
    if type(request) is not CapabilityInvocationRequestEnvelope:
        raise ManagedTurnUnavailable("Managed model request is invalid.")
    expected = {
        "command_name": "kernel.capability_invocations.invoke",
        "command_origin": "managed.http",
        "caller_plugin_id": facts.agent_provider_plugin_id,
        "capability_name": "model.infer",
        "requested_provider_id": facts.model_provider_id,
        "selected_provider_id": facts.model_provider_id,
        "selected_provider_plugin_id": facts.model_provider_plugin_id,
        "selected_capability_name": "model.infer",
        "selected_risk_class": "high",
    }
    contextual = facts.execution_profile == AGENT_RUN_SINGLE_MOVE_CONTEXTUAL_EXECUTION_PROFILE
    parsed = (
        ContextualModelInferenceRequest if contextual else ModelInferenceRequest
    ).from_payload(request.payload)
    if contextual:
        actual = tuple(
            {
                name: item[name]
                for name in (
                    "artifact_id",
                    "artifact_version_id",
                    "content_object_id",
                    "display_name",
                    "media_type",
                    "size_bytes",
                )
            }
            for item in parsed.artifact_inputs
        )
        expected_artifacts = tuple(
            {
                name: getattr(item, name)
                for name in (
                    "artifact_id",
                    "artifact_version_id",
                    "content_object_id",
                    "display_name",
                    "media_type",
                    "size_bytes",
                )
            }
            for item in operation.turn.attachments
        )
        if actual != expected_artifacts:
            raise ManagedTurnUnavailable("Model material differs from the accepted turn.")
    if (
        any(getattr(request, name) != value for name, value in expected.items())
        or selected_model_id(parsed.payload) != facts.selected_model_id
    ):
        raise ManagedTurnUnavailable("Managed model request differs from admitted binding.")
    authority = facts.model_authority_scope
    return ModelInvocationEventContext(
        invocation_id=request.invocation_id,
        command_name=request.command_name,
        command_origin=request.command_origin,
        caller_plugin_id=request.caller_plugin_id,
        capability_name="model.infer",
        selected_provider_id=facts.model_provider_id,
        selected_provider_plugin_id=facts.model_provider_plugin_id,
        selected_model_id=facts.selected_model_id,
        request_schema_id=MODEL_INFER_CONTEXTUAL_REQUEST_SCHEMA_ID
        if contextual
        else MODEL_INFER_REQUEST_SCHEMA_ID,
        provider_class=authority.payload["provider"]["provider_class"],
        data_egress_class=authority.payload["data_egress"]["class"],
        connection_type_id=authority.payload["connection"]["connection_type_id"],
        authority_scope_schema_id=authority.schema_id,
        authority_scope_digest=authority.digest,
    )


def _require_target(namespace, session, scope, operation, *, new_work):
    session.require_participants(scope)
    namespace.validate_transaction(session, scope)
    stamp = namespace.stamp
    origin = operation.origin
    if (stamp.store_id, stamp.history_id) != (origin.store_id, origin.history_id) or (
        new_work and stamp.generation != origin.service_generation
    ):
        raise ManagedTurnUnavailable("Managed operation target or generation differs.")


def begin_model_in_transaction(
    *,
    session,
    scope,
    namespace,
    job_id,
    request,
    registered_current,
    node_revision,
    node_proof,
    evidence_proof,
    retained_authority_id,
    retained_authority_revision,
    app_home=None,
):
    """Stage one model dispatch under the already retained origin-attempt authority."""
    from .contracts import ManagedModelDispatch

    operation = read_managed_operation(session, scope, job_id=job_id)
    _require_target(namespace, session, scope, operation, new_work=True)
    if operation.turn.state != "running":
        raise ManagedTurnUnavailable("Managed turn no longer admits model dispatch.")
    current = registered_current
    if (
        current.binding != operation.facts.binding
        or current.authority_scope != operation.facts.authority_scope
        or current.model_authority_scope != operation.facts.model_authority_scope
    ):
        raise ManagedTurnUnavailable("Registered runtime contracts changed before dispatch.")
    registry = node_registry(session)
    registry.authenticate_new_work(
        operation.origin.node_id,
        authority_scope=operation.authority,
        credential_id=node_proof.credential_id,
        presented_digest=node_proof.presented_digest,
        expected_revision=node_revision,
        scope=scope,
    )
    session.ownership.require_private_scope(operation.authority.principal_scope)
    if (
        session.conversations.get_private_session(
            operation.turn.conversation_id,
            operation.authority.principal_scope,
        )
        is None
    ):
        raise ManagedTurnUnavailable("Managed conversation ownership changed.")
    require_model_authority(session, operation.facts, scope=scope)
    if operation.turn.attachments:
        if app_home is None:
            raise ManagedTurnUnavailable("Current material authority is unavailable.")
        require_private_attachments(
            app_home,
            session,
            operation.authority.principal_scope,
            operation.turn.attachments,
            record=operation.turn,
        )
    authority = registry.authenticate_prior_attempt(
        retained_authority_id,
        binding=operation.attempt_binding,
        credential_id=evidence_proof.credential_id,
        presented_digest=evidence_proof.presented_digest,
        expected_revision=retained_authority_revision,
        scope=scope,
    )
    prior = read_windows(session.events.read_event_windows, (
        EventReadWindow((AGENT_RUN_MODEL_INFERENCE_INTENT_EVENT_TYPE,), 256,
                       agent_run_invocation_id=operation.origin.operation_id),
    ))
    if any(
        event.payload.get("agent_run_invocation_id") == operation.origin.operation_id
        for event in prior
    ):
        raise ManagedTurnUnavailable(
            "Managed model attempt already has dispatch custody; inspect it."
        )
    context = model_context(operation, request)
    intent = append_model_intent_in_current_transaction(
        session=session,
        scope=scope,
        context=context,
        intent_payload=operation.intent_payload(request.invocation_id),
    )
    started = append_model_started_in_current_transaction(
        session=session, scope=scope, context=context
    )
    session.events.append_in_current_transaction(
        scope=scope,
        event_type=_DISPATCH,
        source=_SOURCE,
        actor_id=operation.facts.agent_provider_plugin_id,
        payload={
            "schema_version": 1,
            "operation_id": operation.origin.operation_id,
            "attempt_id": operation.origin.attempt_id,
            "child_id": request.invocation_id,
            "request_digest": request_digest(request),
            "intent_event_id": intent.id,
            "started_event_id": started.id,
            "authority_id": authority.authority_id,
        },
    )
    return ManagedModelDispatch(
        request.invocation_id,
        intent,
        started,
        authority.authority_id,
        authority.revision,
    )


def finish_model_in_transaction(
    *,
    session,
    scope,
    namespace,
    job_id,
    dispatch,
    result,
    evidence_proof,
):
    """Accept exact prior evidence independently of current membership/new-work grants."""
    operation = read_managed_operation(session, scope, job_id=job_id)
    _require_target(namespace, session, scope, operation, new_work=False)
    node_registry(session).authenticate_prior_attempt(
        dispatch.retained_authority_id,
        binding=operation.attempt_binding,
        credential_id=evidence_proof.credential_id,
        presented_digest=evidence_proof.presented_digest,
        expected_revision=dispatch.retained_authority_revision,
        scope=scope,
    )
    ManagedModelAttemptOwner(session, job_id=job_id).require_dispatched_attempt(
        operation.attempt_binding,
        scope=scope,
    )
    if type(result) is not CapabilityProviderInvocationResult:
        raise ManagedTurnUnavailable("Managed result has no typed provider evidence.")
    request = result.request_envelope
    context = model_context(operation, request)
    if result.command_allowed is not True or any(
        getattr(result, name) != getattr(request, name)
        for name in (
            "command_name",
            "command_origin",
            "caller_plugin_id",
            "capability_name",
            "requested_provider_id",
        )
    ):
        raise ManagedTurnUnavailable("Managed result attribution differs from its dispatch.")
    dispatches = session.events.list_events_by_type(
        event_types=(_DISPATCH,), operation_id=operation.origin.operation_id, limit=2
    )
    if len(dispatches) != 1 or dispatches[0].payload != {
        "schema_version": 1,
        "operation_id": operation.origin.operation_id,
        "attempt_id": operation.origin.attempt_id,
        "child_id": request.invocation_id,
        "request_digest": request_digest(request),
        "intent_event_id": dispatch.intent_event.id,
        "started_event_id": dispatch.started_event.id,
        "authority_id": dispatch.retained_authority_id,
    }:
        raise ManagedTurnUnavailable("Managed result differs from the exact dispatched request.")
    if (
        request.invocation_id != dispatch.child_model_invocation_id
        or session.events.get_event(dispatch.intent_event.id) != dispatch.intent_event
        or session.events.get_event(dispatch.started_event.id) != dispatch.started_event
    ):
        raise ManagedTurnUnavailable("Managed result dispatch provenance differs.")
    existing = session.events.list_events_by_type(
        event_types=_TERMINALS, invocation_id=request.invocation_id, limit=1
    )
    if existing:
        raise ManagedTurnUnavailable(
            "Managed model evidence already closed; inspect it without replay."
        )
    if result.invocation_state == "outcome_unknown":
        observations = tuple(
            event
            for event in session.events.list_events_by_type(
                event_types=(_OBSERVED,), operation_id=operation.origin.operation_id
            )
            if event.payload.get("child_id") == request.invocation_id
        )
        if not observations:
            session.events.append_in_current_transaction(
                scope=scope,
                event_type=_OBSERVED,
                source=_SOURCE,
                actor_id=operation.facts.agent_provider_plugin_id,
                payload={
                    "schema_version": 1,
                    "operation_id": operation.origin.operation_id,
                    "attempt_id": operation.origin.attempt_id,
                    "child_id": request.invocation_id,
                    "state": "outcome_unknown",
                    "authority_id": dispatch.retained_authority_id,
                },
            )
        return incomplete_attempt(
            "outcome_unknown",
            child_model_invocation_id=request.invocation_id,
            intent_event=dispatch.intent_event,
            started_event=dispatch.started_event,
        )
    normalized, terminal, trace = append_model_terminal_and_trace_in_current_transaction(
        session=session,
        scope=scope,
        context=context,
        result=result,
    )
    # An earlier uncertain observation remains canonical. Intake of later evidence
    # must not silently authorize rewriting an unknown turn or replaying effects.
    return AgentRunBoundModelAttemptResult(
        attempt_state={
            "succeeded": "succeeded",
            "provider_failed": "failed",
            "response_invalid": "response_invalid",
        }[normalized.invocation_state],
        provider_result=bound_provider_result(normalized, trace=trace),
        child_model_invocation_id=request.invocation_id,
        intent_event=dispatch.intent_event,
        started_event=dispatch.started_event,
        terminal_event=terminal,
        trace_event=trace,
    )
