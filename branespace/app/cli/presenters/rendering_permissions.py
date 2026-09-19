from __future__ import annotations

from branespace.app.cli.presenters.rendering_values import yes_no
from branespace.app.services.governance.permissions import (
    PermissionDecisionInspectionResult,
    PermissionGrantAuditListResult,
    PermissionGrantListResult,
    PermissionGrantResult,
    PermissionPromptabilityInspectionResult,
    PermissionRecoveryCommandResult,
)
from branespace.app.services.governance.permissions.dtos import (
    PermissionGrantCommandResult,
    PermissionRevokeCommandResult,
)


def print_permission_grant_list_result(result: PermissionGrantListResult) -> None:
    print(f"Branespace home: {result.app_home}")
    print("Filters:")
    print(f"  caller_plugin_id: {result.caller_plugin_id or 'all'}")
    print(f"  capability_name: {result.capability_name or 'all'}")

    if result.database_error is not None:
        print(f"Permission grant registry: unavailable ({result.database_error})")
        return

    print(f"Permission grants: {result.returned_count} returned (limit {result.limit})")
    if not result.grants:
        print("No permission grants found.")
        return

    print("Grants:")
    for grant in result.grants:
        print_permission_grant(grant)


def print_permission_grant_audit_list_result(
    result: PermissionGrantAuditListResult,
) -> None:
    print(f"Branespace home: {result.app_home}")
    print("Filters:")
    print(f"  caller_plugin_id: {result.caller_plugin_id or 'all'}")
    print(f"  capability_name: {result.capability_name or 'all'}")
    print(f"after_sequence: {result.after_sequence}")
    print(f"database_error: {result.database_error or 'none'}")

    print(f"Permission grant audit entries: {len(result.entries)} returned (limit {result.limit})")
    print(f"returned_count: {result.returned_count}")
    print(f"invalid_entry_count: {result.invalid_entry_count}")
    if result.database_error is not None:
        return

    if result.entries:
        print("entries:")
        for entry in result.entries:
            print(f"  - sequence: {entry.sequence}")
            print(f"    event_id: {entry.event_id}")
            print(f"    created_at: {entry.created_at}")
            print(f"    actor_id: {entry.actor_id or 'none'}")
            print(f"    source: {entry.source}")
            print(f"    action: {entry.action}")
            print(f"    caller_plugin_id: {entry.caller_plugin_id}")
            print(f"    capability_name: {entry.capability_name}")
            print(f"    risk_class: {entry.risk_class}")
    else:
        print("entries: none")

    if result.invalid_entries:
        print("invalid_entries:")
        for entry in result.invalid_entries:
            print(f"  - sequence: {entry.sequence}")
            print(f"    event_id: {entry.event_id}")
            print(f"    created_at: {entry.created_at}")
            print(f"    event_type: {entry.event_type}")
            print(f"    error: {entry.error}")
    else:
        print("invalid_entries: none")


def print_permission_grant_command_result(result: PermissionGrantCommandResult) -> None:
    if result.reactivated:
        print(f"Reactivated permission: {result.caller_plugin_id}")
    elif result.already_granted:
        print(f"Permission already granted: {result.caller_plugin_id}")
    else:
        print(f"Granted permission: {result.caller_plugin_id}")
    print(f"capability: {result.capability_name}")
    print(f"risk_class: {result.risk_class}")
    print(f"granted_by: {result.granted_by or 'unknown'}")
    print(f"granted_at: {result.granted_at}")
    print(f"status: {result.status}")
    print(f"revoked_by: {result.revoked_by or 'unknown'}")
    print(f"revoked_at: {result.revoked_at or 'none'}")
    already_granted = "yes" if result.already_granted else "no"
    print(f"already_granted: {already_granted}")
    reactivated = "yes" if result.reactivated else "no"
    print(f"reactivated: {reactivated}")


def print_permission_revoke_command_result(result: PermissionRevokeCommandResult) -> None:
    if result.already_revoked:
        print(f"Permission already revoked: {result.caller_plugin_id}")
    else:
        print(f"Revoked permission: {result.caller_plugin_id}")
    print(f"capability: {result.capability_name}")
    print(f"risk_class: {result.risk_class}")
    print(f"status: {result.status}")
    print(f"revoked_by: {result.revoked_by or 'unknown'}")
    print(f"revoked_at: {result.revoked_at or 'none'}")
    grant_found = "yes" if result.grant_found else "no"
    print(f"grant_found: {grant_found}")
    already_revoked = "yes" if result.already_revoked else "no"
    print(f"already_revoked: {already_revoked}")


def print_permission_recovery_command_result(
    result: PermissionRecoveryCommandResult,
) -> None:
    print(f"Permission recovery: {result.recovery_state}")
    print(f"reason: {result.recovery_reason}")
    print(f"caller_plugin_id: {result.caller_plugin_id}")
    print(f"capability: {result.capability_name}")
    print(f"selected_provider_id: {result.selected_provider_id or 'none'}")
    print(f"selected_risk_class: {result.selected_risk_class or 'none'}")
    print(f"promptability: {result.promptability}")
    print(f"promptability_reason: {result.promptability_reason}")
    print(f"effective_grant_state_before: {result.effective_grant_state_before}")
    print(f"grant_status: {result.grant_status or 'none'}")
    print(f"granted_by: {result.granted_by or 'unknown'}")
    print(f"granted_at: {result.granted_at or 'none'}")
    print(f"already_granted: {yes_no(result.already_granted)}")
    print(f"reactivated: {yes_no(result.reactivated)}")
    if result.actor_id is not None:
        print(f"actor_id: {result.actor_id}")


