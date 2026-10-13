"""Exact-target origin-vault custody for enrolled-node opaque credentials.

This module sends no HTTP requests. Native TLS verification, redirects and
current service authority remain the concrete transport/coordinator's duties.
Only public identifiers and verifier digests cross operator enrollment.
"""

import base64
import hashlib
import json
import re
import secrets
from collections.abc import Callable
from dataclasses import dataclass, field
from hmac import compare_digest
from urllib.parse import urlsplit
from uuid import UUID, uuid4

from branespace.kernel.domain.governance.commands import (
    LOCAL_CLI_COMMAND_ORIGIN,
    LOCAL_HTTP_COMMAND_ORIGIN,
    CommandDescriptor,
    CommandRequest,
    CommandValidationError,
)
from branespace.kernel.domain.governance.managed_identity import (
    NodeAuthorityScope,
    PriorAttemptBinding,
    _node_credential,
)
from branespace.kernel.domain.substrate.secrets import SecretRef, SecretValue
from branespace.kernel.ports.substrate.secrets import SecretVault
from branespace.kernel.services.commands import CommandPolicy, CommandPolicyDenied

_SECRET = re.compile(r"[A-Za-z0-9_-]{43}\Z")
_OPERATOR_SEAL = object()
_ACTIONS = ("prepare", "enroll", "rotate", "revoke")
_POLICY = CommandPolicy(
    descriptors=tuple(
        CommandDescriptor(f"kernel.identity.node.{action}", (LOCAL_CLI_COMMAND_ORIGIN,))
        for action in _ACTIONS
    )
    + (
        CommandDescriptor(
            "kernel.identity.node.prepare_evidence",
            (LOCAL_CLI_COMMAND_ORIGIN, LOCAL_HTTP_COMMAND_ORIGIN),
        ),
    )
)


class NodeCredentialError(ValueError):
    """Content-free preparation, parsing or custody rejection."""


@dataclass(frozen=True, slots=True)
class LocalNodeOperator:
    """Non-serializable trusted local-launcher context, never a network identity."""

    actor_id: str
    action: str
    _seal: object = field(repr=False, compare=False)


def admit_local_node_operator(
    *, actor_id: str, action: str, command_origin: str
) -> LocalNodeOperator:
    """Call only from an independently authenticated local operator launcher.

    The launcher fixes origin and actor. Never pass network fields here or treat
    this composition proof as a bearer, human session or administrative role.
    """
    try:
        _POLICY.require_allowed(
            CommandRequest(f"kernel.identity.node.{action}", command_origin, actor_id)
        )
    except CommandPolicyDenied, CommandValidationError:
        raise NodeCredentialError(
            "Node administration requires local operator authority."
        ) from None
    return LocalNodeOperator(actor_id, action, _OPERATOR_SEAL)


def require_local_node_operator(operator: LocalNodeOperator, action: str) -> str:
    if (
        type(operator) is not LocalNodeOperator
        or operator._seal is not _OPERATOR_SEAL
        or operator.action != action
    ):
        raise NodeCredentialError("Node administration requires exact local operator authority.")
    return operator.actor_id


def _origin(value: str) -> None:
    try:
        parsed = urlsplit(value)
        valid = (
            type(value) is str
            and len(value) <= 2048
            and value == value.strip()
            and value.isascii()
            and not any(ord(character) < 33 or ord(character) == 127 for character in value)
            and parsed.scheme == "https"
            and bool(parsed.hostname)
            and parsed.port != 0
            and parsed.username is None
            and parsed.password is None
            and not parsed.path
            and not parsed.query
            and not parsed.fragment
            and value == f"https://{parsed.netloc}"
        )
    except ValueError, TypeError, AttributeError:
        valid = False
    if not valid:
        raise NodeCredentialError("An exact HTTPS service origin is required.")


