"""Shared strict values for the ADR-123 sequential HTTP schema family."""

from __future__ import annotations

import base64
import binascii
import re
from datetime import UTC, datetime
from typing import Annotated, Any, Literal
from urllib.parse import urlsplit
from uuid import RFC_4122, UUID

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, model_validator

from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.substrate.json_values import to_json_compatible
from branespace.surfaces.http.features.agents.agent_runs.sequential.contracts import (
    validate_memory_scope_id,
)

MAX_SIGNED_64 = (1 << 63) - 1
MAX_PREPARE_REQUEST_BYTES = 2_000_000
MAX_CHALLENGE_PACKET_BYTES = 2_097_152
MAX_HTTP_PREPARE_START_BODY_BYTES = 2_097_152
MAX_PREPARE_RESULT_BYTES = 4_194_304
MAX_INITIAL_DECISION_BYTES = 4_194_304
MAX_OPERATION_PACKET_BYTES = 262_144
MAX_OPERATION_DECISION_BYTES = 16_384
MAX_CANCEL_BYTES = 16_384
MAX_HTTP_RESPONSE_BYTES = 4_194_304

_BASE64URL_32 = re.compile(r"^[A-Za-z0-9_-]{43}$", re.ASCII)
_HMAC_SHA256 = re.compile(r"^hmac-sha256:[0-9a-f]{64}$", re.ASCII)
_SHA256 = re.compile(r"^sha256:[0-9a-f]{64}$", re.ASCII)
_FINGERPRINT = re.compile(r"^[0-9a-f]{16}$", re.ASCII)
_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})


class StrictSchema(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
        strict=True,
        frozen=True,
        hide_input_in_errors=True,
    )

    def __repr__(self) -> str:
        return f"<{type(self).__name__} redacted>"

    def __str__(self) -> str:
        return repr(self)


def _identifier(value: str) -> str:
    if not value or value != value.strip() or "\x00" in value:
        raise ValueError("identifier must be non-empty and unpadded.")
    try:
        encoded = value.encode("utf-8")
    except UnicodeEncodeError:
        raise ValueError("identifier must contain Unicode scalars.") from None
    if len(encoded) > 255:
        raise ValueError("identifier exceeds 255 UTF-8 bytes.")
    return value


def _authority_scope(value: str) -> str:
    if not value or value != value.strip() or "\x00" in value:
        raise ValueError("authority scope must be non-empty and unpadded.")
    try:
        encoded = value.encode("utf-8")
    except UnicodeEncodeError:
        raise ValueError("authority scope must contain Unicode scalars.") from None
    if len(encoded) > 8_192:
        raise ValueError("authority scope exceeds 8192 UTF-8 bytes.")
    return value


def _canonical_uuid(value: str) -> str:
    try:
        parsed = UUID(value)
    except ValueError:
        raise ValueError("value must be a canonical RFC 4122 UUID.") from None
    if parsed.variant != RFC_4122 or str(parsed) != value:
        raise ValueError("value must be a canonical RFC 4122 UUID.")
    return value


def _canonical_base64url_32(value: str) -> str:
    if _BASE64URL_32.fullmatch(value) is None:
        raise ValueError("value must be canonical 32-byte base64url.")
    try:
        decoded = base64.b64decode(value + "=", altchars=b"-_", validate=True)
    except binascii.Error, ValueError:
        raise ValueError("value must be canonical 32-byte base64url.") from None
    if (
        len(decoded) != 32
        or base64.urlsafe_b64encode(decoded).rstrip(b"=").decode("ascii") != value
    ):
        raise ValueError("value must be canonical 32-byte base64url.")
    return value


def _canonical_hmac(value: str) -> str:
    if _HMAC_SHA256.fullmatch(value) is None:
        raise ValueError("value must be a canonical HMAC-SHA-256 commitment.")
    return value


def _canonical_sha256(value: str) -> str:
    if _SHA256.fullmatch(value) is None:
        raise ValueError("value must be a canonical SHA-256 digest.")
    return value


def _canonical_fingerprint(value: str) -> str:
    if _FINGERPRINT.fullmatch(value) is None:
        raise ValueError("value must be a 16-character lowercase hexadecimal fingerprint.")
    return value


def _canonical_timestamp(value: str) -> str:
    try:
        parsed = datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)
    except ValueError:
        raise ValueError("value must be UTC RFC 3339 whole seconds.") from None
    if parsed.strftime("%Y-%m-%dT%H:%M:%SZ") != value:
        raise ValueError("value must be UTC RFC 3339 whole seconds.")
    return value


def _shell_origin(value: str) -> str:
    _identifier(value)
    try:
        parsed = urlsplit(value)
        hostname = parsed.hostname
        port = parsed.port
    except ValueError:
        raise ValueError("shell_origin must be an exact loopback Origin.") from None
    if (
        parsed.scheme not in {"http", "https"}
        or parsed.username is not None
        or parsed.password is not None
        or hostname not in _LOOPBACK_HOSTS
        or port is None
        or not 1 <= port <= 65_535
        or parsed.path
        or parsed.query
        or parsed.fragment
    ):
        raise ValueError("shell_origin must be an exact loopback Origin.")
    serialized_host = f"[{hostname}]" if hostname == "::1" else hostname
    if value != f"{parsed.scheme}://{serialized_host}:{port}":
        raise ValueError("shell_origin must be an exact loopback Origin.")
    return value


