from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from branespace.kernel.domain.agents.runs.agent_run_primitives import (
    AGENT_RUN_SEQUENTIAL_CONVERSATION_CONTEXTUAL_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE,
    AGENT_RUN_SEQUENTIAL_CONVERSATION_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE,
)
from branespace.kernel.domain.governance.permissions import (
    RiskClass,
)
from branespace.kernel.domain.governance.scoped_permissions import (
    ScopedPermissionGrant,
    ScopedPermissionGrantRecord,
    ScopedPermissionGrantStatus,
)
from branespace.kernel.domain.models.model_inference import MODEL_INFER_CAPABILITY_NAME


@dataclass(frozen=True, slots=True)
class AgentRunInvocationResult:
    app_home: Path | None
    command_name: str
    command_origin: str
    command_allowed: bool
    command_reason: str
    initiator_kind: str
    initiator_id: str
    caller_plugin_id: str | None
    requested_agent_provider_id: str
    requested_model_provider_id: str
    selected_model_id: str
    invocation_state: str
    invocation_reason: str
    agent_run_invocation_id: str | None = None
    job_id: str | None = None
    run_id: str | None = None
    move_id: str | None = None
    child_model_invocation_id: str | None = None
    model_invocation_terminal_event_id: str | None = None
    model_input_message_ids: tuple[str, ...] = ()
    response_envelope: Any | None = None
    trace_event_id: str | None = None
    trace_event_sequence: int | None = None


@dataclass(frozen=True, slots=True)
class MemoryAwareAgentRunLaneResult:
    """Content-free exact binding summary for one admitted Memory lane."""

    role: str
    capability_name: str
    provider_id: str
    provider_plugin_id: str
    participant_ordinal: int
    participant_required: bool
    memory_scope_digest: str
    binding_schema_id: str
    binding_digest: str
    authority_scope_schema_id: str
    authority_scope_digest: str


@dataclass(frozen=True, slots=True, kw_only=True)
class MemoryAwareAgentRunInvocationResult(AgentRunInvocationResult):
    """Agent result plus the exact content-free Memory-aware profile identity."""

    execution_profile: str
    agent_provider_plugin_id: str
    model_provider_plugin_id: str
    binding_schema_id: str
    binding_digest: str
    authority_scope_schema_id: str
    authority_scope_digest: str
    model_authority_scope_schema_id: str
    model_authority_scope_digest: str
    runtime_requirement_digest: str
    memory_recall_lanes: tuple[MemoryAwareAgentRunLaneResult, ...]
    memory_observe_lanes: tuple[MemoryAwareAgentRunLaneResult, ...]


@dataclass(frozen=True, slots=True)
class AgentRunAuthorityCommandResult:
    app_home: Path
    operation: str
    caller_plugin_id: str
    capability_name: str
    risk_class: str
    agent_provider_id: str
    agent_provider_plugin_id: str
    model_provider_id: str
    model_provider_plugin_id: str
    selected_model_id: str
    execution_profile: str
    binding_digest: str
    authority_scope_schema_id: str
    authority_scope_digest: str
    model_authority_scope_schema_id: str
    model_authority_scope_digest: str
    status: str
    already_granted: bool = False
    reactivated: bool = False
    grant_found: bool = False
    already_revoked: bool = False


@dataclass(frozen=True, slots=True)
class AgentRunModelAuthorityGrantResult:
    """Content-free state for one exact grant required by an Agent Run profile."""

    kind: str
    state: str
    authority_scope_schema_id: str
    authority_scope_digest: str
    caller_plugin_id: str | None = None
    capability_name: str | None = None
    risk_class: str | None = None
    provider_id: str | None = None
    provider_plugin_id: str | None = None
    model_id: str | None = None
    provider_class: str | None = None
    data_egress_class: str | None = None
    connection_type_id: str | None = None
    grant_revision: int | None = None


@dataclass(frozen=True, slots=True)
class AgentRunModelAuthorityReview:
    """Detached exact selection and canonical grant revisions for explicit consent."""

    app_home: Path
    agent_provider_id: str
    agent_provider_plugin_id: str
    model_provider_id: str
    model_provider_plugin_id: str
    model_id: str
    execution_profile: str
    binding_digest: str
    required_grants: tuple[AgentRunModelAuthorityGrantResult, ...]
    compaction_configuration_revision: str | None = None