@dataclass(frozen=True, slots=True)
class NodeCredentialTarget:
    service_origin: str
    authority_scope: NodeAuthorityScope
    purpose: str
    attempt: PriorAttemptBinding | None = None

    def __post_init__(self) -> None:
        _origin(self.service_origin)
        if not isinstance(self.authority_scope, NodeAuthorityScope):
            raise NodeCredentialError("Node credential scope is invalid.")
        if self.purpose == "new_work" and self.attempt is None:
            return
        if (
            self.purpose == "prior_attempt_evidence"
            and isinstance(self.attempt, PriorAttemptBinding)
            and self.attempt.authority_scope == self.authority_scope
        ):
            return
        raise NodeCredentialError("Node credential purpose is not exactly bound.")

    def payload(self) -> dict:
        return {
            "service_origin": self.service_origin,
            "scope": self.authority_scope.payload(),
            "purpose": self.purpose,
            "attempt": None if self.attempt is None else self.attempt.payload(),
        }


@dataclass(frozen=True, slots=True)
class NodeCredentialRegistration:
    """Public operator input; grants no authority until explicitly enrolled."""

    credential_id: str
    verifier_digest: str = field(repr=False)
    target: NodeCredentialTarget

    def __post_init__(self) -> None:
        _node_credential(self.credential_id, self.verifier_digest)
        if not isinstance(self.target, NodeCredentialTarget):
            raise NodeCredentialError("Node credential registration target is invalid.")


@dataclass(frozen=True, slots=True)
class PreparedNodeCredential:
    registration: NodeCredentialRegistration
    secret_ref: SecretRef

    def __post_init__(self) -> None:
        if not isinstance(self.registration, NodeCredentialRegistration):
            raise NodeCredentialError("Node credential metadata is invalid.")
        if self.secret_ref != _reference(self.registration):
            raise NodeCredentialError("Node credential reference is not target-bound.")


@dataclass(frozen=True, slots=True)
class NodeCredentialProof:
    credential_id: str
    presented_digest: str = field(repr=False)


class NodeCredentialCustodyUnknown(NodeCredentialError):
    """The exact reference may exist; inspect it without regenerating or retrying."""

    def __init__(self, prepared: PreparedNodeCredential) -> None:
        super().__init__("Node credential custody is unconfirmed; preserve its exact reference.")
        self.prepared = prepared


def _json(value) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def _reference(registration: NodeCredentialRegistration) -> SecretRef:
    target_digest = hashlib.sha256(_json(registration.target.payload()).encode()).hexdigest()
    return SecretRef("os", f"managed-node.{registration.credential_id}.{target_digest}")


def prepare_node_credential(
    *,
    vault: SecretVault,
    target: NodeCredentialTarget,
    operator: LocalNodeOperator,
    persist_prepared: Callable[[PreparedNodeCredential], None] | None = None,
) -> PreparedNodeCredential:
    """Generate 256 random bits, vault first, then return digest-only metadata.

    No automatic rollback deletes a possibly committed credential. A failed
    write/readback carries its exact non-secret reference for explicit recovery.
    Preparation is not enrollment, dispatch or permission for a network effect.
    A local enrollment owner supplies persist_prepared to commit exact metadata
    before touching the vault. Its failure, including an unknown commit, stops
    before the vault write; the raw value is never passed to that callback.
    """
    if not isinstance(target, NodeCredentialTarget):
        raise NodeCredentialError("Node credential target is invalid.")
    if type(operator) is LocalNodeOperator and operator.action == "prepare_evidence":
        require_local_node_operator(operator, "prepare_evidence")
        if target.purpose != "prior_attempt_evidence":
            raise NodeCredentialError("Evidence preparation cannot create new-work credentials.")
    else:
        require_local_node_operator(operator, "prepare")
    raw = secrets.token_urlsafe(32)
    registration = NodeCredentialRegistration(
        str(uuid4()), hashlib.sha256(raw.encode("ascii")).hexdigest(), target
    )
    prepared = PreparedNodeCredential(registration, _reference(registration))
    envelope = SecretValue(
        _json(
            {
                "version": 1,
                "credential_id": registration.credential_id,
                "target": target.payload(),
                "secret": raw,
            }
        )
    )
    if persist_prepared is not None:
        persist_prepared(prepared)
    try:
        # Generated identity prevents deliberate overwrite; do not adopt an
        # existing ref, even if a backend's ordinary store acts as an upsert.
        if vault.has_secret(prepared.secret_ref):
            raise NodeCredentialError("Generated node credential reference already exists.")
    except NodeCredentialError:
        raise
    except Exception:
        raise NodeCredentialError("Node credential vault is unavailable.") from None
    try:
        vault.store_secret(prepared.secret_ref, envelope)
        node_bearer_for_target(vault=vault, prepared=prepared, target=target)
    except Exception:
        raise NodeCredentialCustodyUnknown(prepared) from None
    return prepared


