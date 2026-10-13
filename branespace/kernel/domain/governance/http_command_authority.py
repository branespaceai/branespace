from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from urllib.parse import urlsplit
from uuid import RFC_4122, UUID

from branespace.kernel.domain.substrate.branes import Brane
from branespace.kernel.domain.substrate.events import Event


class LocalHttpCommandAuthorityValidationError(ValueError):
    """Raised when local HTTP authority input violates invariants."""


@dataclass(frozen=True)
class LocalHttpCommandAuthorityDecision:
    allowed: bool
    reason: str
    authority_scope: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.allowed, bool):
            raise LocalHttpCommandAuthorityValidationError("allowed must be a bool.")
        object.__setattr__(self, "reason", require_non_empty("reason", self.reason))
        if self.authority_scope is not None:
            object.__setattr__(
                self,
                "authority_scope",
                require_non_empty("authority_scope", self.authority_scope),
            )


def require_non_empty(field_name: str, value: str | None) -> str:
    if not isinstance(value, str):
        raise LocalHttpCommandAuthorityValidationError(f"{field_name} must be a string.")
    if value != value.strip() or not value:
        raise LocalHttpCommandAuthorityValidationError(f"{field_name} must not be empty or padded.")
    return value


# Durable local browser authority is separate from a process-local bearer decision.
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


def replay_browser_binding_events(
    events: Iterable[Event], branes: Mapping[str, Brane]
) -> dict[str, LocalShellBrowserBinding]:
    """Fold the closed lifecycle while validating canonical graph provenance."""
    rebuilt: dict[str, LocalShellBrowserBinding] = {}
    unique = {
        name: set()
        for name in (
            "binding_brane_id",
            "registration_request_id",
            "registration_grant_id",
            "revocation_request_id",
        )
    }
    previous_sequence = 0
    for event in events:
        if event.sequence <= previous_sequence:
            raise LocalShellBrowserBindingValidationError("browser-binding event order is invalid.")
        previous_sequence = event.sequence
        if event.source != BINDING_EVENT_SOURCE:
            raise LocalShellBrowserBindingValidationError(
                "browser-binding event source is invalid."
            )
        payload = dict(event.payload)
        if event.event_type == BINDING_REGISTERED_EVENT_TYPE:
            expected = {
                "schema_version",
                "binding_id",
                "binding_brane_id",
                "installation_id",
                "actor_id",
                "shell_origin",
                "credential_schema",
                "public_spki_base64url",
                "registration_request_id",
                "registration_grant_id",
            }
            if (
                type(payload) is not dict
                or set(payload) != expected
                or type(payload["schema_version"]) is not int
                or payload["schema_version"] != 1
            ):
                raise LocalShellBrowserBindingValidationError(
                    "browser-binding registration event is invalid."
                )
            registration = LocalShellBrowserBindingRegistration(
                **{key: payload[key] for key in expected if key != "schema_version"}
            )
            if registration.binding_id in rebuilt:
                raise LocalShellBrowserBindingValidationError(
                    "browser binding was registered twice."
                )
            for name in ("binding_brane_id", "registration_request_id", "registration_grant_id"):
                value = getattr(registration, name)
                if value in unique[name]:
                    raise LocalShellBrowserBindingValidationError(
                        "browser-binding identity is reused."
                    )
                unique[name].add(value)
            brane = branes.get(registration.binding_brane_id)
            if (
                brane is None
                or brane.brane_type != BINDING_BRANE_TYPE
                or brane.source_event_id != event.id
                or event.actor_id != registration.actor_id
            ):
                raise LocalShellBrowserBindingValidationError("browser-binding brane is invalid.")
            rebuilt[registration.binding_id] = LocalShellBrowserBinding(
                **asdict(registration),
                registered_event_id=event.id,
                registered_at=event.created_at,
                lifecycle_state="active",
                latest_lifecycle_event_id=event.id,
                revocation_request_id=None,
                revoked_event_id=None,
                revocation_reason_code=None,
                revoked_at=None,
                last_used_at=None,
            )
            continue
        if event.event_type != BINDING_REVOKED_EVENT_TYPE:
            raise LocalShellBrowserBindingValidationError("browser-binding event type is invalid.")
        expected = {
            "schema_version",
            "binding_id",
            "binding_brane_id",
            "prior_lifecycle_event_id",
            "revocation_request_id",
            "reason_code",
        }
        if (
            type(payload) is not dict
            or set(payload) != expected
            or type(payload["schema_version"]) is not int
            or payload["schema_version"] != 1
        ):
            raise LocalShellBrowserBindingValidationError(
                "browser-binding revocation event is invalid."
            )
        current = rebuilt.get(payload["binding_id"]) if type(payload["binding_id"]) is str else None
        revocation = LocalShellBrowserBindingRevocation(
            binding_id=payload["binding_id"],
            revocation_request_id=payload["revocation_request_id"],
            reason_code=payload["reason_code"],
        )
        if (
            current is None
            or not current.active
            or payload["binding_brane_id"] != current.binding_brane_id
            or payload["prior_lifecycle_event_id"] != current.latest_lifecycle_event_id
            or event.actor_id != current.actor_id
        ):
            raise LocalShellBrowserBindingValidationError(
                "browser-binding revocation transition is invalid."
            )
        if revocation.revocation_request_id in unique["revocation_request_id"]:
            raise LocalShellBrowserBindingValidationError(
                "browser-binding revocation identity is reused."
            )
        unique["revocation_request_id"].add(revocation.revocation_request_id)
        rebuilt[current.binding_id] = LocalShellBrowserBinding(
            binding_id=current.binding_id,
            binding_brane_id=current.binding_brane_id,
            installation_id=current.installation_id,
            actor_id=current.actor_id,
            shell_origin=current.shell_origin,
            credential_schema=current.credential_schema,
            public_spki_base64url=current.public_spki_base64url,
            registration_request_id=current.registration_request_id,
            registration_grant_id=current.registration_grant_id,
            registered_event_id=current.registered_event_id,
            registered_at=current.registered_at,
            lifecycle_state="revoked",
            latest_lifecycle_event_id=event.id,
            revocation_request_id=revocation.revocation_request_id,
            revoked_event_id=event.id,
            revocation_reason_code=revocation.reason_code,
            revoked_at=event.created_at,
            last_used_at=None,
        )
    return rebuilt
