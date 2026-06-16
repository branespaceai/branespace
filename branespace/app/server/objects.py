from __future__ import annotations

from pathlib import Path

from branespace.app.services.objects import ObjectInspectionResult, inspect_object
from branespace.surfaces.http.contracts.objects import ObjectInspectionProjection


class AppObjectStoreReader:
    def __init__(self, *, app_home: Path) -> None:
        self._app_home = app_home

    def inspect_object(self, *, object_id: str) -> ObjectInspectionProjection:
        return object_inspection_projection_from_result(
            inspect_object(
                home=self._app_home,
                object_id=object_id,
            )
        )


def object_inspection_projection_from_result(
    result: ObjectInspectionResult,
) -> ObjectInspectionProjection:
    return ObjectInspectionProjection(
        app_home=str(result.app_home),
        object_id=result.object_id,
        exists=result.exists,
        size_bytes=result.size_bytes,
        object_error=result.object_error,
    )
