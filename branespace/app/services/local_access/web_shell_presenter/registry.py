"""Generation-bound in-memory Web Shell presenter handoff and sessions."""

from __future__ import annotations

import hmac
import math
import secrets
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import NoReturn
from uuid import uuid4

from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes

from .dtos import (
    WEB_SHELL_PRESENTER_HANDOFF_BYTES,
    WEB_SHELL_PRESENTER_SESSION_KEY_BYTES,
    WebShellPresenterBootstrap,
    WebShellPresenterProof,
    WebShellPresenterProofTarget,
    WebShellPresenterSession,
    WebShellPresenterSessionBinding,
    WebShellPresenterValidationError,
    _authority_scope,
    _canonical_base64url_32,
    _decode_canonical_base64url_32,
    _encode_base64url_32,
    _format_timestamp,
    _shell_origin,
    _text,
    _timestamp,
    _uuid,
)

WEB_SHELL_PRESENTER_HANDOFF_TTL_SECONDS = 300
WEB_SHELL_PRESENTER_SESSION_TTL_SECONDS = 28_800


class WebShellPresenterUnavailableError(RuntimeError):
    """Raised without presenter material when bootstrap/session work is unavailable."""


class WebShellPresenterProofRejectedError(RuntimeError):
    """Raised without presenter material when an exact proof cannot be established."""


@dataclass(slots=True, repr=False)
class _PresenterSessionRecord:
    binding: WebShellPresenterSessionBinding
    key: bytearray

    def wipe(self) -> None:
        for index in range(len(self.key)):
            self.key[index] = 0
        self.key.clear()

    def __repr__(self) -> str:
        return "<_PresenterSessionRecord key=redacted>"


