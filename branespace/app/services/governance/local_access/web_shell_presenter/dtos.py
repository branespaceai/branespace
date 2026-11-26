"""Closed ADR-123 Web Shell presenter transport and verification values."""

from __future__ import annotations

import base64
import binascii
import re
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Self
from urllib.parse import urlsplit
from uuid import RFC_4122, UUID

from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes

WEB_SHELL_PRESENTER_BOOTSTRAP_SCHEMA_ID = "agent.run.web_shell_presenter_bootstrap.v1"
WEB_SHELL_PRESENTER_SESSION_SCHEMA_ID = "agent.run.web_shell_presenter_session.v1"
WEB_SHELL_BINDING_PRESENTER_SESSION_SCHEMA_ID = "agent.run.web_shell_presenter_session.v2"
WEB_SHELL_PRESENTER_PROOF_SCHEMA_ID = "agent.run.web_shell_presenter_proof.v1"
WEB_SHELL_PRESENTER_SCHEMA_VERSION = 1

WEB_SHELL_PRESENTER_HANDOFF_BYTES = 32
WEB_SHELL_PRESENTER_HANDOFF_CHARACTERS = 43
WEB_SHELL_PRESENTER_SESSION_KEY_BYTES = 32
WEB_SHELL_PRESENTER_SESSION_KEY_CHARACTERS = 43
WEB_SHELL_PRESENTER_BOOTSTRAP_MAX_BYTES = 16_384
WEB_SHELL_PRESENTER_PROOF_MAX_BYTES = 16_384

WEB_SHELL_PRESENTER_TARGET_KINDS = frozenset(
    {
        "run_plan",
        "computer_operation",
        "computer_operation_for_request",
        "computer_folder_for_request",
    }
)
WEB_SHELL_PRESENTER_DECISIONS = frozenset({"approve", "deny"})

_BASE64URL_PATTERN = re.compile(r"^[A-Za-z0-9_-]{43}$", re.ASCII)
_HMAC_SHA256_PATTERN = re.compile(r"^hmac-sha256:[0-9a-f]{64}$", re.ASCII)
_FINGERPRINT_PATTERN = re.compile(r"^[0-9a-f]{16}$", re.ASCII)
_LOOPBACK_HOSTNAMES = frozenset({"127.0.0.1", "localhost", "::1"})
_TIMESTAMP_FORMAT = "%Y-%m-%dT%H:%M:%SZ"


class WebShellPresenterValidationError(ValueError):
    """Raised when a closed Web Shell presenter value is invalid."""


@dataclass(frozen=True, slots=True, repr=False)
class WebShellPresenterBootstrap:
    handoff_code: str = field(repr=False)
    schema_id: str = WEB_SHELL_PRESENTER_BOOTSTRAP_SCHEMA_ID
    schema_version: int = WEB_SHELL_PRESENTER_SCHEMA_VERSION

    def __post_init__(self) -> None:
        _schema(self.schema_id, self.schema_version, WEB_SHELL_PRESENTER_BOOTSTRAP_SCHEMA_ID)
        _canonical_base64url_32("handoff_code", self.handoff_code)
        _canonical_limit(
            self.to_payload(),
            maximum=WEB_SHELL_PRESENTER_BOOTSTRAP_MAX_BYTES,
            label="Web Shell presenter bootstrap",
        )

    @classmethod
    def from_payload(cls, payload: object) -> Self:
        exact = _exact_object(
            payload,
            fields=frozenset({"schema_id", "schema_version", "handoff_code"}),
            label="Web Shell presenter bootstrap",
        )
        return cls(
            schema_id=exact["schema_id"],
            schema_version=exact["schema_version"],
            handoff_code=exact["handoff_code"],
        )

    def to_payload(self) -> dict[str, object]:
        return {
            "schema_id": self.schema_id,
            "schema_version": self.schema_version,
            "handoff_code": self.handoff_code,
        }

    def __repr__(self) -> str:
        return "<WebShellPresenterBootstrap handoff_code=redacted>"


