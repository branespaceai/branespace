from __future__ import annotations

from typing import Protocol

from branespace.kernel.domain.substrate.status import StatusCheck


class StatusProbe(Protocol):
    def checks(self) -> tuple[StatusCheck, ...]: ...
