"""Existing command reservations fence duplicated HTTP effects across restarts."""

from datetime import UTC, datetime, timedelta

from branespace.kernel.domain.governance.command_idempotency import (
    CommandIdempotencyReservationState,
    CommandIdempotencyScope,
    command_idempotency_request_digest,
)

from .reviews import ChannelSetupConflict


def reserve(home, *, action_id, operation, payload, storage_provider):
    scope = CommandIdempotencyScope(
        command_name="kernel.channel_setup." + operation,
        command_origin="local.http",
        authority_scope=f"app_home:{home}",
        profile_namespace="channel_setup.local",
    )
    now = datetime.now(UTC)
    with (
        storage_provider.session() as session,
        session.transaction() as transaction_scope,
    ):
        session.require_participants(transaction_scope)
        reservation = session.idempotency.reserve(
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


def finish(home, reservation, *, storage_provider):
    record = reservation.record
    with (
        storage_provider.session() as session,
        session.transaction() as transaction_scope,
    ):
        session.require_participants(transaction_scope)
        session.idempotency.complete(
            expected_reservation=record,
            scope=record.scope,
            idempotency_key=record.idempotency_key,
            selected_provider_id=None,
            invocation_id=None,
            trace_event_id=None,
            trace_event_sequence=None,
            now=datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        )