class InMemoryWebShellPresenterRegistry:
    """Own one launch handoff and exact presenter sessions for one host generation."""

    __slots__ = (
        "_actor_id",
        "_closed",
        "_handoff_code",
        "_handoff_consumed",
        "_handoff_expires_at",
        "_host_generation_id",
        "_lock",
        "_monotonic_now",
        "_new_uuid",
        "_random_bytes",
        "_sessions",
        "_successors",
        "_shell_origin",
        "_authority_scope",
        "_utc_now",
    )

    def __init__(
        self,
        *,
        host_generation_id: str,
        shell_origin: str,
        actor_id: str,
        authority_scope: str,
        handoff_code: str | None = None,
        monotonic_now: Callable[[], float] = time.monotonic,
        utc_now: Callable[[], datetime] | None = None,
        random_bytes: Callable[[int], bytes] = secrets.token_bytes,
        new_uuid: Callable[[], str] | None = None,
    ) -> None:
        self._host_generation_id = _uuid("host_generation_id", host_generation_id)
        self._shell_origin = _shell_origin(shell_origin)
        self._actor_id = _text("actor_id", actor_id)
        self._authority_scope = _authority_scope(authority_scope)
        if not callable(monotonic_now) or not callable(random_bytes):
            raise WebShellPresenterValidationError("presenter clocks and entropy must be callable.")
        self._monotonic_now = monotonic_now
        self._utc_now = _default_utc_now if utc_now is None else utc_now
        self._random_bytes = random_bytes
        self._new_uuid = (lambda: str(uuid4())) if new_uuid is None else new_uuid
        if not callable(self._utc_now) or not callable(self._new_uuid):
            raise WebShellPresenterValidationError(
                "presenter clocks and identity must be callable."
            )
        code = (
            generate_web_shell_presenter_handoff_code(random_bytes=random_bytes)
            if handoff_code is None
            else _canonical_base64url_32("handoff_code", handoff_code)
        )
        self._handoff_code = bytearray(_decode_canonical_base64url_32("handoff_code", code))
        handoff_started_at = self._monotonic_snapshot()
        self._handoff_expires_at = handoff_started_at + WEB_SHELL_PRESENTER_HANDOFF_TTL_SECONDS
        self._handoff_consumed = False
        self._closed = False
        self._sessions: dict[str, _PresenterSessionRecord] = {}
        self._successors: dict[str, str] = {}
        self._lock = threading.Lock()

    @property
    def handoff_code(self) -> str:
        with self._lock:
            if self._closed or self._handoff_consumed or len(self._handoff_code) != 32:
                raise WebShellPresenterUnavailableError(
                    "Web Shell presenter handoff is unavailable."
                )
            if self._monotonic_snapshot() >= self._handoff_expires_at:
                _wipe(self._handoff_code)
                raise WebShellPresenterUnavailableError(
                    "Web Shell presenter handoff is unavailable."
                )
            return _encode_base64url_32("handoff_code", bytes(self._handoff_code))

    def redeem(
        self,
        *,
        bootstrap: WebShellPresenterBootstrap,
        shell_origin: str,
        actor_id: str,
        authority_scope: str,
        host_generation_id: str,
    ) -> WebShellPresenterSession:
        """Atomically consume the separate handoff and create one memory-only session."""

        exact_bootstrap = _revalidate_bootstrap(bootstrap)
        exact_origin = _shell_origin(shell_origin)
        exact_actor = _text("actor_id", actor_id)
        exact_scope = _authority_scope(authority_scope)
        exact_generation = _uuid("host_generation_id", host_generation_id)
        candidate = _decode_canonical_base64url_32(
            "handoff_code",
            exact_bootstrap.handoff_code,
        )

        with self._lock:
            if self._closed:
                raise _unavailable()
            if (
                exact_origin != self._shell_origin
                or exact_actor != self._actor_id
                or exact_scope != self._authority_scope
                or exact_generation != self._host_generation_id
            ):
                raise _unavailable()
            if self._handoff_consumed or len(self._handoff_code) != 32:
                raise _unavailable()
            if not hmac.compare_digest(candidate, bytes(self._handoff_code)):
                raise _unavailable()
            if self._monotonic_snapshot() >= self._handoff_expires_at:
                raise _unavailable()

            session = self._issue_session_locked(issued=self._utc_snapshot())
            self._handoff_consumed = True
            _wipe(self._handoff_code)
            return session

    def reissue_from_active_session(
        self,
        *,
        presenter_session_id: str,
        shell_origin: str,
        actor_id: str,
        authority_scope: str,
        host_generation_id: str,
    ) -> WebShellPresenterSession:
        """Rotate one already-proven live binding without extending its lifetime."""

        exact_session_id = _uuid("presenter_session_id", presenter_session_id)
        exact_origin = _shell_origin(shell_origin)
        exact_actor = _text("actor_id", actor_id)
        exact_scope = _authority_scope(authority_scope)
        exact_generation = _uuid("host_generation_id", host_generation_id)
        with self._lock:
            now = self._utc_snapshot()
            source = self._active_record(exact_session_id, now=now)
            if source is None or not _binding_matches(
                source.binding,
                shell_origin=exact_origin,
                actor_id=exact_actor,
                authority_scope=exact_scope,
                host_generation_id=exact_generation,
            ):
                raise _unavailable()
            session = self._issue_session_locked(
                issued=_timestamp("issued_at", source.binding.issued_at)
            )
            retired = self._sessions.pop(exact_session_id, None)
            if retired is None:
                raise _unavailable()
            self._successors[exact_session_id] = session.presenter_session_id
            retired.wipe()
            return session

    def resolve_active_successor(
        self,
        *,
        presenter_session_id: str,
        shell_origin: str,
        actor_id: str,
        authority_scope: str,
        host_generation_id: str,
        minimum_remaining_seconds: int = 0,
        minimum_expires_at: str | None = None,
    ) -> WebShellPresenterSessionBinding | None:
        """Resolve an exact active session or its authenticated rotation successor."""

        exact_session_id = _uuid("presenter_session_id", presenter_session_id)
        exact_origin = _shell_origin(shell_origin)
        exact_actor = _text("actor_id", actor_id)
        exact_scope = _authority_scope(authority_scope)
        exact_generation = _uuid("host_generation_id", host_generation_id)
        if (
            type(minimum_remaining_seconds) is not int
            or not 0 <= minimum_remaining_seconds <= WEB_SHELL_PRESENTER_SESSION_TTL_SECONDS
        ):
            raise WebShellPresenterValidationError("minimum_remaining_seconds is invalid.")
        absolute_minimum_expiry = (
            None
            if minimum_expires_at is None
            else _timestamp("minimum_expires_at", minimum_expires_at)
        )
        with self._lock:
            now = self._utc_snapshot()
            minimum_expiry = now + timedelta(seconds=minimum_remaining_seconds)
            if absolute_minimum_expiry is not None and absolute_minimum_expiry > minimum_expiry:
                minimum_expiry = absolute_minimum_expiry
            visited: set[str] = set()
            candidate = exact_session_id
            while candidate not in visited:
                visited.add(candidate)
                record = self._active_record(candidate, now=now)
                if record is not None:
                    binding = record.binding
                    if not _binding_matches(
                        binding,
                        shell_origin=exact_origin,
                        actor_id=exact_actor,
                        authority_scope=exact_scope,
                        host_generation_id=exact_generation,
                    ):
                        return None
                    return (
                        binding
                        if _timestamp("expires_at", binding.expires_at) > minimum_expiry
                        else None
                    )
                successor = self._successors.get(candidate)
                if successor is None:
                    return None
                candidate = successor
            return None

    def resolve_session(
        self,
        *,
        presenter_session_id: str,
        shell_origin: str,
        actor_id: str,
        authority_scope: str,
        host_generation_id: str,
        minimum_expires_at: str | None = None,
    ) -> WebShellPresenterSessionBinding | None:
        """Resolve one exact non-secret binding; never list, recover, or return its key."""

        exact_session_id = _uuid("presenter_session_id", presenter_session_id)
        exact_origin = _shell_origin(shell_origin)
        exact_actor = _text("actor_id", actor_id)
        exact_scope = _authority_scope(authority_scope)
        exact_generation = _uuid("host_generation_id", host_generation_id)
        minimum_expiry = (
            None
            if minimum_expires_at is None
            else _timestamp("minimum_expires_at", minimum_expires_at)
        )
        with self._lock:
            now = self._utc_snapshot()
            record = self._active_record(exact_session_id, now=now)
            if record is None or not _binding_matches(
                record.binding,
                shell_origin=exact_origin,
                actor_id=exact_actor,
                authority_scope=exact_scope,
                host_generation_id=exact_generation,
            ):
                return None
            if (
                minimum_expiry is not None
                and _timestamp("expires_at", record.binding.expires_at) < minimum_expiry
            ):
                return None
            return record.binding

    def apply_verified_proof[T](
        self,
        *,
        proof: WebShellPresenterProof,
        target: WebShellPresenterProofTarget,
        host_generation_id: str,
        approval_cas: Callable[[], T],
    ) -> T:
        """Verify one proof and run its nonce-consuming approval CAS under the same lock.

        The callback is deliberately coupled to verification: it must perform
        only the bounded durable approval CAS and strict readback. It must not
        execute a Run or computer operation, call back into this registry, or
        retain the session key. A callback exception propagates so its caller
        can classify possible CAS/readback uncertainty without retrying.
        """

        exact_proof = _revalidate_proof(proof)
        exact_target = _revalidate_target(target)
        exact_generation = _uuid("host_generation_id", host_generation_id)
        if not callable(approval_cas):
            raise WebShellPresenterValidationError("approval_cas must be callable.")
        with self._lock:
            now = self._utc_snapshot()
            record = self._active_record(exact_proof.presenter_session_id, now=now)
            if record is None or exact_generation != self._host_generation_id:
                raise _proof_rejected()
            binding = record.binding
            if not _proof_matches_target(exact_proof, exact_target, binding=binding):
                raise _proof_rejected()
            if not _proof_time_is_valid(
                proof=exact_proof,
                target=exact_target,
                binding=binding,
                now=now,
            ):
                raise _proof_rejected()
            computed = hmac.digest(
                bytes(record.key),
                canonical_json_bytes(exact_proof.unsigned_payload()),
                "sha256",
            )
            supplied = bytes.fromhex(exact_proof.mac.removeprefix("hmac-sha256:"))
            if not hmac.compare_digest(computed, supplied):
                raise _proof_rejected()
            return approval_cas()

    def close(self) -> None:
        """Invalidate the generation and wipe retained key bytes best-effort."""

        with self._lock:
            if self._closed:
                return
            self._closed = True
            _wipe(self._handoff_code)
            for record in self._sessions.values():
                record.wipe()
            self._sessions.clear()
            self._successors.clear()

    def _active_record(
        self,
        presenter_session_id: str,
        *,
        now: datetime,
    ) -> _PresenterSessionRecord | None:
        if self._closed:
            return None
        record = self._sessions.get(presenter_session_id)
        if record is None:
            return None
        if now >= _timestamp("expires_at", record.binding.expires_at):
            self._sessions.pop(presenter_session_id, None)
            record.wipe()
            return None
        return record

    def _issue_session_locked(self, *, issued: datetime) -> WebShellPresenterSession:
        expires = issued + timedelta(seconds=WEB_SHELL_PRESENTER_SESSION_TTL_SECONDS)
        session_id = _uuid("presenter_session_id", self._new_uuid())
        if session_id in self._sessions:
            raise _unavailable()
        session_key = self._entropy(WEB_SHELL_PRESENTER_SESSION_KEY_BYTES)
        session_key_text = _encode_base64url_32("presenter_session_key", session_key)
        issued_at = _format_timestamp(issued)
        expires_at = _format_timestamp(expires)
        session = WebShellPresenterSession(
            presenter_session_id=session_id,
            presenter_session_key=session_key_text,
            shell_origin=self._shell_origin,
            actor_id=self._actor_id,
            authority_scope=self._authority_scope,
            issued_at=issued_at,
            expires_at=expires_at,
        )
        binding = WebShellPresenterSessionBinding(
            presenter_session_id=session_id,
            shell_origin=self._shell_origin,
            actor_id=self._actor_id,
            authority_scope=self._authority_scope,
            host_generation_id=self._host_generation_id,
            issued_at=issued_at,
            expires_at=expires_at,
        )
        self._sessions[session_id] = _PresenterSessionRecord(
            binding=binding,
            key=bytearray(session_key),
        )
        return session

    def _monotonic_snapshot(self) -> float:
        value = self._monotonic_now()
        if type(value) not in {int, float} or isinstance(value, bool) or not math.isfinite(value):
            raise WebShellPresenterValidationError("host monotonic time is invalid.")
        return float(value)

    def _utc_snapshot(self) -> datetime:
        value = self._utc_now()
        _format_timestamp(value)
        return value

    def _entropy(self, count: int) -> bytes:
        value = self._random_bytes(count)
        if type(value) is not bytes or len(value) != count:
            raise WebShellPresenterValidationError(
                "Web Shell presenter entropy did not return the requested bytes."
            )
        return value

    def __repr__(self) -> str:
        return "<InMemoryWebShellPresenterRegistry material=redacted>"

    def __copy__(self) -> NoReturn:
        raise TypeError("Web Shell presenter registry is noncopyable.")

    def __deepcopy__(self, memo: object) -> NoReturn:
        del memo
        raise TypeError("Web Shell presenter registry is noncopyable.")

    def __reduce__(self) -> NoReturn:
        raise TypeError("Web Shell presenter registry is nonserializable.")

    def __reduce_ex__(self, protocol: int) -> NoReturn:
        del protocol
        raise TypeError("Web Shell presenter registry is nonserializable.")


