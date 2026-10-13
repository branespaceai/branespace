"""Canonical ceremony projections, lifecycle vocabulary and closed local errors."""

from __future__ import annotations

from dataclasses import dataclass

from branespace.data_layer.authorization_journal.custody import AuthorizationCustodySnapshot
from branespace.kernel.domain.external_authorizations.operations import (
    ExternalAuthorizationLease,
    ExternalAuthorizationState,
)
from branespace.kernel.ports.external_authorizations.ceremonies import (
    AuthorizationCeremonyConflict as AuthorizationCeremonyConflict,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._authorization.ceremony_approvals import (
    OAuthCeremonyApproval,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._authorization.credentials import (
    OAuthCredentialValidation,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._discovery.approvals import (
    OAuthMetadataDiscoveryApproval,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._journals.effect_events import (
    OAuthMetadataEffectSnapshot,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._operation_records.events import (
    OAuthCallbackAdmission,
    OAuthOperationSnapshot,
)

_LIFECYCLE = "kernel.connection_authorization.oauth.lifecycle.transitioned"


_LIFECYCLE_FIELDS = frozenset(
    (
        "schema_version",
        "subject_id",
        "revision",
        "expected_revision",
        "authorization_id",
        "operation_id",
        "from_state",
        "to_state",
        "binding_digest",
        "generation",
        "diagnostic_code",
    )
)


_REVIEW_STAGES = {
    "metadata_discovery": "discovery_approval",
    "browser_ceremony": "ceremony_approval",
}


_CONSUMED_STAGES = {
    "metadata_discovery": "discovering",
    "browser_ceremony": "pending_callback",
}


@dataclass(frozen=True, slots=True)
class AuthorizationCeremonySnapshot:
    authorization_id: str
    lifecycle: ExternalAuthorizationState
    lease: ExternalAuthorizationLease
    operations: tuple[OAuthOperationSnapshot, ...]
    approvals: tuple[OAuthMetadataDiscoveryApproval | OAuthCeremonyApproval, ...]
    effects: tuple[OAuthMetadataEffectSnapshot, ...] = ()
    custody: tuple[AuthorizationCustodySnapshot, ...] = ()
    callbacks: tuple[OAuthCallbackAdmission, ...] = ()
    validations: tuple[OAuthCredentialValidation, ...] = ()
    binding: object = None
    pointer: object = None
    quarantines: tuple = ()
    binding_revision: int = 0
    pointer_revision: int = 0
    disconnects: tuple = ()

    @property
    def disconnect_requested(self):
        return bool(self.disconnects and self.disconnects[-1].proof is None)
