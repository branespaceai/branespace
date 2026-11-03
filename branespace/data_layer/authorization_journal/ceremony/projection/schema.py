"""Closed columns for the event-backed current OAuth read model.

Canonical protocol records remain in events. These relations retain native
coordinates, state and exact evidence references; no history snapshot is stored.
"""

HEAD = "oauth_ceremony_heads"
OPERATION = "oauth_ceremony_operations"
APPROVAL = "oauth_ceremony_approvals"
EFFECT = "oauth_ceremony_effects"
CUSTODY = "oauth_ceremony_custody"
VALIDATION = "oauth_ceremony_validations"
QUARANTINE = "oauth_ceremony_quarantines"
DISCONNECT = "oauth_ceremony_disconnects"

COLUMNS = {
    HEAD: (
        "authorization_id",
        "connection_id",
        "authorization_profile_id",
        "initial_operation_id",
        "latest_operation_id",
        "binding_operation_id",
        "lease_operation_id",
        "lease_generation",
        "lease_unresolved",
        "lifecycle_state",
        "lifecycle_revision",
        "lifecycle_event_id",
        "lifecycle_binding_event_id",
        "lifecycle_operation_id",
        "maximum_generation",
        "maximum_generation_event_id",
        "current_custody_id",
        "binding_event_id",
        "binding_digest",
        "pointer_event_id",
        "binding_revision",
        "pointer_revision",
        "last_event_id",
        "current_validation_digest",
        "current_disconnect_operation_id",
        "complete",
    ),
    OPERATION: (
        "operation_id",
        "authorization_id",
        "reservation_event_id",
        "latest_event_id",
        "callback_event_id",
        "operation_kind",
        "stage",
        "state_revision",
        "outcome",
        "prior_custody_id",
        "prior_pointer_event_id",
    ),
    APPROVAL: (
        "approval_id",
        "authorization_id",
        "operation_id",
        "preparation_event_id",
        "latest_event_id",
        "phase",
        "state",
        "state_revision",
        "selection_id",
        "registration_id",
    ),
    EFFECT: (
        "effect_id",
        "authorization_id",
        "operation_id",
        "reservation_event_id",
        "latest_event_id",
        "stage",
        "state_revision",
        "dispatched",
    ),
    CUSTODY: (
        "custody_id",
        "authorization_id",
        "operation_id",
        "reservation_event_id",
        "latest_event_id",
        "generation",
        "bundle_kind",
        "bundle_revision",
        "status",
        "state_revision",
    ),
    VALIDATION: (
        "validation_digest",
        "authorization_id",
        "operation_id",
        "source_event_id",
        "generation",
        "bundle_revision",
    ),
    QUARANTINE: (
        "operation_id",
        "authorization_id",
        "source_event_id",
        "generation",
        "bundle_revision",
    ),
    DISCONNECT: (
        "operation_id",
        "authorization_id",
        "request_event_id",
        "request_lifecycle_event_id",
        "retirement_event_id",
        "proof_event_id",
    ),
}

PRIMARY_KEYS = {table: columns[0] for table, columns in COLUMNS.items()}
EVENT_COLUMNS = {
    table: tuple(column for column in columns if column.endswith("_event_id"))
    for table, columns in COLUMNS.items()
}
