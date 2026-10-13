from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path
from typing import Any

from branespace.app.services.governance.capabilities.invocation_traces import (
    TRACE_RECORDED_STATE,
    trace_capability_provider_invocation_result,
)
from branespace.app.services.models.inference import (
    invoke_prepared_model_inference_provider,
    local_model_inference_request_payload,
    prepare_model_inference_provider_invocation,
)
from branespace.bootstrap.home.paths import resolve_home
from branespace.kernel.domain.models.model_inference import (
    ModelInferenceContractValidationError,
    ModelInferenceResponse,
)
from branespace.kernel.domain.models.model_invocations import (
    MODEL_INVOCATION_COMPLETED_EVENT_TYPE,
)
from branespace.kernel.ports.substrate.secrets import SecretVault

from ..contracts.dtos import ConversationModelTurnResult
from ..contracts.identities import (
    CORE_MESSAGE_GENERATED_BY_MODEL_INVOCATION_RELATION_TYPE,
    CORE_MESSAGE_USED_AS_MODEL_INVOCATION_INPUT_RELATION_TYPE,
)
from ..messages.commands import (
    CONVERSATION_MODEL_TURN_COMMAND,
    ConversationCommandError,
    _require_core_conversations_source_contract,
    require_conversation_command_allowed,
)
from ..messages.message_graph import (
    MessageGraphRecord,
    MessageGraphWriteError,
    MessageGraphWriteUnconfirmedError,
    record_message_model_invocation_relation,
    record_text_blocks_message_for_conversation,
    record_text_blocks_message_with_model_invocation_relation_for_conversation,
)
from .storage import conversation_history, event_head, terminal_model_fact

CONVERSATION_MODEL_TURN_COMPLETED_REASON = "conversation model turn completed."
CONVERSATION_MODEL_TURN_PRE_ADMISSION_FAILED_REASON = (
    "conversation model turn pre-admission failed."
)
CONVERSATION_MODEL_TURN_USER_MESSAGE_COULD_NOT_BE_RECORDED_REASON = (
    "conversation model turn user message could not be recorded."
)
CONVERSATION_MODEL_TURN_MODEL_INVOCATION_FAILED_REASON = (
    "conversation model turn model invocation failed."
)
CONVERSATION_MODEL_TURN_TRACE_NOT_RECORDED_REASON = (
    "conversation model turn trace was not recorded."
)
CONVERSATION_MODEL_TURN_TERMINAL_EVENT_NOT_RECORDED_REASON = (
    "conversation model turn terminal event was not recorded."
)
CONVERSATION_MODEL_TURN_OUTPUT_MESSAGE_COULD_NOT_BE_RECORDED_REASON = (
    "conversation model turn output message could not be recorded."
)


