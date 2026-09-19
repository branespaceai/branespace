"""Bounded in-memory custody for one-use trusted Shell reattachment proofs."""

from __future__ import annotations

import base64
import hmac
import secrets
import threading
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import NoReturn
from uuid import uuid4

from branespace.app.services.governance.local_access.web_shell_presenter import (
    InMemoryWebShellPresenterRegistry,
    WebShellPresenterSession,
)
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes

from .dtos import (
    SHELL_SESSION_REATTACHMENT_KEY_BYTES,
    ShellSessionReattachmentMaterial,
    ShellSessionReattachmentProof,
    ShellSessionReattachmentResult,
    ShellSessionReattachmentValidationError,
    canonical_base64url_32,
    format_timestamp,
    parse_timestamp,
)

SHELL_SESSION_REATTACHMENT_MAX_ACTIVE = 64


class ShellSessionReattachmentUnavailableError(RuntimeError):
    """Raised without material when a reattachment cannot be established."""


@dataclass(slots=True, repr=False)
class _ReattachmentRecord:
    presenter_session_id: str
    shell_origin: str
    actor_id: str
    authority_scope: str
    host_generation_id: str
    issued_at: str
    expires_at: str
    key: bytearray

    def wipe(self) -> None:
        _wipe(self.key)

    def __repr__(self) -> str:
        return "<_ReattachmentRecord key=redacted>"


class InMemoryShellSessionReattachmentRegistry:
    """Rotate browser-held proof keys into fresh memory-only Shell sessions."""

    __slots__ = (
        "_actor_id",
        "_authority_scope",
        "_authority_token",
        "_closed",
        "_host_generation_id",
        "_lock",
        "_new_uuid",
        "_presenter_index",
        "_presenter_registry",
        "_random_bytes",
        "_records",
        "_shell_origin",
        "_utc_now",
    )

    def __init__(
        self,
        *,
        authority_token: str,
        presenter_registry: InMemoryWebShellPresenterRegistry,
        shell_origin: str,
        actor_id: str,
        authority_scope: str,
        host_generation_id: str,
        utc_now: Callable[[], datetime] | None = None,
        random_bytes: Callable[[int], bytes] = secrets.token_bytes,
        new_uuid: Callable[[], str] | None = None,
    ) -> None:
        if type(presenter_registry) is not InMemoryWebShellPresenterRegistry:
            raise ShellSessionReattachmentValidationError("presenter registry is unavailable.")
        self._authority_token = _secret("authority_token", authority_token)
        self._presenter_registry = presenter_registry
        self._shell_origin = _text("shell_origin", shell_origin)
        self._actor_id = _text("actor_id", actor_id)
        self._authority_scope = _text("authority_scope", authority_scope)
        self._host_generation_id = _text("host_generation_id", host_generation_id)
        self._utc_now = _default_utc_now if utc_now is None else utc_now
        self._random_bytes = random_bytes
        self._new_uuid = (lambda: str(uuid4())) if new_uuid is None else new_uuid
        if (
            not callable(self._utc_now)
            or not callable(random_bytes)
            or not callable(self._new_uuid)
        ):
            raise ShellSessionReattachmentValidationError(
                "reattachment clocks, entropy, and identity must be callable."
            )
        self._records: dict[str, _ReattachmentRecord] = {}
        self._presenter_index: dict[str, str] = {}
        self._closed = False
        self._lock = threading.Lock()

    def register(
        self,
        *,
        presenter_session_id: str,
        shell_origin: str,
        authority_scope: str,
    ) -> ShellSessionReattachmentMaterial:
        now = self._utc_snapshot()
        binding = self._presenter_registry.resolve_session(
            presenter_session_id=presenter_session_id,
            shell_origin=shell_origin,
            actor_id=self._actor_id,
            authority_scope=authority_scope,
            host_generation_id=self._host_generation_id,
        )
        if binding is None:
            raise _unavailable()
        expires = parse_timestamp("expires_at", binding.expires_at)
        if now >= expires:
            raise _unavailable()
        with self._lock:
            if self._closed or shell_origin != self._shell_origin:
                raise _unavailable()
            if not hmac.compare_digest(authority_scope, self._authority_scope):
                raise _unavailable()
            self._discard_presenter_record_locked(presenter_session_id)
            self._discard_expired_locked(now)
            if len(self._records) >= SHELL_SESSION_REATTACHMENT_MAX_ACTIVE:
                raise _unavailable()
            return self._issue_record_locked(
                presenter_session_id=presenter_session_id,
                issued_at=format_timestamp(now),
                expires_at=binding.expires_at,
            )

    def reattach(
        self,
        *,
        proof: ShellSessionReattachmentProof,
        shell_origin: str,
    ) -> ShellSessionReattachmentResult:
        exact_proof = ShellSessionReattachmentProof.from_payload(proof.to_payload())
        now = self._utc_snapshot()
        with self._lock:
            if self._closed or shell_origin != self._shell_origin:
                raise _unavailable()
            if exact_proof.shell_origin != shell_origin:
                raise _unavailable()
            self._discard_expired_locked(now)
            record = self._records.get(exact_proof.reattachment_id)
            if record is None or not _record_matches(
                record,
                shell_origin=self._shell_origin,
                actor_id=self._actor_id,
                authority_scope=self._authority_scope,
                host_generation_id=self._host_generation_id,
            ):
                raise _unavailable()
            issued = parse_timestamp("issued_at", exact_proof.issued_at)
            expires = parse_timestamp("expires_at", exact_proof.expires_at)
            record_expires = parse_timestamp("expires_at", record.expires_at)
            if not (issued <= now < expires and now < record_expires):
                raise _unavailable()
            expected = hmac.digest(
                bytes(record.key),
                canonical_json_bytes(exact_proof.unsigned_payload()),
                "sha256",
            )
            supplied = bytes.fromhex(exact_proof.mac.removeprefix("hmac-sha256:"))
            if not hmac.compare_digest(expected, supplied):
                raise _unavailable()

            self._remove_record_locked(exact_proof.reattachment_id)
            session = self._presenter_registry.reissue_from_active_session(
                presenter_session_id=record.presenter_session_id,
                shell_origin=self._shell_origin,
                actor_id=self._actor_id,
                authority_scope=self._authority_scope,
                host_generation_id=self._host_generation_id,
            )
            if type(session) is not WebShellPresenterSession:
                raise _unavailable()
            replacement = self._issue_record_locked(
                presenter_session_id=session.presenter_session_id,
                issued_at=session.issued_at,
                expires_at=session.expires_at,
            )
            authority_token = self._authority_token
            if authority_token is None:
                raise _unavailable()
            return ShellSessionReattachmentResult(
                authority_token=authority_token,
                presenter_session=session,
                reattachment=replacement,
            )

    def close(self) -> None:
        with self._lock:
            if self._closed:
                return
            self._closed = True
            self._authority_token = None
            for record in self._records.values():
                record.wipe()
            self._records.clear()
            self._presenter_index.clear()

    def _issue_record_locked(
        self,
        *,
        presenter_session_id: str,
        issued_at: str,
        expires_at: str,
    ) -> ShellSessionReattachmentMaterial:
        reattachment_id = self._new_uuid()
        if reattachment_id in self._records:
            raise _unavailable()
        key = self._entropy(SHELL_SESSION_REATTACHMENT_KEY_BYTES)
        key_text = base64.urlsafe_b64encode(key).rstrip(b"=").decode("ascii")
        canonical_base64url_32("reattachment_key", key_text)
        material = ShellSessionReattachmentMaterial(
            reattachment_id=reattachment_id,
            reattachment_key=key_text,
            shell_origin=self._shell_origin,
            issued_at=issued_at,
            expires_at=expires_at,
        )
        self._records[reattachment_id] = _ReattachmentRecord(
            presenter_session_id=presenter_session_id,
            shell_origin=self._shell_origin,
            actor_id=self._actor_id,
            authority_scope=self._authority_scope,
            host_generation_id=self._host_generation_id,
            issued_at=issued_at,
            expires_at=expires_at,
            key=bytearray(key),
        )
        self._presenter_index[presenter_session_id] = reattachment_id
        return material

    def _discard_presenter_record_locked(self, presenter_session_id: str) -> None:
        existing = self._presenter_index.get(presenter_session_id)
        if existing is not None:
            self._remove_record_locked(existing)

    def _discard_expired_locked(self, now: datetime) -> None:
        expired = [
            reattachment_id
            for reattachment_id, record in self._records.items()
            if now >= parse_timestamp("expires_at", record.expires_at)
        ]
        for reattachment_id in expired:
            self._remove_record_locked(reattachment_id)

    def _remove_record_locked(self, reattachment_id: str) -> None:
        record = self._records.pop(reattachment_id, None)
        if record is None:
            return
        if self._presenter_index.get(record.presenter_session_id) == reattachment_id:
            self._presenter_index.pop(record.presenter_session_id, None)
        record.wipe()

    def _utc_snapshot(self) -> datetime:
        value = self._utc_now()
        format_timestamp(value)
        return value

    def _entropy(self, count: int) -> bytes:
        value = self._random_bytes(count)
        if type(value) is not bytes or len(value) != count:
            raise _unavailable()
        return value

    def __repr__(self) -> str:
        return "<InMemoryShellSessionReattachmentRegistry material=redacted>"

    def __copy__(self) -> NoReturn:
        raise TypeError("Shell reattachment registry is noncopyable.")

    def __deepcopy__(self, memo: object) -> NoReturn:
        del memo
        raise TypeError("Shell reattachment registry is noncopyable.")

    def __reduce__(self) -> NoReturn:
        raise TypeError("Shell reattachment registry is nonserializable.")