@dataclass(frozen=True, slots=True)
class AgentRunModelAuthorityResult:
    """Content-free state for the exact model authority used by a direct Agent Run."""

    app_home: Path
    operation: str
    state: str
    reason: str
    agent_provider_id: str
    agent_provider_plugin_id: str
    model_provider_id: str
    model_provider_plugin_id: str
    model_id: str
    provider_class: str
    data_egress_class: str
    connection_type_id: str | None
    caller_plugin_id: str
    capability_name: str
    risk_class: str
    execution_profile: str
    binding_digest: str
    required_grants: tuple[AgentRunModelAuthorityGrantResult, ...]
    conjunction_active: bool
    already_granted: bool = False
    reactivated: bool = False
    grant_found: bool = False
    already_revoked: bool = False
    review: AgentRunModelAuthorityReview | None = None


@dataclass(frozen=True, slots=True)
class AgentRunInspectionResult:
    app_home: Path
    job_id: str
    inspection_state: str
    inspection_reason: str
    agent_run_invocation_id: str | None
    run_id: str | None
    move_id: str | None
    child_model_invocation_id: str | None
    job_state: str | None
    run_state: str | None
    move_state: str | None
    relation_id: str | None
    outer_trace_event_id: str | None
    failure_closure_event_id: str | None
    errors: tuple[str, ...] = ()


_NATIVE_TOOL_PROFILES = frozenset(
    {
        AGENT_RUN_SEQUENTIAL_CONVERSATION_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE,
        AGENT_RUN_SEQUENTIAL_CONVERSATION_CONTEXTUAL_TOOLS_TRUSTED_HOST_EXECUTION_PROFILE,
    }
)
AUTHORITY_ACTIVE_REASON = "Exact model authorization is active."
AUTHORITY_MISSING_REASON = "Exact model authorization has not been granted."
AUTHORITY_REVOKED_REASON = "Exact model authorization was revoked."


@dataclass(frozen=True, slots=True, repr=False)
class _AuthorityRequirement:
    kind: str
    caller_plugin_id: str
    scope_schema_id: str
    scope: Mapping[str, Any]
    scope_digest: str
    capability_name: str
    risk_class: RiskClass
    provider_id: str
    provider_plugin_id: str
    model_id: str
    provider_class: str
    data_egress_class: str
    connection_type_id: str | None

    def grant(self) -> ScopedPermissionGrant:
        return ScopedPermissionGrant(
            caller_plugin_id=self.caller_plugin_id,
            capability_name=self.capability_name,
            risk_class=self.risk_class,
            authority_scope_schema_id=self.scope_schema_id,
            authority_scope_digest=self.scope_digest,
        )


@dataclass(frozen=True, slots=True, repr=False)
class _AuthoritySelection:
    agent_provider_id: str
    agent_provider_plugin_id: str
    model_provider_id: str
    model_provider_plugin_id: str
    selected_model_id: str
    model_provider_risk_class: RiskClass
    model_provider_class: str
    model_data_egress_class: str
    model_connection_type_id: str | None
    execution_profile: str
    binding_digest: str


@dataclass(frozen=True, slots=True, repr=False)
class _DerivedAgentRunModelAuthority:
    app_home: Path
    selection: _AuthoritySelection
    requirements: tuple[_AuthorityRequirement, ...]
    compaction_configuration_revision: str | None = None


def _all_active(records: Sequence[ScopedPermissionGrantRecord | None]) -> bool:
    return bool(records) and all(
        record is not None and record.status is ScopedPermissionGrantStatus.ACTIVE
        for record in records
    )


def _conjunction_state(records: Sequence[ScopedPermissionGrantRecord | None]) -> str:
    if _all_active(records):
        return "active"
    if any(record is None for record in records):
        return "missing"
    return "revoked"