def run_conversation_model_turn(
    *,
    home: Path | None,
    plugin_source_roots: Iterable[Path],
    conversation_id: str,
    input_text: str,
    caller_plugin_id: str,
    provider_id: str,
    model_id: str,
    command_origin: str | None,
    actor_id: str | None = None,
    reveal_output: bool = False,
    vault: SecretVault | None = None,
    storage_provider,
    native_stats_repository=None,
) -> ConversationModelTurnResult:
    effective_command_origin = require_conversation_command_allowed(
        CONVERSATION_MODEL_TURN_COMMAND,
        command_origin,
        actor_id,
    )
    app_home = resolve_home(home)
    source_roots = tuple(plugin_source_roots)

    _require_core_conversations_source_contract(
        source_roots,
        extra_required_relation_types=(
            CORE_MESSAGE_USED_AS_MODEL_INVOCATION_INPUT_RELATION_TYPE,
            CORE_MESSAGE_GENERATED_BY_MODEL_INVOCATION_RELATION_TYPE,
        ),
    )
    history = conversation_history(storage_provider, conversation_id)

    try:
        payload = local_model_inference_request_payload(
            input_text=input_text,
            model_id=model_id,
        )
    except ValueError:
        return _failed_result(
            app_home=app_home,
            command_origin=effective_command_origin,
            reason=CONVERSATION_MODEL_TURN_PRE_ADMISSION_FAILED_REASON,
            conversation_id=conversation_id,
            selected_model_id=model_id,
        )

    explicit_provider_id = _explicit_provider_id(provider_id)
    if explicit_provider_id is None:
        return _failed_result(
            app_home=app_home,
            command_origin=effective_command_origin,
            reason=CONVERSATION_MODEL_TURN_PRE_ADMISSION_FAILED_REASON,
            conversation_id=conversation_id,
            selected_model_id=model_id,
        )

    prepared = prepare_model_inference_provider_invocation(
        native_stats_repository=native_stats_repository,
        storage_provider=storage_provider,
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
            reason=CONVERSATION_MODEL_TURN_PRE_ADMISSION_FAILED_REASON,
            conversation_id=conversation_id,
            selected_model_id=model_id,
            selected_provider_id=prepared_selected["selected_provider_id"],
            selected_provider_plugin_id=prepared_selected["selected_provider_plugin_id"],
        )

    try:
        user_record = record_text_blocks_message_for_conversation(
            storage_provider=storage_provider,
            expected_history=history,
            app_home=app_home,
            conversation_id=conversation_id,
            text_blocks=(input_text,),
            actor_id=actor_id,
        )
    except MessageGraphWriteUnconfirmedError:
        raise ConversationCommandError(
            "Conversation change is unconfirmed; inspect before retrying."
        ) from None
    except MessageGraphWriteError:
        return _failed_result(
            app_home=app_home,
            command_origin=effective_command_origin,
            reason=CONVERSATION_MODEL_TURN_USER_MESSAGE_COULD_NOT_BE_RECORDED_REASON,
            conversation_id=conversation_id,
            selected_model_id=model_id,
            selected_provider_id=prepared_selected["selected_provider_id"],
            selected_provider_plugin_id=prepared_selected["selected_provider_plugin_id"],
        )

    before_model_events = event_head(storage_provider, conversation_id, history)
    invocation_result = invoke_prepared_model_inference_provider(prepared)
    traced = trace_capability_provider_invocation_result(invocation_result)

    request_envelope = invocation_result.request_envelope
    invocation_id = _optional_str_attribute(request_envelope, "invocation_id")
    selected = _selected_metadata_from_invocation(invocation_result, prepared)
    terminal = None
    if invocation_id is not None:
        terminal = terminal_model_fact(
            storage_provider,
            history,
            invocation_id=invocation_id,
            after_sequence=before_model_events,
        )

    input_provenance_relation_id = None
    if terminal is not None:
        try:
            input_provenance_relation_id = record_message_model_invocation_relation(
                storage_provider=storage_provider,
                expected_history=history,
                app_home=app_home,
                message_id=user_record.message_id,
                terminal_event_id=terminal.event_id,
                relation_type=CORE_MESSAGE_USED_AS_MODEL_INVOCATION_INPUT_RELATION_TYPE,
                actor_id=actor_id,
            )
        except MessageGraphWriteUnconfirmedError:
            raise ConversationCommandError(
                "Conversation change is unconfirmed; inspect before retrying."
            ) from None
        except MessageGraphWriteError:
            return _failed_result(
                app_home=app_home,
                command_origin=effective_command_origin,
                reason=CONVERSATION_MODEL_TURN_TERMINAL_EVENT_NOT_RECORDED_REASON,
                conversation_id=conversation_id,
                selected_model_id=model_id,
                user_record=user_record,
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
            reason=CONVERSATION_MODEL_TURN_MODEL_INVOCATION_FAILED_REASON,
            conversation_id=conversation_id,
            selected_model_id=model_id,
            user_record=user_record,
            model_invocation_id=invocation_id,
            selected_provider_id=selected["selected_provider_id"],
            selected_provider_plugin_id=selected["selected_provider_plugin_id"],
            terminal_event_id=getattr(terminal, "event_id", None),
            terminal_event_type=getattr(terminal, "event_type", None),
            trace_state=traced.trace_state,
            trace_event_id=traced.trace_event_id,
            input_provenance_relation_id=input_provenance_relation_id,
        )

    if traced.trace_state != TRACE_RECORDED_STATE:
        return _failed_result(
            app_home=app_home,
            command_origin=effective_command_origin,
            reason=CONVERSATION_MODEL_TURN_TRACE_NOT_RECORDED_REASON,
            conversation_id=conversation_id,
            selected_model_id=model_id,
            user_record=user_record,
            model_invocation_id=invocation_id,
            selected_provider_id=selected["selected_provider_id"],
            selected_provider_plugin_id=selected["selected_provider_plugin_id"],
            terminal_event_id=getattr(terminal, "event_id", None),
            terminal_event_type=getattr(terminal, "event_type", None),
            trace_state=traced.trace_state,
            trace_event_id=traced.trace_event_id,
            input_provenance_relation_id=input_provenance_relation_id,
        )

    if terminal is None or terminal.event_type != MODEL_INVOCATION_COMPLETED_EVENT_TYPE:
        return _failed_result(
            app_home=app_home,
            command_origin=effective_command_origin,
            reason=CONVERSATION_MODEL_TURN_TERMINAL_EVENT_NOT_RECORDED_REASON,
            conversation_id=conversation_id,
            selected_model_id=model_id,
            user_record=user_record,
            model_invocation_id=invocation_id,
            selected_provider_id=selected["selected_provider_id"],
            selected_provider_plugin_id=selected["selected_provider_plugin_id"],
            terminal_event_id=getattr(terminal, "event_id", None),
            terminal_event_type=getattr(terminal, "event_type", None),
            trace_state=traced.trace_state,
            trace_event_id=traced.trace_event_id,
            input_provenance_relation_id=input_provenance_relation_id,
        )

    if invocation_result.response_envelope is None:
        return _failed_result(
            app_home=app_home,
            command_origin=effective_command_origin,
            reason=CONVERSATION_MODEL_TURN_MODEL_INVOCATION_FAILED_REASON,
            conversation_id=conversation_id,
            selected_model_id=model_id,
            user_record=user_record,
            model_invocation_id=invocation_id,
            selected_provider_id=selected["selected_provider_id"],
            selected_provider_plugin_id=selected["selected_provider_plugin_id"],
            terminal_event_id=terminal.event_id,
            terminal_event_type=terminal.event_type,
            trace_state=traced.trace_state,
            trace_event_id=traced.trace_event_id,
            input_provenance_relation_id=input_provenance_relation_id,
        )

    try:
        response = ModelInferenceResponse.from_payload(invocation_result.response_envelope.data)
    except ModelInferenceContractValidationError:
        return _failed_result(
            app_home=app_home,
            command_origin=effective_command_origin,
            reason=CONVERSATION_MODEL_TURN_MODEL_INVOCATION_FAILED_REASON,
            conversation_id=conversation_id,
            selected_model_id=model_id,
            user_record=user_record,
            model_invocation_id=invocation_id,
            selected_provider_id=selected["selected_provider_id"],
            selected_provider_plugin_id=selected["selected_provider_plugin_id"],
            terminal_event_id=terminal.event_id,
            terminal_event_type=terminal.event_type,
            trace_state=traced.trace_state,
            trace_event_id=traced.trace_event_id,
            input_provenance_relation_id=input_provenance_relation_id,
        )

    text_outputs = response.text_outputs
    try:
        (
            output_record,
            output_provenance_relation_id,
        ) = record_text_blocks_message_with_model_invocation_relation_for_conversation(
            storage_provider=storage_provider,
            expected_history=history,
            app_home=app_home,
            conversation_id=conversation_id,
            text_blocks=text_outputs,
            terminal_event_id=terminal.event_id,
            relation_type=CORE_MESSAGE_GENERATED_BY_MODEL_INVOCATION_RELATION_TYPE,
            actor_id=caller_plugin_id,
        )
    except MessageGraphWriteUnconfirmedError:
        raise ConversationCommandError(
            "Conversation change is unconfirmed; inspect before retrying."
        ) from None
    except MessageGraphWriteError:
        return _failed_result(
            app_home=app_home,
            command_origin=effective_command_origin,
            reason=CONVERSATION_MODEL_TURN_OUTPUT_MESSAGE_COULD_NOT_BE_RECORDED_REASON,
            conversation_id=conversation_id,
            selected_model_id=model_id,
            user_record=user_record,
            model_invocation_id=invocation_id,
            selected_provider_id=selected["selected_provider_id"],
            selected_provider_plugin_id=selected["selected_provider_plugin_id"],
            terminal_event_id=terminal.event_id,
            terminal_event_type=terminal.event_type,
            trace_state=traced.trace_state,
            trace_event_id=traced.trace_event_id,
            input_provenance_relation_id=input_provenance_relation_id,
        )

    return ConversationModelTurnResult(
        app_home=app_home,
        command_name=CONVERSATION_MODEL_TURN_COMMAND,
        command_origin=effective_command_origin,
        state="succeeded",
        reason=CONVERSATION_MODEL_TURN_COMPLETED_REASON,
        conversation_id=conversation_id,
        user_message_id=user_record.message_id,
        user_content_object_id=user_record.content_object_id,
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
        input_provenance_relation_id=input_provenance_relation_id,
        output_provenance_relation_id=output_provenance_relation_id,
        output_text_blocks=text_outputs if reveal_output else (),
    )


