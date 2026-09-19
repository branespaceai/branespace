"""Exact non-secret values for the local Shell browser-binding projection."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import UTC, datetime
from urllib.parse import urlsplit
from uuid import RFC_4122, UUID

BINDING_CREDENTIAL_SCHEMA = "shell.browser_binding_credential.ecdsa_p256.v2"
BINDING_BRANE_TYPE = "kernel.local_shell_browser_binding.v1"
BINDING_EVENT_SOURCE = "kernel.local_shell_browser_bindings"
BINDING_REGISTERED_EVENT_TYPE = "kernel.local_shell_browser_binding.registered.v1"
BINDING_REVOKED_EVENT_TYPE = "kernel.local_shell_browser_binding.revoked.v1"
BINDING_ACTOR_ID = "local.node.operator"
BINDING_LIFECYCLE_STATES = frozenset({"active", "revoked"})
BINDING_REVOCATION_REASONS = frozenset(
    {
        "user_requested",
        "key_lost",
        "origin_rebound",
        "installation_replaced",
        "credential_migrated",
    }
)

_BASE64URL_SPKI = re.compile(r"^[A-Za-z0-9_-]{122}$", re.ASCII)
_EVENT_TIMESTAMP = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}Z$", re.ASCII)


class LocalShellBrowserBindingValidationError(ValueError):
    """Raised when a durable browser-binding value is outside its closed form."""


@dataclass(frozen=True, slots=True)
class LocalShellBrowserBindingRegistration:
    binding_id: str
    binding_brane_id: str
    installation_id: str
    shell_origin: str
    credential_schema: str
    public_spki_base64url: str
    registration_request_id: str
    registration_grant_id: str
    actor_id: str = BINDING_ACTOR_ID

    def __post_init__(self) -> None:
        _uuid("binding_id", self.binding_id)
        _uuid("binding_brane_id", self.binding_brane_id)
        _uuid("installation_id", self.installation_id)
        _origin(self.shell_origin)
        if self.credential_schema != BINDING_CREDENTIAL_SCHEMA:
            raise LocalShellBrowserBindingValidationError("credential schema is unsupported.")
        _public_spki(self.public_spki_base64url)
        _uuid("registration_request_id", self.registration_request_id)
        _uuid("registration_grant_id", self.registration_grant_id)
        if self.actor_id != BINDING_ACTOR_ID:
            raise LocalShellBrowserBindingValidationError("binding actor is unsupported.")


@dataclass(frozen=True, slots=True)
class LocalShellBrowserBindingRevocation:
    binding_id: str
    revocation_request_id: str
    reason_code: str

    def __post_init__(self) -> None:
        _uuid("binding_id", self.binding_id)
        _uuid("revocation_request_id", self.revocation_request_id)
        if self.reason_code not in BINDING_REVOCATION_REASONS:
            raise LocalShellBrowserBindingValidationError("revocation reason is unsupported.")


@dataclass(frozen=True, slots=True)
class LocalShellBrowserBinding:
    binding_id: str
    binding_brane_id: str
    installation_id: str
    actor_id: str
    shell_origin: str
    credential_schema: str
    public_spki_base64url: str
    registration_request_id: str
    registration_grant_id: str
    registered_event_id: str
    registered_at: str
    lifecycle_state: str
    latest_lifecycle_event_id: str
    revocation_request_id: str | None
    revoked_event_id: str | None
    revocation_reason_code: str | None
    revoked_at: str | None
    last_used_at: str | None

    def __post_init__(self) -> None:
        LocalShellBrowserBindingRegistration(
            binding_id=self.binding_id,
            binding_brane_id=self.binding_brane_id,
            installation_id=self.installation_id,
            actor_id=self.actor_id,
            shell_origin=self.shell_origin,
            credential_schema=self.credential_schema,
            public_spki_base64url=self.public_spki_base64url,
            registration_request_id=self.registration_request_id,
            registration_grant_id=self.registration_grant_id,
        )
        _uuid("registered_event_id", self.registered_event_id)
        _event_timestamp("registered_at", self.registered_at)
        if self.lifecycle_state not in BINDING_LIFECYCLE_STATES:
            raise LocalShellBrowserBindingValidationError("binding lifecycle is unsupported.")
        _uuid("latest_lifecycle_event_id", self.latest_lifecycle_event_id)
        if self.lifecycle_state == "active":
            if (
                self.latest_lifecycle_event_id != self.registered_event_id
                or self.revocation_request_id is not None
                or self.revoked_event_id is not None
                or self.revocation_reason_code is not None
                or self.revoked_at is not None
            ):
                raise LocalShellBrowserBindingValidationError(
                    "active binding lifecycle is invalid."
                )
        else:
            _uuid("revocation_request_id", self.revocation_request_id)
            _uuid("revoked_event_id", self.revoked_event_id)
            if self.latest_lifecycle_event_id != self.revoked_event_id:
                raise LocalShellBrowserBindingValidationError(
                    "revoked binding lifecycle is invalid."
                )
            if self.revocation_reason_code not in BINDING_REVOCATION_REASONS:
                raise LocalShellBrowserBindingValidationError("revocation reason is unsupported.")
            _event_timestamp("revoked_at", self.revoked_at)
        if self.last_used_at is not None:
            _event_timestamp("last_used_at", self.last_used_at)

    @property
    def active(self) -> bool:
        return self.lifecycle_state == "active"


def binding_from_row(row: object) -> LocalShellBrowserBinding:
    try:
        return LocalShellBrowserBinding(
            binding_id=row["binding_id"],
            binding_brane_id=row["binding_brane_id"],
            installation_id=row["installation_id"],
            actor_id=row["actor_id"],
            shell_origin=row["shell_origin"],
            credential_schema=row["credential_schema"],
            public_spki_base64url=row["public_spki_base64url"],
            registration_request_id=row["registration_request_id"],
            registration_grant_id=row["registration_grant_id"],
            registered_event_id=row["registered_event_id"],
            registered_at=row["registered_at"],
            lifecycle_state=row["lifecycle_state"],
            latest_lifecycle_event_id=row["latest_lifecycle_event_id"],
            revocation_request_id=row["revocation_request_id"],
            revoked_event_id=row["revoked_event_id"],
            revocation_reason_code=row["revocation_reason_code"],
            revoked_at=row["revoked_at"],
            last_used_at=row["last_used_at"],
        )
    except (KeyError, TypeError) as exc:
        raise LocalShellBrowserBindingValidationError(
            "browser-binding projection row is invalid."
        ) from exc


def registration_payload(value: LocalShellBrowserBindingRegistration) -> dict[str, object]:
    return {
        "schema_version": 1,
        "binding_id": value.binding_id,
        "binding_brane_id": value.binding_brane_id,
        "installation_id": value.installation_id,
        "actor_id": value.actor_id,
        "shell_origin": value.shell_origin,
        "credential_schema": value.credential_schema,
        "public_spki_base64url": value.public_spki_base64url,
        "registration_request_id": value.registration_request_id,
        "registration_grant_id": value.registration_grant_id,
    }


def revocation_payload(
    value: LocalShellBrowserBindingRevocation,
    *,
    binding_brane_id: str,
    prior_lifecycle_event_id: str,
) -> dict[str, object]:
    return {
        "schema_version": 1,
        "binding_id": value.binding_id,
        "binding_brane_id": _uuid("binding_brane_id", binding_brane_id),
        "prior_lifecycle_event_id": _uuid("prior_lifecycle_event_id", prior_lifecycle_event_id),
        "revocation_request_id": value.revocation_request_id,
        "reason_code": value.reason_code,
    }


def _uuid(field_name: str, value: object) -> str:
    if type(value) is not str or len(value) != 36:
        raise LocalShellBrowserBindingValidationError(f"{field_name} is invalid.")
    try:
        parsed = UUID(value)
    except (AttributeError, ValueError) as exc:
        raise LocalShellBrowserBindingValidationError(f"{field_name} is invalid.") from exc
    if str(parsed) != value or parsed.variant != RFC_4122:
        raise LocalShellBrowserBindingValidationError(f"{field_name} is invalid.")
    return value


def _origin(value: object) -> str:
    if type(value) is not str:
        raise LocalShellBrowserBindingValidationError("Shell origin is invalid.")
    try:
        parsed = urlsplit(value)
        port = parsed.port
    except ValueError as exc:
        raise LocalShellBrowserBindingValidationError("Shell origin is invalid.") from exc
    if (
        parsed.scheme != "http"
        or parsed.hostname != "127.0.0.1"
        or parsed.username is not None
        or parsed.password is not None
        or port is None
        or not 1 <= port <= 65535
        or parsed.path
        or parsed.query
        or parsed.fragment
        or value != f"http://127.0.0.1:{port}"
    ):
        raise LocalShellBrowserBindingValidationError("Shell origin is invalid.")
    return value


def _public_spki(value: object) -> str:
    if type(value) is not str or _BASE64URL_SPKI.fullmatch(value) is None:
        raise LocalShellBrowserBindingValidationError("public SPKI encoding is invalid.")
    return value


def _event_timestamp(field_name: str, value: object) -> str:
    if type(value) is not str or _EVENT_TIMESTAMP.fullmatch(value) is None:
        raise LocalShellBrowserBindingValidationError(f"{field_name} is invalid.")
    try:
        datetime.strptime(value, "%Y-%m-%dT%H:%M:%S.%fZ").replace(tzinfo=UTC)
    except ValueError as exc:
        raise LocalShellBrowserBindingValidationError(f"{field_name} is invalid.") from exc
    return value


__all__ = (
    "BINDING_ACTOR_ID",
    "BINDING_BRANE_TYPE",
    "BINDING_CREDENTIAL_SCHEMA",
    "BINDING_EVENT_SOURCE",
    "BINDING_REGISTERED_EVENT_TYPE",
    "BINDING_REVOKED_EVENT_TYPE",
    "BINDING_REVOCATION_REASONS",
    "LocalShellBrowserBinding",
    "LocalShellBrowserBindingRegistration",
    "LocalShellBrowserBindingRevocation",
    "LocalShellBrowserBindingValidationError",
    "binding_from_row",
    "registration_payload",
    "revocation_payload",
)
