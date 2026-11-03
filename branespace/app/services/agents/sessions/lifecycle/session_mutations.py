"""Session metadata and irreversible-deletion transactions, with explicit home custody."""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime
from pathlib import Path

from branespace.app.services.agents.sessions.contracts.dtos import (
    AgentSessionCreateResult,
    AgentSessionMutationResult,
)
from branespace.app.services.agents.sessions.contracts.errors import (
    AgentSessionBusy,
    AgentSessionError,
    AgentSessionOutcomeUnknown,
    AgentSessionUnavailable,
)
from branespace.app.services.agents.sessions.lifecycle.command_support import (
    _SESSION_OPERATION_ERRORS,
)
from branespace.app.services.agents.sessions.projections.queries import _summary
from branespace.bootstrap.adapters.object_store.local.store import LocalObjectStore
from branespace.kernel.domain.governance.identity import ResourceAuthorityError
from branespace.kernel.ports.agents.conversation_storage import (
    ConversationStorageError,
    ConversationStorageProvider,
)
from branespace.kernel.ports.substrate.transactions import (
    TransactionOutcomeUnknownError,
)

from .personal_storage import create_personal_session_summary, require_personal_scope
from .storage import local_conversation_storage


def create_session(
    *,
    app_home: Path,
    clock: Callable[[], datetime],
    authority_scope: str,
    idempotency_key: str,
    actor_id: str | None,
    origin: str,
    _remote_control=None,
    storage_provider: ConversationStorageProvider | None = None,
) -> AgentSessionCreateResult:
    if _remote_control is None and origin != "remote.channel":
        try:
            acknowledged = False
            with local_conversation_storage(
                app_home, storage_provider, preserve_result=lambda: acknowledged
            ) as provider:
                summary, duplicate = create_personal_session_summary(
                    home=app_home,
                    provider=provider,
                    clock=clock,
                    authority_scope=authority_scope,
                    idempotency_key=idempotency_key,
                    actor_id=actor_id,
                    origin=origin,
                )
                acknowledged = True
        except TransactionOutcomeUnknownError as exc:
            raise AgentSessionOutcomeUnknown(
                "session creation outcome is unknown; inspect sessions before retrying."
            ) from exc
        except (
            ConversationStorageError,
            ResourceAuthorityError,
            *_SESSION_OPERATION_ERRORS,
        ) as exc:
            raise AgentSessionUnavailable("durable session could not be created.") from exc
        return AgentSessionCreateResult(session=summary, duplicate=duplicate)
    from branespace.app.services.governance.remote_channels.control import _ChannelControlAdmission
    from branespace.app.services.governance.remote_channels.queries import _authority_from_session

    from .private_storage import (
        create_owned_conversation_in_transaction,
        get_private_conversation_in_transaction,
    )

    if (
        type(_remote_control) is not _ChannelControlAdmission
        or _remote_control.control.kind != "new"
        or app_home != _remote_control.transport.calls.home
        or origin != "remote.channel"
        or actor_id != _remote_control.binding.actor_id
        or authority_scope != _remote_control.authority_scope
        or idempotency_key != _remote_control.idempotency_key
        or storage_provider is None
    ):
        raise AgentSessionUnavailable("remote session authority is unavailable.")
    committed = False
    try:
        with storage_provider.session() as storage:
            with storage.transaction() as scope:
                storage.require_participants(scope)
                principal = require_personal_scope(storage)
                previous = get_private_conversation_in_transaction(
                    session=storage,
                    transaction_scope=scope,
                    principal_scope=principal,
                    conversation_id=_remote_control.binding.session_id,
                )
                if previous is None:
                    raise AgentSessionUnavailable("remote session authority is unavailable.")
                _remote_control.record_in_session(storage, scope)
                if storage.turns.active_for_conversation(previous.conversation_id) is not None:
                    raise AgentSessionBusy("Finish or cancel the current turn first.")
                record, duplicate = create_owned_conversation_in_transaction(
                    session=storage,
                    transaction_scope=scope,
                    principal_scope=principal,
                    clock=clock,
                    authority_scope=authority_scope,
                    idempotency_key=idempotency_key,
                    actor_id=actor_id,
                    origin=origin,
                )
                if not duplicate:
                    _authority_from_session(storage).replace_session(
                        _remote_control.binding,
                        session_id=record.conversation_id,
                        message_id=_remote_control.message.external_id,
                        scope=scope,
                    )
                summary = _summary(storage, record)
            committed = True
        return AgentSessionCreateResult(session=summary, duplicate=duplicate)
    except TransactionOutcomeUnknownError as exc:
        raise AgentSessionOutcomeUnknown(
            "session creation outcome is unknown; inspect sessions before retrying."
        ) from exc
    except Exception as exc:
        if committed:
            raise AgentSessionOutcomeUnknown(
                "Session creation was recorded but its response is unavailable. "
                "Inspect sessions before retrying."
            ) from None
        if isinstance(
            exc, (ConversationStorageError, ResourceAuthorityError, *_SESSION_OPERATION_ERRORS)
        ):
            raise AgentSessionUnavailable("durable session could not be created.") from exc
        raise


