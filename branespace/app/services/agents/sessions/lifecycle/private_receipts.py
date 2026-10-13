"""Read bounded completion evidence without replaying or pruning a command.

An absent receipt is never proof of absence of effects. Live ownership is
required except for the existing, exact prior-deletion tombstone authority.
"""

from datetime import datetime

from branespace.app.services.agents.sessions.contracts.errors import AgentSessionUnavailable
from branespace.app.services.agents.sessions.lifecycle.command_support import (
    AGENT_SESSION_ARCHIVE_COMMAND,
    AGENT_SESSION_CREATE_COMMAND,
    AGENT_SESSION_DELETE_COMMAND,
    AGENT_SESSION_DELETION_PROFILE_NAMESPACE,
    AGENT_SESSION_METADATA_PROFILE_NAMESPACE,
    AGENT_SESSION_RENAME_COMMAND,
    AGENT_SESSION_RESTORE_COMMAND,
)
from branespace.app.services.agents.sessions.lifecycle.private_mutations import _require_trace
from branespace.app.services.agents.sessions.lifecycle.private_storage import (
    PRIVATE_CONVERSATION_NAMESPACE,
    get_private_conversation_in_transaction,
)
from branespace.kernel.domain.agents.sessions.session_turns import (
    AGENT_SESSION_ARCHIVED_EVENT_TYPE,
    AGENT_SESSION_DELETED_EVENT_TYPE,
    AGENT_SESSION_RENAMED_EVENT_TYPE,
    AGENT_SESSION_RESTORED_EVENT_TYPE,
    AGENT_SESSION_TURN_EVENT_SOURCE,
    validate_session_title,
)
from branespace.kernel.domain.governance.command_idempotency import (
    CommandIdempotencyRecordState,
    CommandIdempotencyScope,
)
from branespace.kernel.domain.substrate.branes import BRANE_CREATED_EVENT_TYPE, BRANE_EVENT_SOURCE

_COMMANDS = {
    "create": (AGENT_SESSION_CREATE_COMMAND, PRIVATE_CONVERSATION_NAMESPACE),
    "rename": (AGENT_SESSION_RENAME_COMMAND, AGENT_SESSION_METADATA_PROFILE_NAMESPACE),
    "archive": (AGENT_SESSION_ARCHIVE_COMMAND, AGENT_SESSION_METADATA_PROFILE_NAMESPACE),
    "restore": (AGENT_SESSION_RESTORE_COMMAND, AGENT_SESSION_METADATA_PROFILE_NAMESPACE),
    "delete": (AGENT_SESSION_DELETE_COMMAND, AGENT_SESSION_DELETION_PROFILE_NAMESPACE),
}


