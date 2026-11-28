"""Resolve the personal home owner without accepting caller-selected principals."""

from collections.abc import Callable
from datetime import datetime
from pathlib import Path

from branespace.app.services.agents.sessions.contracts.errors import AgentSessionUnavailable
from branespace.app.services.agents.sessions.lifecycle.command_support import (
    AGENT_SESSION_ACTOR_ID,
    AGENT_SESSION_CREATE_COMMAND,
)
from branespace.app.services.agents.sessions.lifecycle.private_storage import (
    create_owned_conversation_in_transaction,
)
from branespace.app.services.agents.sessions.projections.queries import _summary
from branespace.kernel.domain.governance.commands import (
    LOCAL_CLI_COMMAND_ORIGIN,
    LOCAL_HTTP_COMMAND_ORIGIN,
    CommandDescriptor,
    CommandRequest,
)
from branespace.kernel.domain.governance.identity import LocalIdentityUnavailable, PrincipalScope
from branespace.kernel.ports.agents.conversation_storage import (
    ConversationStorageProvider,
    ConversationStorageSession,
)
from branespace.kernel.services.commands import CommandPolicy

_POLICY = CommandPolicy(
    descriptors=(
        CommandDescriptor(
            AGENT_SESSION_CREATE_COMMAND, (LOCAL_CLI_COMMAND_ORIGIN, LOCAL_HTTP_COMMAND_ORIGIN)
        ),
    )
)


def require_personal_scope(session: ConversationStorageSession) -> PrincipalScope:
    try:
        identity = session.local_identity.read()
    except LocalIdentityUnavailable as exc:
        raise AgentSessionUnavailable("Personal identity is unavailable.") from exc
    if identity is None:
        raise AgentSessionUnavailable("Personal identity is not initialized; run branespace init.")
    return PrincipalScope(identity.principal_id, identity.private_space_id)


def create_personal_session_summary(
    *,
    home: Path,
    provider: ConversationStorageProvider,
    clock: Callable[[], datetime],
    authority_scope: str,
    idempotency_key: str,
    actor_id: str | None,
    origin: str,
):
    require_personal_session_creation(origin=origin, actor_id=actor_id)
    with provider.session() as session, session.transaction() as transaction_scope:
        principal_scope = require_personal_scope(session)
        record, duplicate = create_owned_conversation_in_transaction(
            session=session,
            transaction_scope=transaction_scope,
            principal_scope=principal_scope,
            clock=clock,
            authority_scope=authority_scope,
            idempotency_key=idempotency_key,
            actor_id=actor_id,
            origin=origin,
        )
        return _summary(session, record), duplicate


def read_personal_web_creation_receipt(provider, clock, authority_scope, key):
    from branespace.app.services.agents.sessions.lifecycle.private_receipts import (
        inspect_private_creation_receipt,
    )
    from branespace.app.services.agents.sessions.personal.storage import personal_operation

    with (
        personal_operation("Conversation creation receipt could not be read."),
        provider.session(readonly=True) as session,
        session.read_snapshot(),
    ):
        owner = require_personal_scope(session)
        session.ownership.require_private_scope(owner)
        current = inspect_private_creation_receipt(
            session=session,
            principal_scope=owner,
            authority_scope=authority_scope,
            origin=LOCAL_HTTP_COMMAND_ORIGIN,
            actor_id=AGENT_SESSION_ACTOR_ID,
            key=key,
            now=clock(),
            inspect_deletion=True,
        )
        return None if current is None else _summary(session, current)


def require_personal_session_creation(*, origin: str, actor_id: str | None) -> None:
    _POLICY.require_allowed(CommandRequest(AGENT_SESSION_CREATE_COMMAND, origin, actor_id=actor_id))


def require_private_turn_in_session(storage, record):
    """Verify private canonical facts without granting a worker a new origin."""
    records = storage.personal_turns.list_for_conversation(
        conversation_id=record.conversation_id,
        after_sequence=record.accepted_event_sequence - 1,
        limit=1,
        principal_scope=require_personal_scope(storage),
        allowed_profiles=(record.execution_profile,),
    )
    if len(records) != 1 or records[0] != record:
        raise AgentSessionUnavailable("Private conversation turn facts are unavailable.")
    return record
