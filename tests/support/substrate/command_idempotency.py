from __future__ import annotations

from pathlib import Path

from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.sqlite.database.manager import (
    initialize_database,
)
from branespace.kernel.domain.governance.command_idempotency import (
    CommandIdempotencyRecord,
    CommandIdempotencyReservationResult,
    CommandIdempotencyReservationState,
    CommandIdempotencyScope,
    command_idempotency_request_digest,
)
from branespace.kernel.domain.governance.commands import LOCAL_HTTP_COMMAND_ORIGIN

NOW = "2026-06-24T10:00:00Z"
LATER = "2026-06-24T10:00:01Z"
EXPIRES_AT = "2026-06-25T10:00:00Z"


def initialize_home(tmpdir: str) -> Path:
    app_home = ensure_home(Path(tmpdir) / ".branespace")
    initialize_database(app_home)
    return app_home


def command_scope(
    *,
    authority_scope: str = "app_home:/tmp/branespace",
    requested_provider_id: str | None = None,
    profile_namespace: str | None = None,
) -> CommandIdempotencyScope:
    return CommandIdempotencyScope(
        command_name="kernel.capability_invocations.invoke",
        command_origin=LOCAL_HTTP_COMMAND_ORIGIN,
        authority_scope=authority_scope,
        caller_plugin_id="ai.branespace.system.caller_probe",
        capability_name="system.provider_probe.observe",
        requested_provider_id=requested_provider_id,
        profile_namespace=profile_namespace,
    )


def digest_for(scope: CommandIdempotencyScope, *, value: int) -> str:
    return command_idempotency_request_digest(scope=scope, payload={"value": value})


def reserved_record(result: CommandIdempotencyReservationResult) -> CommandIdempotencyRecord:
    if result.state is not CommandIdempotencyReservationState.RESERVED or result.record is None:
        raise AssertionError("expected an exact reserved idempotency record")
    return result.record


def command_idempotency_count(connection) -> int:
    row = connection.execute("SELECT COUNT(*) FROM command_idempotency").fetchone()
    return int(row[0])


def table_columns(connection) -> frozenset[str]:
    return frozenset(
        row["name"] for row in connection.execute("PRAGMA table_info(command_idempotency)")
    )
