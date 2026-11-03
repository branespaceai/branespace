from __future__ import annotations

import uuid
from contextlib import closing, contextmanager
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Literal

from branespace.app.services.agents.runs.core.bindings import (
    PreparedAgentRunBinding,
    prepare_agent_run_surface_binding,
)
from branespace.app.services.agents.runs.core.context import (
    AgentRunBoundModelAttemptResult,
)
from branespace.app.services.agents.runs.core.lifecycle import (
    AgentRunLifecycle,
    initialize_agent_run_lifecycle,
)
from branespace.app.services.agents.runs.core.terminalization import (
    write_failure_terminal,
    write_success_terminal,
)
from branespace.app.services.extensions.runtime import ProviderContractSidecarResult
from branespace.app.services.governance.local_access.command_idempotency import (
    complete_command_idempotency,
    fail_command_idempotency,
    reserve_command_idempotency,
)
from branespace.app.services.models.inference.dtos import (
    BoundModelInferenceInvocationResult,
)
from branespace.data_layer.sqlite.database.manager import (
    connect_existing_database,
    database_path,
)
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.kernel.domain.agents.runs.agent_run_contracts import (
    AgentRunModelRequirementDescriptor,
)
from branespace.kernel.domain.agents.runs.agent_run_facts import (
    agent_run_model_inference_intent_payload_for_initiator,
)
from branespace.kernel.domain.agents.runs.agent_run_primitives import (
    AGENT_RUN_CAPABILITY_NAME,
    AGENT_RUN_EVENT_SOURCE,
    AGENT_RUN_INVOKE_COMMAND,
    AGENT_RUN_MODEL_INFERENCE_INTENT_EVENT_TYPE,
    agent_run_execution_profile_is_contextual,
)
from branespace.kernel.domain.agents.runs.capability_invocation_traces import (
    CAPABILITY_INVOCATION_SUCCEEDED_REASON,
    CAPABILITY_INVOCATION_TRACE_EVENT_SOURCE,
    CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,
    capability_invocation_trace_payload,
)
from branespace.kernel.domain.governance.command_idempotency import (
    CommandIdempotencyRecord,
    CommandIdempotencyScope,
    command_idempotency_request_digest,
)
from branespace.kernel.domain.governance.commands import LOCAL_HTTP_COMMAND_ORIGIN
from branespace.kernel.domain.governance.permissions import RiskClass
from branespace.kernel.domain.models.model_inference import (
    MODEL_INFER_CAPABILITY_NAME,
    MODEL_INFER_REQUEST_SCHEMA_ID,
    MODEL_INFER_RESPONSE_SCHEMA_ID,
)
from branespace.kernel.domain.models.model_inference_authority import (
    MODEL_INFER_AUTHORITY_SCOPE_SCHEMA_ID,
)
from branespace.kernel.domain.models.model_inference_contextual import (
    MODEL_INFER_CONTEXTUAL_CONTRACT_DIGEST,
    MODEL_INFER_CONTEXTUAL_CONTRACT_ID,
    MODEL_INFER_CONTEXTUAL_REQUEST_SCHEMA_ID,
    MODEL_INFER_CONTRACT_STEWARD_PLUGIN_ID,
)
from branespace.kernel.domain.models.model_invocations import (
    MODEL_INVOCATION_COMPLETED_EVENT_TYPE,
    MODEL_INVOCATION_EVENT_SOURCE,
    MODEL_INVOCATION_STARTED_EVENT_TYPE,
    MODEL_RESPONSE_VALID_REASON,
    model_invocation_started_payload,
    model_invocation_terminal_payload,
)
from tests.support.agents.runs.bindings import (
    AGENT_PLUGIN_ID,
    AGENT_PROVIDER_ID,
    MODEL_MANIFEST_DIGEST,
    MODEL_PLUGIN_ID,
    MODEL_PROVIDER_ID,
    runtime_snapshot,
)
from tests.support.substrate.home import sqlite_storage_provider

_RESERVED_AT = "2026-08-24T00:00:00Z"
_FINALIZED_AT = "2026-08-24T00:00:01Z"
_EXPIRES_AT = "2099-08-25T00:00:00Z"
_CONTEXTUAL_RUNTIME_ARTIFACT_REVISION = "sha256:" + ("9" * 64)


@dataclass(frozen=True, slots=True)
class CanonicalAgentRunFixture:
    app_home: Path
    prepared: PreparedAgentRunBinding
    invocation_id: str
    lifecycle: AgentRunLifecycle
    scope: CommandIdempotencyScope
    idempotency_key: str
    reservation: CommandIdempotencyRecord
    storage_provider: object | None = None


