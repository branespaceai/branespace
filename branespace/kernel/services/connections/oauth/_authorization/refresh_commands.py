"""Closed host refresh requests and pure reservation construction; no authority."""

import re
from dataclasses import dataclass

from branespace.kernel.domain.extensions.plugins import validate_lifecycle_identifier
from branespace.kernel.domain.extensions.preparation_changes import ProfilePreparationChangeCursor
from branespace.kernel.domain.external_authorizations.operations import (
    ExternalAuthorizationLease,
    ExternalAuthorizationState,
)
from branespace.kernel.domain.substrate.connections import validate_connection_id
from branespace.kernel.domain.substrate.events import Event

from .._discovery.metadata_effects import INVOCATION_SCHEMA_ID
from .._journals.effect_events import OAuthMetadataEffectSnapshot
from .._operation_records.events import OPERATION_EVENT_SOURCE, OAuthOperationSnapshot
from .._operation_records.operations import OAuthAuthorizationOperation, positive_integer
from .._protocol.effects import OAUTH_STEWARD_PLUGIN_ID, OAUTH_TOKEN_REFRESH
from .._protocol.profile import OAUTH_AUTHORIZATION_PROFILE_ID
from .._protocol.values import (
    OAuthContractValidationError,
    bounded_value,
    digest,
    identity,
    record,
    value_digest,
)
from .ceremony_approvals import OAuthCeremonyApproval
from .credentials import (
    BINDING_SCHEMA_ID,
    POINTER_SCHEMA_ID,
    OAuthCredentialBundleMetadata,
)
from .refresh import (
    MAINTENANCE_SCOPE_SCHEMA_ID,
    REFRESH_SEAL_SCHEMA_ID,
    OAuthRefreshEffect,
    OAuthRefreshValidation,
    maintenance_scope,
    refresh_grant_key,
    refresh_intent,
    refresh_operation_seal,
)


def _invalid():
    raise OAuthContractValidationError("oauth_refresh_command_invalid")


def _attempt(operation, invocation):
    if (
        type(operation) is not OAuthAuthorizationOperation
        or type(invocation) is not OAuthRefreshEffect
    ):
        _invalid()
    o, e = operation.payload, invocation.payload
    if (
        o["operation_kind"] != "refresh"
        or any(o[key] != e[key] for key in ("operation_id", "authorization_id", "lease_generation"))
        or e["deadline_epoch_ms"] > o["deadline_epoch_ms"]
    ):
        _invalid()


def _expected_effect(invocation, expected):
    if (
        type(expected) is not OAuthMetadataEffectSnapshot
        or type(expected.record) is not OAuthRefreshEffect
        or expected.record != invocation
    ):
        _invalid()


def _candidate(operation, metadata):
    if type(metadata) is not OAuthCredentialBundleMetadata:
        _invalid()
    o, m = operation.payload, metadata.payload
    if (
        m["operation_id"] != o["operation_id"]
        or m["authorization_id"] != o["authorization_id"]
        or m["bundle_revision"] != o["lease_generation"]
    ):
        _invalid()


@dataclass(frozen=True, slots=True, repr=False)
class ReserveRefresh:
    operation_id: str
    effect_id: str
    nonce: str
    owner_digest: str
    now_epoch_ms: int
    dependent_deadline_epoch_ms: int
    expected_pointer_digest: str

    def __post_init__(self):
        identity(self.operation_id)
        identity(self.effect_id)
        digest(self.owner_digest)
        digest(self.expected_pointer_digest)
        positive_integer(self.now_epoch_ms)
        positive_integer(self.dependent_deadline_epoch_ms)
        if (
            self.operation_id == self.effect_id
            or type(self.nonce) is not str
            or re.fullmatch(r"[0-9a-f]{64}", self.nonce) is None
            or not 0 < self.dependent_deadline_epoch_ms - self.now_epoch_ms <= 60000
        ):
            _invalid()


@dataclass(frozen=True, slots=True, repr=False)
class DispatchRefresh:
    operation: OAuthAuthorizationOperation
    invocation: OAuthRefreshEffect
    expected_effect: OAuthMetadataEffectSnapshot

    def __post_init__(self):
        _attempt(self.operation, self.invocation)
        _expected_effect(self.invocation, self.expected_effect)
        if self.expected_effect.state.stage != "reserved":
            _invalid()


