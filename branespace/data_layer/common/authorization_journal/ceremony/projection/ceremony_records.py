"""Canonical ceremony projections, lifecycle vocabulary and closed local errors."""

from __future__ import annotations

from dataclasses import dataclass

from branespace.data_layer.common.authorization_journal.ceremony.projection.custody import (
    AuthorizationCustodySnapshot,
)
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


@dataclass(frozen=True, slots=True)
class AuthorizationCurrentFacts:
    """Current head and an explicitly selected, bounded dependency closure.

    Collections contain the latest, binding, leased and requested operations'
    required records. Initial identity remains an explicit coordinate. These
    collections are not an authorization history or a
    complete custody inventory. An exact historical operation remains historical
    even when returned alongside the current head; the lease decides ownership.
    """

    authorization_id: str
    lifecycle: ExternalAuthorizationState
    lease: ExternalAuthorizationLease
    operations: tuple[OAuthOperationSnapshot, ...]
    approvals: tuple[OAuthMetadataDiscoveryApproval | OAuthCeremonyApproval, ...]
    effects: tuple[OAuthMetadataEffectSnapshot, ...]
    custody: tuple[AuthorizationCustodySnapshot, ...]
    callbacks: tuple[OAuthCallbackAdmission, ...]
    validations: tuple
    binding: object
    pointer: object
    quarantines: tuple
    binding_revision: int
    pointer_revision: int
    disconnects: tuple
    initial_operation_id: str
    latest_operation_id: str
    binding_operation_id: str | None
    maximum_generation: int
    current_custody_id: str | None
    last_event_id: str
    last_event_sequence: int
    preparation_events: tuple

    @property
    def disconnect_requested(self):
        return any(item.proof is None for item in self.disconnects)

    @classmethod
    def from_state(cls, authorization_id, state):
        """Project already validated normalized state; perform no acquisition."""
        validations, quarantines, binding, pointer, _, binding_revision, pointer_revision, _ = (
            state.publications
        )
        return cls(
            authorization_id=authorization_id,
            lifecycle=state.lifecycle,
            lease=state.lease,
            operations=tuple(state.operations.values()),
            approvals=tuple(state.approvals.values()),
            effects=tuple(state.effects[0].values()),
            custody=tuple(state.custody[0].values()),
            callbacks=tuple(state.callbacks.values()),
            validations=tuple(validations.values()),
            binding=binding,
            pointer=pointer,
            quarantines=tuple(quarantines.values()),
            binding_revision=binding_revision,
            pointer_revision=pointer_revision,
            disconnects=tuple(state.disconnects[0].values()),
            initial_operation_id=state.initial_operation_id,
            latest_operation_id=state.latest_operation_id,
            binding_operation_id=state.binding_operation_id,
            maximum_generation=state.maximum_generation,
            current_custody_id=state.current_custody_id,
            last_event_id=state.previous_event.id,
            last_event_sequence=state.previous_event.sequence,
            preparation_events=tuple(state.preparations.values()),
        )
