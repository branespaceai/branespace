"""External identity bindings are facts, not self-authorizing login claims."""

import hashlib
import ipaddress
import json
from collections.abc import Mapping
from dataclasses import asdict, dataclass, field, fields
from pathlib import PurePath
from urllib.parse import urlsplit
from uuid import UUID

from branespace.kernel.domain.governance.identity import PrincipalScope
from branespace.kernel.domain.substrate.secrets import SecretRef

MANAGED_PROVISIONED = "kernel.identity.managed_provisioned.v1"
MEMBERSHIP_ACTIVATED = "kernel.identity.membership_activated.v1"
MEMBERSHIP_REVOKED = "kernel.identity.membership_revoked.v1"
MEMBERSHIP_EVENTS = (MANAGED_PROVISIONED, MEMBERSHIP_ACTIVATED, MEMBERSHIP_REVOKED)


class ManagedIdentityError(ValueError):
    """Bounded identity validation, inconsistency or command failure."""


class ManagedIdentityDenied(ManagedIdentityError):
    """No active membership; authentication must never create one implicitly."""


class ManagedIdentityOutcomeUnknown(ManagedIdentityError):
    """A mutation may have committed; no automatic replay is authorized."""


@dataclass(frozen=True, slots=True)
class ExternalIdentityKey:
    context_id: str
    issuer: str
    subject: str

    def __post_init__(self) -> None:
        for value, maximum in ((self.context_id, 255), (self.issuer, 2048), (self.subject, 255)):
            if (
                type(value) is not str
                or not value
                or len(value) > maximum
                or any(ord(character) < 32 or ord(character) == 127 for character in value)
            ):
                raise ManagedIdentityError("External identity key is invalid.")
        if self.context_id != self.context_id.strip() or self.issuer != self.issuer.strip():
            raise ManagedIdentityError("External identity key is invalid.")
        try:
            parsed = urlsplit(self.issuer)
            valid = (
                parsed.scheme in {"https", "http"}
                and parsed.hostname
                and parsed.port != 0
                and not parsed.username
                and not parsed.password
                and not parsed.query
                and not parsed.fragment
            )
        except ValueError:
            valid = False
        if not valid:
            raise ManagedIdentityError("External identity issuer is invalid.")
        # Do not normalize any component: proof verification separately enforces
        # configured TLS/issuer trust; this value preserves exact protocol equality.


@dataclass(frozen=True, slots=True)
class ManagedMembership:
    key: ExternalIdentityKey
    principal_scope: PrincipalScope
    ownership_relation_id: str
    binding_event_id: str
    state: str
    revision: int
    source_event_id: str

    def __post_init__(self) -> None:
        if not isinstance(self.key, ExternalIdentityKey) or not isinstance(
            self.principal_scope, PrincipalScope
        ):
            raise ManagedIdentityError("Managed identity scope is invalid.")
        for value in (self.ownership_relation_id, self.binding_event_id, self.source_event_id):
            try:
                valid = type(value) is str and str(UUID(value)) == value
            except ValueError, AttributeError:
                valid = False
            if not valid:
                raise ManagedIdentityError("Managed identity provenance is invalid.")
        if self.state not in {"active", "revoked"} or type(self.revision) is not int:
            raise ManagedIdentityError("Managed membership state is invalid.")
        if self.revision < 1:
            raise ManagedIdentityError("Managed membership revision is invalid.")

    def provision_payload(self) -> dict[str, str | int]:
        return {
            "context_id": self.key.context_id,
            "issuer": self.key.issuer,
            "subject": self.key.subject,
            "principal_id": self.principal_scope.principal_id,
            "private_space_id": self.principal_scope.private_space_id,
            "ownership_relation_id": self.ownership_relation_id,
            "state": "active",
            "revision": 1,
        }

    def state_payload(self) -> dict[str, str | int]:
        return {
            "context_id": self.key.context_id,
            "principal_id": self.principal_scope.principal_id,
            "state": self.state,
            "revision": self.revision,
            "binding_event_id": self.binding_event_id,
        }


NODE_BRANE_TYPE = "kernel.identity.enrolled_node.v1"
NODE_OWNERSHIP_RELATION = "kernel.identity.owns_node.v1"
NODE_ENROLLED = "kernel.identity.node_enrolled.v1"
NODE_CHANGED = "kernel.identity.node_credential_changed.v1"
ATTEMPT_AUTHORITY_BRANE_TYPE = "kernel.identity.prior_attempt_authority.v1"
ATTEMPT_NODE_RELATION = "kernel.identity.node_retains_attempt.v1"
ATTEMPT_AUTHORITY_RETAINED = "kernel.identity.attempt_authority_retained.v1"
ATTEMPT_AUTHORITY_CHANGED = "kernel.identity.attempt_authority_changed.v1"