@dataclass(frozen=True, slots=True, repr=False)
class TraceRefresh:
    operation: OAuthAuthorizationOperation
    invocation: OAuthRefreshEffect
    expected_effect: OAuthMetadataEffectSnapshot
    result_commitment_digest: str

    def __post_init__(self):
        _attempt(self.operation, self.invocation)
        _expected_effect(self.invocation, self.expected_effect)
        if self.expected_effect.state.stage != "dispatched":
            _invalid()
        digest(self.result_commitment_digest)


@dataclass(frozen=True, slots=True, repr=False)
class RecordRefreshCustody:
    """Record only the normal reserved-to-written candidate transition."""

    operation: OAuthAuthorizationOperation
    invocation: OAuthRefreshEffect
    evidence_digest: str

    def __post_init__(self):
        _attempt(self.operation, self.invocation)
        digest(self.evidence_digest)


@dataclass(frozen=True, slots=True, repr=False)
class ValidateRefreshCandidate:
    operation: OAuthAuthorizationOperation
    invocation: OAuthRefreshEffect
    metadata: OAuthCredentialBundleMetadata
    evidence_digest: str

    def __post_init__(self):
        _attempt(self.operation, self.invocation)
        _candidate(self.operation, self.metadata)
        digest(self.evidence_digest)


@dataclass(frozen=True, slots=True, repr=False)
class PublishRefreshCandidate:
    operation: OAuthAuthorizationOperation
    invocation: OAuthRefreshEffect
    metadata: OAuthCredentialBundleMetadata
    evidence_digest: str
    validation: OAuthRefreshValidation

    def __post_init__(self):
        _attempt(self.operation, self.invocation)
        _candidate(self.operation, self.metadata)
        digest(self.evidence_digest)
        if type(self.validation) is not OAuthRefreshValidation:
            _invalid()
        value = self.validation.payload
        if (
            value["operation_record_digest"] != self.operation.digest
            or value["invocation_digest"] != self.invocation.digest
            or value["candidate_metadata_digest"] != self.metadata.digest
            or value["candidate_metadata"] != self.metadata.payload
        ):
            _invalid()


def _cursor(value):
    if type(value) is not ProfilePreparationChangeCursor:
        _invalid()
    identity(value.store_id)
    identity(value.history_id)
    positive_integer(value.sequence, zero=True)
    if value.sequence == 0:
        if any(item is not None for item in (value.event_id, value.event_type, value.event_source)):
            _invalid()
    else:
        identity(value.event_id)
        if any(
            type(item) is not str or not item for item in (value.event_type, value.event_source)
        ):
            _invalid()


@dataclass(frozen=True, slots=True, repr=False)
class ReadRefreshCurrent:
    """Inert current-state selection; neither a cached result nor permission."""

    connection_id: str
    profile_id: str
    operation_id: str | None = None
    plugin_ids: tuple[str, ...] = ()
    runtime_cursor: ProfilePreparationChangeCursor | None = None
    planned_operation_id: str | None = None
    planned_effect_id: str | None = None
    fresh_after_epoch_ms: int | None = None
    expected_effect: OAuthMetadataEffectSnapshot | None = None
    expected_operation: OAuthAuthorizationOperation | None = None

    def __post_init__(self):
        if type(self.connection_id) is not str:
            _invalid()
        validate_connection_id(self.connection_id)
        if type(self.profile_id) is not str or self.profile_id != OAUTH_AUTHORIZATION_PROFILE_ID:
            _invalid()
        if self.operation_id is not None:
            identity(self.operation_id)
        if (
            type(self.plugin_ids) is not tuple
            or len(self.plugin_ids) > 512
            or any(type(item) is not str for item in self.plugin_ids)
        ):
            _invalid()
        selected = tuple(
            sorted({validate_lifecycle_identifier("plugin_id", item) for item in self.plugin_ids})
        )
        object.__setattr__(self, "plugin_ids", selected)
        if self.runtime_cursor is not None:
            _cursor(self.runtime_cursor)
        if (self.planned_operation_id is None) != (self.planned_effect_id is None):
            _invalid()
        if self.planned_operation_id is not None:
            identity(self.planned_operation_id)
            identity(self.planned_effect_id)
            if self.operation_id is not None or self.planned_operation_id == self.planned_effect_id:
                _invalid()
        if self.fresh_after_epoch_ms is not None:
            positive_integer(self.fresh_after_epoch_ms)
        if (self.expected_effect is None) != (self.expected_operation is None):
            _invalid()
        if self.expected_operation is not None:
            if type(self.expected_effect) is not OAuthMetadataEffectSnapshot:
                _invalid()
            _attempt(self.expected_operation, self.expected_effect.record)
            if (
                self.operation_id != self.expected_operation.payload["operation_id"]
                or self.connection_id != self.expected_operation.payload["connection_id"]
            ):
                _invalid()


