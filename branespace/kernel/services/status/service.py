from __future__ import annotations

from collections.abc import Iterable

from branespace.kernel.domain.substrate.status import (
    KernelStatus,
    StatusCheck,
)
from branespace.kernel.ports.substrate.status import StatusProbe


class StatusService:
    def __init__(self, *, probes: Iterable[StatusProbe]) -> None:
        self._probes = tuple(probes)

    def status(self) -> KernelStatus:
        checks: list[StatusCheck] = []
        for probe in self._probes:
            checks.extend(probe.checks())
        return KernelStatus(checks=tuple(checks))