class EnrolledNodeError(ValueError):
    """Bounded invalid, inconsistent or unavailable executor authority."""


class EnrolledNodeDenied(EnrolledNodeError):
    """The presented credential cannot authorize the requested purpose."""


def _node_uuid(value: str) -> None:
    try:
        valid = type(value) is str and str(UUID(value)) == value
    except ValueError, AttributeError:
        valid = False
    if not valid:
        raise EnrolledNodeError("Enrolled node identity is invalid.")


def _node_label(value: str) -> None:
    if (
        type(value) is not str
        or not value
        or len(value) > 255
        or value != value.strip()
        or any(ord(character) < 32 or ord(character) == 127 for character in value)
    ):
        raise EnrolledNodeError("Enrolled node contract label is invalid.")


def _node_credential(credential_id: str, verifier_digest: str) -> None:
    _node_uuid(credential_id)
    if (
        type(verifier_digest) is not str
        or len(verifier_digest) != 64
        or any(character not in "0123456789abcdef" for character in verifier_digest)
    ):
        raise EnrolledNodeError("Enrolled node credential verifier is invalid.")


@dataclass(frozen=True, slots=True)
class NodeAuthorityScope:
    """Immutable identity binding, not a namespace or membership admission permit."""

    store_id: str
    history_id: str
    context_id: str
    principal_scope: PrincipalScope

    def __post_init__(self) -> None:
        _node_uuid(self.store_id)
        _node_uuid(self.history_id)
        _node_label(self.context_id)
        if not isinstance(self.principal_scope, PrincipalScope):
            raise EnrolledNodeError("Enrolled node private scope is invalid.")

    def payload(self) -> dict[str, str]:
        return {
            "store_id": self.store_id,
            "history_id": self.history_id,
            "context_id": self.context_id,
            "principal_id": self.principal_scope.principal_id,
            "private_space_id": self.principal_scope.private_space_id,
        }


@dataclass(frozen=True, slots=True)
class NodeEnrollment:
    node_id: str
    ownership_relation_id: str
    authority_scope: NodeAuthorityScope
    credential_id: str
    verifier_digest: str = field(repr=False)
    state: str
    revision: int
    enrollment_event_id: str
    source_event_id: str

    def __post_init__(self) -> None:
        for value in (
            self.node_id,
            self.ownership_relation_id,
            self.enrollment_event_id,
            self.source_event_id,
        ):
            _node_uuid(value)
        if not isinstance(self.authority_scope, NodeAuthorityScope):
            raise EnrolledNodeError("Enrolled node scope is invalid.")
        _node_credential(self.credential_id, self.verifier_digest)
        if self.state not in {"active", "revoked"}:
            raise EnrolledNodeError("Enrolled node state is invalid.")
        if type(self.revision) is not int or self.revision < 1:
            raise EnrolledNodeError("Enrolled node revision is invalid.")

    def payload(self) -> dict[str, str | int]:
        return {
            **self.authority_scope.payload(),
            "node_id": self.node_id,
            "ownership_relation_id": self.ownership_relation_id,
            "credential_id": self.credential_id,
            "verifier_digest": self.verifier_digest,
            "purpose": "new_work",
            "state": self.state,
            "revision": self.revision,
        }


@dataclass(frozen=True, slots=True)
class PriorAttemptBinding:
    """The exact dispatched attempt; its owner must verify canonical causality."""

    authority_scope: NodeAuthorityScope
    node_id: str
    operation_id: str
    attempt_id: str
    origin_generation: str
    evidence_contract: str

    def __post_init__(self) -> None:
        if not isinstance(self.authority_scope, NodeAuthorityScope):
            raise EnrolledNodeError("Prior attempt scope is invalid.")
        for value in (self.node_id, self.operation_id, self.attempt_id, self.origin_generation):
            _node_uuid(value)
        _node_label(self.evidence_contract)

    def payload(self) -> dict[str, str]:
        return {
            **self.authority_scope.payload(),
            "node_id": self.node_id,
            "operation_id": self.operation_id,
            "attempt_id": self.attempt_id,
            "origin_generation": self.origin_generation,
            "evidence_contract": self.evidence_contract,
        }