@dataclass(frozen=True, slots=True)
class CanonicalAgentRunResult:
    fixture: CanonicalAgentRunFixture
    child_model_invocation_id: str
    model_terminal_event_id: str
    outer_trace_event_id: str
    outer_trace_event_sequence: int
    idempotency_record: CommandIdempotencyRecord

    @property
    def invocation_id(self) -> str:
        return self.fixture.invocation_id

    @property
    def lifecycle(self) -> AgentRunLifecycle:
        return self.fixture.lifecycle


def begin_canonical_agent_run(
    *,
    app_home: Path,
    authority_scope: str,
    idempotency_key: str,
    agent_provider_id: str,
    model_provider_id: str,
    model_id: str,
    execution_profile: str,
    request_payload: dict[str, Any],
    storage_provider=None,
) -> CanonicalAgentRunFixture:
    if not idempotency_key.startswith("agent-session-turn-"):
        raise AssertionError("session Agent Run key is not deterministic")
    prepared = _prepared_session_binding(
        agent_provider_id=agent_provider_id,
        model_provider_id=model_provider_id,
        model_id=model_id,
        execution_profile=execution_profile,
    )
    invocation_id = str(uuid.uuid4())
    scope = CommandIdempotencyScope(
        command_name=AGENT_RUN_INVOKE_COMMAND,
        command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
        authority_scope=authority_scope,
        capability_name=AGENT_RUN_CAPABILITY_NAME,
        requested_provider_id=agent_provider_id,
    )
    reservation = reserve_command_idempotency(
        storage_provider=(
            sqlite_storage_provider(app_home) if storage_provider is None else storage_provider
        ),
        scope=scope,
        idempotency_key=idempotency_key,
        request_digest=command_idempotency_request_digest(
            scope=scope,
            payload={
                "agent_provider_id": agent_provider_id,
                "model_provider_id": model_provider_id,
                "model_id": model_id,
                "execution_profile": execution_profile,
                "request": request_payload,
            },
        ),
        selected_provider_id=agent_provider_id,
        invocation_id=invocation_id,
        now=_RESERVED_AT,
        expires_at=_EXPIRES_AT,
    )
    initialized = initialize_agent_run_lifecycle(
        app_home=app_home,
        storage_provider=storage_provider,
        agent_run_invocation_id=invocation_id,
        caller_plugin_id=None,
        initiator=prepared.initiator,
        agent_provider_id=prepared.agent_provider_id,
        agent_provider_plugin_id=prepared.agent_provider_plugin_id,
        model_provider_id=prepared.model_provider_id,
        model_provider_plugin_id=prepared.model_provider_plugin_id,
        selected_model_id=prepared.selected_model_id,
        binding_digest=prepared.binding.digest,
        agent_authority_scope_digest=prepared.authority_scope.digest,
        model_authority_scope_digest=prepared.model_authority_scope.digest,
        execution_profile=prepared.execution_profile,
    )
    if initialized.state != "initialized" or initialized.lifecycle is None:
        raise AssertionError(f"canonical Agent Run did not initialize: {initialized}")
    return CanonicalAgentRunFixture(
        app_home=app_home,
        prepared=prepared,
        invocation_id=invocation_id,
        lifecycle=initialized.lifecycle,
        scope=scope,
        idempotency_key=idempotency_key,
        reservation=reservation.record,
        storage_provider=storage_provider,
    )


