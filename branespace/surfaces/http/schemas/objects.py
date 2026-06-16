from __future__ import annotations

from pydantic import BaseModel

from branespace.surfaces.http.contracts.objects import ObjectInspectionProjection


class ObjectInspectionResponse(BaseModel):
    app_home: str
    object_id: str
    exists: bool
    size_bytes: int | None
    object_error: str | None

    @classmethod
    def from_projection(
        cls,
        projection: ObjectInspectionProjection,
    ) -> ObjectInspectionResponse:
        return cls(
            app_home=projection.app_home,
            object_id=projection.object_id,
            exists=projection.exists,
            size_bytes=projection.size_bytes,
            object_error=projection.object_error,
        )
