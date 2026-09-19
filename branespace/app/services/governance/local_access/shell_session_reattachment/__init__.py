"""Generation-bound trusted Web Shell reattachment proof custody."""

from .dtos import (
    SHELL_SESSION_REATTACHMENT_MATERIAL_SCHEMA_ID,
    SHELL_SESSION_REATTACHMENT_PROOF_LIFETIME_SECONDS,
    SHELL_SESSION_REATTACHMENT_PROOF_SCHEMA_ID,
    SHELL_SESSION_REATTACHMENT_REGISTRATION_SCHEMA_ID,
    SHELL_SESSION_REATTACHMENT_RESULT_SCHEMA_ID,
    ShellSessionReattachmentMaterial,
    ShellSessionReattachmentProof,
    ShellSessionReattachmentResult,
    ShellSessionReattachmentValidationError,
)
from .registry import (
    InMemoryShellSessionReattachmentRegistry,
    ShellSessionReattachmentUnavailableError,
)

__all__ = (
    "SHELL_SESSION_REATTACHMENT_MATERIAL_SCHEMA_ID",
    "SHELL_SESSION_REATTACHMENT_PROOF_LIFETIME_SECONDS",
    "SHELL_SESSION_REATTACHMENT_PROOF_SCHEMA_ID",
    "SHELL_SESSION_REATTACHMENT_REGISTRATION_SCHEMA_ID",
    "SHELL_SESSION_REATTACHMENT_RESULT_SCHEMA_ID",
    "InMemoryShellSessionReattachmentRegistry",
    "ShellSessionReattachmentMaterial",
    "ShellSessionReattachmentProof",
    "ShellSessionReattachmentResult",
    "ShellSessionReattachmentUnavailableError",
    "ShellSessionReattachmentValidationError",
)