def finish_canonical_agent_run(
    fixture: CanonicalAgentRunFixture,
    *,
    outcome: Literal["completed", "failed"],
    finalize_idempotency: bool = True,
) -> CanonicalAgentRunResult:
    attempt = _append_completed_model_attempt(fixture)
    if outcome == "completed":
        terminal = write_success_terminal(
            app_home=fixture.app_home,
            storage_provider=fixture.storage_provider,
            prepared=fixture.prepared,
            lifecycle=fixture.lifecycle,
            agent_run_invocation_id=fixture.invocation_id,
            attempt=attempt,
        )
        if terminal.state != "succeeded" or terminal.trace_event is None:
            raise AssertionError(f"canonical Agent Run did not complete: {terminal}")
        record = (
            complete_command_idempotency(
                storage_provider=(
                    sqlite_storage_provider(fixture.app_home)
                    if fixture.storage_provider is None
                    else fixture.storage_provider
                ),
                expected_reservation=fixture.reservation,
                scope=fixture.scope,
                idempotency_key=fixture.idempotency_key,
                selected_provider_id=fixture.prepared.agent_provider_id,
                invocation_id=fixture.invocation_id,
                trace_event_id=terminal.trace_event.id,
                trace_event_sequence=terminal.trace_event.sequence,
                now=_FINALIZED_AT,
            )
            if finalize_idempotency
            else fixture.reservation
        )
    else:
        terminal = write_failure_terminal(
            app_home=fixture.app_home,
            storage_provider=fixture.storage_provider,
            prepared=fixture.prepared,
            lifecycle=fixture.lifecycle,
            agent_run_invocation_id=fixture.invocation_id,
            failure_reason="agent_provider_failed",
            attempt=attempt,
        )
        if (
            terminal.state != "failed"
            or terminal.reason != "agent_provider_failed"
            or terminal.trace_event is None
        ):
            raise AssertionError(f"canonical Agent Run did not fail: {terminal}")
        record = (
            fail_command_idempotency(
                storage_provider=(
                    sqlite_storage_provider(fixture.app_home)
                    if fixture.storage_provider is None
                    else fixture.storage_provider
                ),
                expected_reservation=fixture.reservation,
                scope=fixture.scope,
                idempotency_key=fixture.idempotency_key,
                selected_provider_id=fixture.prepared.agent_provider_id,
                invocation_id=fixture.invocation_id,
                trace_event_id=terminal.trace_event.id,
                trace_event_sequence=terminal.trace_event.sequence,
                failure_category="agent_run",
                failure_reason="provider_failed",
                now=_FINALIZED_AT,
            )
            if finalize_idempotency
            else fixture.reservation
        )
    assert attempt.terminal_event is not None
    assert attempt.child_model_invocation_id is not None
    assert terminal.trace_event is not None
    return CanonicalAgentRunResult(
        fixture=fixture,
        child_model_invocation_id=attempt.child_model_invocation_id,
        model_terminal_event_id=attempt.terminal_event.id,
        outer_trace_event_id=terminal.trace_event.id,
        outer_trace_event_sequence=terminal.trace_event.sequence,
        idempotency_record=record,
    )


def _prepared_session_binding(
    *,
    agent_provider_id: str,
    model_provider_id: str,
    model_id: str,
    execution_profile: str,
) -> PreparedAgentRunBinding:
    snapshot = runtime_snapshot()
    snapshot = replace(
        snapshot,
        agent_run_model_requirements=(
            AgentRunModelRequirementDescriptor(
                provider_id=AGENT_PROVIDER_ID,
                provider_plugin_id=AGENT_PLUGIN_ID,
                execution_profile=execution_profile,
            ),
        ),
        provider_contract_sidecars=(
            (
                ProviderContractSidecarResult(
                    provider_id=MODEL_PROVIDER_ID,
                    provider_plugin_id=MODEL_PLUGIN_ID,
                    capability_name=MODEL_INFER_CAPABILITY_NAME,
                    activated_manifest_digest=MODEL_MANIFEST_DIGEST,
                    runtime_artifact_revision=(_CONTEXTUAL_RUNTIME_ARTIFACT_REVISION),
                    steward_plugin_id=MODEL_INFER_CONTRACT_STEWARD_PLUGIN_ID,
                    contract_id=MODEL_INFER_CONTEXTUAL_CONTRACT_ID,
                    contract_digest=MODEL_INFER_CONTEXTUAL_CONTRACT_DIGEST,
                ),
            )
            if agent_run_execution_profile_is_contextual(execution_profile)
            else ()
        ),
    )
    return prepare_agent_run_surface_binding(
        runtime_snapshot=snapshot,
        command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
        agent_provider_id=agent_provider_id,
        model_provider_id=model_provider_id,
        model_id=model_id,
        execution_profile=execution_profile,
    )


@contextmanager
def _model_fact_events(fixture):
    if fixture.storage_provider is not None:
        with fixture.storage_provider.session() as session, session.transaction() as scope:
            session.require_participants(scope)
            yield session.events
    else:
        with closing(connect_existing_database(database_path(fixture.app_home))) as connection:
            yield SQLiteEventStore(connection)


