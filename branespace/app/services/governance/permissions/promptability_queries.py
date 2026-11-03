from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path

from branespace.app.services.extensions.runtime import PluginRuntimeLoadingResult
from branespace.app.services.extensions.runtime.loading.lifetime import runtime_result_scope
from branespace.app.services.governance.capabilities.invocation_preflights import (
    CapabilityInvocationPreflightInspectionResult,
    inspect_capability_invocation_preflight,
)
from branespace.kernel.domain.governance.commands import LOCAL_HTTP_COMMAND_ORIGIN
from branespace.kernel.domain.governance.permissions import (
    PermissionGrantStatus,
    RiskClass,
)
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageProvider
from branespace.kernel.ports.governance.permissions import PermissionGrantReadError

from .dtos import PermissionPromptabilityInspectionResult
from .storage import read_permission_grants

SYSTEM_PERMISSION_GATE_PROMPT_CALLER_PLUGIN_ID = "ai.branespace.system.permission_gate_probe_caller"
SYSTEM_PERMISSION_GATE_PROMPT_CAPABILITY_NAME = "system.permission_gate_probe.observe"
PROMPTABILITY_SOURCE_SURFACE = "local_http"
PROMPTABILITY_DIAGNOSTIC_SOURCE = "local_http_capability_invocation_preflight"
PROMPTABLE = "promptable"
NOT_PROMPTABLE = "not_promptable"
EFFECTIVE_GRANT_ACTIVE = "active"
EFFECTIVE_GRANT_REVOKED = "revoked"
EFFECTIVE_GRANT_ABSENT = "absent"
EFFECTIVE_GRANT_UNAVAILABLE = "unavailable"
EFFECTIVE_GRANT_UNKNOWN = "unknown"
PROMPTABILITY_REQUIRED_REASON = "permission grant required for selected high-risk provider"
PROMPTABILITY_ALREADY_ADMITTED_REASON = "permission already admitted"
PROMPTABILITY_NOT_PERMISSION_DENIED_REASON = "request is not permission-denied"
PROMPTABILITY_SELECTED_METADATA_UNAVAILABLE_REASON = "selected provider metadata unavailable"
PROMPTABILITY_EFFECTIVE_GRANT_UNAVAILABLE_REASON = "effective grant state unavailable"
PROMPTABILITY_CALLER_INACTIVE_REASON = "caller is not active"
PROMPTABILITY_CALLER_REQUIREMENT_MISSING_REASON = "caller does not declare capability"
PROMPTABILITY_DIAGNOSTIC_UNAVAILABLE_REASON = "diagnostic unavailable"
PROMPTABILITY_RISK_NOT_HIGH_REASON = "selected risk class is not high"


def inspect_system_permission_gate_promptability(
    *,
    home: Path | None,
    plugin_source_roots: Iterable[Path] = (),
    runtime_loading_result: PluginRuntimeLoadingResult | None = None,
    storage_provider: ConversationStorageProvider | None = None,
) -> PermissionPromptabilityInspectionResult:
    preflight = inspect_capability_invocation_preflight(
        home=home,
        caller_plugin_id=SYSTEM_PERMISSION_GATE_PROMPT_CALLER_PLUGIN_ID,
        capability_name=SYSTEM_PERMISSION_GATE_PROMPT_CAPABILITY_NAME,
        command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
        provider_id=None,
        plugin_source_roots=plugin_source_roots,
        runtime_loading_result=runtime_loading_result,
        storage_provider=storage_provider,
    )
    with runtime_result_scope(
        preflight.runtime_loading_result, owned=runtime_loading_result is None
    ):
        effective_grant_state, grant_read_error = effective_grant_state_for_preflight(
            preflight,
            storage_provider=storage_provider,
        )
        missing_subject_facts = missing_prompt_subject_facts(
            preflight,
            effective_grant_state=effective_grant_state,
        )
        promptability, promptability_reason = classify_promptability(
            preflight,
            effective_grant_state=effective_grant_state,
            missing_subject_facts=missing_subject_facts,
            effective_grant_read_error=grant_read_error,
        )

        return PermissionPromptabilityInspectionResult(
            app_home=preflight.app_home,
            source_surface=PROMPTABILITY_SOURCE_SURFACE,
            diagnostic_source=PROMPTABILITY_DIAGNOSTIC_SOURCE,
            caller_plugin_id=preflight.caller_plugin_id,
            capability_name=preflight.capability_name,
            requested_provider_id=preflight.requested_provider_id,
            selected_provider_id=preflight.selected_provider_id,
            selected_provider_plugin_id=preflight.selected_provider_plugin_id,
            selected_capability_name=preflight.selected_capability_name,
            selected_risk_class=preflight.selected_risk_class,
            preflight_state=preflight.preflight_state,
            preflight_reason=preflight.preflight_reason,
            admission_state=preflight.admission_state,
            admission_reason=preflight.admission_reason,
            permission_allowed=preflight.permission_allowed,
            permission_reason=preflight.permission_reason,
            caller_active=preflight.caller_active,
            caller_declares_capability=preflight.caller_declares_capability,
            handler_ready=preflight.handler_ready,
            effective_grant_state=effective_grant_state,
            promptability=promptability,
            promptability_reason=promptability_reason,
            missing_subject_facts=missing_subject_facts,
            database_error=preflight.database_error,
            grant_read_error=grant_read_error or preflight.grant_read_error,
            runtime_lifecycle_error=preflight.runtime_lifecycle_error,
            runtime_activation_error=preflight.runtime_activation_error,
            runtime_failed_import_count=preflight.runtime_failed_import_count,
            runtime_failed_entrypoint_count=preflight.runtime_failed_entrypoint_count,
            runtime_failed_provider_validation_count=(
                preflight.runtime_failed_provider_validation_count
            ),
            source_error_count=preflight.source_error_count,
            source_conflict_count=preflight.source_conflict_count,
        )


