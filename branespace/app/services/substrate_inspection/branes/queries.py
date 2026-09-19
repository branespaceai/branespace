from __future__ import annotations

from pathlib import Path

from branespace.bootstrap.home.paths import resolve_home
from branespace.data_layer.sqlite.database.manager import database_path
from branespace.data_layer.sqlite.substrate.branes.store import BraneReadError, read_branes
from branespace.kernel.domain.substrate.branes import Brane

from .dtos import BraneListResult, BraneResult

DEFAULT_BRANE_LIMIT = 50
MAX_BRANE_LIMIT = 100


def list_branes(
    *,
    home: Path | None,
    limit: int = DEFAULT_BRANE_LIMIT,
) -> BraneListResult:
    app_home = resolve_home(home)
    normalized_limit = validate_limit(limit)
    db_path = database_path(app_home)

    if not db_path.is_file():
        return BraneListResult(
            app_home=app_home,
            database_error="database missing",
            limit=normalized_limit,
            returned_count=0,
            branes=(),
        )

    try:
        branes = read_branes(db_path, limit=normalized_limit)
    except BraneReadError as exc:
        return BraneListResult(
            app_home=app_home,
            database_error=str(exc),
            limit=normalized_limit,
            returned_count=0,
            branes=(),
        )

    brane_results = tuple(brane_result(brane) for brane in branes)
    return BraneListResult(
        app_home=app_home,
        database_error=None,
        limit=normalized_limit,
        returned_count=len(brane_results),
        branes=brane_results,
    )


def validate_limit(value: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError("limit must be an integer.")
    if value < 1:
        raise ValueError("limit must be positive.")
    if value > MAX_BRANE_LIMIT:
        raise ValueError(f"limit must not exceed {MAX_BRANE_LIMIT}.")
    return value


def brane_result(brane: Brane) -> BraneResult:
    return BraneResult(
        id=brane.id,
        brane_type=brane.brane_type,
        source_event_id=brane.source_event_id,
        created_at=brane.created_at,
    )
