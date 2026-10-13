from __future__ import annotations

from pathlib import Path

from branespace.app.services.extensions.runtime import (
    MountedPluginRuntime,
    PluginRuntimeLoadingResult,
    current_runtime_loading_result,
)
from branespace.app.services.governance.permissions import (
    InvalidPermissionGrantAuditEntry,
    PermissionDecisionInspectionResult,
    PermissionGrantAuditEntry,
    PermissionGrantAuditListResult,
    PermissionGrantListResult,
    PermissionPromptabilityInspectionResult,
    PermissionRecoveryCommandResult,
    inspect_permission_decision,
    inspect_system_permission_gate_promptability,
    list_permission_grant_audit_entries,
    list_permission_grants,
    recover_system_permission_gate_prompt_from_local_http,
)
from branespace.kernel.domain.governance.commands import LOCAL_HTTP_COMMAND_ORIGIN
from branespace.surfaces.http.features.governance.permissions.contracts import (
    InvalidPermissionGrantAuditEntryProjection,
    PermissionDecisionProjection,
    PermissionGrantAuditEntryProjection,
    PermissionGrantAuditListProjection,
    PermissionGrantListProjection,
    PermissionGrantProjection,
    PermissionPromptabilityProjection,
    PermissionRecoveryProjection,
)


class AppPermissionGrantReader:
    def __init__(self, *, app_home: Path, storage_provider=None) -> None:
        self._app_home = app_home
        self._storage_provider = storage_provider

    def list_permission_grants(
        self,
        *,
        caller_plugin_id: str | None,
        capability_name: str | None,
        limit: int,
    ) -> PermissionGrantListProjection:
        return permission_grant_list_projection_from_result(
            list_permission_grants(
                home=self._app_home,
                storage_provider=self._storage_provider,
                caller_plugin_id=caller_plugin_id,
                capability_name=capability_name,
                limit=limit,
            )
        )


class AppPermissionGrantAuditReader:
    def __init__(self, *, app_home: Path, storage_provider=None) -> None:
        self._app_home = app_home
        self._storage_provider = storage_provider

    def list_audit_entries(
        self,
        *,
        after_sequence: int,
        limit: int,
        caller_plugin_id: str | None,
        capability_name: str | None,
    ) -> PermissionGrantAuditListProjection:
        return permission_grant_audit_list_projection_from_result(
            list_permission_grant_audit_entries(
                home=self._app_home,
                storage_provider=self._storage_provider,
                after_sequence=after_sequence,
                limit=limit,
                caller_plugin_id=caller_plugin_id,
                capability_name=capability_name,
            )
        )


class AppPermissionDecisionReader:
    def __init__(
        self,
        *,
        app_home: Path,
        plugin_source_roots: tuple[str | Path, ...],
        runtime_loading_result: PluginRuntimeLoadingResult | MountedPluginRuntime | None = None,
        storage_provider=None,
    ) -> None:
        self._app_home = app_home
        self._storage_provider = storage_provider
        self._plugin_source_roots = tuple(Path(root) for root in plugin_source_roots)
        self._runtime_loading_result = runtime_loading_result

    def inspect_decision(
        self,
        *,
        caller_plugin_id: str,
        capability_name: str,
    ) -> PermissionDecisionProjection:
        return permission_decision_projection_from_result(
            inspect_permission_decision(
                home=self._app_home,
                storage_provider=self._storage_provider,
                caller_plugin_id=caller_plugin_id,
                capability_name=capability_name,
                plugin_source_roots=self._plugin_source_roots,
                runtime_loading_result=(
                    None
                    if self._runtime_loading_result is None
                    else current_runtime_loading_result(self._runtime_loading_result)
                ),
            )
        )


class AppPermissionPromptabilityReader:
    def __init__(
        self,
        *,
        app_home: Path,
        plugin_source_roots: tuple[str | Path, ...],
        runtime_loading_result: PluginRuntimeLoadingResult | MountedPluginRuntime | None = None,
        storage_provider=None,
    ) -> None:
        self._app_home = app_home
        self._storage_provider = storage_provider
        self._plugin_source_roots = tuple(Path(root) for root in plugin_source_roots)
        self._runtime_loading_result = runtime_loading_result

    def inspect_system_gate(self) -> PermissionPromptabilityProjection:
        return permission_promptability_projection_from_result(
            inspect_system_permission_gate_promptability(
                home=self._app_home,
                storage_provider=self._storage_provider,
                plugin_source_roots=self._plugin_source_roots,
                runtime_loading_result=(
                    None
                    if self._runtime_loading_result is None
                    else current_runtime_loading_result(self._runtime_loading_result)
                ),
            )
        )


class AppPermissionRecoveryCommand:
    def __init__(
        self,
        *,
        app_home: Path,
        plugin_source_roots: tuple[str | Path, ...],
        storage_provider=None,
    ) -> None:
        self._app_home = app_home
        self._storage_provider = storage_provider
        self._plugin_source_roots = tuple(Path(root) for root in plugin_source_roots)

    def recover_system_gate(self) -> PermissionRecoveryProjection:
        return permission_recovery_projection_from_result(
            recover_system_permission_gate_prompt_from_local_http(
                home=self._app_home,
                storage_provider=self._storage_provider,
                plugin_source_roots=self._plugin_source_roots,
                command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
            )
        )


def permission_grant_list_projection_from_result(
    result: PermissionGrantListResult,
) -> PermissionGrantListProjection:
    return PermissionGrantListProjection(
        app_home=str(result.app_home),
        database_error=result.database_error,
        caller_plugin_id=result.caller_plugin_id,
        capability_name=result.capability_name,
        limit=result.limit,
        returned_count=result.returned_count,
        grants=tuple(
            PermissionGrantProjection(
                caller_plugin_id=grant.caller_plugin_id,
                capability_name=grant.capability_name,
                risk_class=grant.risk_class,
                granted_by=grant.granted_by,
                granted_at=grant.granted_at,
                status=grant.status,
                revoked_by=grant.revoked_by,
                revoked_at=grant.revoked_at,
            )
            for grant in result.grants
        ),
    )


