from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path

from branespace.app.services.capability_invocation_traces import (
    TRACE_RECORDED_STATE,
    trace_capability_provider_invocation_result,
)
from branespace.app.services.model_inference import (
    invoke_prepared_model_inference_provider,
    local_model_inference_request_payload_from_text_blocks,
    prepare_model_inference_provider_invocation,
    read_model_invocation_terminal_event_after,
)
from branespace.bootstrap.home.paths import resolve_home
from branespace.data_layer.sqlite.database.manager import database_path
from branespace.data_layer.sqlite.events.store import read_latest_event_sequence
from branespace.kernel.domain.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.model_inference import (
    ModelInferenceContractValidationError,
    ModelInferenceResponse,
)
from branespace.kernel.domain.model_invocations import MODEL_INVOCATION_COMPLETED_EVENT_TYPE
from branespace.kernel.ports.secrets import SecretVault

from .commands import (
    CONVERSATION_CONTEXT_MODEL_TURN_COMMAND,
    _require_core_conversations_source_contract,
    _require_existing_conversation,
    _require_initialized_database,
    require_conversation_command_allowed,
)
from .context_preview import ContextPreviewResult, preview_context_for_conversation
from .contracts import (
    CORE_MESSAGE_GENERATED_BY_MODEL_INVOCATION_RELATION_TYPE,
    CORE_MESSAGE_USED_AS_MODEL_INVOCATION_INPUT_RELATION_TYPE,
)
from .dtos import ContextBoundConversationModelTurnResult
from .message_graph import (
    MessageGraphRecord,
    MessageGraphWriteError,
    record_message_model_invocation_relations,
    record_text_blocks_message_for_conversation,
    record_text_blocks_message_with_model_invocation_relation_for_conversation,
)
from .model_turns import (
    _explicit_provider_id,
    _optional_str_attribute,
    _selected_metadata_from_invocation,
    _selected_metadata_from_prepared,
)

CONVERSATION_CONTEXT_MODEL_TURN_COMPLETED_REASON = (
    "context-bound conversation model turn completed."
)
CONVERSATION_CONTEXT_MODEL_TURN_EMPTY_CONTEXT_REASON = (
    "context-bound conversation model turn selected no prior context."
)
CONVERSATION_CONTEXT_MODEL_TURN_PRE_ADMISSION_FAILED_REASON = (
    "context-bound conversation model turn pre-admission failed."
)
CONVERSATION_CONTEXT_MODEL_TURN_SUBMITTED_MESSAGE_COULD_NOT_BE_RECORDED_REASON = (
    "context-bound conversation model turn submitted message could not be recorded."
)
CONVERSATION_CONTEXT_MODEL_TURN_MODEL_INVOCATION_FAILED_REASON = (
    "context-bound conversation model turn model invocation failed."
)
CONVERSATION_CONTEXT_MODEL_TURN_TRACE_NOT_RECORDED_REASON = (
    "context-bound conversation model turn trace was not recorded."
)
CONVERSATION_CONTEXT_MODEL_TURN_TERMINAL_EVENT_NOT_RECORDED_REASON = (
    "context-bound conversation model turn terminal event was not recorded."
)
CONVERSATION_CONTEXT_MODEL_TURN_INPUT_PROVENANCE_NOT_RECORDED_REASON = (
    "context-bound conversation model turn input provenance was not recorded."
)
CONVERSATION_CONTEXT_MODEL_TURN_OUTPUT_MESSAGE_COULD_NOT_BE_RECORDED_REASON = (
    "context-bound conversation model turn output message could not be recorded."
)


