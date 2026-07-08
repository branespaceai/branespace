from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from branespace.bootstrap.home.paths import resolve_home
from branespace.data_layer.sqlite.database.manager import database_path
from branespace.data_layer.sqlite.events.store import (
    EventReadError,
    read_event_result_by_id,
)
from branespace.kernel.domain.capability_invocation_traces import (
    CAPABILITY_INVOCATION_TRACE_EVENT_SOURCE,
    CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,
    CapabilityInvocationTraceValidationError,
    parse_capability_invocation_trace_payload,
)
from branespace.kernel.domain.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.events import Event, EventValidationError
from branespace.kernel.domain.message_content import MESSAGE_CONTENT_SCHEMA_ID

from .commands import (
    CONVERSATION_APPEND_CAPABILITY_RESULT_MESSAGE_COMMAND,
    ConversationCommandError,
    _require_core_conversations_source_contract,
    _require_existing_conversation,
    _require_initialized_database,
    require_conversation_command_allowed,
)
from .contracts import CORE_MESSAGE_GENERATED_BY_CAPABILITY_INVOCATION_RELATION_TYPE
from .dtos import CapabilityResultMessageAppendResult
from .message_graph import (
    MessageGraphWriteError,
    record_text_blocks_message_with_capability_invocation_relation_for_conversation,
)


@dataclass(frozen=True)
class CapabilityTraceForMessage:
    event: Event
    payload: Mapping[str, Any]


def append_capability_result_message(
    *,
    home: Path | None,
    plugin_source_roots: Iterable[Path],
    conversation_id: str,
    trace_event_id: str,
    text_blocks: Sequence[str],
    command_origin: str | None,
    actor_id: str | None = None,
) -> CapabilityResultMessageAppendResult:
    require_conversation_command_allowed(
        CONVERSATION_APPEND_CAPABILITY_RESULT_MESSAGE_COMMAND,
        command_origin,
        actor_id,
    )
    app_home = resolve_home(home)
    source_roots = tuple(plugin_source_roots)

    _require_initialized_database(app_home)
    _require_core_conversations_source_contract(
        source_roots,
        extra_required_relation_types=(
            CORE_MESSAGE_GENERATED_BY_CAPABILITY_INVOCATION_RELATION_TYPE,
        ),
    )
    _require_existing_conversation(app_home, conversation_id)
    trace = read_capability_invocation_trace_for_message(
        app_home=app_home,
        trace_event_id=trace_event_id,
    )

    try:
        (
            record,
            capability_result_provenance_relation_id,
        ) = record_text_blocks_message_with_capability_invocation_relation_for_conversation(
            app_home=app_home,
            conversation_id=conversation_id,
            text_blocks=text_blocks,
            trace_event_id=trace.event.id,
            relation_type=CORE_MESSAGE_GENERATED_BY_CAPABILITY_INVOCATION_RELATION_TYPE,
            actor_id=actor_id,
        )
    except MessageGraphWriteError as exc:
        raise ConversationCommandError(str(exc)) from None

    return CapabilityResultMessageAppendResult(
        app_home=app_home,
        command_name=CONVERSATION_APPEND_CAPABILITY_RESULT_MESSAGE_COMMAND,
        command_origin=command_origin if command_origin is not None else LOCAL_CLI_COMMAND_ORIGIN,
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
    app_home: Path,
    trace_event_id: str,
) -> CapabilityTraceForMessage:
    try:
        result = read_event_result_by_id(database_path(app_home), event_id=trace_event_id)
    except EventReadError, EventValidationError:
        raise ConversationCommandError(
            "capability invocation trace event could not be read."
        ) from None

    if result is None:
        raise ConversationCommandError("capability invocation trace event was not found.")
    if result.event is None:
        raise ConversationCommandError("capability invocation trace event is invalid.")
    if result.event.event_type != CAPABILITY_INVOCATION_TRACED_EVENT_TYPE:
        raise ConversationCommandError("expected kernel.capability.invocation.traced.")
    if result.event.source != CAPABILITY_INVOCATION_TRACE_EVENT_SOURCE:
        raise ConversationCommandError("capability invocation trace event is invalid.")

    try:
        payload = parse_capability_invocation_trace_payload(result.event.payload)
    except CapabilityInvocationTraceValidationError:
        raise ConversationCommandError("capability invocation trace event is invalid.") from None

    return CapabilityTraceForMessage(event=result.event, payload=payload)
