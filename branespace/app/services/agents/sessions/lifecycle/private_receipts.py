"""Read bounded completion evidence without replaying or pruning a command.

An absent receipt is never proof of absence of effects. Live ownership is
required except for the existing, exact prior-deletion tombstone authority.
"""

from datetime import datetime

from branespace.app.services.agents.sessions.contracts.errors import (
    AgentSessionCreationDeleted,
    AgentSessionUnavailable,
)
from branespace.app.services.agents.sessions.lifecycle.command_support import (
    AGENT_SESSION_ARCHIVE_COMMAND,
    AGENT_SESSION_DELETE_COMMAND,
    AGENT_SESSION_DELETION_PROFILE_NAMESPACE,
    AGENT_SESSION_METADATA_PROFILE_NAMESPACE,
    AGENT_SESSION_RENAME_COMMAND,
    AGENT_SESSION_RESTORE_COMMAND,
)
from branespace.app.services.agents.sessions.lifecycle.private_mutations import _require_trace
from branespace.app.services.agents.sessions.lifecycle.private_storage import (
    creation_receipt_identity,
    get_private_conversation_in_transaction,
    read_owned_conversation_facts,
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
    if action == "create":
        record = inspect_private_creation_receipt(
            session=session,
            principal_scope=principal_scope,
            authority_scope=authority_scope,
            origin="managed.http",
            actor_id=principal_scope.principal_id,
            key=operation_id,
            now=now,
        )
        return None if record is None else record.conversation_id
    current = tombstone = None
    if action == "delete":
        tombstone = session.deletions.get_owned(conversation_id, principal_scope)
        if tombstone is None:
            return None
        if session.ownership.get_owned(conversation_id, principal_scope) is not None:
            raise AgentSessionUnavailable("Conversation deletion projections need repair.")
    else:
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
    receipt = _completed_receipt(session, scope, operation_id, now)
    if receipt is None:
        return None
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


def _completed_receipt(session, scope, key, now):
    receipt = session.idempotency.get(scope=scope, idempotency_key=key)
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
    if receipt.scope != scope or receipt.idempotency_key != key:
        raise AgentSessionUnavailable("Conversation receipt scope is inconsistent.")
    if receipt.invocation_id is None or receipt.selected_provider_id is not None:
        raise AgentSessionUnavailable("Conversation receipt subject is inconsistent.")
    return receipt


def inspect_private_creation_receipt(
    *, session, principal_scope, authority_scope, origin, actor_id, key, now, inspect_deletion=False
):
    """Inspect exactly one create key on the caller's current, private snapshot."""
    scope, digest = creation_receipt_identity(principal_scope, authority_scope, origin)
    receipt = _completed_receipt(session, scope, key, now)
    if receipt is None:
        return None
    if receipt.request_digest != digest:
        raise AgentSessionUnavailable("Conversation creation receipt digest is inconsistent.")
    facts = read_owned_conversation_facts(session, principal_scope, receipt.invocation_id)
    if facts is None:
        if not inspect_deletion:
            return None
        # The store checks canonical creation, ownership and deletion events, and
        # its retention cutoff. A missing tombstone establishes no outcome.
        tombstone = session.deletions.get_owned(receipt.invocation_id, principal_scope)
        if tombstone is None:
            return None
        if (tombstone.conversation_id, tombstone.principal_id, tombstone.private_space_id) != (
            receipt.invocation_id,
            principal_scope.principal_id,
            principal_scope.private_space_id,
        ):
            raise AgentSessionUnavailable("Conversation deletion receipt is inconsistent.")
        event = session.events.get_event(tombstone.conversation_event_id)
    else:
        _, event = facts
    _require_creation(event, receipt.invocation_id, actor_id)
    if (receipt.trace_event_id, receipt.trace_event_sequence) != (event.id, event.sequence):
        raise AgentSessionUnavailable("Conversation receipt provenance is inconsistent.")
    if facts is None:
        raise AgentSessionCreationDeleted()
    return facts[0]


def _require_creation(event, subject, actor_id):
    if (
        event is None
        or event.actor_id != actor_id
        or event.source != BRANE_EVENT_SOURCE
        or event.event_type != BRANE_CREATED_EVENT_TYPE
        or event.payload != {"brane_id": subject, "brane_type": "core.conversation"}
    ):
        raise AgentSessionUnavailable("Conversation creation proof is unavailable.")


def _require_managed_metadata_trace(session, current, receipt, principal_id):
    creation = session.events.get_event(current.source_event_id)
    _require_creation(creation, current.conversation_id, principal_id)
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