def inspect_private_metadata_receipt(
    *,
    session,
    transaction_scope,
    principal_scope,
    authority_scope,
    now,
    action,
    operation_id,
    conversation_id,
) -> str | None:
    """Return a proven subject, or unresolved; caller owns fresh human admission."""
    session.require_participants(transaction_scope)
    session.ownership.require_private_scope(principal_scope)
    current = tombstone = None
    if action == "delete":
        tombstone = session.deletions.get_owned(conversation_id, principal_scope)
        if tombstone is None:
            return None
        if session.ownership.get_owned(conversation_id, principal_scope) is not None:
            raise AgentSessionUnavailable("Conversation deletion projections need repair.")
    elif action != "create":
        current = get_private_conversation_in_transaction(
            session=session,
            transaction_scope=transaction_scope,
            principal_scope=principal_scope,
            conversation_id=conversation_id,
        )
        if current is None:
            return None
    command, namespace = _COMMANDS[action]
    scope = CommandIdempotencyScope(
        command_name=command,
        command_origin="managed.http",
        authority_scope=(
            f"{authority_scope}|principal={principal_scope.principal_id}"
            f"|space={principal_scope.private_space_id}"
        ),
        profile_namespace=namespace,
    )
    receipt = session.idempotency.get(scope=scope, idempotency_key=operation_id)
    if receipt is None or receipt.state is not CommandIdempotencyRecordState.COMPLETED:
        return None
    try:
        expiry = datetime.fromisoformat(receipt.expires_at)
        if expiry.utcoffset() is None:
            raise ValueError
    except ValueError, TypeError:
        raise AgentSessionUnavailable("Conversation receipt expiry is inconsistent.") from None
    if expiry <= now:
        return None
    if receipt.scope != scope or receipt.idempotency_key != operation_id:
        raise AgentSessionUnavailable("Conversation receipt scope is inconsistent.")
    if receipt.invocation_id is None or receipt.selected_provider_id is not None:
        raise AgentSessionUnavailable("Conversation receipt subject is inconsistent.")
    if action == "create":
        current = get_private_conversation_in_transaction(
            session=session,
            transaction_scope=transaction_scope,
            principal_scope=principal_scope,
            conversation_id=receipt.invocation_id,
        )
        if current is None:
            return None
        event = session.events.get_event(current.source_event_id)
        _require_managed_creation(event, current.conversation_id, principal_scope.principal_id)
        expected = (event.id, event.sequence)
    else:
        if receipt.invocation_id != conversation_id:
            return None
        if action == "delete":
            event = session.events.get_event(tombstone.deletion_event_id)
            if (
                event is None
                or event.actor_id != principal_scope.principal_id
                or event.source != AGENT_SESSION_TURN_EVENT_SOURCE
                or event.event_type != AGENT_SESSION_DELETED_EVENT_TYPE
                or event.payload != tombstone.payload()
            ):
                raise AgentSessionUnavailable("Conversation deletion proof is unavailable.")
            expected = (event.id, event.sequence)
        else:
            # No-op receipts may refer to creation or another metadata action.
            # This proves recorded completion, not the original rename payload.
            _require_trace(session, current, receipt.trace_event_id, receipt.trace_event_sequence)
            _require_managed_metadata_trace(session, current, receipt, principal_scope.principal_id)
            return conversation_id
    if (receipt.trace_event_id, receipt.trace_event_sequence) != expected:
        raise AgentSessionUnavailable("Conversation receipt provenance is inconsistent.")
    return receipt.invocation_id


def _require_managed_creation(event, subject, principal_id):
    if (
        event is None
        or event.actor_id != principal_id
        or event.source != BRANE_EVENT_SOURCE
        or event.event_type != BRANE_CREATED_EVENT_TYPE
        or event.payload != {"brane_id": subject, "brane_type": "core.conversation"}
    ):
        raise AgentSessionUnavailable("Managed conversation creation proof is unavailable.")


def _require_managed_metadata_trace(session, current, receipt, principal_id):
    creation = session.events.get_event(current.source_event_id)
    _require_managed_creation(creation, current.conversation_id, principal_id)
    event = session.events.get_event(receipt.trace_event_id)
    if event.id == creation.id:
        return
    payload = event.payload
    common = {"schema_version", "session_id", "previous_revision", "command_origin"}
    renamed = event.event_type == AGENT_SESSION_RENAMED_EVENT_TYPE
    if (
        event.actor_id != principal_id
        or event.source != AGENT_SESSION_TURN_EVENT_SOURCE
        or payload.get("command_origin") != "managed.http"
        or type(payload.get("schema_version")) is not int
        or payload["schema_version"] != 1
        or payload.get("session_id") != current.conversation_id
        or type(payload.get("previous_revision")) is not int
        or not 1 <= payload["previous_revision"] < current.session_revision
        or event.sequence <= creation.sequence
        or set(payload) != common | ({"title"} if renamed else {"archived"})
    ):
        raise AgentSessionUnavailable("Managed metadata receipt fact is inconsistent.")
    if renamed:
        validate_session_title(payload["title"])
    elif event.event_type not in {
        AGENT_SESSION_ARCHIVED_EVENT_TYPE,
        AGENT_SESSION_RESTORED_EVENT_TYPE,
    } or payload["archived"] is not (event.event_type == AGENT_SESSION_ARCHIVED_EVENT_TYPE):
        raise AgentSessionUnavailable("Managed metadata receipt fact is inconsistent.")
