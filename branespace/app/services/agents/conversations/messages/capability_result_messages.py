from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from branespace.bootstrap.home.paths import resolve_home
from branespace.kernel.domain.agents.runs.capability_invocation_traces import (
    CAPABILITY_INVOCATION_TRACE_EVENT_SOURCE,
    CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,
    CapabilityInvocationTraceValidationError,
    parse_capability_invocation_trace_payload,
)
from branespace.kernel.domain.substrate.events import (
    Event,
    EventValidationError,
)
from branespace.kernel.domain.substrate.message_content import MESSAGE_CONTENT_SCHEMA_ID
from branespace.kernel.ports.agents.conversation_storage import (
    ConversationEventStore,
    ConversationStorageProvider,
)
from branespace.kernel.ports.substrate.events import EventReadError
from branespace.kernel.ports.substrate.transactions import TransactionError

from ..contracts.dtos import CapabilityResultMessageAppendResult
from ..contracts.identities import CORE_MESSAGE_GENERATED_BY_CAPABILITY_INVOCATION_RELATION_TYPE
from .commands import (
    CONVERSATION_APPEND_CAPABILITY_RESULT_MESSAGE_COMMAND,
    ConversationCommandError,
    _require_core_conversations_source_contract,
    require_conversation_command_allowed,
)
from .message_graph import (
    MessageGraphWriteError,
    MessageGraphWriteUnconfirmedError,
    record_text_blocks_message_with_capability_invocation_relation_for_conversation,
)
from .queries import QUERY_ERRORS
from .storage import require_owned_conversation


@dataclass(frozen=True)
class CapabilityTraceForMessage:
    event: Event
    payload: Mapping[str, Any]


def append_capability_result_message(
    *,
    home: Path | None,
    storage_provider: ConversationStorageProvider,
    plugin_source_roots: Iterable[Path],
    conversation_id: str,
    trace_event_id: str,
    text_blocks: Sequence[str],
    command_origin: str | None,
    actor_id: str | None = None,
) -> CapabilityResultMessageAppendResult:
    effective_command_origin = require_conversation_command_allowed(
        CONVERSATION_APPEND_CAPABILITY_RESULT_MESSAGE_COMMAND,
        command_origin,
        actor_id,
    )
    app_home = resolve_home(home)
    source_roots = tuple(plugin_source_roots)

    _require_core_conversations_source_contract(
        source_roots,
        extra_required_relation_types=(
            CORE_MESSAGE_GENERATED_BY_CAPABILITY_INVOCATION_RELATION_TYPE,
        ),
    )
    try:
        with storage_provider.session(readonly=True) as session, session.read_snapshot():
            require_owned_conversation(session, conversation_id)
            history = session.history.current()
            trace = read_capability_invocation_trace_for_message(
                events=session.events, trace_event_id=trace_event_id
            )
    except (*QUERY_ERRORS, EventReadError, EventValidationError, TransactionError):
        raise ConversationCommandError("Private conversation is unavailable.") from None

    try:
        (
            record,
            capability_result_provenance_relation_id,
        ) = record_text_blocks_message_with_capability_invocation_relation_for_conversation(
            app_home=app_home,
            storage_provider=storage_provider,
            expected_history=history,
            conversation_id=conversation_id,
            text_blocks=text_blocks,
            expected_trace=trace.event,
            relation_type=CORE_MESSAGE_GENERATED_BY_CAPABILITY_INVOCATION_RELATION_TYPE,
            actor_id=actor_id,
        )
    except MessageGraphWriteUnconfirmedError:
        raise ConversationCommandError(
            "Conversation change is unconfirmed; inspect before retrying."
        ) from None
    except MessageGraphWriteError as exc:
        raise ConversationCommandError(str(exc)) from None

    return CapabilityResultMessageAppendResult(
        app_home=app_home,
        command_name=CONVERSATION_APPEND_CAPABILITY_RESULT_MESSAGE_COMMAND,
        command_origin=effective_command_origin,
        content_schema_id=MESSAGE_CONTENT_SCHEMA_ID,
        conversation_id=conversation_id,
        message_id=record.message_id,
        content_object_id=record.content_object_id,
        content_size_bytes=record.content_size_bytes,
        conversation_message_relation_id=record.conversation_message_relation_id,
        message_content_relation_id=record.message_content_relation_id,
        capability_result_provenance_relation_id=capability_result_provenance_relation_id,
        trace_event_id=trace.event.id,
        trace_event_type=trace.event.event_type,
        trace_invocation_id=trace.payload["invocation_id"],
        trace_invocation_state=trace.payload["invocation_state"],
        trace_capability_name=trace.payload["capability_name"],
        trace_selected_provider_id=trace.payload["selected_provider_id"],
        trace_selected_provider_plugin_id=trace.payload["selected_provider_plugin_id"],
    )


def read_capability_invocation_trace_for_message(
    *,
    events: ConversationEventStore,
    trace_event_id: str,
) -> CapabilityTraceForMessage:
    try:
        event = events.get_event(trace_event_id)
    except EventReadError, EventValidationError:
        raise ConversationCommandError(
            "capability invocation trace event could not be read."
        ) from None

    if event is None:
        raise ConversationCommandError("capability invocation trace event was not found.")
    if event.event_type != CAPABILITY_INVOCATION_TRACED_EVENT_TYPE:
        raise ConversationCommandError("expected kernel.capability.invocation.traced.")
    if event.source != CAPABILITY_INVOCATION_TRACE_EVENT_SOURCE:
        raise ConversationCommandError("capability invocation trace event is invalid.")

    try:
        payload = parse_capability_invocation_trace_payload(event.payload)
    except CapabilityInvocationTraceValidationError:
        raise ConversationCommandError("capability invocation trace event is invalid.") from None

    return CapabilityTraceForMessage(event=event, payload=payload)
