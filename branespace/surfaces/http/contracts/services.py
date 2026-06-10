from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from branespace.kernel.domain.status import KernelStatus


class StatusReader(Protocol):
    def status(self) -> KernelStatus: ...


@dataclass(frozen=True)
class HttpServices:
    status_service: StatusReader