def _append_completed_model_attempt(
    fixture: CanonicalAgentRunFixture,
) -> AgentRunBoundModelAttemptResult:
    prepared = fixture.prepared
    child_id = str(uuid.uuid4())
    intent_request_schema_id = (
        MODEL_INFER_CONTEXTUAL_REQUEST_SCHEMA_ID
        if agent_run_execution_profile_is_contextual(prepared.execution_profile)
        else MODEL_INFER_REQUEST_SCHEMA_ID
    )
    common = {
        "invocation_id": child_id,
        "caller_plugin_id": prepared.agent_provider_plugin_id,
        "capability_name": MODEL_INFER_CAPABILITY_NAME,
        "selected_provider_id": prepared.model_provider_id,
        "selected_provider_plugin_id": prepared.model_provider_plugin_id,
        "selected_model_id": prepared.selected_model_id,
        "request_schema_id": intent_request_schema_id,
        "response_schema_id": MODEL_INFER_RESPONSE_SCHEMA_ID,
        "provider_class": prepared.model_authority.provider_class,
        "data_egress_class": prepared.model_authority.data_egress_class,
        "connection_type_id": prepared.model_authority.connection_type_id,
        "authority_scope_schema_id": MODEL_INFER_AUTHORITY_SCOPE_SCHEMA_ID,
        "authority_scope_digest": prepared.model_authority_scope.digest,
        "payload_persisted": False,
        "response_data_persisted": False,
    }
    with _model_fact_events(fixture) as events:
        intent = events.append(
            event_type=AGENT_RUN_MODEL_INFERENCE_INTENT_EVENT_TYPE,
            actor_id=prepared.agent_provider_plugin_id,
            source=AGENT_RUN_EVENT_SOURCE,
            payload=agent_run_model_inference_intent_payload_for_initiator(
                agent_run_invocation_id=fixture.invocation_id,
                child_model_invocation_id=child_id,
                job_id=fixture.lifecycle.job_id,
                run_id=fixture.lifecycle.run_id,
                move_id=fixture.lifecycle.move_id,
                initiator=prepared.initiator,
                agent_provider_id=prepared.agent_provider_id,
                agent_provider_plugin_id=prepared.agent_provider_plugin_id,
                model_provider_id=prepared.model_provider_id,
                model_provider_plugin_id=prepared.model_provider_plugin_id,
                selected_model_id=prepared.selected_model_id,
                binding_digest=prepared.binding.digest,
                agent_authority_scope_digest=prepared.authority_scope.digest,
                model_authority_scope_digest=prepared.model_authority_scope.digest,
                execution_profile=prepared.execution_profile,
                request_schema_id=intent_request_schema_id,
            ),
        )
        started = events.append(
            event_type=MODEL_INVOCATION_STARTED_EVENT_TYPE,
            actor_id=prepared.agent_provider_plugin_id,
            source=MODEL_INVOCATION_EVENT_SOURCE,
            payload=model_invocation_started_payload(
                command_name="kernel.capability_invocations.invoke",
                command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                **common,
            ),
        )
        terminal = events.append(
            event_type=MODEL_INVOCATION_COMPLETED_EVENT_TYPE,
            actor_id=prepared.agent_provider_plugin_id,
            source=MODEL_INVOCATION_EVENT_SOURCE,
            payload=model_invocation_terminal_payload(
                terminal_state="completed",
                terminal_reason=MODEL_RESPONSE_VALID_REASON,
                provider_error_type=None,
                provider_error_reason=None,
                response_error=None,
                usage_summary={},
                provider_trace_summary={},
                **common,
            ),
        )
        trace = events.append(
            event_type=CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,
            actor_id=prepared.agent_provider_plugin_id,
            source=CAPABILITY_INVOCATION_TRACE_EVENT_SOURCE,
            payload=capability_invocation_trace_payload(
                invocation_id=child_id,
                command_name="kernel.capability_invocations.invoke",
                command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
                caller_plugin_id=prepared.agent_provider_plugin_id,
                capability_name=MODEL_INFER_CAPABILITY_NAME,
                requested_provider_id=prepared.model_provider_id,
                selected_provider_id=prepared.model_provider_id,
                selected_provider_plugin_id=prepared.model_provider_plugin_id,
                selected_capability_name=MODEL_INFER_CAPABILITY_NAME,
                selected_risk_class=RiskClass.HIGH.value,
                invocation_state="succeeded",
                invocation_reason=CAPABILITY_INVOCATION_SUCCEEDED_REASON,
                provider_error_type=None,
                provider_error_reason=None,
                response_error=None,
            ),
        )
    return AgentRunBoundModelAttemptResult(
        attempt_state="succeeded",
        provider_result=BoundModelInferenceInvocationResult(
            invocation_state="succeeded",
            invocation_reason=CAPABILITY_INVOCATION_SUCCEEDED_REASON,
            response_envelope=None,
            provider_error_type=None,
            provider_error_reason=None,
            response_error=None,
            trace_state="recorded",
            trace_reason="trace recorded.",
            trace_event_id=trace.id,
            trace_event_sequence=trace.sequence,
        ),
        child_model_invocation_id=child_id,
        intent_event=intent,
        started_event=started,
        terminal_event=terminal,
        trace_event=trace,
    )