def generate_web_shell_presenter_handoff_code(
    *,
    random_bytes: Callable[[int], bytes] = secrets.token_bytes,
) -> str:
    if not callable(random_bytes):
        raise WebShellPresenterValidationError("presenter entropy must be callable.")
    value = random_bytes(WEB_SHELL_PRESENTER_HANDOFF_BYTES)
    return _encode_base64url_32("handoff_code", value)


def _revalidate_bootstrap(value: object) -> WebShellPresenterBootstrap:
    if type(value) is not WebShellPresenterBootstrap:
        raise WebShellPresenterValidationError("presenter bootstrap is not exact.")
    snapshot = WebShellPresenterBootstrap.from_payload(value.to_payload())
    if snapshot != value:
        raise WebShellPresenterValidationError("presenter bootstrap is invalid.")
    return value


def _revalidate_proof(value: object) -> WebShellPresenterProof:
    if type(value) is not WebShellPresenterProof:
        raise WebShellPresenterValidationError("presenter proof is not exact.")
    snapshot = WebShellPresenterProof.from_payload(value.to_payload())
    if snapshot != value:
        raise WebShellPresenterValidationError("presenter proof is invalid.")
    return value


def _revalidate_target(value: object) -> WebShellPresenterProofTarget:
    if type(value) is not WebShellPresenterProofTarget:
        raise WebShellPresenterValidationError("presenter proof target is not exact.")
    return value