def _failed_result(
    *,
    app_home: Path,
    command_origin: str,
    reason: str,
    conversation_id: str,
    selected_model_id: str,
    user_record: MessageGraphRecord | None = None,
    model_invocation_id: str | None = None,
    selected_provider_id: str | None = None,
    selected_provider_plugin_id: str | None = None,
    terminal_event_id: str | None = None,
    terminal_event_type: str | None = None,
    trace_state: str | None = None,
    trace_event_id: str | None = None,
    model_output_message_id: str | None = None,
    output_content_object_id: str | None = None,
    input_provenance_relation_id: str | None = None,
    output_provenance_relation_id: str | None = None,
) -> ConversationModelTurnResult:
    return ConversationModelTurnResult(
        app_home=app_home,
        command_name=CONVERSATION_MODEL_TURN_COMMAND,
        command_origin=command_origin,
        state="failed",
        reason=reason,
        conversation_id=conversation_id,
        user_message_id=getattr(user_record, "message_id", None),
        user_content_object_id=getattr(user_record, "content_object_id", None),
        model_invocation_id=model_invocation_id,
        selected_provider_id=selected_provider_id,
        selected_provider_plugin_id=selected_provider_plugin_id,
        selected_model_id=selected_model_id,
        terminal_event_id=terminal_event_id,
        terminal_event_type=terminal_event_type,
        trace_state=trace_state,
        trace_event_id=trace_event_id,
        model_output_message_id=model_output_message_id,
        output_content_object_id=output_content_object_id,
        input_provenance_relation_id=input_provenance_relation_id,
        output_provenance_relation_id=output_provenance_relation_id,
        output_text_blocks=(),
    )


def _selected_metadata_from_invocation(
    invocation_result: Any,
    prepared: Any,
) -> dict[str, str | None]:
    request_envelope = invocation_result.request_envelope
    if request_envelope is not None:
        return {
            "selected_provider_id": _optional_str_attribute(
                request_envelope,
                "selected_provider_id",
            ),
            "selected_provider_plugin_id": _optional_str_attribute(
                request_envelope,
                "selected_provider_plugin_id",
            ),
        }
    return _selected_metadata_from_prepared(prepared)


def _selected_metadata_from_prepared(prepared: Any) -> dict[str, str | None]:
    preflight = getattr(prepared.preparation, "preflight", None)
    return {
        "selected_provider_id": _optional_str_attribute(preflight, "selected_provider_id"),
        "selected_provider_plugin_id": _optional_str_attribute(
            preflight,
            "selected_provider_plugin_id",
        ),
    }


def _optional_str_attribute(source: Any, name: str) -> str | None:
    value = getattr(source, name, None)
    if isinstance(value, str):
        return value
    return None


def _explicit_provider_id(value: str | None) -> str | None:
    if not isinstance(value, str):
        return None
    if value == "" or value.strip() != value:
        return None
    return value
