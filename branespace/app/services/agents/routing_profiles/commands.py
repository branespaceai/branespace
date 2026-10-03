"""Existing command policy/idempotency envelope for routing Profile writes."""

from datetime import UTC, datetime, timedelta

from branespace.data_layer.sqlite.governance.command_idempotency.store import (
    SQLiteCommandIdempotencyRegistry,
)
from branespace.kernel.domain.governance.command_idempotency import (
    CommandIdempotencyRecordState,
    CommandIdempotencyReservationState,
    CommandIdempotencyScope,
    command_idempotency_request_digest,
    validate_idempotency_key,
)
from branespace.kernel.domain.governance.commands import CommandDescriptor, CommandRequest
from branespace.kernel.services.commands import CommandPolicy

from .errors import RoutingProfileConflict, RoutingProfileOutcomeUnknown

_PREFIX = "kernel.profile.routing_presets."
_POLICY = CommandPolicy(
    descriptors=tuple(
        CommandDescriptor(_PREFIX + action, ("local.cli", "local.http"))
        for action in ("create", "replace", "delete", "authorize")
    )
)


class RoutingCommand:
    def __init__(self, action, origin, key, payload):
        _POLICY.require_allowed(CommandRequest(_PREFIX + action, origin))
        validate_idempotency_key(key)
        self.scope = CommandIdempotencyScope(
            command_name=_PREFIX + action,
            command_origin=origin,
            authority_scope="local_operator",
            profile_namespace="routing_profiles",
        )
        self.digest = command_idempotency_request_digest(scope=self.scope, payload=payload)
        self.key = key

    def completed(self, connection):
        record = SQLiteCommandIdempotencyRegistry(connection).get(
            scope=self.scope, idempotency_key=self.key
        )
        if record is None:
            return None
        if record.request_digest != self.digest:
            raise RoutingProfileConflict("routing_profile_idempotency_conflict")
        if record.state is not CommandIdempotencyRecordState.COMPLETED:
            raise RoutingProfileOutcomeUnknown("routing_profile_command_unconfirmed")
        return record

    def reserve(self, connection):
        now = datetime.now(UTC)
        value = SQLiteCommandIdempotencyRegistry(connection).reserve(
            scope=self.scope,
            idempotency_key=self.key,
            request_digest=self.digest,
            selected_provider_id=None,
            invocation_id=None,
            now=now.strftime("%Y-%m-%dT%H:%M:%SZ"),
            expires_at=(now + timedelta(days=1)).strftime("%Y-%m-%dT%H:%M:%SZ"),
        )
        if value.state not in {
            CommandIdempotencyReservationState.RESERVED,
            CommandIdempotencyReservationState.DUPLICATE_COMPLETED,
        }:
            raise RoutingProfileConflict("routing_profile_idempotency_conflict")
        return value

    def complete(self, connection, reservation, event_id=None, sequence=None):
        SQLiteCommandIdempotencyRegistry(connection).complete(
            expected_reservation=reservation.record,
            scope=self.scope,
            idempotency_key=self.key,
            selected_provider_id=None,
            invocation_id=None,
            trace_event_id=event_id,
            trace_event_sequence=sequence,
            now=datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        )
