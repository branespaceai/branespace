from __future__ import annotations

from pydantic import BaseModel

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


class PermissionGrantResponse(BaseModel):
    caller_plugin_id: str
    capability_name: str
    risk_class: str
    granted_by: str | None
    granted_at: str
    status: str
    revoked_by: str | None
    revoked_at: str | None

    @classmethod
    def from_projection(
        cls,
        grant: PermissionGrantProjection,
    ) -> PermissionGrantResponse:
        return cls(
            caller_plugin_id=grant.caller_plugin_id,
            capability_name=grant.capability_name,
            risk_class=grant.risk_class,
            granted_by=grant.granted_by,
            granted_at=grant.granted_at,
            status=grant.status,
            revoked_by=grant.revoked_by,
            revoked_at=grant.revoked_at,
        )


class PermissionGrantListResponse(BaseModel):
    app_home: str
    database_error: str | None
    caller_plugin_id: str | None
    capability_name: str | None
    limit: int
    returned_count: int
    grants: tuple[PermissionGrantResponse, ...]

    @classmethod
    def from_projection(
        cls,
        projection: PermissionGrantListProjection,
    ) -> PermissionGrantListResponse:
        return cls(
            app_home=projection.app_home,
            database_error=projection.database_error,
            caller_plugin_id=projection.caller_plugin_id,
            capability_name=projection.capability_name,
            limit=projection.limit,
            returned_count=projection.returned_count,
            grants=tuple(
                PermissionGrantResponse.from_projection(grant) for grant in projection.grants
            ),
        )


class PermissionGrantAuditEntryResponse(BaseModel):
    sequence: int
    event_id: str
    actor_id: str | None
    source: str
    created_at: str
    action: str
    caller_plugin_id: str
    capability_name: str
    risk_class: str

    @classmethod
    def from_projection(
        cls,
        projection: PermissionGrantAuditEntryProjection,
    ) -> PermissionGrantAuditEntryResponse:
        return cls(
            sequence=projection.sequence,
            event_id=projection.event_id,
            actor_id=projection.actor_id,
            source=projection.source,
            created_at=projection.created_at,
            action=projection.action,
            caller_plugin_id=projection.caller_plugin_id,
            capability_name=projection.capability_name,
            risk_class=projection.risk_class,
        )


class InvalidPermissionGrantAuditEntryResponse(BaseModel):
    sequence: int
    event_id: str
    created_at: str
    event_type: str
    error: str

    @classmethod
    def from_projection(
        cls,
        projection: InvalidPermissionGrantAuditEntryProjection,
    ) -> InvalidPermissionGrantAuditEntryResponse:
        return cls(
            sequence=projection.sequence,
            event_id=projection.event_id,
            created_at=projection.created_at,
            event_type=projection.event_type,
            error=projection.error,
        )


class PermissionGrantAuditListResponse(BaseModel):
    app_home: str
    database_error: str | None
    after_sequence: int
    limit: int
    caller_plugin_id: str | None
    capability_name: str | None
    returned_count: int
    invalid_entry_count: int
    entries: tuple[PermissionGrantAuditEntryResponse, ...]
    invalid_entries: tuple[InvalidPermissionGrantAuditEntryResponse, ...]

    @classmethod
    def from_projection(
        cls,
        projection: PermissionGrantAuditListProjection,
    ) -> PermissionGrantAuditListResponse:
        return cls(
            app_home=projection.app_home,
            database_error=projection.database_error,
            after_sequence=projection.after_sequence,
            limit=projection.limit,
            caller_plugin_id=projection.caller_plugin_id,
            capability_name=projection.capability_name,
            returned_count=projection.returned_count,
            invalid_entry_count=projection.invalid_entry_count,
            entries=tuple(
                PermissionGrantAuditEntryResponse.from_projection(entry)
                for entry in projection.entries
            ),
            invalid_entries=tuple(
                InvalidPermissionGrantAuditEntryResponse.from_projection(invalid_entry)
                for invalid_entry in projection.invalid_entries
            ),
        )


class PermissionDecisionResponse(BaseModel):
    app_home: str
    database_error: str | None
    runtime_lifecycle_error: str | None
    runtime_activation_error: str | None
    runtime_failed_import_count: int
    runtime_failed_entrypoint_count: int
    runtime_failed_provider_validation_count: int
    source_error_count: int
    source_conflict_count: int
    caller_plugin_id: str
    capability_name: str
    decision_available: bool
    allowed: bool | None
    reason: str | None
    provider_status: str
    provider_count: int
    provider_id: str | None
    provider_plugin_id: str | None
    risk_class: str | None
    caller_active: bool
    caller_declares_capability: bool

    @classmethod
    def from_projection(
        cls,
        projection: PermissionDecisionProjection,
    ) -> PermissionDecisionResponse:
        return cls(
            app_home=projection.app_home,
            database_error=projection.database_error,
            runtime_lifecycle_error=projection.runtime_lifecycle_error,
            runtime_activation_error=projection.runtime_activation_error,
            runtime_failed_import_count=projection.runtime_failed_import_count,
            runtime_failed_entrypoint_count=projection.runtime_failed_entrypoint_count,
            runtime_failed_provider_validation_count=(
                projection.runtime_failed_provider_validation_count
            ),
            source_error_count=projection.source_error_count,
            source_conflict_count=projection.source_conflict_count,
            caller_plugin_id=projection.caller_plugin_id,
            capability_name=projection.capability_name,
            decision_available=projection.decision_available,
            allowed=projection.allowed,
            reason=projection.reason,
            provider_status=projection.provider_status,
            provider_count=projection.provider_count,
            provider_id=projection.provider_id,
            provider_plugin_id=projection.provider_plugin_id,
            risk_class=projection.risk_class,
            caller_active=projection.caller_active,
            caller_declares_capability=projection.caller_declares_capability,
        )


