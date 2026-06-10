from __future__ import annotations

from typing import Protocol

from branespace.kernel.domain.status import StatusCheck


class StatusProbe(Protocol):
    def checks(self) -> tuple[StatusCheck, ...]: ...
