"""Transport-neutral object store inspection service."""

from branespace.app.services.objects.dtos import ObjectInspectionResult
from branespace.app.services.objects.queries import inspect_object

__all__ = [
    "ObjectInspectionResult",
    "inspect_object",
]