def _require_secret(value: str) -> str:
    if type(value) is not str or not _SECRET.fullmatch(value):
        raise NodeCredentialError("Node bearer credential is invalid.")
    try:
        decoded = base64.b64decode(value + "=", altchars=b"-_", validate=True)
        if len(decoded) != 32 or base64.urlsafe_b64encode(decoded).decode().rstrip("=") != value:
            raise ValueError
    except ValueError:
        raise NodeCredentialError("Node bearer credential is invalid.") from None
    return value


def node_bearer_for_target(
    *, vault: SecretVault, prepared: PreparedNodeCredential, target: NodeCredentialTarget
) -> SecretValue:
    """Release only to the exact target. This is not live service admission.

    No membership lookup is appropriate here: retained prior-attempt evidence
    must survive membership revocation. The service verifies current purpose
    authority when receiving each request. Never forward this value on redirects.
    """
    if not isinstance(prepared, PreparedNodeCredential) or target != prepared.registration.target:
        raise NodeCredentialError("Node credential recipient or purpose does not match.")
    registration = prepared.registration
    if prepared.secret_ref != _reference(registration):
        raise NodeCredentialError("Node credential reference is not target-bound.")
    try:
        value = vault.read_secret(prepared.secret_ref)
        if not isinstance(value, SecretValue) or len(value.reveal()) > 8192:
            raise ValueError
        envelope = json.loads(value.reveal())
        if (
            type(envelope) is not dict
            or set(envelope) != {"version", "credential_id", "target", "secret"}
            or type(envelope["version"]) is not int
            or envelope["version"] != 1
            or envelope["credential_id"] != registration.credential_id
            or envelope["target"] != target.payload()
        ):
            raise ValueError
        raw = _require_secret(envelope["secret"])
        if not compare_digest(
            hashlib.sha256(raw.encode("ascii")).hexdigest(), registration.verifier_digest
        ):
            raise ValueError
        return SecretValue(f"Bearer bn1.{registration.credential_id}.{raw}")
    except Exception:
        raise NodeCredentialError(
            "Node credential custody is unavailable or inconsistent."
        ) from None


def parse_node_bearer(authorization_values: tuple[str, ...]) -> NodeCredentialProof:
    """Parse exactly one header; callers establish native TLS provenance first."""
    try:
        if type(authorization_values) is not tuple or len(authorization_values) != 1:
            raise ValueError
        value = authorization_values[0]
        if type(value) is not str or not value.startswith("Bearer bn1.") or len(value) != 91:
            raise ValueError
        credential_id, raw = value[len("Bearer bn1.") :].split(".")
        if str(UUID(credential_id)) != credential_id:
            raise ValueError
        _require_secret(raw)
    except ValueError, TypeError, AttributeError:
        raise NodeCredentialError("Exactly one valid node Bearer credential is required.") from None
    return NodeCredentialProof(credential_id, hashlib.sha256(raw.encode("ascii")).hexdigest())