@dataclass(frozen=True, slots=True, repr=False)
class ReadRefreshReceipt:
    """Read one exact committed event and canonical state, without effect authority."""

    current: ReadRefreshCurrent
    expected_event: Event

    def __post_init__(self):
        if (
            type(self.current) is not ReadRefreshCurrent
            or type(self.expected_event) is not Event
            or self.current.operation_id is None
            or self.current.planned_operation_id is not None
            or self.current.expected_effect is not None
            or self.current.fresh_after_epoch_ms is not None
            or self.expected_event.source != OPERATION_EVENT_SOURCE
            or self.expected_event.payload.get("operation_id") != self.current.operation_id
        ):
            _invalid()


@dataclass(frozen=True, slots=True, repr=False)
class ReservedRefreshInputs:
    operation: OAuthAuthorizationOperation
    invocation: OAuthRefreshEffect
    metadata: OAuthCredentialBundleMetadata
    approval: OAuthCeremonyApproval
    ceremony_operation: OAuthOperationSnapshot
    ceremony_effect: OAuthMetadataEffectSnapshot

    def __post_init__(self):
        _attempt(self.operation, self.invocation)
        if (
            type(self.metadata) is not OAuthCredentialBundleMetadata
            or type(self.approval) is not OAuthCeremonyApproval
            or type(self.ceremony_operation) is not OAuthOperationSnapshot
            or type(self.ceremony_effect) is not OAuthMetadataEffectSnapshot
        ):
            _invalid()


