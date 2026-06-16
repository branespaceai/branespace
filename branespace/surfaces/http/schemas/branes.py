from __future__ import annotations

from pydantic import BaseModel

from branespace.surfaces.http.contracts.branes import (
    BraneListProjection,
    BraneProjection,
)


class BraneResponse(BaseModel):
    id: str
    brane_type: str
    source_event_id: str
    created_at: str

    @classmethod
    def from_projection(cls, brane: BraneProjection) -> BraneResponse:
        return cls(
            id=brane.id,
            brane_type=brane.brane_type,
            source_event_id=brane.source_event_id,
            created_at=brane.created_at,
        )


class BraneListResponse(BaseModel):
    app_home: str
    database_error: str | None
    limit: int
    returned_count: int
    branes: tuple[BraneResponse, ...]

    @classmethod
    def from_projection(cls, projection: BraneListProjection) -> BraneListResponse:
        return cls(
            app_home=projection.app_home,
            database_error=projection.database_error,
            limit=projection.limit,
            returned_count=projection.returned_count,
            branes=tuple(BraneResponse.from_projection(brane) for brane in projection.branes),
        )