@dataclass(frozen=True, slots=True, repr=False)
class WebShellPresenterSession:
    presenter_session_id: str
    presenter_session_key: str = field(repr=False)
    shell_origin: str
    actor_id: str
    authority_scope: str = field(repr=False)
    issued_at: str
    expires_at: str
    schema_id: str = WEB_SHELL_PRESENTER_SESSION_SCHEMA_ID
    schema_version: int = WEB_SHELL_PRESENTER_SCHEMA_VERSION

    def __post_init__(self) -> None:
        _schema(self.schema_id, self.schema_version, WEB_SHELL_PRESENTER_SESSION_SCHEMA_ID)
        _uuid("presenter_session_id", self.presenter_session_id)
        _canonical_base64url_32("presenter_session_key", self.presenter_session_key)
        _shell_origin(self.shell_origin)
        _text("actor_id", self.actor_id)
        _authority_scope(self.authority_scope)
        _ordered_timestamps(self.issued_at, self.expires_at, label="presenter session")
        _canonical_limit(self.to_payload(), maximum=16_384, label="Web Shell presenter session")

    @classmethod
    def from_payload(cls, payload: object) -> Self:
        exact = _exact_object(
            payload,
            fields=frozenset(
                {
                    "schema_id",
                    "schema_version",
                    "presenter_session_id",
                    "presenter_session_key",
                    "shell_origin",
                    "actor_id",
                    "authority_scope",
                    "issued_at",
                    "expires_at",
                }
            ),
            label="Web Shell presenter session",
        )
        return cls(**exact)

    def to_payload(self) -> dict[str, object]:
        return {
            "schema_id": self.schema_id,
            "schema_version": self.schema_version,
            "presenter_session_id": self.presenter_session_id,
            "presenter_session_key": self.presenter_session_key,
            "shell_origin": self.shell_origin,
            "actor_id": self.actor_id,
            "authority_scope": self.authority_scope,
            "issued_at": self.issued_at,
            "expires_at": self.expires_at,
        }

    def __repr__(self) -> str:
        return "<WebShellPresenterSession presenter_session_key=redacted>"


@dataclass(frozen=True, slots=True, repr=False)
class WebShellBindingPresenterSession:
    presenter_session_id: str
    presenter_session_key: str = field(repr=False)
    binding_id: str
    page_instance_id: str
    shell_origin: str
    actor_id: str
    authority_scope: str = field(repr=False)
    issued_at: str
    expires_at: str
    schema: str = WEB_SHELL_BINDING_PRESENTER_SESSION_SCHEMA_ID

    def __post_init__(self) -> None:
        if self.schema != WEB_SHELL_BINDING_PRESENTER_SESSION_SCHEMA_ID:
            raise WebShellPresenterValidationError("binding presenter schema is unsupported.")
        _uuid("presenter_session_id", self.presenter_session_id)
        _hmac_sha256("presenter_session_key", self.presenter_session_key)
        _uuid("binding_id", self.binding_id)
        _uuid("page_instance_id", self.page_instance_id)
        _shell_origin(self.shell_origin)
        _text("actor_id", self.actor_id)
        _authority_scope(self.authority_scope)
        _ordered_timestamps(self.issued_at, self.expires_at, label="binding presenter session")

    def __repr__(self) -> str:
        return "<WebShellBindingPresenterSession presenter_session_key=redacted>"