def run_context_bound_conversation_model_turn(
    *,
    home: Path | None,
    plugin_source_roots: Iterable[Path],
    conversation_id: str,
    input_text: str,
    caller_plugin_id: str,
    provider_id: str,
    model_id: str,
    message_limit: int,
    text_character_budget: int,
    command_origin: str | None,
    actor_id: str | None = None,
    reveal_output: bool = False,
    vault: SecretVault | None = None,
) -> ContextBoundConversationModelTurnResult:
    require_conversation_command_allowed(
        CONVERSATION_CONTEXT_MODEL_TURN_COMMAND,
        command_origin,
        actor_id,
    )
    app_home = resolve_home(home)
    effective_command_origin = command_origin or LOCAL_CLI_COMMAND_ORIGIN
    source_roots = tuple(plugin_source_roots)

    _require_initialized_database(app_home)
    _require_core_conversations_source_contract(
        source_roots,
        extra_required_relation_types=(
            CORE_MESSAGE_USED_AS_MODEL_INVOCATION_INPUT_RELATION_TYPE,
            CORE_MESSAGE_GENERATED_BY_MODEL_INVOCATION_RELATION_TYPE,
        ),
    )
    _require_existing_conversation(app_home, conversation_id)

    preview = preview_context_for_conversation(
        home=app_home,
        conversation_id=conversation_id,
        message_limit=message_limit,
        text_character_budget=text_character_budget,
        command_origin=effective_command_origin,
        actor_id=actor_id,
        reveal_selected_text=True,
    )
    if preview.database_error is not None or not preview.found or preview.type_error is not None:
        return _failed_result(
            app_home=app_home,
            command_origin=effective_command_origin,
            reason=CONVERSATION_CONTEXT_MODEL_TURN_PRE_ADMISSION_FAILED_REASON,
            conversation_id=conversation_id,
            selected_model_id=model_id,
            preview=preview,
        )
    if preview.included_count == 0:
        return _failed_result(
            app_home=app_home,
            command_origin=effective_command_origin,
            reason=CONVERSATION_CONTEXT_MODEL_TURN_EMPTY_CONTEXT_REASON,
            conversation_id=conversation_id,
            selected_model_id=model_id,
            preview=preview,
        )

    selected_context_message_ids = _selected_context_message_ids(preview)
    prior_text_blocks = _selected_context_text_blocks(preview)
    try:
        payload = local_model_inference_request_payload_from_text_blocks(
            input_text_blocks=(*prior_text_blocks, input_text),
            model_id=model_id,
        )
    except ValueError:
        return _failed_result(
            app_home=app_home,
            command_origin=effective_command_origin,
            reason=CONVERSATION_CONTEXT_MODEL_TURN_PRE_ADMISSION_FAILED_REASON,
            conversation_id=conversation_id,
            selected_model_id=model_id,
            preview=preview,
            selected_context_message_ids=selected_context_message_ids,
        )

    explicit_provider_id = _explicit_provider_id(provider_id)
    if explicit_provider_id is None:
        return _failed_result(
            app_home=app_home,
            command_origin=effective_command_origin,
            reason=CONVERSATION_CONTEXT_MODEL_TURN_PRE_ADMISSION_FAILED_REASON,
            conversation_id=conversation_id,
            selected_model_id=model_id,
            preview=preview,
            selected_context_message_ids=selected_context_message_ids,
        )

    prepared = prepare_model_inference_provider_invocation(
        home=app_home,
        caller_plugin_id=caller_plugin_id,
        command_origin=effective_command_origin,
        payload=payload,
        provider_id=explicit_provider_id,
        plugin_source_roots=source_roots,
        vault=vault,
    )
    prepared_selected = _selected_metadata_from_prepared(prepared)
    if prepared.preparation.preparation_state != "ready" or prepared.request_envelope is None:
        return _failed_result(
            app_home=app_home,
            command_origin=effective_command_origin,
            reason=CONVERSATION_CONTEXT_MODEL_TURN_PRE_ADMISSION_FAILED_REASON,
            conversation_id=conversation_id,
            selected_model_id=model_id,
            preview=preview,
            selected_context_message_ids=selected_context_message_ids,
            selected_provider_id=prepared_selected["selected_provider_id"],
            selected_provider_plugin_id=prepared_selected["selected_provider_plugin_id"],
        )

    try:
        submitted_record = record_text_blocks_message_for_conversation(
            app_home=app_home,
            conversation_id=conversation_id,
            text_blocks=(input_text,),
            actor_id=actor_id,
        )
    except MessageGraphWriteError:
        return _failed_result(
            app_home=app_home,
            command_origin=effective_command_origin,
            reason=CONVERSATION_CONTEXT_MODEL_TURN_SUBMITTED_MESSAGE_COULD_NOT_BE_RECORDED_REASON,
            conversation_id=conversation_id,
            selected_model_id=model_id,
            preview=preview,
            selected_context_message_ids=selected_context_message_ids,
            selected_provider_id=prepared_selected["selected_provider_id"],
            selected_provider_plugin_id=prepared_selected["selected_provider_plugin_id"],
        )

    before_model_events = read_latest_event_sequence(database_path(app_home))
    invocation_result = invoke_prepared_model_inference_provider(prepared)
    traced = trace_capability_provider_invocation_result(invocation_result)

    request_envelope = invocation_result.request_envelope
    invocation_id = _optional_str_attribute(request_envelope, "invocation_id")
    selected = _selected_metadata_from_invocation(invocation_result, prepared)
    terminal = None
    if invocation_id is not None:
        terminal = read_model_invocation_terminal_event_after(
            database_path(app_home),
            invocation_id=invocation_id,
            after_sequence=before_model_events,
        )

    if terminal is None:
        return _failed_result(
            app_home=app_home,
            command_origin=effective_command_origin,
            reason=CONVERSATION_CONTEXT_MODEL_TURN_TERMINAL_EVENT_NOT_RECORDED_REASON,
            conversation_id=conversation_id,
            selected_model_id=model_id,
            preview=preview,
            selected_context_message_ids=selected_context_message_ids,
            submitted_record=submitted_record,
            model_invocation_id=invocation_id,
            selected_provider_id=selected["selected_provider_id"],
            selected_provider_plugin_id=selected["selected_provider_plugin_id"],
            trace_state=traced.trace_state,
            trace_event_id=traced.trace_event_id,
        )

    input_provenance_relation_ids: tuple[str, ...] = ()
    try:
        input_provenance_relation_ids = _record_input_provenance_relations(
            app_home=app_home,
            message_ids=(*selected_context_message_ids, submitted_record.message_id),
            terminal_event_id=terminal.event_id,
            actor_id=actor_id,
        )
    except MessageGraphWriteError:
        return _failed_result(
            app_home=app_home,
            command_origin=effective_command_origin,
            reason=CONVERSATION_CONTEXT_MODEL_TURN_INPUT_PROVENANCE_NOT_RECORDED_REASON,
            conversation_id=conversation_id,
            selected_model_id=model_id,
            preview=preview,
            selected_context_message_ids=selected_context_message_ids,
            submitted_record=submitted_record,
            model_invocation_id=invocation_id,
            selected_provider_id=selected["selected_provider_id"],
            selected_provider_plugin_id=selected["selected_provider_plugin_id"],
            terminal_event_id=terminal.event_id,
            terminal_event_type=terminal.event_type,
            trace_state=traced.trace_state,
            trace_event_id=traced.trace_event_id,
        )

    if invocation_result.invocation_state != "succeeded":
        return _failed_result(
            app_home=app_home,
            command_origin=effective_command_origin,
            reason=CONVERSATION_CONTEXT_MODEL_TURN_MODEL_INVOCATION_FAILED_REASON,
            conversation_id=conversation_id,
            selected_model_id=model_id,
            preview=preview,
            selected_context_message_ids=selected_context_message_ids,
            submitted_record=submitted_record,
            model_invocation_id=invocation_id,
            selected_provider_id=selected["selected_provider_id"],
            selected_provider_plugin_id=selected["selected_provider_plugin_id"],
            terminal_event_id=getattr(terminal, "event_id", None),
            terminal_event_type=getattr(terminal, "event_type", None),
            trace_state=traced.trace_state,
            trace_event_id=traced.trace_event_id,
            input_provenance_relation_ids=input_provenance_relation_ids,
        )

    if traced.trace_state != TRACE_RECORDED_STATE:
        return _failed_result(
            app_home=app_home,
            command_origin=effective_command_origin,
            reason=CONVERSATION_CONTEXT_MODEL_TURN_TRACE_NOT_RECORDED_REASON,
            conversation_id=conversation_id,
            selected_model_id=model_id,
            preview=preview,
            selected_context_message_ids=selected_context_message_ids,
            submitted_record=submitted_record,
            model_invocation_id=invocation_id,
            selected_provider_id=selected["selected_provider_id"],
            selected_provider_plugin_id=selected["selected_provider_plugin_id"],
            terminal_event_id=getattr(terminal, "event_id", None),
            terminal_event_type=getattr(terminal, "event_type", None),
            trace_state=traced.trace_state,
            trace_event_id=traced.trace_event_id,
            input_provenance_relation_ids=input_provenance_relation_ids,
        )

    if terminal is None or terminal.event_type != MODEL_INVOCATION_COMPLETED_EVENT_TYPE:
        return _failed_result(
            app_home=app_home,
            command_origin=effective_command_origin,
            reason=CONVERSATION_CONTEXT_MODEL_TURN_TERMINAL_EVENT_NOT_RECORDED_REASON,
            conversation_id=conversation_id,
            selected_model_id=model_id,
            preview=preview,
            selected_context_message_ids=selected_context_message_ids,
            submitted_record=submitted_record,
            model_invocation_id=invocation_id,
            selected_provider_id=selected["selected_provider_id"],
            selected_provider_plugin_id=selected["selected_provider_plugin_id"],
            terminal_event_id=getattr(terminal, "event_id", None),
            terminal_event_type=getattr(terminal, "event_type", None),
            trace_state=traced.trace_state,
            trace_event_id=traced.trace_event_id,
            input_provenance_relation_ids=input_provenance_relation_ids,
        )

    if invocation_result.response_envelope is None:
        return _failed_result(
            app_home=app_home,
            command_origin=effective_command_origin,
            reason=CONVERSATION_CONTEXT_MODEL_TURN_MODEL_INVOCATION_FAILED_REASON,
            conversation_id=conversation_id,
            selected_model_id=model_id,
            preview=preview,
            selected_context_message_ids=selected_context_message_ids,
            submitted_record=submitted_record,
            model_invocation_id=invocation_id,
            selected_provider_id=selected["selected_provider_id"],
            selected_provider_plugin_id=selected["selected_provider_plugin_id"],
            terminal_event_id=terminal.event_id,
            terminal_event_type=terminal.event_type,
            trace_state=traced.trace_state,
            trace_event_id=traced.trace_event_id,
            input_provenance_relation_ids=input_provenance_relation_ids,
        )

    try:
        response = ModelInferenceResponse.from_payload(invocation_result.response_envelope.data)
    except ModelInferenceContractValidationError:
        return _failed_result(
            app_home=app_home,
            command_origin=effective_command_origin,
            reason=CONVERSATION_CONTEXT_MODEL_TURN_MODEL_INVOCATION_FAILED_REASON,
            conversation_id=conversation_id,
            selected_model_id=model_id,
            preview=preview,
            selected_context_message_ids=selected_context_message_ids,
            submitted_record=submitted_record,
            model_invocation_id=invocation_id,
            selected_provider_id=selected["selected_provider_id"],
            selected_provider_plugin_id=selected["selected_provider_plugin_id"],
            terminal_event_id=terminal.event_id,
            terminal_event_type=terminal.event_type,
            trace_state=traced.trace_state,
            trace_event_id=traced.trace_event_id,
            input_provenance_relation_ids=input_provenance_relation_ids,
        )

    output_text_blocks = response.text_outputs
    try:
        (
            output_record,
            output_provenance_relation_id,
        ) = record_text_blocks_message_with_model_invocation_relation_for_conversation(
            app_home=app_home,
            conversation_id=conversation_id,
            text_blocks=output_text_blocks,
            terminal_event_id=terminal.event_id,
            relation_type=CORE_MESSAGE_GENERATED_BY_MODEL_INVOCATION_RELATION_TYPE,
            actor_id=caller_plugin_id,
        )
    except MessageGraphWriteError:
        return _failed_result(
            app_home=app_home,
            command_origin=effective_command_origin,
            reason=CONVERSATION_CONTEXT_MODEL_TURN_OUTPUT_MESSAGE_COULD_NOT_BE_RECORDED_REASON,
            conversation_id=conversation_id,
            selected_model_id=model_id,
            preview=preview,
            selected_context_message_ids=selected_context_message_ids,
            submitted_record=submitted_record,
            model_invocation_id=invocation_id,
            selected_provider_id=selected["selected_provider_id"],
            selected_provider_plugin_id=selected["selected_provider_plugin_id"],
            terminal_event_id=terminal.event_id,
            terminal_event_type=terminal.event_type,
            trace_state=traced.trace_state,
            trace_event_id=traced.trace_event_id,
            input_provenance_relation_ids=input_provenance_relation_ids,
        )

    return ContextBoundConversationModelTurnResult(
        app_home=app_home,
        command_name=CONVERSATION_CONTEXT_MODEL_TURN_COMMAND,
        command_origin=effective_command_origin,
        state="succeeded",
        reason=CONVERSATION_CONTEXT_MODEL_TURN_COMPLETED_REASON,
        conversation_id=conversation_id,
        selected_context_message_ids=selected_context_message_ids,
        context_requested_message_limit=preview.requested_message_limit,
        context_effective_message_limit=preview.effective_message_limit,
        context_requested_text_character_budget=preview.requested_text_character_budget,
        context_effective_text_character_budget=preview.effective_text_character_budget,
        context_included_count=preview.included_count,
        context_omitted_count=preview.omitted_count,
        context_oldest_cursor=preview.oldest_cursor,
        context_newest_cursor=preview.newest_cursor,
        context_has_older=preview.has_older,
        submitted_message_id=submitted_record.message_id,
        submitted_content_object_id=submitted_record.content_object_id,
        model_invocation_id=invocation_id,
        selected_provider_id=selected["selected_provider_id"],
        selected_provider_plugin_id=selected["selected_provider_plugin_id"],
        selected_model_id=model_id,
        terminal_event_id=terminal.event_id,
        terminal_event_type=terminal.event_type,
        trace_state=traced.trace_state,
        trace_event_id=traced.trace_event_id,
        model_output_message_id=output_record.message_id,
        output_content_object_id=output_record.content_object_id,
        input_provenance_relation_ids=input_provenance_relation_ids,
        output_provenance_relation_id=output_provenance_relation_id,
        output_text_blocks=output_text_blocks if reveal_output else (),
    )


