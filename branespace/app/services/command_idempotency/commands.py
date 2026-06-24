from __future__ import annotations

from contextlib import closing
from pathlib import Path

from branespace.bootstrap.home.paths import resolve_home
from branespace.data_layer.sqlite.command_idempotency import (
    SQLiteCommandIdempotencyRegistry,
)
from branespace.data_layer.sqlite.database.manager import (
    DATABASE_OPERATION_ERRORS,
    connect_existing_database,
    database_path,
)
from branespace.kernel.domain.command_idempotency import (
    CommandIdempotencyReservationResult,
    CommandIdempotencyScope,
)


class CommandIdempotencyCommandError(RuntimeError):
    """Raised when a command idempotency reservation cannot be attempted."""


def reserve_command_idempotency(
    *,
    home: Path | None,
    scope: CommandIdempotencyScope,
    idempotency_key: str,
    request_digest: str,
    selected_provider_id: str | None,
    invocation_id: str | None,
    now: str,
    expires_at: str,
) -> CommandIdempotencyReservationResult:
    app_home = resolve_home(home)
    db_path = database_path(app_home)
    if not db_path.is_file():
        raise CommandIdempotencyCommandError(
            "Branespace home is not initialized; run `branespace init` first."
        )

    try:
        with closing(connect_existing_database(db_path)) as connection:
            return SQLiteCommandIdempotencyRegistry(connection).reserve(
                scope=scope,
                idempotency_key=idempotency_key,
                request_digest=request_digest,
                selected_provider_id=selected_provider_id,
                invocation_id=invocation_id,
                now=now,
                expires_at=expires_at,
            )
    except DATABASE_OPERATION_ERRORS as exc:
        raise CommandIdempotencyCommandError(
            f"Command idempotency reservation failed: {exc}"
        ) from exc