def _record_matches(
    record: _ReattachmentRecord,
    *,
    shell_origin: str,
    actor_id: str,
    authority_scope: str,
    host_generation_id: str,
) -> bool:
    return (
        record.shell_origin == shell_origin
        and record.actor_id == actor_id
        and hmac.compare_digest(record.authority_scope, authority_scope)
        and record.host_generation_id == host_generation_id
    )


def _default_utc_now() -> datetime:
    return datetime.now(UTC).replace(microsecond=0)


def _text(name: str, value: object) -> str:
    if type(value) is not str or not value or value != value.strip() or "\0" in value:
        raise ShellSessionReattachmentValidationError(f"{name} is invalid.")
    return value


def _secret(name: str, value: object) -> str:
    exact = _text(name, value)
    if any(character.isspace() for character in exact):
        raise ShellSessionReattachmentValidationError(f"{name} is invalid.")
    return exact


def _wipe(value: bytearray) -> None:
    for index in range(len(value)):
        value[index] = 0
    value.clear()


def _unavailable() -> ShellSessionReattachmentUnavailableError:
    return ShellSessionReattachmentUnavailableError("Trusted Shell reattachment is unavailable.")


__all__ = (
    "SHELL_SESSION_REATTACHMENT_MAX_ACTIVE",
    "InMemoryShellSessionReattachmentRegistry",
    "ShellSessionReattachmentUnavailableError",
)