class PermissionPromptabilityResponse(BaseModel):
    app_home: str | None
    source_surface: str
    diagnostic_source: str
    caller_plugin_id: str
    capability_name: str
    requested_provider_id: str | None
    selected_provider_id: str | None
    selected_provider_plugin_id: str | None
    selected_capability_name: str | None
    selected_risk_class: str | None
    preflight_state: str
    preflight_reason: str
    admission_state: str | None
    admission_reason: str | None
    permission_allowed: bool | None
    permission_reason: str | None
    caller_active: bool
    caller_declares_capability: bool
    handler_ready: bool | None
    effective_grant_state: str
    promptability: str
    promptability_reason: str
    missing_subject_facts: tuple[str, ...]
    database_error: str | None
    grant_read_error: str | None
    runtime_lifecycle_error: str | None
    runtime_activation_error: str | None
    runtime_failed_import_count: int
    runtime_failed_entrypoint_count: int
    runtime_failed_provider_validation_count: int
    source_error_count: int
    source_conflict_count: int

    @classmethod
    def from_projection(
        cls,
        projection: PermissionPromptabilityProjection,
    ) -> PermissionPromptabilityResponse:
        return cls(
            app_home=projection.app_home,
            source_surface=projection.source_surface,
            diagnostic_source=projection.diagnostic_source,
            caller_plugin_id=projection.caller_plugin_id,
            capability_name=projection.capability_name,
            requested_provider_id=projection.requested_provider_id,
            selected_provider_id=projection.selected_provider_id,
            selected_provider_plugin_id=projection.selected_provider_plugin_id,
            selected_capability_name=projection.selected_capability_name,
            selected_risk_class=projection.selected_risk_class,
            preflight_state=projection.preflight_state,
            preflight_reason=projection.preflight_reason,
            admission_state=projection.admission_state,
            admission_reason=projection.admission_reason,
            permission_allowed=projection.permission_allowed,
            permission_reason=projection.permission_reason,
            caller_active=projection.caller_active,
            caller_declares_capability=projection.caller_declares_capability,
            handler_ready=projection.handler_ready,
            effective_grant_state=projection.effective_grant_state,
            promptability=projection.promptability,
            promptability_reason=projection.promptability_reason,
            missing_subject_facts=projection.missing_subject_facts,
            database_error=projection.database_error,
            grant_read_error=projection.grant_read_error,
            runtime_lifecycle_error=projection.runtime_lifecycle_error,
            runtime_activation_error=projection.runtime_activation_error,
            runtime_failed_import_count=projection.runtime_failed_import_count,
            runtime_failed_entrypoint_count=projection.runtime_failed_entrypoint_count,
            runtime_failed_provider_validation_count=(
                projection.runtime_failed_provider_validation_count
            ),
            source_error_count=projection.source_error_count,
            source_conflict_count=projection.source_conflict_count,
        )


class PermissionRecoveryResponse(BaseModel):
    recovery_state: str
    recovery_reason: str
    caller_plugin_id: str
    capability_name: str
    selected_provider_id: str | None
    selected_risk_class: str | None
    promptability: str
    promptability_reason: str
    effective_grant_state_before: str
    grant_status: str | None
    granted_by: str | None
    granted_at: str | None
    already_granted: bool
    reactivated: bool

    @classmethod
    def from_projection(
        cls,
        projection: PermissionRecoveryProjection,
    ) -> PermissionRecoveryResponse:
        return cls(
            recovery_state=projection.recovery_state,
            recovery_reason=projection.recovery_reason,
            caller_plugin_id=projection.caller_plugin_id,
            capability_name=projection.capability_name,
            selected_provider_id=projection.selected_provider_id,
            selected_risk_class=projection.selected_risk_class,
            promptability=projection.promptability,
            promptability_reason=projection.promptability_reason,
            effective_grant_state_before=projection.effective_grant_state_before,
            grant_status=projection.grant_status,
            granted_by=projection.granted_by,
            granted_at=projection.granted_at,
            already_granted=projection.already_granted,
            reactivated=projection.reactivated,
        )
