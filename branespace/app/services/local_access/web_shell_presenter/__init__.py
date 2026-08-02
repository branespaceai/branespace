"""Host-owned, memory-only Web Shell presenter authority."""

from .dtos import (
    WEB_SHELL_PRESENTER_BOOTSTRAP_SCHEMA_ID,
    WEB_SHELL_PRESENTER_HANDOFF_BYTES,
    WEB_SHELL_PRESENTER_HANDOFF_CHARACTERS,
    WEB_SHELL_PRESENTER_PROOF_SCHEMA_ID,
    WEB_SHELL_PRESENTER_SESSION_KEY_BYTES,
    WEB_SHELL_PRESENTER_SESSION_KEY_CHARACTERS,
    WEB_SHELL_PRESENTER_SESSION_SCHEMA_ID,
    WebShellPresenterBootstrap,
    WebShellPresenterProof,
    WebShellPresenterProofTarget,
    WebShellPresenterSession,
    WebShellPresenterSessionBinding,
    WebShellPresenterValidationError,
)
from .registry import (
    WEB_SHELL_PRESENTER_HANDOFF_TTL_SECONDS,
    WEB_SHELL_PRESENTER_SESSION_TTL_SECONDS,
    InMemoryWebShellPresenterRegistry,
    WebShellPresenterProofRejectedError,
    WebShellPresenterUnavailableError,
    generate_web_shell_presenter_handoff_code,
)

__all__ = (
    "WEB_SHELL_PRESENTER_BOOTSTRAP_SCHEMA_ID",
    "WEB_SHELL_PRESENTER_HANDOFF_BYTES",
    "WEB_SHELL_PRESENTER_HANDOFF_CHARACTERS",
    "WEB_SHELL_PRESENTER_HANDOFF_TTL_SECONDS",
    "WEB_SHELL_PRESENTER_PROOF_SCHEMA_ID",
    "WEB_SHELL_PRESENTER_SESSION_KEY_BYTES",
    "WEB_SHELL_PRESENTER_SESSION_KEY_CHARACTERS",
    "WEB_SHELL_PRESENTER_SESSION_SCHEMA_ID",
    "WEB_SHELL_PRESENTER_SESSION_TTL_SECONDS",
    "InMemoryWebShellPresenterRegistry",
    "WebShellPresenterBootstrap",
    "WebShellPresenterProof",
    "WebShellPresenterProofRejectedError",
    "WebShellPresenterProofTarget",
    "WebShellPresenterSession",
    "WebShellPresenterSessionBinding",
    "WebShellPresenterUnavailableError",
    "WebShellPresenterValidationError",
    "generate_web_shell_presenter_handoff_code",
)
