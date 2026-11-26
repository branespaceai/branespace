"""Ephemeral presenter secrets and content-free retirement notifications."""

import secrets
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass, field
from datetime import UTC, datetime

from .dtos import (
    WEB_SHELL_PRESENTER_HANDOFF_BYTES,
    WebShellPresenterBootstrap,
    WebShellPresenterProof,
    WebShellPresenterProofTarget,
    WebShellPresenterSessionBinding,
    WebShellPresenterValidationError,
    _encode_base64url_32,
)


def notify_retirement(listeners):
    for callback in tuple(listeners):
        with suppress(Exception):
            callback()
    listeners.clear()


@dataclass(slots=True, repr=False)
class _PresenterSessionRecord:
    binding: WebShellPresenterSessionBinding
    key: bytearray
    expires_at: datetime
    used_tool_nonces: set[str] = field(default_factory=set)
    retirement_listeners: set = field(default_factory=set)

    def wipe(self) -> None:
        for index in range(len(self.key)):
            self.key[index] = 0
        self.key.clear()
        self.used_tool_nonces.clear()
        notify_retirement(self.retirement_listeners)

    def __repr__(self) -> str:
        return "<_PresenterSessionRecord key=redacted>"


@dataclass(slots=True, repr=False)
class _PresenterHandoff:
    code: bytearray
    expires_at: float
    consumed: bool = False

    def wipe(self) -> None:
        for index in range(len(self.code)):
            self.code[index] = 0
        self.code.clear()


class WebShellPresenterUnavailableError(RuntimeError):
    """Raised without presenter material when bootstrap/session work is unavailable."""


class WebShellPresenterProofRejectedError(RuntimeError):
    """Raised without presenter material when an exact proof cannot be established."""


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
