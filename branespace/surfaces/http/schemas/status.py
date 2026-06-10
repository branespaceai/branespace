from __future__ import annotations

from pydantic import BaseModel

from branespace.kernel.domain.status import KernelStatus, StatusCheck


class StatusCheckResponse(BaseModel):
    name: str
    state: str
    detail: str

    @classmethod
    def from_domain(cls, check: StatusCheck) -> StatusCheckResponse:
        return cls(name=check.name, state=check.state.value, detail=check.detail)


class KernelStatusResponse(BaseModel):
    healthy: bool
    checks: tuple[StatusCheckResponse, ...]

    @classmethod
    def from_domain(cls, status: KernelStatus) -> KernelStatusResponse:
        return cls(
            healthy=status.healthy,
            checks=tuple(StatusCheckResponse.from_domain(check) for check in status.checks),
        )
