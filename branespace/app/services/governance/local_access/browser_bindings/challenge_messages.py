from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from branespace.data_layer.sqlite.governance.local_shell_browser_bindings import (
    LocalShellBrowserBinding,
)

from .contracts import (
    MANAGEMENT_CHALLENGE_RESULT_SCHEMA,
    PAIRING_CHALLENGE_RESULT_SCHEMA,
    REGISTRATION_CHALLENGE_RESULT_SCHEMA,
    RENEWAL_CHALLENGE_RESULT_SCHEMA,
    BrowserBindingChallengeResult,
    BrowserBindingProtocolError,
    ManagementChallengeRequest,
    ManagementChallengeResult,
    PairingChallengeRequest,
    RegistrationChallengeRequest,
    RenewalChallengeRequest,
    RenewalResult,
)
from .cryptography import (
    BrowserBindingProofInvalidError,
    encode_canonical_base64url,
    verify_p256_p1363_signature,
)
from .signing import SIGNING_INPUT_SCHEMA, build_signing_frame


@dataclass(slots=True, repr=False)
class _Challenge:
    challenge_id: str
    operation: str
    binding_id: str
    request_id: str
    signing_input: bytes
    issued_at: str
    expires_at: str
    deadline: float
    public_spki_base64url: str
    launch_presenter_session_id: str | None = None
    registration_grant_id: str | None = None
    credential_schema: str | None = None
    page_instance_id: str | None = None
    target_browser: str | None = None
    target_binding_id: str | None = None
    reason_code: str | None = None
    consumed: bool = False

    def __repr__(self) -> str:
        return f"<_Challenge operation={self.operation!r} material=redacted>"


@dataclass(frozen=True, slots=True)
class _RegistrationGrant:
    grant_id: str
    request: RegistrationChallengeRequest


@dataclass(slots=True, repr=False)
class _RenewalReadback:
    binding_id: str
    page_instance_id: str
    result: RenewalResult | None
    deadline: float

    def __repr__(self) -> str:
        return "<_RenewalReadback authority_generation=redacted>"


def _decode_spki(value: str) -> bytes:
    from .cryptography import canonical_p256_spki

    return canonical_p256_spki(value)


def _registration_matches_binding(
    request: RegistrationChallengeRequest,
    binding: LocalShellBrowserBinding,
) -> bool:
    return (
        request.binding_id == binding.binding_id
        and request.registration_request_id == binding.registration_request_id
        and request.credential_schema == binding.credential_schema
        and request.public_spki_base64url == binding.public_spki_base64url
    )


def _same_pending_registration(
    prior: RegistrationChallengeRequest,
    candidate: RegistrationChallengeRequest,
) -> bool:
    """Allow a fresh explicit launch to resume one unchanged pending key."""

    return (
        prior.binding_id == candidate.binding_id
        and prior.registration_request_id == candidate.registration_request_id
        and prior.credential_schema == candidate.credential_schema
        and prior.public_spki_base64url == candidate.public_spki_base64url
    )


