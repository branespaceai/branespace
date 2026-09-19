"""Closed values for reload-safe trusted Web Shell reattachment."""

from __future__ import annotations

import base64
import binascii
import re
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any, Self
from urllib.parse import urlsplit
from uuid import RFC_4122, UUID

from branespace.app.services.governance.local_access.web_shell_presenter import (
    WebShellPresenterSession,
)
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes

SHELL_SESSION_REATTACHMENT_REGISTRATION_SCHEMA_ID = "shell.session_reattachment_registration.v1"
SHELL_SESSION_REATTACHMENT_MATERIAL_SCHEMA_ID = "shell.session_reattachment.v1"
SHELL_SESSION_REATTACHMENT_PROOF_SCHEMA_ID = "shell.session_reattachment_proof.v1"
SHELL_SESSION_REATTACHMENT_RESULT_SCHEMA_ID = "shell.session_reattachment_result.v1"
SHELL_SESSION_REATTACHMENT_SCHEMA_VERSION = 1
SHELL_SESSION_REATTACHMENT_KEY_BYTES = 32
SHELL_SESSION_REATTACHMENT_PROOF_LIFETIME_SECONDS = 30
SHELL_SESSION_REATTACHMENT_MAX_BYTES = 16_384

_BASE64URL_32 = re.compile(r"^[A-Za-z0-9_-]{43}$", re.ASCII)
_HMAC_SHA256 = re.compile(r"^hmac-sha256:[0-9a-f]{64}$", re.ASCII)
_TIMESTAMP_FORMAT = "%Y-%m-%dT%H:%M:%SZ"
_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})


class ShellSessionReattachmentValidationError(ValueError):
    """Raised when a closed reattachment value is invalid."""


@dataclass(frozen=True, slots=True, repr=False)
class ShellSessionReattachmentMaterial:
    reattachment_id: str
    reattachment_key: str = field(repr=False)
    shell_origin: str
    issued_at: str
    expires_at: str
    schema_id: str = SHELL_SESSION_REATTACHMENT_MATERIAL_SCHEMA_ID
    schema_version: int = SHELL_SESSION_REATTACHMENT_SCHEMA_VERSION

    def __post_init__(self) -> None:
        _schema(
            self.schema_id,
            self.schema_version,
            SHELL_SESSION_REATTACHMENT_MATERIAL_SCHEMA_ID,
        )
        _uuid("reattachment_id", self.reattachment_id)
        _canonical_base64url_32("reattachment_key", self.reattachment_key)
        _shell_origin(self.shell_origin)
        _ordered_timestamps(self.issued_at, self.expires_at, label="reattachment")
        _bounded(self.to_payload(), label="Shell reattachment material")

    def to_payload(self) -> dict[str, object]:
        return {
            "schema_id": self.schema_id,
            "schema_version": self.schema_version,
            "reattachment_id": self.reattachment_id,
            "reattachment_key": self.reattachment_key,
            "shell_origin": self.shell_origin,
            "issued_at": self.issued_at,
            "expires_at": self.expires_at,
        }

    def __repr__(self) -> str:
        return "<ShellSessionReattachmentMaterial key=redacted>"


