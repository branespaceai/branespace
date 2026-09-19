from __future__ import annotations

from pydantic import BaseModel, ConfigDict

from branespace.surfaces.http.features.governance.local_access.contracts import (
    ShellAuthorityHandoffProjection,
)


class ShellAuthorityHandoffRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    handoff_code: str


class ShellAuthorityHandoffResponse(BaseModel):
    authorization_scheme: str
    authority_token: str

    @classmethod
    def from_projection(
        cls,
        projection: ShellAuthorityHandoffProjection,
    ) -> ShellAuthorityHandoffResponse:
        if projection.authorization_scheme is None or projection.authority_token is None:
            raise ValueError("redeemed handoff projection must include authority data.")
        return cls(
            authorization_scheme=projection.authorization_scheme,
            authority_token=projection.authority_token,
        )
