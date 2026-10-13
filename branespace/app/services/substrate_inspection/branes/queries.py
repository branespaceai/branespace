from __future__ import annotations

from pathlib import Path

from branespace.app.runtime.storage.selection import select_core_storage
from branespace.bootstrap.home.paths import resolve_home
from branespace.kernel.domain.substrate.branes import Brane
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.ports.agents.conversation_storage import (
    ConversationStorageError,
    ConversationStorageProvider,
)
from branespace.kernel.ports.substrate.branes import BraneReadError
from branespace.kernel.ports.substrate.transactions import TransactionError

from .dtos import BraneListResult, BraneResult

DEFAULT_BRANE_LIMIT = 50
MAX_BRANE_LIMIT = 100


def list_branes(
    *,
    home: Path | None,
    limit: int = DEFAULT_BRANE_LIMIT,
    storage_provider: ConversationStorageProvider | None = None,
) -> BraneListResult:
    app_home = resolve_home(home)
    normalized_limit = validate_limit(limit)
    error = None
    try:
        provider = (
            select_core_storage(app_home).conversation_storage()
            if storage_provider is None
            else storage_provider
        )
        with provider.session(readonly=True) as session, session.read_snapshot():
            branes = session.branes.list_branes(limit=normalized_limit)
    except BraneReadError as exc:
        error = (
            "brane registry contains invalid data."
            if str(exc) == "brane registry contains invalid data."
            else "brane registry could not be read."
        )
    except CoreStorageUnavailable, ConversationStorageError, TransactionError:
        error = "brane registry could not be read."
    if error is not None:
        return BraneListResult(
            app_home=app_home,
            database_error=error,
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