def build_refresh_reservation(
    request,
    *,
    lifecycle,
    lease,
    binding,
    pointer,
    metadata,
    approval,
    ceremony_operation,
    ceremony_effect,
    grant_event_revision,
    activated_manifest_digest,
    runtime_artifact_revision,
):
    """Build exact immutable intent from already acquired facts; perform no I/O.

    A None result means the existing credential already outlives the requested
    work. The caller still owns current-state admission and atomic publication.
    """
    if (
        type(request) is not ReserveRefresh
        or type(lifecycle) is not ExternalAuthorizationState
        or type(lease) is not ExternalAuthorizationLease
        or type(metadata) is not OAuthCredentialBundleMetadata
        or lifecycle.state != "ready"
        or lease.operation_id is not None
        or lease.unresolved
    ):
        _invalid()
    b = record(
        bounded_value(binding, maximum_bytes=16384),
        {
            "schema_id",
            "schema_version",
            "authorization_id",
            "generation",
            "connection_id",
            "authorization_profile_id",
            "protected_resource",
            "issuer",
            "principal_digest",
            "granted_scopes",
            "parent_bindings",
            "ceremony_approval_digest",
        },
    )
    p = record(
        bounded_value(pointer, maximum_bytes=8192),
        {
            "schema_id",
            "schema_version",
            "authorization_id",
            "generation",
            "bundle_revision",
            "candidate_metadata_digest",
            "binding_digest",
            "validation_fact_digest",
        },
    )
    for key in ("generation", "bundle_revision"):
        positive_integer(p[key])
    positive_integer(b["generation"])
    identity(p["authorization_id"])
    if (
        p["schema_id"] != POINTER_SCHEMA_ID
        or type(p["schema_version"]) is not int
        or p["schema_version"] != 1
        or value_digest(POINTER_SCHEMA_ID, p) != request.expected_pointer_digest
        or p["binding_digest"] != value_digest(BINDING_SCHEMA_ID, b)
        or p["candidate_metadata_digest"] != metadata.digest
        or any(
            p[key] != metadata.payload[key]
            for key in ("authorization_id", "generation", "bundle_revision")
        )
        or b["schema_id"] != BINDING_SCHEMA_ID
        or type(b["schema_version"]) is not int
        or b["schema_version"] != 1
        or b["authorization_id"] != p["authorization_id"]
        or b["generation"] != p["generation"]
        or b["authorization_profile_id"] != OAUTH_AUTHORIZATION_PROFILE_ID
        or lease.generation < p["bundle_revision"]
    ):
        _invalid()
    if metadata.payload["expires_at_epoch_ms"] > request.dependent_deadline_epoch_ms + 60000:
        return None
    if (
        not metadata.payload["refresh_available"]
        or type(approval) is not OAuthCeremonyApproval
        or type(ceremony_operation) is not OAuthOperationSnapshot
        or type(ceremony_effect) is not OAuthMetadataEffectSnapshot
        or ceremony_effect.record.kind != "code_exchange"
        or ceremony_effect.pending is None
    ):
        _invalid()
    positive_integer(grant_event_revision)
    digest(activated_manifest_digest)
    digest(runtime_artifact_revision)
    original = ceremony_operation.record.payload
    if (
        original["operation_kind"] not in ("authorize", "reauthorize")
        or original["operation_id"] != approval.payload["operation_id"]
        or original["operation_id"] != ceremony_effect.record.payload["operation_id"]
        or original["authorization_id"] != p["authorization_id"]
        or original["connection_id"] != b["connection_id"]
        or original["authorization_profile_id"] != b["authorization_profile_id"]
        or any(
            ceremony_effect.record.payload[key] != value
            for key, value in (
                ("activated_manifest_digest", activated_manifest_digest),
                ("runtime_artifact_revision", runtime_artifact_revision),
            )
        )
    ):
        _invalid()
    authority = maintenance_scope(binding=b, approval=approval)
    operation = OAuthAuthorizationOperation(
        {
            **original,
            "operation_id": request.operation_id,
            "operation_kind": "refresh",
            "predecessor_state": "ready",
            "expected_authorization_revision": lifecycle.revision,
            "lease_generation": lease.generation + 1,
            "owner_digest": request.owner_digest,
            "request_commitment_digest": refresh_intent(
                scope=authority,
                pointer=p,
                grant_event_revision=grant_event_revision,
            ),
            "deadline_epoch_ms": min(
                request.now_epoch_ms + 30000, request.dependent_deadline_epoch_ms
            ),
        }
    )
    package, o = OAUTH_TOKEN_REFRESH, operation.payload
    value = {
        "schema_id": INVOCATION_SCHEMA_ID,
        "schema_version": 1,
        "effect_id": request.effect_id,
        **{
            key: o[key]
            for key in ("operation_id", "authorization_id", "lease_generation", "deadline_epoch_ms")
        },
        "operation_revision": 2,
        "caller_plugin_id": OAUTH_STEWARD_PLUGIN_ID,
        "capability_name": package.capability_name,
        "provider_id": package.provider_id,
        "provider_plugin_id": OAUTH_STEWARD_PLUGIN_ID,
        "contract_steward_plugin_id": OAUTH_STEWARD_PLUGIN_ID,
        "contract_id": package.contract_id,
        "contract_digest": package.contract_digest,
        "risk_class": package.risk_class,
        "activated_manifest_digest": activated_manifest_digest,
        "runtime_artifact_revision": runtime_artifact_revision,
        "authority_scope_schema_id": MAINTENANCE_SCOPE_SCHEMA_ID,
        "authority_scope": authority,
        "authority_scope_digest": refresh_grant_key(authority)["authority_scope_digest"],
        "operation_seal_schema_id": REFRESH_SEAL_SCHEMA_ID,
        "nonce": request.nonce,
        "credential_revision": p["bundle_revision"],
        "credential_pointer_digest": request.expected_pointer_digest,
        "grant_event_revision": grant_event_revision,
    }
    value["operation_seal_digest"] = refresh_operation_seal(value)
    invocation = OAuthRefreshEffect(value)
    return ReservedRefreshInputs(
        operation,
        invocation,
        metadata,
        approval,
        ceremony_operation,
        ceremony_effect,
    )
