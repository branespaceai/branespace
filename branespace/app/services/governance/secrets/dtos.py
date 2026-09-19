from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class SecretCommandResult:
    app_home: Path
    secret_ref: str
    namespace: str
    event_type: str
