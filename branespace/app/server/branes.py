from __future__ import annotations

from pathlib import Path

from branespace.app.services.branes import BraneListResult, list_branes
from branespace.surfaces.http.contracts.branes import (
    BraneListProjection,
    BraneProjection,
)


class AppBraneRegistryReader:
    def __init__(self, *, app_home: Path) -> None:
        self._app_home = app_home

    def list_branes(self, *, limit: int) -> BraneListProjection:
        return brane_list_projection_from_result(
            list_branes(
                home=self._app_home,
                limit=limit,
            )
        )


def brane_list_projection_from_result(result: BraneListResult) -> BraneListProjection:
    return BraneListProjection(
        app_home=str(result.app_home),
        database_error=result.database_error,
        limit=result.limit,
        returned_count=result.returned_count,
        branes=tuple(
            BraneProjection(
                id=brane.id,
                brane_type=brane.brane_type,
                source_event_id=brane.source_event_id,
                created_at=brane.created_at,
            )
            for brane in result.branes
        ),
    )
