from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class VerifiedLoginIdentity:
    """Login proof only; no membership, role, ownership or execution authority."""

    context_id: str
    issuer: str
    subject: str
    issued_at: int
    verified_at: int
    expires_at: int


@dataclass(frozen=True)
class CompletedOidcLogin:
    identity: VerifiedLoginIdentity
    access_token: str = field(repr=False)
    access_token_expires_at: int
    # The ID token is deliberately not exposed as a managed API bearer.


@dataclass(frozen=True)
class VerifiedAccessIdentity:
    """Authenticated API identity, requiring independent live Core authorization."""

    context_id: str
    issuer: str
    subject: str
    audience: str
    client_id: str
    issued_at: int
    expires_at: int
