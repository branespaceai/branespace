from __future__ import annotations

from pathlib import Path

from branespace.bootstrap.adapters.object_store.local.store import LocalObjectStore
from branespace.bootstrap.home.paths import resolve_home
from branespace.kernel.domain.substrate.objects import (
    ObjectId,
    ObjectNotFoundError,
    ObjectStoreIntegrityError,
)

from .dtos import ObjectInspectionResult


def inspect_object(
    *,
    home: Path | None,
    object_id: str,
) -> ObjectInspectionResult:
    app_home = resolve_home(home)
    normalized_object_id = ObjectId(object_id)
    store = LocalObjectStore(root=app_home / "objects")

    try:
        stored_object = store.inspect(normalized_object_id)
    except ObjectNotFoundError:
        return ObjectInspectionResult(
            app_home=app_home,
            object_id=normalized_object_id.value,
            exists=False,
            size_bytes=None,
            object_error=None,
        )
    except OSError, ObjectStoreIntegrityError:
        return ObjectInspectionResult(
            app_home=app_home,
            object_id=normalized_object_id.value,
            exists=False,
            size_bytes=None,
            object_error="object_inspection_failed",
        )

    return ObjectInspectionResult(
        app_home=app_home,
        object_id=stored_object.object_id.value,
        exists=True,
        size_bytes=stored_object.size_bytes,
        object_error=None,
    )