type Identifier = Annotated[str, AfterValidator(_identifier)]
type MemoryScopeId = Annotated[str, AfterValidator(validate_memory_scope_id)]
type AuthorityScope = Annotated[str, AfterValidator(_authority_scope)]
type CanonicalUuid = Annotated[str, AfterValidator(_canonical_uuid)]
type CanonicalBase64url32 = Annotated[str, AfterValidator(_canonical_base64url_32)]
type CanonicalHmac = Annotated[str, AfterValidator(_canonical_hmac)]
type CanonicalSha256 = Annotated[str, AfterValidator(_canonical_sha256)]
type CanonicalFingerprint = Annotated[str, AfterValidator(_canonical_fingerprint)]
type CanonicalTimestamp = Annotated[str, AfterValidator(_canonical_timestamp)]
type ShellOrigin = Annotated[str, AfterValidator(_shell_origin)]
type NonnegativeSigned64 = Annotated[int, Field(strict=True, ge=0, le=MAX_SIGNED_64)]
type PositiveSigned64 = Annotated[int, Field(strict=True, ge=1, le=MAX_SIGNED_64)]
type ExactOne = Annotated[int, Field(strict=True, ge=1, le=1)]


def _require_true(value: bool) -> bool:
    if value is not True:
        raise ValueError("value must be exactly true.")
    return value


type ExactTrue = Annotated[bool, Field(strict=True), AfterValidator(_require_true)]


def plain_object(value: object, *, label: str) -> dict[str, Any]:
    compatible = to_json_compatible(value)
    if type(compatible) is not dict:
        raise TypeError(f"{label} must be an exact JSON object.")
    return compatible


def bounded(payload: object, *, maximum: int, label: str) -> None:
    if len(canonical_json_bytes(payload)) > maximum:
        raise ValueError(f"{label} exceeds its canonical byte limit.")


class AgentRunTextBlockSchema(StrictSchema):
    type: Literal["text"]
    text: str = Field(min_length=1)


class AgentRunRequestSchema(StrictSchema):
    schema_version: ExactOne
    goal: list[AgentRunTextBlockSchema] = Field(min_length=1)
    metadata: dict[str, Any] = Field(default_factory=dict)

    @model_validator(mode="after")
    def require_empty_metadata(self) -> AgentRunRequestSchema:
        if self.metadata:
            raise ValueError("metadata must be an empty object.")
        return self


class ExactExecutablePredicateSchema(StrictSchema):
    schema_id: Literal["computer.execute.predicate.run_delegated.v1"]
    schema_version: ExactOne
    predicate_ordinal: Annotated[int, Field(ge=1, le=16)]
    approval_requirement: Literal["run_delegated", "per_operation"]
    predicate_kind: Literal["exact_executable"]
    executable: str = Field(min_length=1)


class AdvertisedShellPredicateSchema(ExactExecutablePredicateSchema):
    predicate_kind: Literal["advertised_shell"]
    shell_profile_id: Identifier
    executable_revision: Identifier
    dialect_id: Identifier
    arbitrary_shell_script: ExactTrue


type ComputerPredicateSchema = Annotated[
    ExactExecutablePredicateSchema | AdvertisedShellPredicateSchema,
    Field(discriminator="predicate_kind"),
]


class WebShellPresenterProofSchema(StrictSchema):
    schema_id: Literal["agent.run.web_shell_presenter_proof.v1"]
    schema_version: ExactOne
    presenter_session_id: CanonicalUuid
    target_kind: Literal[
        "run_plan",
        "computer_operation",
        "computer_operation_for_request",
        "computer_folder_for_request",
    ]
    target_id: CanonicalUuid
    decision: Literal["approve", "deny"]
    target_commitment: CanonicalHmac
    fingerprint: CanonicalFingerprint
    actor_id: Identifier
    authority_scope: AuthorityScope
    shell_origin: ShellOrigin
    presenter_nonce: CanonicalBase64url32
    issued_at: CanonicalTimestamp
    expires_at: CanonicalTimestamp
    mac: CanonicalHmac

    @model_validator(mode="after")
    def validate_correlated_material(self) -> WebShellPresenterProofSchema:
        if self.fingerprint != self.target_commitment.removeprefix("hmac-sha256:")[:16]:
            raise ValueError("fingerprint does not match target_commitment.")
        issued = datetime.strptime(self.issued_at, "%Y-%m-%dT%H:%M:%SZ")
        expires = datetime.strptime(self.expires_at, "%Y-%m-%dT%H:%M:%SZ")
        if expires <= issued:
            raise ValueError("presenter proof expiry must follow issuance.")
        bounded(
            self.model_dump(mode="json", exclude_unset=True),
            maximum=MAX_OPERATION_DECISION_BYTES,
            label="presenter proof",
        )
        return self


__all__ = (
    "AdvertisedShellPredicateSchema",
    "AgentRunRequestSchema",
    "AgentRunTextBlockSchema",
    "AuthorityScope",
    "CanonicalBase64url32",
    "CanonicalFingerprint",
    "CanonicalHmac",
    "CanonicalSha256",
    "CanonicalTimestamp",
    "CanonicalUuid",
    "ComputerPredicateSchema",
    "ExactExecutablePredicateSchema",
    "ExactOne",
    "ExactTrue",
    "Identifier",
    "MAX_CANCEL_BYTES",
    "MAX_CHALLENGE_PACKET_BYTES",
    "MAX_HTTP_PREPARE_START_BODY_BYTES",
    "MAX_HTTP_RESPONSE_BYTES",
    "MAX_INITIAL_DECISION_BYTES",
    "MAX_OPERATION_DECISION_BYTES",
    "MAX_OPERATION_PACKET_BYTES",
    "MAX_PREPARE_REQUEST_BYTES",
    "MAX_PREPARE_RESULT_BYTES",
    "MemoryScopeId",
    "NonnegativeSigned64",
    "PositiveSigned64",
    "StrictSchema",
    "WebShellPresenterProofSchema",
    "bounded",
    "plain_object",
)
