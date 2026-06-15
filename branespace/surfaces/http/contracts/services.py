from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from branespace.kernel.domain.status import KernelStatus
from branespace.surfaces.http.contracts.plugins import PluginPreflightReader


class StatusReader(Protocol):
    def status(self) -> KernelStatus: ...


@dataclass(frozen=True)
class HttpServices:
    status_service: StatusReader
    plugin_preflight_reader: PluginPreflightReader | None = None
