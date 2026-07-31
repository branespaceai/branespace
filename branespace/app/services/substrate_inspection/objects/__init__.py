"""Transport-neutral object store inspection service."""

from branespace.app.services.substrate_inspection.objects.dtos import ObjectInspectionResult
from branespace.app.services.substrate_inspection.objects.queries import inspect_object

__all__ = [
    "ObjectInspectionResult",
    "inspect_object",
]