@dataclass(frozen=True, slots=True)
class BrowserBindingChallengeEncoder:
    """Encode challenges within one immutable installation/origin/authority scope."""

    _installation_id: str
    _shell_origin: str
    _authority_scope: str

    def _new_registration_challenge(
        self,
        request: RegistrationChallengeRequest,
        registration_grant_id: str,
        *,
        material: tuple[str, str, str, float, bytes],
    ) -> _Challenge:
        challenge_id, issued, expires, deadline, nonce = material
        signing_input = build_signing_frame(
            (
                ("schema", SIGNING_INPUT_SCHEMA.encode()),
                ("operation", b"registration"),
                ("challenge_id", challenge_id.encode()),
                ("binding_id", request.binding_id.encode()),
                ("installation_id", self._installation_id.encode()),
                ("shell_origin", self._shell_origin.encode()),
                ("authority_scope", self._authority_scope.encode()),
                ("expires_at", expires.encode()),
                ("registration_request_id", request.registration_request_id.encode()),
                ("registration_grant_id", registration_grant_id.encode()),
                (
                    "launch_presenter_session_id",
                    request.launch_presenter_session_id.encode(),
                ),
                ("credential_schema", request.credential_schema.encode()),
                ("public_spki", _decode_spki(request.public_spki_base64url)),
                ("nonce", nonce),
            )
        )
        return _Challenge(
            challenge_id=challenge_id,
            operation="registration",
            binding_id=request.binding_id,
            request_id=request.registration_request_id,
            signing_input=signing_input,
            issued_at=issued,
            expires_at=expires,
            deadline=deadline,
            public_spki_base64url=request.public_spki_base64url,
            launch_presenter_session_id=request.launch_presenter_session_id,
            registration_grant_id=registration_grant_id,
            credential_schema=request.credential_schema,
        )

    def _new_renewal_challenge(
        self,
        request: RenewalChallengeRequest,
        binding: LocalShellBrowserBinding,
        *,
        material: tuple[str, str, str, float, bytes],
    ) -> _Challenge:
        challenge_id, issued, expires, deadline, nonce = material
        signing_input = build_signing_frame(
            (
                ("schema", SIGNING_INPUT_SCHEMA.encode()),
                ("operation", b"renewal"),
                ("challenge_id", challenge_id.encode()),
                ("binding_id", request.binding_id.encode()),
                ("installation_id", self._installation_id.encode()),
                ("shell_origin", self._shell_origin.encode()),
                ("authority_scope", self._authority_scope.encode()),
                ("expires_at", expires.encode()),
                ("renewal_request_id", request.renewal_request_id.encode()),
                ("page_instance_id", request.page_instance_id.encode()),
                ("nonce", nonce),
            )
        )
        return _Challenge(
            challenge_id=challenge_id,
            operation="renewal",
            binding_id=request.binding_id,
            request_id=request.renewal_request_id,
            signing_input=signing_input,
            issued_at=issued,
            expires_at=expires,
            deadline=deadline,
            public_spki_base64url=binding.public_spki_base64url,
            page_instance_id=request.page_instance_id,
        )

    def _new_pairing_challenge(
        self,
        request: PairingChallengeRequest,
        binding: LocalShellBrowserBinding,
        *,
        material: tuple[str, str, str, float, bytes],
    ) -> _Challenge:
        challenge_id, issued, expires, deadline, nonce = material
        signing_input = build_signing_frame(
            (
                ("schema", SIGNING_INPUT_SCHEMA.encode()),
                ("operation", b"pairing"),
                ("challenge_id", challenge_id.encode()),
                ("binding_id", request.binding_id.encode()),
                ("installation_id", self._installation_id.encode()),
                ("shell_origin", self._shell_origin.encode()),
                ("authority_scope", self._authority_scope.encode()),
                ("expires_at", expires.encode()),
                ("pairing_request_id", request.pairing_request_id.encode()),
                ("page_instance_id", request.page_instance_id.encode()),
                ("target_browser", request.target_browser.encode()),
                ("nonce", nonce),
            )
        )
        return _Challenge(
            challenge_id=challenge_id,
            operation="pairing",
            binding_id=request.binding_id,
            request_id=request.pairing_request_id,
            signing_input=signing_input,
            issued_at=issued,
            expires_at=expires,
            deadline=deadline,
            public_spki_base64url=binding.public_spki_base64url,
            page_instance_id=request.page_instance_id,
            target_browser=request.target_browser,
        )

    def _new_management_challenge(
        self,
        request: ManagementChallengeRequest,
        binding: LocalShellBrowserBinding,
        *,
        material: tuple[str, str, str, float, bytes],
    ) -> _Challenge:
        challenge_id, issued, expires, deadline, nonce = material
        signing_input = build_signing_frame(
            (
                ("schema", SIGNING_INPUT_SCHEMA.encode()),
                ("operation", request.operation.encode()),
                ("challenge_id", challenge_id.encode()),
                ("binding_id", request.binding_id.encode()),
                ("installation_id", self._installation_id.encode()),
                ("shell_origin", self._shell_origin.encode()),
                ("authority_scope", self._authority_scope.encode()),
                ("expires_at", expires.encode()),
                ("management_request_id", request.management_request_id.encode()),
                ("page_instance_id", request.page_instance_id.encode()),
                ("target_binding_id", request.target_binding_id.encode()),
                ("reason_code", request.reason_code.encode()),
                ("nonce", nonce),
            )
        )
        return _Challenge(
            challenge_id=challenge_id,
            operation=request.operation,
            binding_id=request.binding_id,
            request_id=request.management_request_id,
            signing_input=signing_input,
            issued_at=issued,
            expires_at=expires,
            deadline=deadline,
            public_spki_base64url=binding.public_spki_base64url,
            page_instance_id=request.page_instance_id,
            target_binding_id=request.target_binding_id,
            reason_code=request.reason_code,
        )