def _failed_result(
    *,
    app_home: Path,
    command_origin: str,
    reason: str,
    conversation_id: str,
    selected_model_id: str,
    preview: ContextPreviewResult | None = None,
    selected_context_message_ids: tuple[str, ...] = (),
    submitted_record: MessageGraphRecord | None = None,
    model_invocation_id: str | None = None,
    selected_provider_id: str | None = None,
    selected_provider_plugin_id: str | None = None,
    terminal_event_id: str | None = None,
    terminal_event_type: str | None = None,
    trace_state: str | None = None,
    trace_event_id: str | None = None,
    input_provenance_relation_ids: tuple[str, ...] = (),
) -> ContextBoundConversationModelTurnResult:
    return ContextBoundConversationModelTurnResult(
        app_home=app_home,
        command_name=CONVERSATION_CONTEXT_MODEL_TURN_COMMAND,
        command_origin=command_origin,
        state="failed",
        reason=reason,
        conversation_id=conversation_id,
        selected_context_message_ids=selected_context_message_ids,
        context_requested_message_limit=getattr(preview, "requested_message_limit", 0),
        context_effective_message_limit=getattr(preview, "effective_message_limit", 0),
        context_requested_text_character_budget=getattr(
            preview,
            "requested_text_character_budget",
            0,
        ),
        context_effective_text_character_budget=getattr(
            preview,
            "effective_text_character_budget",
            0,
        ),
        context_included_count=getattr(preview, "included_count", 0),
        context_omitted_count=getattr(preview, "omitted_count", 0),
        context_oldest_cursor=getattr(preview, "oldest_cursor", None),
        context_newest_cursor=getattr(preview, "newest_cursor", None),
        context_has_older=getattr(preview, "has_older", False),
        submitted_message_id=getattr(submitted_record, "message_id", None),
        submitted_content_object_id=getattr(submitted_record, "content_object_id", None),
        model_invocation_id=model_invocation_id,
        selected_provider_id=selected_provider_id,
        selected_provider_plugin_id=selected_provider_plugin_id,
        selected_model_id=selected_model_id,
        terminal_event_id=terminal_event_id,
        terminal_event_type=terminal_event_type,
        trace_state=trace_state,
        trace_event_id=trace_event_id,
        model_output_message_id=None,
        output_content_object_id=None,
        input_provenance_relation_ids=input_provenance_relation_ids,
        output_provenance_relation_id=None,
        output_text_blocks=(),
    )


def _selected_context_message_ids(preview: ContextPreviewResult) -> tuple[str, ...]:
    return tuple(
        message.message_id
        for message in preview.messages
        if message.included and message.message_id is not None
    )


def _selected_context_text_blocks(preview: ContextPreviewResult) -> tuple[str, ...]:
    return tuple(
        block
        for message in preview.messages
        if message.included
        for content in message.content_objects
        for block in content.text_blocks
    )


def _record_input_provenance_relations(
    *,
    app_home: Path,
    message_ids: Iterable[str],
    terminal_event_id: str,
    actor_id: str | None,
) -> tuple[str, ...]:
    return record_message_model_invocation_relations(
        app_home=app_home,
        message_ids=message_ids,
        terminal_event_id=terminal_event_id,
        relation_type=CORE_MESSAGE_USED_AS_MODEL_INVOCATION_INPUT_RELATION_TYPE,
        actor_id=actor_id,
    )
