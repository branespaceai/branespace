"""Closed, non-secret custody claims for pre-Core OS-vault credentials."""

import json
import re
from dataclasses import dataclass
from typing import Literal
from uuid import UUID

from branespace.kernel.domain.substrate.secrets import SecretRef, SecretValue
from branespace.kernel.ports.substrate.secrets import SecretBackendPreconditionUnavailable

_INVALID = "boot credential ownership is unavailable"
_FIELDS = frozenset({"intent_id", "custody_id", "role", "target_digest", "secret_ref"})
_MAX_ENVELOPE_BYTES = 1024 * 1024


class BootCredentialOwnershipError(SecretBackendPreconditionUnavailable):
    """This call refused foreign, malformed or ambiguous credential custody.

    No conclusion follows about an earlier write or its eventual outcome.
    """


def _uuid(value: str) -> UUID:
    if type(value) is str:
        try:
            result = UUID(value)
            if str(result) == value:
                return result
        except ValueError:
            pass
    raise BootCredentialOwnershipError(_INVALID)


def reference_for(intent_id: str, custody_id: str, role: str) -> SecretRef:
    intent, custody = _uuid(intent_id), _uuid(custody_id)
    if type(role) is not str or role not in ("runtime", "operator"):
        raise BootCredentialOwnershipError(_INVALID)
    return SecretRef("os", f"core-storage.{intent.hex}.{role}.{custody.hex}")


@dataclass(frozen=True)
class BootCredentialClaim:
    intent_id: str
    custody_id: str
    role: Literal["runtime", "operator"]
    target_digest: str
    secret_ref: SecretRef

    def __post_init__(self) -> None:
        if (
            type(self.target_digest) is not str
            or re.fullmatch(r"[0-9a-f]{64}", self.target_digest) is None
            or type(self.secret_ref) is not SecretRef
            or self.secret_ref != reference_for(self.intent_id, self.custody_id, self.role)
        ):
            raise BootCredentialOwnershipError(_INVALID)

    def to_payload(self) -> dict[str, str]:
        return {
            "intent_id": self.intent_id,
            "custody_id": self.custody_id,
            "role": self.role,
            "target_digest": self.target_digest,
            "secret_ref": str(self.secret_ref),
        }

    @classmethod
    def from_payload(cls, value: object) -> BootCredentialClaim:
        if type(value) is dict and value.keys() == _FIELDS:
            try:
                return cls(
                    value["intent_id"],
                    value["custody_id"],
                    value["role"],
                    value["target_digest"],
                    SecretRef.parse(value["secret_ref"]),
                )
            except ValueError, BootCredentialOwnershipError:
                pass
        raise BootCredentialOwnershipError(_INVALID)


def encode_owned_credential(claim: BootCredentialClaim, value: SecretValue) -> SecretValue:
    if type(claim) is not BootCredentialClaim or type(value) is not SecretValue:
        raise BootCredentialOwnershipError(_INVALID)
    raw = json.dumps(
        {"version": 1, "claim": claim.to_payload(), "password": value.reveal()},
        ensure_ascii=True,
        separators=(",", ":"),
        sort_keys=True,
    )
    if len(raw.encode("utf-8")) > _MAX_ENVELOPE_BYTES:
        raise BootCredentialOwnershipError(_INVALID)
    return SecretValue(raw)


def _closed_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise BootCredentialOwnershipError(_INVALID)
        result[key] = value
    return result


def decode_owned_credential(claim: BootCredentialClaim, value: SecretValue) -> SecretValue:
    if type(claim) is BootCredentialClaim and type(value) is SecretValue:
        try:
            raw = value.reveal()
            if len(raw.encode("utf-8")) <= _MAX_ENVELOPE_BYTES:
                envelope = json.loads(raw, object_pairs_hook=_closed_object)
                if (
                    type(envelope) is dict
                    and envelope.keys() == {"version", "claim", "password"}
                    and type(envelope["version"]) is int
                    and envelope["version"] == 1
                    and BootCredentialClaim.from_payload(envelope["claim"]) == claim
                ):
                    return SecretValue(envelope["password"])
        except ValueError, RecursionError, BootCredentialOwnershipError:
            pass
    # Outside the handler: JSON errors can retain the complete secret input.
    raise BootCredentialOwnershipError(_INVALID)
