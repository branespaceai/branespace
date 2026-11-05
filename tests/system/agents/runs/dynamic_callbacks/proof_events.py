"""Standalone event writes for the non-product dynamic-callback proof host.

The supported single-Move child owns claim and settlement in application code.
This experimental test host has a different intent contract and explicit staged
failure injection; its independent event/readback helpers are fixture code only.
"""

from collections.abc import Mapping
from typing import Any

from branespace.app.services.agents.runs.core.model_child import (
    _append_event_in_current_transaction,
    _append_model_terminal_in_current_transaction,
    _model_started_payload,
)
from branespace.app.services.governance.permissions.storage import permission_storage_scope
from branespace.app.services.models.inference.invocation_events import ModelInvocationEventContext
from branespace.kernel.domain.models.model_invocations import (
    MODEL_INVOCATION_EVENT_SOURCE,
    MODEL_INVOCATION_STARTED_EVENT_TYPE,
)
from branespace.kernel.domain.substrate.events import Event
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageSession
from branespace.kernel.ports.substrate.transactions import TransactionOutcomeUnknownError


def append_strict_event(
    *,
    app_home: Any,
    event_type: str,
    actor_id: str | None,
    source: str,
    payload: Mapping[str, Any],
    storage_provider=None,
) -> Event:
    committed = confirmed = False
    try:
        with (
            permission_storage_scope(
                app_home, storage_provider, preserve_result=lambda: confirmed
            ) as provider,
            provider.session() as session,
        ):
            with session.transaction() as scope:
                written = _append_event_in_current_transaction(
                    session=session,
                    scope=scope,
                    event_type=event_type,
                    actor_id=actor_id,
                    source=source,
                    payload=payload,
                )
            committed = True
            result = _confirm_event(session, written, "strict event")
            confirmed = True
            return result
    except TransactionOutcomeUnknownError:
        raise
    except Exception as exc:
        if committed:
            raise TransactionOutcomeUnknownError(
                "Strict event acknowledgement is unavailable."
            ) from exc
        raise


def append_model_started_event(
    *,
    app_home: Any,
    context: ModelInvocationEventContext,
    storage_provider=None,
) -> Event:
    return append_strict_event(
        app_home=app_home,
        event_type=MODEL_INVOCATION_STARTED_EVENT_TYPE,
        actor_id=context.caller_plugin_id,
        source=MODEL_INVOCATION_EVENT_SOURCE,
        payload=_model_started_payload(context),
        storage_provider=storage_provider,
    )


def append_model_terminal_event(
    *,
    app_home: Any,
    context: ModelInvocationEventContext,
    terminal_state: str,
    terminal_reason: str,
    provider_error_type: str | None,
    provider_error_reason: str | None,
    response_error: str | None,
    storage_provider=None,
) -> Event:
    committed = confirmed = False
    try:
        with (
            permission_storage_scope(
                app_home, storage_provider, preserve_result=lambda: confirmed
            ) as provider,
            provider.session() as session,
        ):
            with session.transaction() as scope:
                written = _append_model_terminal_in_current_transaction(
                    session=session,
                    scope=scope,
                    context=context,
                    terminal_state=terminal_state,
                    terminal_reason=terminal_reason,
                    provider_error_type=provider_error_type,
                    provider_error_reason=provider_error_reason,
                    response_error=response_error,
                )
            committed = True
            result = _confirm_event(session, written, "strict model terminal")
            confirmed = True
            return result
    except TransactionOutcomeUnknownError:
        raise
    except Exception as exc:
        if committed:
            raise TransactionOutcomeUnknownError(
                "Strict event acknowledgement is unavailable."
            ) from exc
        raise


def _confirm_event(
    session: ConversationStorageSession,
    written: Event,
    description: str,
) -> Event:
    try:
        readback = session.events.get_event(written.id)
    except Exception as exc:
        raise TransactionOutcomeUnknownError(
            f"{description} commit readback could not be completed."
        ) from exc
    if readback != written:
        raise TransactionOutcomeUnknownError(
            f"{description} commit readback did not match the written event."
        )
    return readback


