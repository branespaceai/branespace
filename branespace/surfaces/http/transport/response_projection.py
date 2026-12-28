from collections.abc import Iterable
from typing import Any

from pydantic import BaseModel


def projection_fields(
    source: object, response: type[BaseModel], *, exclude: tuple[str, ...] = ()
) -> dict[str, Any]:
    """Read only declared fields, leaving nested conversions to the response."""
    return {name: getattr(source, name) for name in response.model_fields if name not in exclude}


def project_items[T: BaseModel](items: Iterable[object], response: type[T]) -> list[T]:
    return [response(**projection_fields(item, response)) for item in items]