def effective_grant_state_for_preflight(
    preflight: CapabilityInvocationPreflightInspectionResult,
    *,
    storage_provider: ConversationStorageProvider | None = None,
) -> tuple[str, str | None]:
    if preflight.database_error is not None:
        return EFFECTIVE_GRANT_UNAVAILABLE, None
    if preflight.grant_read_error is not None:
        return EFFECTIVE_GRANT_UNAVAILABLE, preflight.grant_read_error
    if preflight.app_home is None or preflight.selected_risk_class is None:
        return EFFECTIVE_GRANT_UNKNOWN, None
    try:
        selected_risk_class = RiskClass(preflight.selected_risk_class)
    except ValueError:
        return EFFECTIVE_GRANT_UNKNOWN, None

    try:
        grant_records = read_permission_grants(
            preflight.app_home,
            storage_provider=storage_provider,
            runtime_loading_result=preflight.runtime_loading_result,
            caller_plugin_id=preflight.caller_plugin_id,
            capability_name=preflight.capability_name,
        )
    except PermissionGrantReadError as exc:
        return EFFECTIVE_GRANT_UNAVAILABLE, str(exc)

    matching_records = tuple(
        record for record in grant_records if record.risk_class is selected_risk_class
    )
    if any(record.status is PermissionGrantStatus.ACTIVE for record in matching_records):
        return EFFECTIVE_GRANT_ACTIVE, None
    if any(record.status is PermissionGrantStatus.REVOKED for record in matching_records):
        return EFFECTIVE_GRANT_REVOKED, None
    return EFFECTIVE_GRANT_ABSENT, None


def missing_prompt_subject_facts(
    preflight: CapabilityInvocationPreflightInspectionResult,
    *,
    effective_grant_state: str,
) -> tuple[str, ...]:
    missing: list[str] = []
    if preflight.selected_provider_id is None:
        missing.append("selected_provider_id")
    if preflight.selected_provider_plugin_id is None:
        missing.append("selected_provider_plugin_id")
    if preflight.selected_capability_name is None:
        missing.append("selected_capability_name")
    if preflight.selected_risk_class is None:
        missing.append("selected_risk_class")
    if effective_grant_state in {
        EFFECTIVE_GRANT_UNAVAILABLE,
        EFFECTIVE_GRANT_UNKNOWN,
    }:
        missing.append("effective_grant_state")
    return tuple(missing)


def classify_promptability(
    preflight: CapabilityInvocationPreflightInspectionResult,
    *,
    effective_grant_state: str,
    missing_subject_facts: tuple[str, ...],
    effective_grant_read_error: str | None,
) -> tuple[str, str]:
    if (
        preflight.database_error is not None
        or preflight.runtime_lifecycle_error is not None
        or preflight.runtime_activation_error is not None
        or preflight.runtime_failed_import_count
        + preflight.runtime_failed_entrypoint_count
        + preflight.runtime_failed_provider_validation_count
        > 0
        or effective_grant_read_error is not None
    ):
        return NOT_PROMPTABLE, PROMPTABILITY_DIAGNOSTIC_UNAVAILABLE_REASON
    if any(fact != "effective_grant_state" for fact in missing_subject_facts):
        return NOT_PROMPTABLE, PROMPTABILITY_SELECTED_METADATA_UNAVAILABLE_REASON
    if preflight.caller_active is False:
        return NOT_PROMPTABLE, PROMPTABILITY_CALLER_INACTIVE_REASON
    if preflight.caller_declares_capability is False:
        return NOT_PROMPTABLE, PROMPTABILITY_CALLER_REQUIREMENT_MISSING_REASON
    if effective_grant_state in {EFFECTIVE_GRANT_UNAVAILABLE, EFFECTIVE_GRANT_UNKNOWN}:
        return NOT_PROMPTABLE, PROMPTABILITY_EFFECTIVE_GRANT_UNAVAILABLE_REASON
    if preflight.selected_risk_class != RiskClass.HIGH.value:
        return NOT_PROMPTABLE, PROMPTABILITY_RISK_NOT_HIGH_REASON
    if effective_grant_state == EFFECTIVE_GRANT_ACTIVE:
        return NOT_PROMPTABLE, PROMPTABILITY_ALREADY_ADMITTED_REASON
    if (
        preflight.command_allowed
        and preflight.preflight_state == "admission_denied"
        and preflight.admission_state == "denied"
        and preflight.permission_allowed is False
        and effective_grant_state in {EFFECTIVE_GRANT_ABSENT, EFFECTIVE_GRANT_REVOKED}
    ):
        return PROMPTABLE, PROMPTABILITY_REQUIRED_REASON
    return NOT_PROMPTABLE, PROMPTABILITY_NOT_PERMISSION_DENIED_REASON