@dataclass(frozen=True, slots=True)
class PriorAttemptAuthority:
    authority_id: str
    node_relation_id: str
    binding: PriorAttemptBinding
    credential_id: str
    verifier_digest: str = field(repr=False)
    intake_state: str
    custody_state: str
    revision: int
    retained_event_id: str
    source_event_id: str

    def __post_init__(self) -> None:
        for value in (
            self.authority_id,
            self.node_relation_id,
            self.retained_event_id,
            self.source_event_id,
        ):
            _node_uuid(value)
        if not isinstance(self.binding, PriorAttemptBinding):
            raise EnrolledNodeError("Prior attempt binding is invalid.")
        _node_credential(self.credential_id, self.verifier_digest)
        if self.intake_state not in {"active", "revoked"}:
            raise EnrolledNodeError("Prior attempt intake state is invalid.")
        if self.custody_state not in {"unresolved", "settled", "disposed"}:
            raise EnrolledNodeError("Prior attempt custody state is invalid.")
        if type(self.revision) is not int or self.revision < 1:
            raise EnrolledNodeError("Prior attempt revision is invalid.")

    def payload(self) -> dict[str, str | int]:
        return {
            **self.binding.payload(),
            "authority_id": self.authority_id,
            "node_relation_id": self.node_relation_id,
            "credential_id": self.credential_id,
            "verifier_digest": self.verifier_digest,
            "purpose": "prior_attempt_evidence",
            "intake_state": self.intake_state,
            "custody_state": self.custody_state,
            "revision": self.revision,
        }


MANAGED_CONTEXT_BRANE_TYPE = "kernel.identity.managed_context.v1"
MANAGED_CONTEXT_OWNER_RELATION = "kernel.identity.has_managed_context.v1"
MANAGED_CONTEXT_JOINED = "kernel.identity.managed_context_joined.v1"
MANAGED_CONTEXT_LEFT = "kernel.identity.managed_context_left.v1"
MANAGED_CONTEXT_REJOINED = "kernel.identity.managed_context_rejoined.v1"
MANAGED_CONTEXT_EVENTS = (MANAGED_CONTEXT_JOINED, MANAGED_CONTEXT_LEFT, MANAGED_CONTEXT_REJOINED)


class ManagedContextError(ValueError):
    """Local managed-context facts or requested transition are unavailable."""


def _context_url(value: str, *, callback: bool = False):
    try:
        parsed = urlsplit(value)
        valid = (
            type(value) is str
            and 1 <= len(value) <= 2048
            and value.isascii()
            and not any(ord(character) < 33 or ord(character) == 127 for character in value)
            and bool(parsed.hostname)
            and parsed.port != 0
            and parsed.username is None
            and parsed.password is None
            and not parsed.query
            and not parsed.fragment
            and "\\" not in value
        )
        if callback:
            valid = (
                valid
                and parsed.scheme == "http"
                and parsed.port is not None
                and ipaddress.ip_address(parsed.hostname).is_loopback
                and bool(parsed.path)
            )
        else:
            valid = valid and parsed.scheme == "https"
    except ValueError, TypeError, AttributeError:
        valid = False
    if not valid:
        raise ManagedContextError("Managed context requires exact trusted service URLs.")
    return parsed