def permission_grant_audit_list_projection_from_result(
    result: PermissionGrantAuditListResult,
) -> PermissionGrantAuditListProjection:
    return PermissionGrantAuditListProjection(
        app_home=str(result.app_home),
        database_error=result.database_error,
        after_sequence=result.after_sequence,
        limit=result.limit,
        caller_plugin_id=result.caller_plugin_id,
        capability_name=result.capability_name,
        returned_count=result.returned_count,
        invalid_entry_count=result.invalid_entry_count,
        entries=tuple(
            permission_grant_audit_entry_projection_from_entry(entry) for entry in result.entries
        ),
        invalid_entries=tuple(
            invalid_permission_grant_audit_entry_projection_from_entry(invalid_entry)
            for invalid_entry in result.invalid_entries
        ),
    )


def permission_decision_projection_from_result(
    result: PermissionDecisionInspectionResult,
) -> PermissionDecisionProjection:
    return PermissionDecisionProjection(
        app_home=str(result.app_home),
        database_error=result.database_error,
        runtime_lifecycle_error=result.runtime_lifecycle_error,
        runtime_activation_error=result.runtime_activation_error,
        runtime_failed_import_count=result.runtime_failed_import_count,
        runtime_failed_entrypoint_count=result.runtime_failed_entrypoint_count,
        runtime_failed_provider_validation_count=(result.runtime_failed_provider_validation_count),
        source_error_count=result.source_error_count,
        source_conflict_count=result.source_conflict_count,
        caller_plugin_id=result.caller_plugin_id,
        capability_name=result.capability_name,
        decision_available=result.decision_available,
        allowed=result.allowed,
        reason=result.reason,
        provider_status=result.provider_status,
        provider_count=result.provider_count,
        provider_id=result.provider_id,
        provider_plugin_id=result.provider_plugin_id,
        risk_class=result.risk_class,
        caller_active=result.caller_active,
        caller_declares_capability=result.caller_declares_capability,
    )


def permission_promptability_projection_from_result(
    result: PermissionPromptabilityInspectionResult,
) -> PermissionPromptabilityProjection:
    return PermissionPromptabilityProjection(
        app_home=None if result.app_home is None else str(result.app_home),
        source_surface=result.source_surface,
        diagnostic_source=result.diagnostic_source,
        caller_plugin_id=result.caller_plugin_id,
        capability_name=result.capability_name,
        requested_provider_id=result.requested_provider_id,
        selected_provider_id=result.selected_provider_id,
        selected_provider_plugin_id=result.selected_provider_plugin_id,
        selected_capability_name=result.selected_capability_name,
        selected_risk_class=result.selected_risk_class,
        preflight_state=result.preflight_state,
        preflight_reason=result.preflight_reason,
        admission_state=result.admission_state,
        admission_reason=result.admission_reason,
        permission_allowed=result.permission_allowed,
        permission_reason=result.permission_reason,
        caller_active=result.caller_active,
        caller_declares_capability=result.caller_declares_capability,
        handler_ready=result.handler_ready,
        effective_grant_state=result.effective_grant_state,
        promptability=result.promptability,
        promptability_reason=result.promptability_reason,
        missing_subject_facts=result.missing_subject_facts,
        database_error=result.database_error,
        grant_read_error=result.grant_read_error,
        runtime_lifecycle_error=result.runtime_lifecycle_error,
        runtime_activation_error=result.runtime_activation_error,
        runtime_failed_import_count=result.runtime_failed_import_count,
        runtime_failed_entrypoint_count=result.runtime_failed_entrypoint_count,
        runtime_failed_provider_validation_count=(result.runtime_failed_provider_validation_count),
        source_error_count=result.source_error_count,
        source_conflict_count=result.source_conflict_count,
    )


def permission_recovery_projection_from_result(
    result: PermissionRecoveryCommandResult,
) -> PermissionRecoveryProjection:
    return PermissionRecoveryProjection(
        recovery_state=result.recovery_state,
        recovery_reason=result.recovery_reason,
        caller_plugin_id=result.caller_plugin_id,
        capability_name=result.capability_name,
        selected_provider_id=result.selected_provider_id,
        selected_risk_class=result.selected_risk_class,
        promptability=result.promptability,
        promptability_reason=result.promptability_reason,
        effective_grant_state_before=result.effective_grant_state_before,
        grant_status=result.grant_status,
        granted_by=result.granted_by,
        granted_at=result.granted_at,
        already_granted=result.already_granted,
        reactivated=result.reactivated,
    )


def permission_grant_audit_entry_projection_from_entry(
    entry: PermissionGrantAuditEntry,
) -> PermissionGrantAuditEntryProjection:
    return PermissionGrantAuditEntryProjection(
        sequence=entry.sequence,
        event_id=entry.event_id,
        actor_id=entry.actor_id,
        source=entry.source,
        created_at=entry.created_at,
        action=entry.action,
        caller_plugin_id=entry.caller_plugin_id,
        capability_name=entry.capability_name,
        risk_class=entry.risk_class,
    )


def invalid_permission_grant_audit_entry_projection_from_entry(
    entry: InvalidPermissionGrantAuditEntry,
) -> InvalidPermissionGrantAuditEntryProjection:
    return InvalidPermissionGrantAuditEntryProjection(
        sequence=entry.sequence,
        event_id=entry.event_id,
        created_at=entry.created_at,
        event_type=entry.event_type,
        error=entry.error,
    )