def delete_archived_session(
    *,
    app_home,
    clock,
    session_id,
    authority_scope,
    idempotency_key,
    actor_id,
    origin,
    storage_provider=None,
) -> bool:
    from .private_deletions import delete_owned_conversation_in_transaction

    acknowledged = False
    try:
        with local_conversation_storage(
            app_home, storage_provider, preserve_result=lambda: acknowledged
        ) as provider:
            with provider.session() as session, session.transaction() as scope:
                principal_scope = require_personal_scope(session)
                result = delete_owned_conversation_in_transaction(
                    session=session,
                    transaction_scope=scope,
                    principal_scope=principal_scope,
                    clock=clock,
                    conversation_id=session_id,
                    authority_scope=authority_scope,
                    idempotency_key=idempotency_key,
                    actor_id=actor_id,
                    origin=origin,
                )
            acknowledged = True
        return result.duplicate
    except TransactionOutcomeUnknownError:
        raise AgentSessionOutcomeUnknown("session deletion outcome is unknown.") from None
    except AgentSessionError:
        raise
    except (ResourceAuthorityError, ConversationStorageError, *_SESSION_OPERATION_ERRORS):
        raise AgentSessionUnavailable("agent session could not be permanently deleted.") from None


def reconcile_pending_content_deletions(
    *,
    app_home,
    session_id=None,
    storage_provider=None,
) -> int:
    """One bounded personal-owner batch; remaining candidates stay durable."""
    from .private_deletions import reconcile_owned_content_deletions_in_transaction

    objects = LocalObjectStore(root=app_home / "objects")
    acknowledged = False
    try:
        with local_conversation_storage(
            app_home, storage_provider, preserve_result=lambda: acknowledged
        ) as provider:
            with provider.session() as session, session.transaction() as scope:
                principal_scope = require_personal_scope(session)
                result = reconcile_owned_content_deletions_in_transaction(
                    session=session,
                    transaction_scope=scope,
                    principal_scope=principal_scope,
                    conversation_id=session_id,
                    objects=objects,
                )
            acknowledged = True
        return result
    except TransactionOutcomeUnknownError:
        raise AgentSessionOutcomeUnknown(
            "conversation content cleanup outcome is unknown."
        ) from None
    except (ResourceAuthorityError, ConversationStorageError, *_SESSION_OPERATION_ERRORS):
        return 1


def _mutate_session_metadata(
    *,
    app_home: Path,
    clock: Callable[[], datetime],
    session_id: str,
    title: str | None,
    archived: bool | None,
    command_name: str,
    event_type: str,
    authority_scope: str,
    idempotency_key: str,
    actor_id: str | None,
    origin: str,
    storage_provider: ConversationStorageProvider | None = None,
) -> AgentSessionMutationResult:
    from .private_mutations import mutate_owned_conversation_in_transaction

    acknowledged = False
    try:
        with local_conversation_storage(
            app_home, storage_provider, preserve_result=lambda: acknowledged
        ) as provider:
            with provider.session() as session, session.transaction() as transaction:
                principal_scope = require_personal_scope(session)
                updated, duplicate = mutate_owned_conversation_in_transaction(
                    session=session,
                    transaction_scope=transaction,
                    principal_scope=principal_scope,
                    clock=clock,
                    conversation_id=session_id,
                    title=title,
                    archived=archived,
                    command_name=command_name,
                    event_type=event_type,
                    authority_scope=authority_scope,
                    idempotency_key=idempotency_key,
                    actor_id=actor_id,
                    origin=origin,
                )
                summary = _summary(session, updated)
            acknowledged = True
    except AgentSessionError:
        raise
    except TransactionOutcomeUnknownError as exc:
        raise AgentSessionOutcomeUnknown(
            "session metadata outcome is unknown; inspect the session before retrying."
        ) from exc
    except (ConversationStorageError, ResourceAuthorityError, *_SESSION_OPERATION_ERRORS) as exc:
        raise AgentSessionUnavailable("session metadata could not be changed.") from exc
    return AgentSessionMutationResult(session=summary, duplicate=duplicate)