@dataclass(frozen=True, slots=True)
class ManagedContextConfiguration:
    """Immutable non-secret trust selection; never authentication or join proof."""

    service_origin: str
    store_id: str
    history_id: str
    context_id: str
    issuer: str
    discovery_url: str
    client_id: str
    redirect_uri: str
    signing_algorithm: str
    resource: str
    issuer_ca_file: str | None = None
    service_ca_file: str | None = None

    def __post_init__(self) -> None:
        service = _context_url(self.service_origin)
        issuer = _context_url(self.issuer)
        discovery = _context_url(self.discovery_url)
        _context_url(self.resource)
        _context_url(self.redirect_uri, callback=True)
        if self.service_origin != f"https://{service.netloc}":
            raise ManagedContextError("Managed service must be an exact HTTPS origin.")
        if (issuer.hostname, issuer.port or 443) != (discovery.hostname, discovery.port or 443):
            raise ManagedContextError("Managed discovery must remain on the trusted issuer origin.")
        for value in (self.store_id, self.history_id):
            _node_uuid(value)
        for value in (self.context_id, self.client_id):
            _node_label(value)
        if type(self.signing_algorithm) is not str or self.signing_algorithm not in {
            "RS256",
            "ES256",
            "PS256",
        }:
            raise ManagedContextError("Managed signing algorithm is unsupported.")
        for value in (self.issuer_ca_file, self.service_ca_file):
            if value is not None and (
                type(value) is not str
                or not 1 <= len(value) <= 4096
                or any(ord(character) < 32 or ord(character) == 127 for character in value)
                or not PurePath(value).is_absolute()
            ):
                raise ManagedContextError("Managed CA paths must be explicit absolute paths.")

    @classmethod
    def from_payload(cls, payload: Mapping) -> ManagedContextConfiguration:
        if not isinstance(payload, Mapping) or set(payload) != {item.name for item in fields(cls)}:
            raise ManagedContextError("Managed configuration fields are invalid.")
        return cls(**payload)

    def payload(self) -> dict[str, str | None]:
        return asdict(self)

    @property
    def digest(self) -> str:
        canonical = json.dumps(self.payload(), sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


@dataclass(frozen=True, slots=True)
class LocalManagedContext:
    """Local selection metadata; remote canonical content remains at its service."""

    context_id: str
    ownership_relation_id: str
    local_principal_id: str
    configuration: ManagedContextConfiguration
    remote_scope: PrincipalScope
    state: str
    revision: int
    joined_event_id: str
    source_event_id: str

    def __post_init__(self) -> None:
        for value in (
            self.context_id,
            self.ownership_relation_id,
            self.local_principal_id,
            self.joined_event_id,
            self.source_event_id,
        ):
            _node_uuid(value)
        if (
            not isinstance(self.configuration, ManagedContextConfiguration)
            or not isinstance(self.remote_scope, PrincipalScope)
            or self.state not in {"active", "left"}
            or type(self.revision) is not int
            or self.revision < 1
        ):
            raise ManagedContextError("Managed context facts are invalid.")

    def payload(self) -> dict:
        return {
            "context_id": self.context_id,
            "ownership_relation_id": self.ownership_relation_id,
            "local_principal_id": self.local_principal_id,
            "configuration": self.configuration.payload(),
            "remote_principal_id": self.remote_scope.principal_id,
            "remote_private_space_id": self.remote_scope.private_space_id,
            "state": self.state,
            "revision": self.revision,
        }


LOCAL_NODE_BRANE_TYPE = "kernel.identity.local_node_binding.v1"
LOCAL_NODE_CONTEXT_RELATION = "kernel.identity.context_has_local_node.v1"
LOCAL_NODE_PREPARED = "kernel.identity.local_node_prepared.v1"
LOCAL_NODE_VAULT_CONFIRMED = "kernel.identity.local_node_vault_confirmed.v1"
LOCAL_NODE_PROVED = "kernel.identity.local_node_proved.v1"
LOCAL_NODE_EVENTS = (LOCAL_NODE_PREPARED, LOCAL_NODE_VAULT_CONFIRMED, LOCAL_NODE_PROVED)


class LocalNodeBindingError(ValueError):
    """Local enrollment custody is invalid or requires explicit inspection."""


@dataclass(frozen=True, slots=True)
class NodeEnrollmentManifest:
    """Public operator handoff; neither enrollment nor proof of service authority."""

    service_origin: str
    authority_scope: NodeAuthorityScope
    credential_id: str
    verifier_digest: str = field(repr=False)

    def __post_init__(self):
        parsed = _context_url(self.service_origin)
        if self.service_origin != f"https://{parsed.netloc}" or not isinstance(
            self.authority_scope, NodeAuthorityScope
        ):
            raise LocalNodeBindingError("Node manifest target is invalid.")
        _node_credential(self.credential_id, self.verifier_digest)

    def payload(self):
        return {
            "schema_version": 1,
            "service_origin": self.service_origin,
            "authority_scope": self.authority_scope.payload(),
            "purpose": "new_work",
            "credential_id": self.credential_id,
            "verifier_digest": self.verifier_digest,
        }

    @classmethod
    def from_payload(cls, value):
        if (
            not isinstance(value, Mapping)
            or set(value)
            != {
                "schema_version",
                "service_origin",
                "authority_scope",
                "purpose",
                "credential_id",
                "verifier_digest",
            }
            or type(value["schema_version"]) is not int
            or value["schema_version"] != 1
            or value["purpose"] != "new_work"
        ):
            raise LocalNodeBindingError("Node manifest fields are invalid.")
        authority = value["authority_scope"]
        if not isinstance(authority, Mapping) or set(authority) != {
            "store_id",
            "history_id",
            "context_id",
            "principal_id",
            "private_space_id",
        }:
            raise LocalNodeBindingError("Node manifest scope is invalid.")
        return cls(
            value["service_origin"],
            NodeAuthorityScope(
                authority["store_id"],
                authority["history_id"],
                authority["context_id"],
                PrincipalScope(authority["principal_id"], authority["private_space_id"]),
            ),
            value["credential_id"],
            value["verifier_digest"],
        )


@dataclass(frozen=True, slots=True)
class LocalManagedNodeBinding:
    """Origin custody only; active records never replace live remote admission."""

    binding_id: str
    context_relation_id: str
    local_principal_id: str
    context_id: str
    context_revision: int
    configuration_digest: str
    manifest: NodeEnrollmentManifest
    secret_ref: SecretRef
    vault_confirmed: bool
    state: str
    node_id: str | None
    node_revision: int | None
    revision: int
    prepared_event_id: str
    source_event_id: str

    def __post_init__(self):
        for value in (
            self.binding_id,
            self.context_relation_id,
            self.local_principal_id,
            self.context_id,
            self.prepared_event_id,
            self.source_event_id,
        ):
            _node_uuid(value)
        if self.node_id is not None:
            _node_uuid(self.node_id)
        for value in (self.context_revision, self.revision):
            if type(value) is not int or value < 1:
                raise LocalNodeBindingError("Local node revision is invalid.")
        if (
            type(self.configuration_digest) is not str
            or len(self.configuration_digest) != 64
            or any(c not in "0123456789abcdef" for c in self.configuration_digest)
            or not isinstance(self.manifest, NodeEnrollmentManifest)
            or not isinstance(self.secret_ref, SecretRef)
            or type(self.vault_confirmed) is not bool
            or self.state not in {"prepared", "active"}
        ):
            raise LocalNodeBindingError("Local node custody is invalid.")
        if self.state == "prepared":
            valid = self.node_id is None and self.node_revision is None
        else:
            valid = (
                self.vault_confirmed
                and self.node_id is not None
                and type(self.node_revision) is int
                and self.node_revision > 0
            )
        if not valid:
            raise LocalNodeBindingError("Local node activation facts are incomplete.")

    def payload(self):
        return {
            **{
                item.name: getattr(self, item.name)
                for item in fields(self)
                if item.name
                not in {"manifest", "secret_ref", "prepared_event_id", "source_event_id"}
            },
            "manifest": self.manifest.payload(),
            "vault": self.secret_ref.to_settings_value(),
        }

    @classmethod
    def from_payload(cls, value, *, prepared_event_id, source_event_id):
        names = {item.name for item in fields(cls)} - {
            "secret_ref",
            "prepared_event_id",
            "source_event_id",
        } | {"vault"}
        if not isinstance(value, Mapping) or set(value) != names:
            raise LocalNodeBindingError("Local node custody fields are invalid.")
        data = dict(value)
        data["manifest"] = NodeEnrollmentManifest.from_payload(data["manifest"])
        data["secret_ref"] = SecretRef.from_settings_value(data.pop("vault"))
        return cls(**data, prepared_event_id=prepared_event_id, source_event_id=source_event_id)


def require_local_node_transition(previous, current, event_type):
    immutable = (
        "binding_id",
        "context_relation_id",
        "local_principal_id",
        "context_id",
        "configuration_digest",
        "manifest",
        "secret_ref",
        "prepared_event_id",
    )
    if any(getattr(previous, name) != getattr(current, name) for name in immutable) or (
        current.revision != previous.revision + 1
    ):
        raise LocalNodeBindingError("Local node transition changes immutable custody.")
    if event_type == LOCAL_NODE_VAULT_CONFIRMED:
        valid = (
            not previous.vault_confirmed
            and current.vault_confirmed
            and previous.state == current.state == "prepared"
            and previous.context_revision == current.context_revision
        )
    elif event_type == LOCAL_NODE_PROVED:
        valid = (
            previous.vault_confirmed
            and current.vault_confirmed
            and current.state == "active"
            and current.context_revision >= previous.context_revision
            and (previous.node_id is None or previous.node_id == current.node_id)
            and (previous.node_revision is None or previous.node_revision <= current.node_revision)
        )
    else:
        valid = False
    if not valid:
        raise LocalNodeBindingError("Local node lifecycle transition is invalid.")


def require_local_node_context(binding, context):
    authority = binding.manifest.authority_scope
    if (
        context is None
        or context.context_id != binding.context_id
        or context.local_principal_id != binding.local_principal_id
        or context.configuration.digest != binding.configuration_digest
        or context.configuration.service_origin != binding.manifest.service_origin
        or context.remote_scope != authority.principal_scope
        or (
            context.configuration.store_id,
            context.configuration.history_id,
            context.configuration.context_id,
        )
        != (authority.store_id, authority.history_id, authority.context_id)
    ):
        raise LocalNodeBindingError("Local node target differs from its canonical context.")
