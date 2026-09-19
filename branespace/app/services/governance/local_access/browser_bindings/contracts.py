"""Closed v2 values for local Shell browser-binding authority."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Self
from uuid import RFC_4122, UUID

from branespace.app.services.governance.local_access.browser_bindings.cryptography import (
    canonical_p256_spki,
)
from branespace.app.services.governance.local_access.web_shell_presenter import (
    WebShellBindingPresenterSession,
)
from branespace.data_layer.sqlite.governance.local_shell_browser_bindings import (
    BINDING_CREDENTIAL_SCHEMA,
    LocalShellBrowserBinding,
)

BROWSER_BINDING_PROTOCOL_VERSION = 2
BROWSER_BINDING_MAX_BODY_BYTES = 16_384
BROWSER_BINDING_ERROR_SCHEMA = "shell.browser_binding.error.v2"

REGISTRATION_CHALLENGE_REQUEST_SCHEMA = "shell.browser_binding.registration_challenge_request.v2"
REGISTRATION_CHALLENGE_RESULT_SCHEMA = "shell.browser_binding.registration_challenge_result.v2"
REGISTRATION_PROOF_SCHEMA = "shell.browser_binding.registration_proof.v2"
REGISTRATION_RESULT_SCHEMA = "shell.browser_binding.registration_result.v2"
RENEWAL_CHALLENGE_REQUEST_SCHEMA = "shell.browser_binding.renewal_challenge_request.v2"
RENEWAL_CHALLENGE_RESULT_SCHEMA = "shell.browser_binding.renewal_challenge_result.v2"
RENEWAL_PROOF_SCHEMA = "shell.browser_binding.renewal_proof.v2"
RENEWAL_RESULT_SCHEMA = "shell.browser_binding.renewal_result.v2"
PAIRING_CHALLENGE_REQUEST_SCHEMA = "shell.browser_binding.pairing_challenge_request.v2"
PAIRING_CHALLENGE_RESULT_SCHEMA = "shell.browser_binding.pairing_challenge_result.v2"
PAIRING_PROOF_SCHEMA = "shell.browser_binding.pairing_proof.v2"
PAIRING_RESULT_SCHEMA = "shell.browser_binding.pairing_result.v2"
MANAGEMENT_CHALLENGE_REQUEST_SCHEMA = "shell.browser_binding.management_challenge_request.v2"
MANAGEMENT_CHALLENGE_RESULT_SCHEMA = "shell.browser_binding.management_challenge_result.v2"
INVENTORY_PROOF_SCHEMA = "shell.browser_binding.inventory_proof.v2"
INVENTORY_RESULT_SCHEMA = "shell.browser_binding.inventory_result.v2"
REVOCATION_PROOF_SCHEMA = "shell.browser_binding.revocation_proof.v2"
REVOCATION_RESULT_SCHEMA = "shell.browser_binding.revocation_result.v2"
AUTHORITY_GENERATION_SCHEMA = "shell.browser_authority_generation.v2"

PAIRING_BROWSER_TARGETS = frozenset({"default", "safari", "chrome", "firefox", "edge"})
MANAGEMENT_OPERATIONS = frozenset({"inventory", "revocation"})

_ERRORS: dict[str, tuple[int, str]] = {
    "invalid_request": (400, "The browser-binding request is invalid."),
    "schema_unsupported": (400, "The browser-binding schema is unsupported."),
    "authority_required": (401, "Current command authority is required."),
    "proof_invalid": (401, "The browser-binding proof is invalid."),
    "origin_mismatch": (403, "The trusted Shell origin is required."),
    "binding_revoked": (403, "The browser binding is unavailable."),
    "pairing_not_authorized": (403, "Trusted pairing authority is required."),
    "not_found": (404, "The browser binding was not found."),
    "route_not_found": (404, "The browser-binding route was not found."),
    "method_unsupported": (405, "The browser-binding method is unsupported."),
    "challenge_unknown": (404, "The browser-binding challenge is unknown."),
    "challenge_consumed": (409, "The browser-binding challenge was already consumed."),
    "idempotency_conflict": (409, "The request identity conflicts."),
    "registration_conflict": (409, "The browser-binding registration conflicts."),
    "registration_committed": (409, "The browser-binding registration is committed."),
    "registration_grant_consumed": (409, "The registration grant was already consumed."),
    "expired": (410, "The browser-binding challenge expired."),
    "media_type_unsupported": (415, "Content-Type application/json is required."),
    "host_misdirected": (421, "The Shell proxy host is misdirected."),
    "quota_exceeded": (429, "The browser-binding quota was exceeded."),
    "coordinator_unavailable": (503, "Browser-binding authority is unavailable."),
}


class BrowserBindingProtocolError(RuntimeError):
    def __init__(self, code: str) -> None:
        try:
            status, message = _ERRORS[code]
        except KeyError as exc:
            raise ValueError("browser-binding error code is unsupported.") from exc
        super().__init__(message)
        self.code = code
        self.status_code = status
        self.message = message

    def to_payload(self) -> dict[str, object]:
        return {
            "schema": BROWSER_BINDING_ERROR_SCHEMA,
            "version": BROWSER_BINDING_PROTOCOL_VERSION,
            "code": self.code,
            "message": self.message,
            "retryable": False,
        }


@dataclass(frozen=True, slots=True)
class RegistrationChallengeRequest:
    binding_id: str
    registration_request_id: str
    launch_presenter_session_id: str
    credential_schema: str
    public_spki_base64url: str

    def __post_init__(self) -> None:
        _uuid(self.binding_id)
        _uuid(self.registration_request_id)
        _uuid(self.launch_presenter_session_id)
        if self.credential_schema != BINDING_CREDENTIAL_SCHEMA:
            raise ValueError("credential schema is unsupported.")
        canonical_p256_spki(self.public_spki_base64url)


@dataclass(frozen=True, slots=True)
class RegistrationProof:
    challenge_id: str
    binding_id: str
    launch_presenter_session_id: str
    ecdsa_signature_base64url: str = field(repr=False)
    launch_presenter_mac: str = field(repr=False)

    def __post_init__(self) -> None:
        _uuid(self.challenge_id)
        _uuid(self.binding_id)
        _uuid(self.launch_presenter_session_id)
        _nonempty(self.ecdsa_signature_base64url)
        _nonempty(self.launch_presenter_mac)


@dataclass(frozen=True, slots=True)
class RenewalChallengeRequest:
    binding_id: str
    page_instance_id: str
    renewal_request_id: str

    def __post_init__(self) -> None:
        _uuid(self.binding_id)
        _uuid(self.page_instance_id)
        _uuid(self.renewal_request_id)


@dataclass(frozen=True, slots=True)
class RenewalProof:
    challenge_id: str
    binding_id: str
    ecdsa_signature_base64url: str = field(repr=False)

    def __post_init__(self) -> None:
        _uuid(self.challenge_id)
        _uuid(self.binding_id)
        _nonempty(self.ecdsa_signature_base64url)


@dataclass(frozen=True, slots=True)
class PairingChallengeRequest:
    binding_id: str
    page_instance_id: str
    pairing_request_id: str
    target_browser: str

    def __post_init__(self) -> None:
        _uuid(self.binding_id)
        _uuid(self.page_instance_id)
        _uuid(self.pairing_request_id)
        if self.target_browser not in PAIRING_BROWSER_TARGETS:
            raise ValueError("pairing browser target is unsupported.")


@dataclass(frozen=True, slots=True)
class PairingProof:
    challenge_id: str
    binding_id: str
    ecdsa_signature_base64url: str = field(repr=False)

    def __post_init__(self) -> None:
        _uuid(self.challenge_id)
        _uuid(self.binding_id)
        _nonempty(self.ecdsa_signature_base64url)


@dataclass(frozen=True, slots=True)
class ManagementChallengeRequest:
    binding_id: str
    page_instance_id: str
    management_request_id: str
    operation: str
    target_binding_id: str
    reason_code: str

    def __post_init__(self) -> None:
        _uuid(self.binding_id)
        _uuid(self.page_instance_id)
        _uuid(self.management_request_id)
        if self.operation not in MANAGEMENT_OPERATIONS:
            raise ValueError("management operation is unsupported.")
        if self.operation == "inventory":
            if self.target_binding_id or self.reason_code:
                raise ValueError("inventory target fields must be empty.")
            return
        _uuid(self.target_binding_id)
        if self.reason_code not in {
            "user_requested",
            "key_lost",
            "origin_rebound",
            "installation_replaced",
            "credential_migrated",
        }:
            raise ValueError("revocation reason is unsupported.")


@dataclass(frozen=True, slots=True)
class InventoryProof:
    challenge_id: str
    binding_id: str
    ecdsa_signature_base64url: str = field(repr=False)

    def __post_init__(self) -> None:
        _uuid(self.challenge_id)
        _uuid(self.binding_id)
        _nonempty(self.ecdsa_signature_base64url)


@dataclass(frozen=True, slots=True)
class RevocationProof:
    challenge_id: str
    binding_id: str
    ecdsa_signature_base64url: str = field(repr=False)

    def __post_init__(self) -> None:
        _uuid(self.challenge_id)
        _uuid(self.binding_id)
        _nonempty(self.ecdsa_signature_base64url)


@dataclass(frozen=True, slots=True)
class BrowserBindingChallengeResult:
    schema: str
    challenge_id: str
    binding_id: str
    request_id: str
    signing_input_base64url: str = field(repr=False)
    issued_at: str
    expires_at: str
    created: bool = field(compare=False)
    version: int = BROWSER_BINDING_PROTOCOL_VERSION

    def __post_init__(self) -> None:
        if self.schema not in {
            REGISTRATION_CHALLENGE_RESULT_SCHEMA,
            RENEWAL_CHALLENGE_RESULT_SCHEMA,
            PAIRING_CHALLENGE_RESULT_SCHEMA,
        }:
            raise ValueError("challenge result schema is unsupported.")
        _uuid(self.challenge_id)
        _uuid(self.binding_id)
        _uuid(self.request_id)
        _nonempty(self.signing_input_base64url)
        _timestamp(self.issued_at)
        _timestamp(self.expires_at)
        if type(self.created) is not bool or self.version != BROWSER_BINDING_PROTOCOL_VERSION:
            raise ValueError("challenge result is invalid.")

    def to_payload(self) -> dict[str, object]:
        request_field = {
            REGISTRATION_CHALLENGE_RESULT_SCHEMA: "registration_request_id",
            RENEWAL_CHALLENGE_RESULT_SCHEMA: "renewal_request_id",
            PAIRING_CHALLENGE_RESULT_SCHEMA: "pairing_request_id",
        }[self.schema]
        return {
            "schema": self.schema,
            "version": self.version,
            "challenge_id": self.challenge_id,
            "binding_id": self.binding_id,
            request_field: self.request_id,
            "signing_input_base64url": self.signing_input_base64url,
            "issued_at": self.issued_at,
            "expires_at": self.expires_at,
        }


@dataclass(frozen=True, slots=True)
class RegistrationResult:
    binding_id: str
    registration_request_id: str
    installation_id: str
    shell_origin: str
    credential_schema: str
    registered_at: str
    created: bool = field(compare=False)
    state: str = "active"
    schema: str = REGISTRATION_RESULT_SCHEMA
    version: int = BROWSER_BINDING_PROTOCOL_VERSION

    @classmethod
    def from_binding(cls, binding: LocalShellBrowserBinding, *, created: bool) -> Self:
        if not binding.active:
            raise BrowserBindingProtocolError("binding_revoked")
        return cls(
            binding_id=binding.binding_id,
            registration_request_id=binding.registration_request_id,
            installation_id=binding.installation_id,
            shell_origin=binding.shell_origin,
            credential_schema=binding.credential_schema,
            registered_at=_event_timestamp_to_v2(binding.registered_at),
            created=created,
        )

    def to_payload(self) -> dict[str, object]:
        return {
            "schema": self.schema,
            "version": self.version,
            "state": self.state,
            "binding_id": self.binding_id,
            "registration_request_id": self.registration_request_id,
            "installation_id": self.installation_id,
            "shell_origin": self.shell_origin,
            "credential_schema": self.credential_schema,
            "registered_at": self.registered_at,
        }


@dataclass(frozen=True, slots=True, repr=False)
class BrowserAuthorityGeneration:
    generation_id: str
    supervisor_lifetime_id: str
    authority_token: str = field(repr=False)
    presenter_session: WebShellBindingPresenterSession
    schema: str = AUTHORITY_GENERATION_SCHEMA
    authorization_scheme: str = "Bearer"

    def __post_init__(self) -> None:
        _uuid(self.generation_id)
        _uuid4(self.supervisor_lifetime_id)
        _nonempty(self.authority_token)
        if self.schema != AUTHORITY_GENERATION_SCHEMA or self.authorization_scheme != "Bearer":
            raise ValueError("authority generation is invalid.")

    def to_payload(self) -> dict[str, object]:
        presenter = self.presenter_session
        return {
            "schema": self.schema,
            "generation_id": self.generation_id,
            "supervisor_lifetime_id": self.supervisor_lifetime_id,
            "authorization_scheme": self.authorization_scheme,
            "authority_token": self.authority_token,
            "presenter_session": {
                "schema": presenter.schema,
                "presenter_session_id": presenter.presenter_session_id,
                "presenter_session_key": presenter.presenter_session_key,
                "binding_id": presenter.binding_id,
                "page_instance_id": presenter.page_instance_id,
                "shell_origin": presenter.shell_origin,
                "actor_id": presenter.actor_id,
                "authority_scope": presenter.authority_scope,
                "issued_at": _whole_second_to_v2(presenter.issued_at),
                "expires_at": _whole_second_to_v2(presenter.expires_at),
            },
        }


@dataclass(frozen=True, slots=True, repr=False)
class RenewalResult:
    binding_id: str
    installation_id: str
    shell_origin: str
    authority_generation: BrowserAuthorityGeneration
    created: bool = field(compare=False)
    schema: str = RENEWAL_RESULT_SCHEMA
    version: int = BROWSER_BINDING_PROTOCOL_VERSION

    def to_payload(self) -> dict[str, object]:
        return {
            "schema": self.schema,
            "version": self.version,
            "binding_id": self.binding_id,
            "installation_id": self.installation_id,
            "shell_origin": self.shell_origin,
            "authority_generation": self.authority_generation.to_payload(),
        }


@dataclass(frozen=True, slots=True, repr=False)
class PairingResult:
    pairing_request_id: str
    pairing_launch_id: str
    trusted_launch_url: str = field(repr=False)
    expires_at: str
    created: bool = field(compare=False)
    schema: str = PAIRING_RESULT_SCHEMA
    version: int = BROWSER_BINDING_PROTOCOL_VERSION

    def __post_init__(self) -> None:
        _uuid(self.pairing_request_id)
        _uuid(self.pairing_launch_id)
        _nonempty(self.trusted_launch_url)
        _timestamp(self.expires_at)
        if (
            type(self.created) is not bool
            or self.schema != PAIRING_RESULT_SCHEMA
            or self.version != BROWSER_BINDING_PROTOCOL_VERSION
        ):
            raise ValueError("pairing result is invalid.")

    def to_payload(self) -> dict[str, object]:
        return {
            "schema": self.schema,
            "version": self.version,
            "pairing_request_id": self.pairing_request_id,
            "pairing_launch_id": self.pairing_launch_id,
            "trusted_launch_url": self.trusted_launch_url,
            "expires_at": self.expires_at,
        }


@dataclass(frozen=True, slots=True)
class ManagementChallengeResult:
    challenge_id: str
    binding_id: str
    management_request_id: str
    operation: str
    signing_input_base64url: str = field(repr=False)
    issued_at: str
    expires_at: str
    created: bool = field(compare=False)
    schema: str = MANAGEMENT_CHALLENGE_RESULT_SCHEMA
    version: int = BROWSER_BINDING_PROTOCOL_VERSION

    def __post_init__(self) -> None:
        _uuid(self.challenge_id)
        _uuid(self.binding_id)
        _uuid(self.management_request_id)
        if self.operation not in MANAGEMENT_OPERATIONS:
            raise ValueError("management operation is unsupported.")
        _nonempty(self.signing_input_base64url)
        _timestamp(self.issued_at)
        _timestamp(self.expires_at)
        if (
            type(self.created) is not bool
            or self.schema != MANAGEMENT_CHALLENGE_RESULT_SCHEMA
            or self.version != BROWSER_BINDING_PROTOCOL_VERSION
        ):
            raise ValueError("management challenge result is invalid.")

    def to_payload(self) -> dict[str, object]:
        return {
            "schema": self.schema,
            "version": self.version,
            "challenge_id": self.challenge_id,
            "binding_id": self.binding_id,
            "management_request_id": self.management_request_id,
            "operation": self.operation,
            "signing_input_base64url": self.signing_input_base64url,
            "issued_at": self.issued_at,
            "expires_at": self.expires_at,
        }


@dataclass(frozen=True, slots=True)
class BindingInventoryResult:
    bindings: tuple[LocalShellBrowserBinding, ...]
    schema: str = INVENTORY_RESULT_SCHEMA
    version: int = BROWSER_BINDING_PROTOCOL_VERSION

    def __post_init__(self) -> None:
        if (
            type(self.bindings) is not tuple
            or len(self.bindings) > 16
            or any(type(binding) is not LocalShellBrowserBinding for binding in self.bindings)
            or self.schema != INVENTORY_RESULT_SCHEMA
            or self.version != BROWSER_BINDING_PROTOCOL_VERSION
        ):
            raise ValueError("binding inventory is invalid.")

    def to_payload(self) -> dict[str, object]:
        return {
            "schema": self.schema,
            "version": self.version,
            "bindings": [_inventory_item(binding) for binding in self.bindings],
        }


@dataclass(frozen=True, slots=True)
class RevocationResult:
    revocation_request_id: str
    binding_id: str
    reason_code: str
    revoked_at: str
    created: bool = field(compare=False)
    lifecycle_state: str = "revoked"
    schema: str = REVOCATION_RESULT_SCHEMA
    version: int = BROWSER_BINDING_PROTOCOL_VERSION

    @classmethod
    def from_binding(cls, binding: LocalShellBrowserBinding, *, created: bool) -> Self:
        if (
            binding.active
            or binding.revocation_request_id is None
            or binding.revocation_reason_code is None
            or binding.revoked_at is None
        ):
            raise ValueError("revoked binding result is unavailable.")
        return cls(
            revocation_request_id=binding.revocation_request_id,
            binding_id=binding.binding_id,
            reason_code=binding.revocation_reason_code,
            revoked_at=_event_timestamp_to_v2(binding.revoked_at),
            created=created,
        )

    def to_payload(self) -> dict[str, object]:
        return {
            "schema": self.schema,
            "version": self.version,
            "revocation_request_id": self.revocation_request_id,
            "binding_id": self.binding_id,
            "lifecycle_state": self.lifecycle_state,
            "reason_code": self.reason_code,
            "revoked_at": self.revoked_at,
        }


def exact_payload(payload: object, *, schema: str, fields: frozenset[str]) -> dict[str, Any]:
    if type(payload) is not dict or set(payload) != fields:
        raise BrowserBindingProtocolError("invalid_request")
    if payload.get("schema") != schema:
        raise BrowserBindingProtocolError("schema_unsupported")
    if (
        type(payload.get("version")) is not int
        or payload.get("version") != BROWSER_BINDING_PROTOCOL_VERSION
    ):
        raise BrowserBindingProtocolError("schema_unsupported")
    return dict(payload)


def _uuid(value: object) -> str:
    if type(value) is not str or len(value) != 36:
        raise ValueError("identity is invalid.")
    try:
        parsed = UUID(value)
    except (AttributeError, ValueError) as exc:
        raise ValueError("identity is invalid.") from exc
    if str(parsed) != value or parsed.variant != RFC_4122:
        raise ValueError("identity is invalid.")
    return value


def _uuid4(value: object) -> str:
    canonical = _uuid(value)
    if UUID(canonical).version != 4:
        raise ValueError("identity is invalid.")
    return canonical


def _nonempty(value: object) -> str:
    if (
        type(value) is not str
        or not value
        or value != value.strip()
        or any(character.isspace() for character in value)
    ):
        raise ValueError("text value is invalid.")
    return value


def _timestamp(value: object) -> datetime:
    if type(value) is not str:
        raise ValueError("timestamp is invalid.")
    try:
        parsed = datetime.strptime(value, "%Y-%m-%dT%H:%M:%S.%fZ").replace(tzinfo=UTC)
    except ValueError as exc:
        raise ValueError("timestamp is invalid.") from exc
    if parsed.strftime("%Y-%m-%dT%H:%M:%S.%fZ") != value:
        raise ValueError("timestamp is invalid.")
    return parsed


def _event_timestamp_to_v2(value: str) -> str:
    parsed = datetime.strptime(value, "%Y-%m-%dT%H:%M:%S.%fZ").replace(tzinfo=UTC)
    return parsed.strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def _whole_second_to_v2(value: str) -> str:
    parsed = datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)
    return parsed.strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def _inventory_item(binding: LocalShellBrowserBinding) -> dict[str, object]:
    item: dict[str, object] = {
        "binding_id": binding.binding_id,
        "credential_schema": binding.credential_schema,
        "shell_origin": binding.shell_origin,
        "lifecycle_state": binding.lifecycle_state,
        "registered_at": _event_timestamp_to_v2(binding.registered_at),
    }
    if binding.revoked_at is not None:
        item["revoked_at"] = _event_timestamp_to_v2(binding.revoked_at)
    if binding.last_used_at is not None:
        item["last_used_at"] = _event_timestamp_to_v2(binding.last_used_at)
    return item


__all__ = (
    "AUTHORITY_GENERATION_SCHEMA",
    "BROWSER_BINDING_ERROR_SCHEMA",
    "BROWSER_BINDING_MAX_BODY_BYTES",
    "BROWSER_BINDING_PROTOCOL_VERSION",
    "INVENTORY_PROOF_SCHEMA",
    "INVENTORY_RESULT_SCHEMA",
    "MANAGEMENT_CHALLENGE_REQUEST_SCHEMA",
    "MANAGEMENT_CHALLENGE_RESULT_SCHEMA",
    "PAIRING_BROWSER_TARGETS",
    "PAIRING_CHALLENGE_REQUEST_SCHEMA",
    "PAIRING_CHALLENGE_RESULT_SCHEMA",
    "PAIRING_PROOF_SCHEMA",
    "PAIRING_RESULT_SCHEMA",
    "REGISTRATION_CHALLENGE_REQUEST_SCHEMA",
    "REGISTRATION_CHALLENGE_RESULT_SCHEMA",
    "REGISTRATION_PROOF_SCHEMA",
    "REGISTRATION_RESULT_SCHEMA",
    "RENEWAL_CHALLENGE_REQUEST_SCHEMA",
    "RENEWAL_CHALLENGE_RESULT_SCHEMA",
    "RENEWAL_PROOF_SCHEMA",
    "RENEWAL_RESULT_SCHEMA",
    "REVOCATION_PROOF_SCHEMA",
    "REVOCATION_RESULT_SCHEMA",
    "BindingInventoryResult",
    "BrowserAuthorityGeneration",
    "BrowserBindingChallengeResult",
    "BrowserBindingProtocolError",
    "InventoryProof",
    "ManagementChallengeRequest",
    "ManagementChallengeResult",
    "PairingChallengeRequest",
    "PairingProof",
    "PairingResult",
    "RegistrationChallengeRequest",
    "RegistrationProof",
    "RegistrationResult",
    "RenewalChallengeRequest",
    "RenewalProof",
    "RenewalResult",
    "RevocationProof",
    "RevocationResult",
    "exact_payload",
)
