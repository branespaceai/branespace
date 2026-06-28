from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path

from branespace.kernel.domain.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.permissions import RiskClass

from .commands import PermissionGrantCommandError, grant_permission
from .dtos import (
    PermissionPromptabilityInspectionResult,
    PermissionRecoveryCommandResult,
)
from .promptability_queries import (
    EFFECTIVE_GRANT_ABSENT,
    EFFECTIVE_GRANT_REVOKED,
    PROMPTABILITY_DIAGNOSTIC_SOURCE,
    PROMPTABILITY_SOURCE_SURFACE,
    PROMPTABLE,
    SYSTEM_PERMISSION_GATE_PROMPT_CALLER_PLUGIN_ID,
    SYSTEM_PERMISSION_GATE_PROMPT_CAPABILITY_NAME,
    inspect_system_permission_gate_promptability,
)

RECOVERY_RECOVERED = "recovered"
RECOVERY_NOT_RECOVERED = "not_recovered"
RECOVERY_ALLOWED_REASON = "fixed system permission gate promptability recovered"
RECOVERY_NOT_PROMPTABLE_REASON = "permission promptability is not currently recoverable"
RECOVERY_SUBJECT_MISMATCH_REASON = "fixed recovery subject facts did not match"
RECOVERY_COMMAND_ORIGIN_REASON = "permission recovery command is trusted CLI only"


class PermissionRecoveryCommandError(RuntimeError):
    """Raised when trusted CLI permission recovery cannot be attempted."""


def recover_system_permission_gate_prompt(
    *,
    home: Path | None,
    plugin_source_roots: Iterable[Path] = (),
    command_origin: str | None,
    actor_id: str | None = None,
) -> PermissionRecoveryCommandResult:
    if command_origin != LOCAL_CLI_COMMAND_ORIGIN:
        raise PermissionRecoveryCommandError(RECOVERY_COMMAND_ORIGIN_REASON)

    if plugin_source_roots is None:
        plugin_source_roots = ()

    promptability = inspect_system_permission_gate_promptability(
        home=home,
        plugin_source_roots=plugin_source_roots,
    )
    if not recovery_is_allowed(promptability):
        return not_recovered_result(promptability, actor_id=actor_id)

    try:
        grant = grant_permission(
            home=home,
            caller_plugin_id=SYSTEM_PERMISSION_GATE_PROMPT_CALLER_PLUGIN_ID,
            capability_name=SYSTEM_PERMISSION_GATE_PROMPT_CAPABILITY_NAME,
            risk_class=RiskClass.HIGH.value,
            command_origin=command_origin,
            actor_id=actor_id,
        )
    except PermissionGrantCommandError as exc:
        raise PermissionRecoveryCommandError(str(exc)) from exc

    return PermissionRecoveryCommandResult(
        recovery_state=RECOVERY_RECOVERED,
        recovery_reason=RECOVERY_ALLOWED_REASON,
        app_home=promptability.app_home,
        caller_plugin_id=promptability.caller_plugin_id,
        capability_name=promptability.capability_name,
        selected_provider_id=promptability.selected_provider_id,
        selected_risk_class=promptability.selected_risk_class,
        promptability=promptability.promptability,
        promptability_reason=promptability.promptability_reason,
        effective_grant_state_before=promptability.effective_grant_state,
        grant_status=grant.status,
        granted_by=grant.granted_by,
        granted_at=grant.granted_at,
        already_granted=grant.already_granted,
        reactivated=grant.reactivated,
        actor_id=actor_id,
    )


def recovery_is_allowed(result: PermissionPromptabilityInspectionResult) -> bool:
    return (
        result.promptability == PROMPTABLE
        and fixed_recovery_subject_matches(result)
        and result.effective_grant_state in {EFFECTIVE_GRANT_ABSENT, EFFECTIVE_GRANT_REVOKED}
        and not result.missing_subject_facts
        and result.database_error is None
        and result.grant_read_error is None
        and result.runtime_lifecycle_error is None
        and result.runtime_activation_error is None
        and result.runtime_failed_import_count == 0
        and result.runtime_failed_entrypoint_count == 0
        and result.runtime_failed_provider_validation_count == 0
        and result.source_error_count == 0
        and result.source_conflict_count == 0
    )


def fixed_recovery_subject_matches(result: PermissionPromptabilityInspectionResult) -> bool:
    return (
        result.source_surface == PROMPTABILITY_SOURCE_SURFACE
        and result.diagnostic_source == PROMPTABILITY_DIAGNOSTIC_SOURCE
        and result.caller_plugin_id == SYSTEM_PERMISSION_GATE_PROMPT_CALLER_PLUGIN_ID
        and result.capability_name == SYSTEM_PERMISSION_GATE_PROMPT_CAPABILITY_NAME
        and result.requested_provider_id is None
        and result.selected_provider_id is not None
        and result.selected_provider_plugin_id is not None
        and result.selected_capability_name == SYSTEM_PERMISSION_GATE_PROMPT_CAPABILITY_NAME
        and result.selected_risk_class == RiskClass.HIGH.value
    )


def not_recovered_result(
    result: PermissionPromptabilityInspectionResult,
    *,
    actor_id: str | None,
) -> PermissionRecoveryCommandResult:
    recovery_reason = RECOVERY_NOT_PROMPTABLE_REASON
    if result.promptability == PROMPTABLE and not fixed_recovery_subject_matches(result):
        recovery_reason = RECOVERY_SUBJECT_MISMATCH_REASON

    return PermissionRecoveryCommandResult(
        recovery_state=RECOVERY_NOT_RECOVERED,
        recovery_reason=recovery_reason,
        app_home=result.app_home,
        caller_plugin_id=result.caller_plugin_id,
        capability_name=result.capability_name,
        selected_provider_id=result.selected_provider_id,
        selected_risk_class=result.selected_risk_class,
        promptability=result.promptability,
        promptability_reason=result.promptability_reason,
        effective_grant_state_before=result.effective_grant_state,
        grant_status=None,
        granted_by=None,
        granted_at=None,
        already_granted=False,
        reactivated=False,
        actor_id=actor_id,
    )