@dataclass(frozen=True, slots=True, repr=False)
class ShellSessionReattachmentProof:
    reattachment_id: str
    shell_origin: str
    nonce: str = field(repr=False)
    issued_at: str
    expires_at: str
    mac: str = field(repr=False)
    schema_id: str = SHELL_SESSION_REATTACHMENT_PROOF_SCHEMA_ID
    schema_version: int = SHELL_SESSION_REATTACHMENT_SCHEMA_VERSION

    def __post_init__(self) -> None:
        _schema(self.schema_id, self.schema_version, SHELL_SESSION_REATTACHMENT_PROOF_SCHEMA_ID)
        _uuid("reattachment_id", self.reattachment_id)
        _shell_origin(self.shell_origin)
        _canonical_base64url_32("nonce", self.nonce)
        issued, expires = _ordered_timestamps(
            self.issued_at,
            self.expires_at,
            label="reattachment proof",
        )
        if expires - issued != timedelta(seconds=SHELL_SESSION_REATTACHMENT_PROOF_LIFETIME_SECONDS):
            raise ShellSessionReattachmentValidationError("reattachment proof lifetime is invalid.")
        if type(self.mac) is not str or _HMAC_SHA256.fullmatch(self.mac) is None:
            raise ShellSessionReattachmentValidationError("reattachment proof MAC is invalid.")
        _bounded(self.to_payload(), label="Shell reattachment proof")

    @classmethod
    def from_payload(cls, payload: object) -> Self:
        exact = _exact_object(
            payload,
            fields=frozenset(
                {
                    "schema_id",
                    "schema_version",
                    "reattachment_id",
                    "shell_origin",
                    "nonce",
                    "issued_at",
                    "expires_at",
                    "mac",
                }
            ),
            label="Shell reattachment proof",
        )
        return cls(**exact)

    def unsigned_payload(self) -> dict[str, object]:
        return {
            "schema_id": self.schema_id,
            "schema_version": self.schema_version,
            "reattachment_id": self.reattachment_id,
            "shell_origin": self.shell_origin,
            "nonce": self.nonce,
            "issued_at": self.issued_at,
            "expires_at": self.expires_at,
        }

    def to_payload(self) -> dict[str, object]:
        return {**self.unsigned_payload(), "mac": self.mac}

    def __repr__(self) -> str:
        return "<ShellSessionReattachmentProof material=redacted>"


@dataclass(frozen=True, slots=True, repr=False)
class ShellSessionReattachmentResult:
    authority_token: str = field(repr=False)
    presenter_session: WebShellPresenterSession
    reattachment: ShellSessionReattachmentMaterial
    authorization_scheme: str = "Bearer"
    schema_id: str = SHELL_SESSION_REATTACHMENT_RESULT_SCHEMA_ID
    schema_version: int = SHELL_SESSION_REATTACHMENT_SCHEMA_VERSION

    def __post_init__(self) -> None:
        _schema(self.schema_id, self.schema_version, SHELL_SESSION_REATTACHMENT_RESULT_SCHEMA_ID)
        if self.authorization_scheme != "Bearer":
            raise ShellSessionReattachmentValidationError(
                "reattachment authorization scheme is invalid."
            )
        _secret("authority_token", self.authority_token)
        if type(self.presenter_session) is not WebShellPresenterSession:
            raise ShellSessionReattachmentValidationError(
                "reattachment presenter session is invalid."
            )
        if type(self.reattachment) is not ShellSessionReattachmentMaterial:
            raise ShellSessionReattachmentValidationError(
                "replacement reattachment material is invalid."
            )

    def __repr__(self) -> str:
        return "<ShellSessionReattachmentResult material=redacted>"


def canonical_base64url_32(name: str, value: object) -> str:
    return _canonical_base64url_32(name, value)


def format_timestamp(value: datetime) -> str:
    if type(value) is not datetime or value.tzinfo != UTC or value.microsecond != 0:
        raise ShellSessionReattachmentValidationError("timestamp is invalid.")
    return value.strftime(_TIMESTAMP_FORMAT)


def parse_timestamp(name: str, value: object) -> datetime:
    if type(value) is not str:
        raise ShellSessionReattachmentValidationError(f"{name} is invalid.")
    try:
        parsed = datetime.strptime(value, _TIMESTAMP_FORMAT).replace(tzinfo=UTC)
    except ValueError as error:
        raise ShellSessionReattachmentValidationError(f"{name} is invalid.") from error
    if parsed.strftime(_TIMESTAMP_FORMAT) != value:
        raise ShellSessionReattachmentValidationError(f"{name} is invalid.")
    return parsed


def _schema(schema_id: object, schema_version: object, expected_id: str) -> None:
    if schema_id != expected_id or type(schema_version) is not int or schema_version != 1:
        raise ShellSessionReattachmentValidationError("Shell reattachment schema is unsupported.")


