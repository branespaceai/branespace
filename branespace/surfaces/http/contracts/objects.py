from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True)
class ObjectInspectionProjection:
    app_home: str
    object_id: str
    exists: bool
    size_bytes: int | None
    object_error: str | None


class ObjectStoreReader(Protocol):
    def inspect_object(self, *, object_id: str) -> ObjectInspectionProjection: ...
