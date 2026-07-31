from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class ObjectInspectionResult:
    app_home: Path
    object_id: str
    exists: bool
    size_bytes: int | None
    object_error: str | None
