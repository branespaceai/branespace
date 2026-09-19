from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any


@dataclass(frozen=True)
class CapabilityInvocationEnvelopePreparationResult:
    app_home: Path | None
    command_name: str
    command_origin: str
    command_allowed: bool
    command_reason: str
    caller_plugin_id: str
    capability_name: str
    requested_provider_id: str | None
    preparation_state: str
    preparation_reason: str
    payload_error: str | None
    preflight: Any | None
    request_envelope: Any | None
