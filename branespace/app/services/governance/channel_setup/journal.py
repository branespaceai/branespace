"""Existing command reservations fence duplicated HTTP effects across restarts."""

from contextlib import closing
from datetime import UTC, datetime, timedelta

from branespace.data_layer.sqlite.database.manager import connect_existing_database, database_path
from branespace.data_layer.sqlite.governance.command_idempotency.store import (
    SQLiteCommandIdempotencyRegistry,
)
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.governance.command_idempotency import (
    CommandIdempotencyReservationState,
    CommandIdempotencyScope,
    command_idempotency_request_digest,
)

from .reviews import ChannelSetupConflict


def reserve(home, *, action_id, operation, payload):
    scope = CommandIdempotencyScope(
        command_name="kernel.channel_setup." + operation,
        command_origin="local.http",
        authority_scope=f"app_home:{home}",
        profile_namespace="channel_setup.local",
    )
    now = datetime.now(UTC)
    with (
        closing(connect_existing_database(database_path(home))) as connection,
        SQLiteUnitOfWork(connection).transaction(),
    ):
        reservation = SQLiteCommandIdempotencyRegistry(connection).reserve(
            scope=scope,
            idempotency_key=action_id,
            request_digest=command_idempotency_request_digest(scope=scope, payload=payload),
            selected_provider_id=None,
            invocation_id=None,
            now=now.strftime("%Y-%m-%dT%H:%M:%SZ"),
            expires_at=(now + timedelta(days=1)).strftime("%Y-%m-%dT%H:%M:%SZ"),
        )
    if reservation.state is CommandIdempotencyReservationState.CONFLICT:
        raise ChannelSetupConflict("channel_setup_action_changed")
    return reservation


def finish(home, reservation):
    record = reservation.record
    with (
        closing(connect_existing_database(database_path(home))) as connection,
        SQLiteUnitOfWork(connection).transaction(),
    ):
        SQLiteCommandIdempotencyRegistry(connection).complete(
            expected_reservation=record,
            scope=record.scope,
            idempotency_key=record.idempotency_key,
            selected_provider_id=None,
            invocation_id=None,
            trace_event_id=None,
            trace_event_sequence=None,
            now=datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        )