def print_permission_grant(grant: PermissionGrantResult) -> None:
    print(grant.caller_plugin_id)
    print(f"  capability: {grant.capability_name}")
    print(f"  risk_class: {grant.risk_class}")
    print(f"  granted_by: {grant.granted_by or 'unknown'}")
    print(f"  granted_at: {grant.granted_at}")
    print(f"  status: {grant.status}")
    print(f"  revoked_by: {grant.revoked_by or 'none'}")
    print(f"  revoked_at: {grant.revoked_at or 'none'}")


def print_permission_decision_inspection_result(
    result: PermissionDecisionInspectionResult,
) -> None:
    print(f"Branespace home: {result.app_home}")
    if not result.decision_available:
        print("Permission decision: unavailable")
        print(f"reason: {permission_decision_unavailable_reason(result)}")
    else:
        decision = "allowed" if result.allowed else "denied"
        print(f"Permission decision: {decision}")
        print(f"reason: {result.reason}")

    print(f"caller_plugin_id: {result.caller_plugin_id}")
    print(f"capability: {result.capability_name}")
    print(f"provider_status: {result.provider_status}")
    print(f"provider_count: {result.provider_count}")
    print(f"provider_id: {result.provider_id or 'none'}")
    print(f"provider_plugin_id: {result.provider_plugin_id or 'none'}")
    print(f"risk_class: {result.risk_class or 'none'}")
    print(f"caller_active: {yes_no(result.caller_active)}")
    print(f"caller_declares_capability: {yes_no(result.caller_declares_capability)}")
    print(f"source_error_count: {result.source_error_count}")
    print(f"source_conflict_count: {result.source_conflict_count}")
    print(f"runtime_lifecycle_error: {result.runtime_lifecycle_error or 'none'}")
    print(f"runtime_activation_error: {result.runtime_activation_error or 'none'}")
    print(f"runtime_failed_import_count: {result.runtime_failed_import_count}")
    print(f"runtime_failed_entrypoint_count: {result.runtime_failed_entrypoint_count}")
    print(
        "runtime_failed_provider_validation_count: "
        f"{result.runtime_failed_provider_validation_count}"
    )


def print_permission_promptability_inspection_result(
    result: PermissionPromptabilityInspectionResult,
) -> None:
    print(f"Branespace home: {result.app_home}")
    print(f"Permission promptability: {result.promptability}")
    print(f"reason: {result.promptability_reason}")
    print(f"source_surface: {result.source_surface}")
    print(f"diagnostic_source: {result.diagnostic_source}")
    print(f"caller_plugin_id: {result.caller_plugin_id}")
    print(f"capability: {result.capability_name}")
    print(f"requested_provider_id: {result.requested_provider_id or 'none'}")
    print(f"selected_provider_id: {result.selected_provider_id or 'none'}")
    print(f"selected_provider_plugin_id: {result.selected_provider_plugin_id or 'none'}")
    print(f"selected_capability: {result.selected_capability_name or 'none'}")
    print(f"selected_risk_class: {result.selected_risk_class or 'none'}")
    print(f"preflight_state: {result.preflight_state}")
    print(f"preflight_reason: {result.preflight_reason}")
    print(f"admission_state: {result.admission_state or 'none'}")
    print(f"admission_reason: {result.admission_reason or 'none'}")
    permission_allowed = (
        "none" if result.permission_allowed is None else yes_no(result.permission_allowed)
    )
    print(f"permission_allowed: {permission_allowed}")
    print(f"permission_reason: {result.permission_reason or 'none'}")
    print(f"caller_active: {yes_no(result.caller_active)}")
    print(f"caller_declares_capability: {yes_no(result.caller_declares_capability)}")
    handler_ready = "none" if result.handler_ready is None else yes_no(result.handler_ready)
    print(f"handler_ready: {handler_ready}")
    print(f"effective_grant_state: {result.effective_grant_state}")
    missing = ", ".join(result.missing_subject_facts) if result.missing_subject_facts else "none"
    print(f"missing_subject_facts: {missing}")
    print(f"database_error: {result.database_error or 'none'}")
    print(f"grant_read_error: {result.grant_read_error or 'none'}")
    print(f"runtime_lifecycle_error: {result.runtime_lifecycle_error or 'none'}")
    print(f"runtime_activation_error: {result.runtime_activation_error or 'none'}")
    print(f"runtime_failed_import_count: {result.runtime_failed_import_count}")
    print(f"runtime_failed_entrypoint_count: {result.runtime_failed_entrypoint_count}")
    print(
        "runtime_failed_provider_validation_count: "
        f"{result.runtime_failed_provider_validation_count}"
    )
    print(f"source_error_count: {result.source_error_count}")
    print(f"source_conflict_count: {result.source_conflict_count}")


def permission_decision_unavailable_reason(
    result: PermissionDecisionInspectionResult,
) -> str:
    if result.database_error is not None:
        return f"database unavailable ({result.database_error})"
    if result.runtime_lifecycle_error is not None:
        return f"runtime lifecycle unavailable ({result.runtime_lifecycle_error})"
    if result.runtime_activation_error is not None:
        return f"runtime activation unavailable ({result.runtime_activation_error})"
    if (
        result.runtime_failed_import_count
        + result.runtime_failed_entrypoint_count
        + result.runtime_failed_provider_validation_count
    ) > 0:
        return (
            "runtime loading unavailable "
            f"(failed_import_count={result.runtime_failed_import_count}, "
            f"failed_entrypoint_count={result.runtime_failed_entrypoint_count}, "
            "failed_provider_validation_count="
            f"{result.runtime_failed_provider_validation_count})"
        )
    return "decision unavailable"