@dataclass(frozen=True, slots=True, repr=False)
class WebShellPresenterProof:
    presenter_session_id: str
    target_kind: str
    target_id: str
    decision: str
    target_commitment: str
    fingerprint: str
    actor_id: str
    authority_scope: str = field(repr=False)
    shell_origin: str
    presenter_nonce: str = field(repr=False)
    issued_at: str
    expires_at: str
    mac: str = field(repr=False)
    schema_id: str = WEB_SHELL_PRESENTER_PROOF_SCHEMA_ID
    schema_version: int = WEB_SHELL_PRESENTER_SCHEMA_VERSION

    def __post_init__(self) -> None:
        _schema(self.schema_id, self.schema_version, WEB_SHELL_PRESENTER_PROOF_SCHEMA_ID)
        _uuid("presenter_session_id", self.presenter_session_id)
        _enum("target_kind", self.target_kind, WEB_SHELL_PRESENTER_TARGET_KINDS)
        _uuid("target_id", self.target_id)
        _enum("decision", self.decision, WEB_SHELL_PRESENTER_DECISIONS)
        if self.decision != "approve" and self.target_kind in (
            "computer_operation_for_request",
            "computer_folder_for_request",
        ):
            raise WebShellPresenterValidationError("Only approval can cover the current request.")
        _commitment_and_fingerprint(self.target_commitment, self.fingerprint)
        _text("actor_id", self.actor_id)
        _authority_scope(self.authority_scope)
        _shell_origin(self.shell_origin)
        _canonical_base64url_32("presenter_nonce", self.presenter_nonce)
        _ordered_timestamps(self.issued_at, self.expires_at, label="presenter proof")
        _hmac_sha256("mac", self.mac)
        _canonical_limit(
            self.to_payload(),
            maximum=WEB_SHELL_PRESENTER_PROOF_MAX_BYTES,
            label="Web Shell presenter proof",
        )

    @classmethod
    def from_payload(cls, payload: object) -> Self:
        exact = _exact_object(
            payload,
            fields=frozenset(
                {
                    "schema_id",
                    "schema_version",
                    "presenter_session_id",
                    "target_kind",
                    "target_id",
                    "decision",
                    "target_commitment",
                    "fingerprint",
                    "actor_id",
                    "authority_scope",
                    "shell_origin",
                    "presenter_nonce",
                    "issued_at",
                    "expires_at",
                    "mac",
                }
            ),
            label="Web Shell presenter proof",
        )
        return cls(**exact)

    def unsigned_payload(self) -> dict[str, object]:
        return {
            "schema_id": self.schema_id,
            "schema_version": self.schema_version,
            "presenter_session_id": self.presenter_session_id,
            "target_kind": self.target_kind,
            "target_id": self.target_id,
            "decision": self.decision,
            "target_commitment": self.target_commitment,
            "fingerprint": self.fingerprint,
            "actor_id": self.actor_id,
            "authority_scope": self.authority_scope,
            "shell_origin": self.shell_origin,
            "presenter_nonce": self.presenter_nonce,
            "issued_at": self.issued_at,
            "expires_at": self.expires_at,
        }

    def to_payload(self) -> dict[str, object]:
        return {**self.unsigned_payload(), "mac": self.mac}

    def __repr__(self) -> str:
        return (
            f"<WebShellPresenterProof target_kind={self.target_kind} "
            f"decision={self.decision} material=redacted>"
        )


@dataclass(frozen=True, slots=True, repr=False)
class WebShellPresenterProofTarget:
    presenter_session_id: str
    target_kind: str
    target_id: str
    decision: str
    target_commitment: str
    fingerprint: str
    actor_id: str
    authority_scope: str = field(repr=False)
    shell_origin: str
    presenter_nonce: str = field(repr=False)
    issued_at: str
    expires_at: str

    def __post_init__(self) -> None:
        _uuid("presenter_session_id", self.presenter_session_id)
        _enum("target_kind", self.target_kind, WEB_SHELL_PRESENTER_TARGET_KINDS)
        _uuid("target_id", self.target_id)
        _enum("decision", self.decision, WEB_SHELL_PRESENTER_DECISIONS)
        if self.decision != "approve" and self.target_kind in (
            "computer_operation_for_request",
            "computer_folder_for_request",
        ):
            raise WebShellPresenterValidationError("Only approval can cover the current request.")
        _commitment_and_fingerprint(self.target_commitment, self.fingerprint)
        _text("actor_id", self.actor_id)
        _authority_scope(self.authority_scope)
        _shell_origin(self.shell_origin)
        _canonical_base64url_32("presenter_nonce", self.presenter_nonce)
        _ordered_timestamps(self.issued_at, self.expires_at, label="presenter target")

    def __repr__(self) -> str:
        return "<WebShellPresenterProofTarget material=redacted>"


@dataclass(frozen=True, slots=True, repr=False)
class WebShellPresenterSessionBinding:
    presenter_session_id: str
    shell_origin: str
    actor_id: str
    authority_scope: str = field(repr=False)
    host_generation_id: str
    issued_at: str
    expires_at: str
    browser_binding_id: str | None = None
    page_instance_id: str | None = None

    def __post_init__(self) -> None:
        _uuid("presenter_session_id", self.presenter_session_id)
        _shell_origin(self.shell_origin)
        _text("actor_id", self.actor_id)
        _authority_scope(self.authority_scope)
        _uuid("host_generation_id", self.host_generation_id)
        _ordered_timestamps(self.issued_at, self.expires_at, label="presenter session binding")
        if (self.browser_binding_id is None) != (self.page_instance_id is None):
            raise WebShellPresenterValidationError("binding presenter provenance is incomplete.")
        if self.browser_binding_id is not None:
            _uuid("browser_binding_id", self.browser_binding_id)
            _uuid("page_instance_id", self.page_instance_id)

    def __repr__(self) -> str:
        return "<WebShellPresenterSessionBinding material=redacted>"