def _uuid(name: str, value: object) -> str:
    if type(value) is not str or len(value) != 36:
        raise ShellSessionReattachmentValidationError(f"{name} is invalid.")
    try:
        parsed = UUID(value)
    except ValueError as error:
        raise ShellSessionReattachmentValidationError(f"{name} is invalid.") from error
    if str(parsed) != value or parsed.variant != RFC_4122:
        raise ShellSessionReattachmentValidationError(f"{name} is invalid.")
    return value


def _canonical_base64url_32(name: str, value: object) -> str:
    if type(value) is not str or _BASE64URL_32.fullmatch(value) is None:
        raise ShellSessionReattachmentValidationError(f"{name} is invalid.")
    try:
        decoded = base64.b64decode(value + "=", altchars=b"-_", validate=True)
    except (binascii.Error, ValueError) as error:
        raise ShellSessionReattachmentValidationError(f"{name} is invalid.") from error
    if (
        len(decoded) != SHELL_SESSION_REATTACHMENT_KEY_BYTES
        or base64.urlsafe_b64encode(decoded).rstrip(b"=").decode("ascii") != value
    ):
        raise ShellSessionReattachmentValidationError(f"{name} is invalid.")
    return value


def _shell_origin(value: object) -> str:
    if type(value) is not str or not value or value != value.strip() or "\0" in value:
        raise ShellSessionReattachmentValidationError("shell_origin is invalid.")
    parsed = urlsplit(value)
    if (
        parsed.scheme not in {"http", "https"}
        or parsed.hostname not in _LOOPBACK_HOSTS
        or parsed.port is None
        or parsed.path
        or parsed.query
        or parsed.fragment
        or parsed.username is not None
        or parsed.password is not None
        or parsed.geturl() != value
    ):
        raise ShellSessionReattachmentValidationError("shell_origin is invalid.")
    return value


def _ordered_timestamps(
    issued_at: object,
    expires_at: object,
    *,
    label: str,
) -> tuple[datetime, datetime]:
    issued = parse_timestamp("issued_at", issued_at)
    expires = parse_timestamp("expires_at", expires_at)
    if expires <= issued:
        raise ShellSessionReattachmentValidationError(f"{label} timestamps are invalid.")
    return issued, expires


def _secret(name: str, value: object) -> str:
    if (
        type(value) is not str
        or not value
        or value != value.strip()
        or any(character.isspace() for character in value)
    ):
        raise ShellSessionReattachmentValidationError(f"{name} is invalid.")
    return value


def _exact_object(
    value: object,
    *,
    fields: frozenset[str],
    label: str,
) -> dict[str, Any]:
    if type(value) is not dict or any(type(key) is not str for key in value):
        raise ShellSessionReattachmentValidationError(f"{label} must be an exact object.")
    if set(value) != fields:
        raise ShellSessionReattachmentValidationError(f"{label} fields are invalid.")
    return dict(value)


def _bounded(value: object, *, label: str) -> None:
    try:
        encoded = canonical_json_bytes(value)
    except Exception as error:
        raise ShellSessionReattachmentValidationError(f"{label} is invalid.") from error
    if len(encoded) > SHELL_SESSION_REATTACHMENT_MAX_BYTES:
        raise ShellSessionReattachmentValidationError(f"{label} is too large.")


__all__ = (
    "SHELL_SESSION_REATTACHMENT_MATERIAL_SCHEMA_ID",
    "SHELL_SESSION_REATTACHMENT_PROOF_LIFETIME_SECONDS",
    "SHELL_SESSION_REATTACHMENT_PROOF_SCHEMA_ID",
    "SHELL_SESSION_REATTACHMENT_REGISTRATION_SCHEMA_ID",
    "SHELL_SESSION_REATTACHMENT_RESULT_SCHEMA_ID",
    "ShellSessionReattachmentMaterial",
    "ShellSessionReattachmentProof",
    "ShellSessionReattachmentResult",
    "ShellSessionReattachmentValidationError",
    "canonical_base64url_32",
    "format_timestamp",
    "parse_timestamp",
)
