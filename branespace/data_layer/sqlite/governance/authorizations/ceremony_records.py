"""Canonical ceremony projections, lifecycle vocabulary and closed local errors."""

from __future__ import annotations

from dataclasses import dataclass

from branespace.data_layer.sqlite.governance.authorizations.custody import (
    AuthorizationCustodySnapshot,
)
from branespace.kernel.domain.external_authorizations.operations import (
    ExternalAuthorizationLease,
    ExternalAuthorizationState,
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


def _operation_approval(approvals, operation_id, phase=None):
    return next(
        (
            a
            for a in reversed(tuple(approvals))
            if a.payload["operation_id"] == operation_id
            and (phase is None or a.payload["phase"] == phase)
        ),
        None,
    )


def operation_authority(approvals, operation, binding, *, _replay_approval_digests=None):
    if operation.state.kind == "refresh":
        return next(
            (
                a
                for a in approvals
                if binding is not None
                and _approval_digest(a, _replay_approval_digests)
                == binding["ceremony_approval_digest"]
            ),
            None,
        )
    return _operation_approval(approvals, operation.record.payload["operation_id"])


def _approval_digest(approval, replay_digests):
    if replay_digests is not None:
        cached = replay_digests.get(approval.payload["approval_id"])
        if cached is not None and cached[0] is approval:
            return cached[1]
    return approval.digest


class AuthorizationCeremonyUnavailable(RuntimeError):
    def __init__(self):
        super().__init__("authorization_ceremony_unavailable")


class AuthorizationCeremonyConflict(RuntimeError):
    def __init__(self):
        super().__init__("authorization_ceremony_conflict")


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