def _exact_object(
    value: object,
    *,
    fields: frozenset[str],
    label: str,
) -> dict[str, Any]:
    if type(value) is not dict or any(type(key) is not str for key in value):
        raise WebShellPresenterValidationError(f"{label} must be an exact object.")
    if set(value) != fields:
        raise WebShellPresenterValidationError(f"{label} fields are invalid.")
    return dict(value)


def _schema(schema_id: object, schema_version: object, expected_id: str) -> None:
    if type(schema_id) is not str or schema_id != expected_id:
        raise WebShellPresenterValidationError("schema_id is unsupported.")
    if type(schema_version) is not int or schema_version != WEB_SHELL_PRESENTER_SCHEMA_VERSION:
        raise WebShellPresenterValidationError("schema_version is unsupported.")


def _canonical_base64url_32(field_name: str, value: object) -> str:
    if type(value) is not str or _BASE64URL_PATTERN.fullmatch(value) is None:
        raise WebShellPresenterValidationError(f"{field_name} must be canonical 32-byte base64url.")
    try:
        decoded = base64.b64decode(value + "=", altchars=b"-_", validate=True)
    except (binascii.Error, ValueError) as exc:
        raise WebShellPresenterValidationError(
            f"{field_name} must be canonical 32-byte base64url."
        ) from exc
    if (
        len(decoded) != 32
        or base64.urlsafe_b64encode(decoded).rstrip(b"=").decode("ascii") != value
    ):
        raise WebShellPresenterValidationError(f"{field_name} must be canonical 32-byte base64url.")
    return value


def _decode_canonical_base64url_32(field_name: str, value: object) -> bytes:
    exact = _canonical_base64url_32(field_name, value)
    return base64.b64decode(exact + "=", altchars=b"-_", validate=True)


def _encode_base64url_32(field_name: str, value: object) -> str:
    if type(value) is not bytes or len(value) != 32:
        raise WebShellPresenterValidationError(f"{field_name} must contain exactly 32 bytes.")
    encoded = base64.urlsafe_b64encode(value).rstrip(b"=").decode("ascii")
    return _canonical_base64url_32(field_name, encoded)


def _uuid(field_name: str, value: object) -> str:
    if type(value) is not str or len(value) != 36:
        raise WebShellPresenterValidationError(f"{field_name} must be a canonical RFC 4122 UUID.")
    try:
        parsed = UUID(value)
    except (AttributeError, ValueError) as exc:
        raise WebShellPresenterValidationError(
            f"{field_name} must be a canonical RFC 4122 UUID."
        ) from exc
    if str(parsed) != value or parsed.variant != RFC_4122:
        raise WebShellPresenterValidationError(f"{field_name} must be a canonical RFC 4122 UUID.")
    return value


def _text(field_name: str, value: object, *, maximum: int = 255) -> str:
    if type(value) is not str or not value or value != value.strip():
        raise WebShellPresenterValidationError(f"{field_name} must be non-empty and unpadded.")
    if any(0xD800 <= ord(character) <= 0xDFFF for character in value):
        raise WebShellPresenterValidationError(f"{field_name} must contain Unicode scalars.")
    try:
        encoded = value.encode("utf-8")
    except UnicodeEncodeError as exc:
        raise WebShellPresenterValidationError(
            f"{field_name} must contain Unicode scalars."
        ) from exc
    if len(encoded) > maximum or "\x00" in value:
        raise WebShellPresenterValidationError(f"{field_name} exceeds its accepted form.")
    return value


def _authority_scope(value: object) -> str:
    return _text("authority_scope", value, maximum=8_192)


def _shell_origin(value: object) -> str:
    exact = _text("shell_origin", value)
    try:
        parsed = urlsplit(exact)
        hostname = parsed.hostname
        port = parsed.port
    except ValueError as exc:
        raise WebShellPresenterValidationError(
            "shell_origin must be an exact loopback Origin."
        ) from exc
    if (
        parsed.scheme not in {"http", "https"}
        or parsed.username is not None
        or parsed.password is not None
        or hostname not in _LOOPBACK_HOSTNAMES
        or port is None
        or port <= 0
        or parsed.path
        or parsed.query
        or parsed.fragment
    ):
        raise WebShellPresenterValidationError("shell_origin must be an exact loopback Origin.")
    serialized_host = f"[{hostname}]" if hostname == "::1" else hostname
    if exact != f"{parsed.scheme}://{serialized_host}:{port}":
        raise WebShellPresenterValidationError("shell_origin must be an exact loopback Origin.")
    return exact