def _result(
    derived: _DerivedAgentRunModelAuthority,
    *,
    operation: str,
    state: str,
    records: Sequence[ScopedPermissionGrantRecord | None],
    already_granted: bool = False,
    reactivated: bool = False,
    grant_found: bool = False,
    already_revoked: bool = False,
    review: AgentRunModelAuthorityReview | None = None,
) -> AgentRunModelAuthorityResult:
    selection = derived.selection
    reason = {
        "active": AUTHORITY_ACTIVE_REASON,
        "missing": AUTHORITY_MISSING_REASON,
        "revoked": AUTHORITY_REVOKED_REASON,
    }[state]
    tool_aware = selection.execution_profile in _NATIVE_TOOL_PROFILES
    required_grants = tuple(
        AgentRunModelAuthorityGrantResult(
            kind=requirement.kind,
            state=("missing" if record is None else record.status.value),
            authority_scope_schema_id=requirement.scope_schema_id,
            authority_scope_digest=requirement.scope_digest,
            caller_plugin_id=requirement.caller_plugin_id if tool_aware else None,
            capability_name=requirement.capability_name if tool_aware else None,
            risk_class=requirement.risk_class.value if tool_aware else None,
            provider_id=requirement.provider_id if tool_aware else None,
            provider_plugin_id=requirement.provider_plugin_id if tool_aware else None,
            model_id=requirement.model_id if tool_aware else None,
            provider_class=requirement.provider_class if tool_aware else None,
            data_egress_class=requirement.data_egress_class if tool_aware else None,
            connection_type_id=requirement.connection_type_id if tool_aware else None,
        )
        for requirement, record in zip(derived.requirements, records, strict=True)
    )
    return AgentRunModelAuthorityResult(
        app_home=derived.app_home,
        operation=operation,
        state=state,
        reason=reason,
        agent_provider_id=selection.agent_provider_id,
        agent_provider_plugin_id=selection.agent_provider_plugin_id,
        model_provider_id=selection.model_provider_id,
        model_provider_plugin_id=selection.model_provider_plugin_id,
        model_id=selection.selected_model_id,
        provider_class=selection.model_provider_class,
        data_egress_class=selection.model_data_egress_class,
        connection_type_id=selection.model_connection_type_id,
        caller_plugin_id=selection.agent_provider_plugin_id,
        capability_name=MODEL_INFER_CAPABILITY_NAME,
        risk_class=selection.model_provider_risk_class.value,
        execution_profile=selection.execution_profile,
        binding_digest=selection.binding_digest,
        required_grants=required_grants,
        conjunction_active=_all_active(records),
        already_granted=already_granted,
        reactivated=reactivated,
        grant_found=grant_found,
        already_revoked=already_revoked,
        review=review,
    )


def _authority_review(derived, states) -> AgentRunModelAuthorityReview:
    selection = derived.selection
    return AgentRunModelAuthorityReview(
        app_home=derived.app_home,
        agent_provider_id=selection.agent_provider_id,
        agent_provider_plugin_id=selection.agent_provider_plugin_id,
        model_provider_id=selection.model_provider_id,
        model_provider_plugin_id=selection.model_provider_plugin_id,
        model_id=selection.selected_model_id,
        execution_profile=selection.execution_profile,
        binding_digest=selection.binding_digest,
        compaction_configuration_revision=derived.compaction_configuration_revision,
        required_grants=tuple(
            AgentRunModelAuthorityGrantResult(
                kind=requirement.kind,
                state="missing" if record is None else record.status.value,
                authority_scope_schema_id=requirement.scope_schema_id,
                authority_scope_digest=requirement.scope_digest,
                caller_plugin_id=requirement.caller_plugin_id,
                capability_name=requirement.capability_name,
                risk_class=requirement.risk_class.value,
                provider_id=requirement.provider_id,
                provider_plugin_id=requirement.provider_plugin_id,
                model_id=requirement.model_id,
                provider_class=requirement.provider_class,
                data_egress_class=requirement.data_egress_class,
                connection_type_id=requirement.connection_type_id,
                grant_revision=revision,
            )
            for requirement, (record, revision) in zip(derived.requirements, states, strict=True)
        ),
    )