def _binding_matches(
    binding: WebShellPresenterSessionBinding,
    *,
    shell_origin: str,
    actor_id: str,
    authority_scope: str,
    host_generation_id: str,
) -> bool:
    return (
        binding.shell_origin == shell_origin
        and binding.actor_id == actor_id
        and binding.authority_scope == authority_scope
        and binding.host_generation_id == host_generation_id
    )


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


def _default_utc_now() -> datetime:
    return datetime.now(UTC).replace(microsecond=0)


def _wipe(value: bytearray) -> None:
    for index in range(len(value)):
        value[index] = 0
    value.clear()


def _unavailable() -> WebShellPresenterUnavailableError:
    return WebShellPresenterUnavailableError("Web Shell presenter bootstrap is unavailable.")


def _proof_rejected() -> WebShellPresenterProofRejectedError:
    return WebShellPresenterProofRejectedError("Web Shell presenter proof is unavailable.")


__all__ = (
    "WEB_SHELL_PRESENTER_HANDOFF_TTL_SECONDS",
    "WEB_SHELL_PRESENTER_SESSION_TTL_SECONDS",
    "InMemoryWebShellPresenterRegistry",
    "WebShellPresenterProofRejectedError",
    "WebShellPresenterUnavailableError",
    "generate_web_shell_presenter_handoff_code",
)