def _enum(field_name: str, value: object, accepted: frozenset[str]) -> str:
    if type(value) is not str or value not in accepted:
        raise WebShellPresenterValidationError(f"{field_name} is unsupported.")
    return value


def _hmac_sha256(field_name: str, value: object) -> str:
    if type(value) is not str or _HMAC_SHA256_PATTERN.fullmatch(value) is None:
        raise WebShellPresenterValidationError(f"{field_name} must be canonical HMAC-SHA-256.")
    return value


def _commitment_and_fingerprint(commitment: object, fingerprint: object) -> None:
    exact_commitment = _hmac_sha256("target_commitment", commitment)
    if type(fingerprint) is not str or _FINGERPRINT_PATTERN.fullmatch(fingerprint) is None:
        raise WebShellPresenterValidationError(
            "fingerprint must be exactly 16 lowercase hexadecimal characters."
        )
    if fingerprint != exact_commitment.removeprefix("hmac-sha256:")[:16]:
        raise WebShellPresenterValidationError("fingerprint does not match target_commitment.")


def _timestamp(field_name: str, value: object) -> datetime:
    if type(value) is not str:
        raise WebShellPresenterValidationError(f"{field_name} must be UTC RFC 3339 seconds.")
    try:
        parsed = datetime.strptime(value, _TIMESTAMP_FORMAT).replace(tzinfo=UTC)
    except ValueError as exc:
        raise WebShellPresenterValidationError(
            f"{field_name} must be UTC RFC 3339 seconds."
        ) from exc
    if parsed.strftime(_TIMESTAMP_FORMAT) != value:
        raise WebShellPresenterValidationError(f"{field_name} must be UTC RFC 3339 seconds.")
    return parsed


def _ordered_timestamps(issued_at: object, expires_at: object, *, label: str) -> None:
    issued = _timestamp("issued_at", issued_at)
    expires = _timestamp("expires_at", expires_at)
    if expires <= issued:
        raise WebShellPresenterValidationError(f"{label} expiry must be after issuance.")


def _format_timestamp(value: datetime) -> str:
    if (
        type(value) is not datetime
        or value.tzinfo is None
        or value.utcoffset() != UTC.utcoffset(value)
        or value.microsecond != 0
    ):
        raise WebShellPresenterValidationError("host time must be an exact UTC whole second.")
    return value.strftime(_TIMESTAMP_FORMAT)


def _canonical_limit(value: object, *, maximum: int, label: str) -> None:
    try:
        encoded = canonical_json_bytes(value)
    except Exception as exc:
        raise WebShellPresenterValidationError(f"{label} must be canonical JSON.") from exc
    if len(encoded) > maximum:
        raise WebShellPresenterValidationError(f"{label} exceeds its byte limit.")


def _proof_matches_target(
    proof: WebShellPresenterProof,
    target: WebShellPresenterProofTarget,
    *,
    binding: WebShellPresenterSessionBinding,
) -> bool:
    return (
        proof.presenter_session_id == binding.presenter_session_id
        and target.presenter_session_id == binding.presenter_session_id
        and proof.target_kind == target.target_kind
        and proof.target_id == target.target_id
        and proof.decision == target.decision
        and proof.target_commitment == target.target_commitment
        and proof.fingerprint == target.fingerprint
        and proof.actor_id == binding.actor_id == target.actor_id
        and proof.authority_scope == binding.authority_scope == target.authority_scope
        and proof.shell_origin == binding.shell_origin == target.shell_origin
        and proof.presenter_nonce == target.presenter_nonce
    )


def _proof_time_is_valid(
    *,
    proof: WebShellPresenterProof,
    target: WebShellPresenterProofTarget,
    binding: WebShellPresenterSessionBinding,
    now: datetime,
) -> bool:
    session_issued = _timestamp("issued_at", binding.issued_at)
    session_expires = _timestamp("expires_at", binding.expires_at)
    target_issued = _timestamp("issued_at", target.issued_at)
    target_expires = _timestamp("expires_at", target.expires_at)
    proof_issued = _timestamp("issued_at", proof.issued_at)
    proof_expires = _timestamp("expires_at", proof.expires_at)
    return (
        max(session_issued, target_issued)
        <= proof_issued
        <= now
        < proof_expires
        <= min(session_expires, target_expires)
    )