def _challenge_result(challenge: _Challenge, *, created: bool) -> BrowserBindingChallengeResult:
    schema = (
        REGISTRATION_CHALLENGE_RESULT_SCHEMA
        if challenge.operation == "registration"
        else PAIRING_CHALLENGE_RESULT_SCHEMA
        if challenge.operation == "pairing"
        else RENEWAL_CHALLENGE_RESULT_SCHEMA
    )
    return BrowserBindingChallengeResult(
        schema=schema,
        challenge_id=challenge.challenge_id,
        binding_id=challenge.binding_id,
        request_id=challenge.request_id,
        signing_input_base64url=encode_canonical_base64url(challenge.signing_input),
        issued_at=challenge.issued_at,
        expires_at=challenge.expires_at,
        created=created,
    )


def _management_challenge_result(
    challenge: _Challenge, *, created: bool
) -> ManagementChallengeResult:
    return ManagementChallengeResult(
        schema=MANAGEMENT_CHALLENGE_RESULT_SCHEMA,
        challenge_id=challenge.challenge_id,
        binding_id=challenge.binding_id,
        management_request_id=challenge.request_id,
        operation=challenge.operation,
        signing_input_base64url=encode_canonical_base64url(challenge.signing_input),
        issued_at=challenge.issued_at,
        expires_at=challenge.expires_at,
        created=created,
    )


def _verify_ecdsa(challenge: _Challenge, signature: str) -> None:
    try:
        verify_p256_p1363_signature(
            public_spki_base64url=challenge.public_spki_base64url,
            signing_input=challenge.signing_input,
            signature_base64url=signature,
        )
    except BrowserBindingProofInvalidError:
        raise BrowserBindingProtocolError("proof_invalid") from None


def _format_timestamp(value: datetime) -> str:
    return value.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def _text(value: object) -> str:
    if type(value) is not str or not value or value != value.strip():
        raise ValueError("coordinator text value is invalid.")
    return value


def _monotonic_snapshot(monotonic_now: Callable[[], float]) -> float:
    value = monotonic_now()
    if type(value) not in {int, float} or isinstance(value, bool) or not math.isfinite(value):
        raise BrowserBindingProtocolError("coordinator_unavailable")
    return float(value)


def _utc_snapshot(utc_now: Callable[[], datetime]) -> datetime:
    value = utc_now()
    if type(value) is not datetime or value.tzinfo is None or value.utcoffset() != timedelta(0):
        raise BrowserBindingProtocolError("coordinator_unavailable")
    return value.astimezone(UTC)


def _allocate_uuid(new_uuid: Callable[[], str]) -> str:
    value = new_uuid()
    try:
        from uuid import RFC_4122, UUID

        parsed = UUID(value)
    except AttributeError, TypeError, ValueError:
        raise BrowserBindingProtocolError("coordinator_unavailable") from None
    if str(parsed) != value or parsed.variant != RFC_4122:
        raise BrowserBindingProtocolError("coordinator_unavailable")
    return value
