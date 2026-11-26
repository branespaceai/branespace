"""Private routing receipts through one retained personal storage composition."""

from contextlib import contextmanager

from branespace.app.services.agents.routing.request import (
    routed_parent_id,
    routing_digest,
    routing_request,
)
from branespace.app.services.agents.sessions.contracts.errors import AgentSessionBusy
from branespace.app.services.agents.sessions.personal.projections import require_session
from branespace.app.services.agents.sessions.personal.storage import personal_turn_session
from branespace.kernel.domain.agents.routing.attempts import RoutingAttemptConflict
from branespace.kernel.domain.agents.sessions.pending_inputs import ACTIVE_INPUT_STATES


class PrivateRoutingAttempts:
    def __init__(self, context):
        self.context = context
        self.store = context.session.routing_attempts

    def _owned(self, record):
        if record is not None:
            require_session(self.context, record.session_id)
        return record

    def get(self, attempt_id):
        return self._owned(self.store.get(attempt_id))

    def by_request(self, digest):
        return self._owned(self.store.by_request(digest))

    def for_turn(self, turn_id):
        return self._owned(self.store.for_turn(turn_id))

    def previous_submission(self, session_id):
        require_session(self.context, session_id)
        return self._owned(self.store.previous_submission(session_id))

    def pending(self):
        return tuple(self._owned(record) for record in self.store.pending())

    def reserve(self, record):
        self._owned(record)
        result, created = self.store.reserve(record, scope=self.context.scope)
        return self._owned(result), created

    def advance(self, record, **changes):
        self._owned(record)
        return self.store.advance(record, scope=self.context.scope, **changes)


@contextmanager
def routing_session(execution, *, readonly=False):
    with personal_turn_session(
        execution, readonly=readonly, profiles=execution.view_profiles
    ) as context:
        if readonly:
            context.session.require_coherent_read()
        else:
            context.session.require_participants(context.scope)
        yield PrivateRoutingAttempts(context), context


def selected_route(
    context, *, attempt_id, session_id, selection, family, content_id, key, conversation=None
):
    """Bind the current private routing decision before receipt replay/admission."""
    if conversation is None:
        conversation = require_session(context, session_id)
    elif conversation.conversation_id != session_id:
        raise AgentSessionBusy("Routing target admission changed.")
    if attempt_id is None:
        if context.session.routing_attempts.active_for_conversation(session_id) is not None:
            raise AgentSessionBusy("This conversation has an active routing submission.")
        return None
    record = context.session.routing_attempts.get(attempt_id)
    if (
        record is None
        or record.session_id != session_id
        or record.state not in {"dispatching", "submitted"}
        or (record.state == "dispatching" and conversation.archived)
        or record.cancellation_requested
        or record.selected_target is None
        or record.selected_target.family != family
        or record.selected_target.preset_id != selection.preset_id
        or record.selected_target.preset_revision != selection.preset_revision
        or record.submitted_content_object_id != content_id
        or record.target_idempotency_key != key
    ):
        raise AgentSessionBusy("Routing target admission changed.")
    return record


def require_routing_admission(context, route, *, parent_key=None):
    if route is None:
        return None, None
    target = route.selected_target
    current = context.session.routing_attempts.require_target(
        attempt_id=route.attempt_id,
        session_id=route.session_id,
        family=target.family,
        preset_id=target.preset_id,
        preset_revision=target.preset_revision,
        submitted_content_object_id=route.submitted_content_object_id,
        idempotency_key=route.target_idempotency_key,
        scope=context.scope,
    )
    if current != route:
        raise RoutingAttemptConflict("routing_target_admission_invalid")
    return bind_routing_queue_input(context, route, parent_key=parent_key)


def bind_routing_queue_input(context, route, *, parent_key=None):
    """Return this writer's exact parent after the current routing target check.

    The pair is confined to the caller's accepting writer. Recording the turn,
    routing receipt and queue link there avoids a later settlement writer; it
    never supplies authority to another phase or retries a dispatched route.
    """
    store, parent = _queued_parent(context, route, parent_key=parent_key)
    context.session.intake.require_routed_submission_available(
        route, parent_input=parent, scope=context.scope
    )
    return store, parent


def _queued_parent(context, route, *, parent_key=None):
    """Match complete canonical intent, never just a reserved-looking key."""
    store = context.session.personal_inputs.bound(context.principal_scope, context.scope)
    if parent_key is not None:
        identity = routed_parent_id(route, parent_key, "pending-input-")
        record = None if identity is None else store.get(identity)
        if (
            record is None
            or record.session_id != route.session_id
            or record.state not in ACTIVE_INPUT_STATES
        ):
            return None, None
    else:
        matches = tuple(
            record
            for record in store.list(route.session_id)
            if routing_digest("pending-input-" + record.input_id) == route.request_key_digest
        )
        if not matches:
            return None, None
        if len(matches) != 1:
            raise RoutingAttemptConflict("routing_queue_parent_invalid")
        (record,) = matches
    if record.state != "dispatching" or record.mode != "queue":
        raise RoutingAttemptConflict("routing_queue_parent_invalid")
    captured = store.command(record)
    if captured["family"] != "routing":
        raise RoutingAttemptConflict("routing_queue_parent_invalid")
    body = dict(captured["submission"])
    blocks = tuple(item["text"] for item in body.pop("goal"))
    expected = routing_request(session_id=route.session_id, text_blocks=blocks, **body)
    if routing_digest(expected) != route.request_digest:
        raise RoutingAttemptConflict("routing_queue_parent_invalid")
    return store, record


def require_routing_replay(route, turn_id):
    if route is not None and (route.state != "submitted" or route.turn_id != turn_id):
        raise RoutingAttemptConflict("routing_target_receipt_invalid")
