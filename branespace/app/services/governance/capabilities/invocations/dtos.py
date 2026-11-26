from __future__ import annotations

from collections.abc import Callable
from contextlib import AbstractContextManager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from branespace.kernel.ports.agents.conversation_storage import ConversationStorageProvider


@dataclass(frozen=True)
class CapabilityProviderInvocationResult:
    app_home: Path | None
    command_name: str
    command_origin: str
    command_allowed: bool
    command_reason: str
    caller_plugin_id: str
    capability_name: str
    requested_provider_id: str | None
    invocation_state: str
    invocation_reason: str
    preparation: Any | None
    request_envelope: Any | None
    response_envelope: Any | None
    provider_error_type: str | None
    provider_error_reason: str | None
    response_error: str | None
    _storage_provider: Any | None = field(default=None, repr=False, compare=False, kw_only=True)
    _storage_history: Any | None = field(default=None, repr=False, compare=False, kw_only=True)
    _open_trace_storage: (
        Callable[[Path], AbstractContextManager[ConversationStorageProvider]] | None
    ) = field(
        default=None,
        repr=False,
        compare=False,
        kw_only=True,
    )
    _direct_resource_invocation: bool = field(
        default=False, repr=False, compare=False, kw_only=True
    )


@dataclass(frozen=True)
class PreparedCapabilityProviderInvocation:
    preparation: Any
    request_envelope: Any | None
    response_envelope: None
    plugin_source_roots: tuple[Path, ...]
    vault: Any | None = None
    operation_binding_context: Any | None = None
    runtime_loading_result: Any | None = None
    _oauth_admission: Any | None = field(default=None, repr=False, compare=False)
    _storage_provider: Any | None = field(default=None, repr=False, compare=False, kw_only=True)
    _native_stats_repository: Any | None = field(
        default=None, repr=False, compare=False, kw_only=True
    )
