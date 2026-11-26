"""Compose the existing fresh local submission through one fixed storage program."""

from types import FunctionType

from branespace.app.runtime.plugins.snapshot_imports import plugin_runtime_callback_gate
from branespace.app.runtime.storage.selection import selected_submission_writer
from branespace.app.services.agents.conversations.contracts import identities
from branespace.app.services.agents.conversations.messages import message_graph
from branespace.app.services.agents.routing.storage import selected_route
from branespace.app.services.agents.scheduling.admission import selected_schedule
from branespace.app.services.agents.sessions.contracts.dtos import AgentSessionTurnSubmissionResult
from branespace.app.services.agents.sessions.contracts.errors import (
    AgentSessionBusy,
    AgentSessionConflict,
    AgentSessionNotFound,
)
from branespace.app.services.agents.sessions.lifecycle import completion_graph, submission
from branespace.app.services.agents.sessions.personal import acceptance, artifacts, projections
from branespace.app.services.agents.sessions.projections.queries import _selection_view
from branespace.app.services.agents.sessions.projections.turn_view import materialize_turn_view
from branespace.kernel.domain.agents.presets.sequential_composition_presets import (
    SequentialAgentRunMemoryMode,
)
from branespace.kernel.domain.substrate.message_content import (
    message_content_bytes_from_text_blocks,
    message_content_payload_from_bytes,
)
from branespace.kernel.ports.agents.personal_turns import (
    PersonalSubmissionCommand,
    PersonalSubmissionRequest,
)

_PROGRAM = tuple(
    (module, name, value)
    for module in (message_graph, completion_graph, submission, acceptance, artifacts, projections)
    for name, value in vars(module).items()
    if type(value) is FunctionType
)
_GRAPH_KINDS = tuple(
    getattr(identities, name)
    for name in (
        "CORE_CONVERSATION_BRANE_TYPE",
        "CORE_CONVERSATION_TURN_BRANE_TYPE",
        "CORE_MESSAGE_BRANE_TYPE",
        "CORE_CONVERSATION_HAS_MESSAGE_RELATION_TYPE",
        "CORE_MESSAGE_HAS_CONTENT_OBJECT_RELATION_TYPE",
        "CORE_CONVERSATION_HAS_TURN_RELATION_TYPE",
        "CORE_CONVERSATION_TURN_SUBMITTED_MESSAGE_RELATION_TYPE",
    )
)


def original_submission_program(caller, originals):
    return all(caller.get(name) is value for name, value in originals) and all(
        getattr(module, name) is value for module, name, value in _PROGRAM
    )


def eligible(
    owner,
    profile,
    *,
    caller,
    originals,
    remote,
    web_roles,
    attachments,
    attachment_egress_confirmed,
    routing_attempt_id,
    idempotency_key,
):
    return (
        owner is not None
        and not remote
        and web_roles is None
        and not attachments
        and attachment_egress_confirmed is False
        and routing_attempt_id is None
        and type(idempotency_key) is str
        and not idempotency_key.startswith("scheduled-")
        and profile.record.document.memory_mode is SequentialAgentRunMemoryMode.DISABLED
        and original_submission_program(caller, originals)
    )


def try_submission(
    owner,
    profile,
    *,
    caller,
    originals,
    session_id,
    selection,
    execution_profile,
    actor,
    timestamp,
    generation_id,
    receipt_scope,
    idempotency_key,
    digest,
    receipt_now,
    expires,
    text_blocks,
    content_id,
):
    """None is only a proved no-write, cleaned-up fallback, never a failed apply."""
    request = None
    result = None
    with (
        plugin_runtime_callback_gate(),
        owner.transaction(execution_profile=execution_profile, admitted=True) as context,
    ):
        writer = selected_submission_writer(owner._provider, context.session)
        if writer is None:
            return None
        # No explicit route does not mean no active routing operation. Keep its
        # ordinary busy fence before the fixed command acquires any intake facts.
        route = selected_route(
            context,
            attempt_id=None,
            session_id=session_id,
            selection=selection,
            family="agent.run.composition_preset.sequential_function_tools_trusted_host.v1",
            content_id=content_id.value,
            key=idempotency_key,
        )
        scheduled = selected_schedule(
            context,
            home=profile.home,
            session_id=session_id,
            key=idempotency_key,
            route=route,
            selection=selection,
            content_id=content_id.value,
            family="function_tools",
        )
        if route is not None or scheduled is not None:
            return None
        if not original_submission_program(caller, originals):
            return None
        request = PersonalSubmissionRequest(
            owner.history,
            context.principal_scope,
            session_id,
            selection,
            execution_profile,
            actor,
            timestamp,
            generation_id,
            receipt_scope,
            idempotency_key,
            digest,
            receipt_now,
            expires,
            message_content_bytes_from_text_blocks(text_blocks),
            content_id,
            _GRAPH_KINDS,
        )
        facts = writer.prepare(request, scope=context.scope)
        if facts is NotImplemented:
            return None
        if facts.conversation is None:
            raise AgentSessionNotFound("agent session was not found.")
        if facts.profile != profile.record:
            raise AgentSessionConflict("function-tool run profile changed before turn acceptance.")
        if facts.conversation.archived:
            raise AgentSessionConflict("archived session cannot accept a new turn.")
        if facts.active_turn is not None:
            raise AgentSessionBusy("this session already has a queued or running turn.")
        if not original_submission_program(caller, originals):
            raise AgentSessionConflict(
                "function-tool submission program changed before acceptance."
            )
        result = writer.apply(PersonalSubmissionCommand(facts), scope=context.scope)
        if not original_submission_program(caller, originals):
            raise AgentSessionConflict(
                "function-tool submission program changed during acceptance."
            )
    # The result and exact content are released only after owner commit and
    # native cleanup. This is the new turn's own immutable input, not a later read.
    view = new_text_turn_view(result.turn, request.content)
    return AgentSessionTurnSubmissionResult(turn=view, duplicate=False), result.turn


def new_text_turn_view(record, raw):
    """Project only the newly accepted turn and the exact text published by this command."""
    submitted = tuple(block["text"] for block in message_content_payload_from_bytes(raw)["blocks"])
    return materialize_turn_view(
        record=record,
        selection=_selection_view(record.selection),
        usage={},
        submitted_blocks=submitted,
        submitted_error=None,
        output_blocks=(),
        output_error=None,
        output_artifacts=(),
        output_artifacts_error=None,
        acquired_artifacts=(),
        acquired_artifacts_error=None,
        first_versions=frozenset(),
        context_compaction=None,
    )
