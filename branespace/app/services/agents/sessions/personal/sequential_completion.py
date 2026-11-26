"""Captured storage custody and canonical sequential conversation publication.

Selected providers settle admitted private sequential turns. Remote channels
retain their bounded function-tool profiles; settlement grants no intake authority.
"""

from contextlib import contextmanager, nullcontext
from dataclasses import dataclass
from functools import partial

from branespace.app.services.agents.conversations.messages.message_graph import (
    MessageGraphWriteError,
    prepare_text_blocks_content,
)
from branespace.app.services.agents.sessions.contracts.errors import (
    AgentSessionConflict,
    AgentSessionNotFound,
    AgentSessionUnavailable,
)
from branespace.app.services.agents.sessions.lifecycle.command_support import (
    _require_current_claim,
    _require_current_generation,
)
from branespace.app.services.agents.sessions.lifecycle.completion_graph import (
    completion_event_fields,
    publish_completed_turn_message,
    record_completed_message_graph,
)
from branespace.app.services.agents.sessions.lifecycle.personal_storage import (
    require_personal_scope,
    require_private_turn_in_session,
)
from branespace.app.services.agents.sessions.personal.projections import private_session_for_turn
from branespace.app.services.agents.sessions.personal.storage import (
    PERSONAL_SEQUENTIAL_SETTLEMENT_PROFILES,
    SELECTED_FUNCTION_TOOL_PROFILES,
    PersonalTurnAccess,
)
from branespace.app.services.agents.sessions.personal.turn_state import _cancel_current_turn
from branespace.bootstrap.adapters.object_store.local.store import LocalObjectStore
from branespace.kernel.domain.agents.sessions.session_turns import (
    AGENT_SESSION_TURN_EVENT_SOURCE,
    AgentSessionTurnRecord,
    AgentSessionTurnState,
)
from branespace.kernel.domain.governance.commands import (
    LOCAL_CLI_COMMAND_ORIGIN,
    LOCAL_HTTP_COMMAND_ORIGIN,
)
from branespace.kernel.domain.governance.identity import PrincipalScope
from branespace.kernel.domain.substrate.objects import ObjectStoreIntegrityError
from branespace.kernel.ports.substrate.branes import BraneCommands
from branespace.kernel.ports.substrate.transactions import (
    TransactionCommittedCleanupError,
    TransactionOutcomeUnknownError,
    atomic_write_command,
)


@dataclass(frozen=True)
class SequentialTurnSession:
    session: object
    scope: object
    turns: object
    registry: BraneCommands
    history: object
    current: AgentSessionTurnRecord
    principal_scope: PrincipalScope


@contextmanager
def sequential_turn_session(provider, *, claimed, expected_history=None, readonly=False):
    committed = False
    try:
        acquisition = (
            provider.session(readonly=True)
            if readonly
            else provider.phase_session(expected_history=expected_history)
        )
        with acquisition as owner:
            if not readonly:
                from branespace.kernel.ports.agents.personal_turns import PersonalConversationRead

                select = getattr(type(owner), "select_private_conversation", None)
                if select is not None:
                    select(
                        owner, PersonalConversationRead(claimed.conversation_id, claimed.turn_id)
                    )
            boundary = owner.read_snapshot() if readonly else owner.admitted_transaction()
            with boundary as entered:
                session, scope = (owner, entered) if readonly else entered[:2]
                writer_scope = None if readonly else scope
                if not readonly:
                    session.require_participants(scope)
                history = session.history.require_current(
                    (session.admitted_history if expected_history is None else expected_history),
                    scope=writer_scope,
                )
                remote = claimed.command_origin == "remote.channel"
                turns = session.turns
                profiles = (
                    SELECTED_FUNCTION_TOOL_PROFILES
                    if remote
                    else PERSONAL_SEQUENTIAL_SETTLEMENT_PROFILES
                )
                if claimed.execution_profile not in profiles or claimed.command_origin not in {
                    LOCAL_CLI_COMMAND_ORIGIN,
                    LOCAL_HTTP_COMMAND_ORIGIN,
                    "remote.channel",
                }:
                    raise AgentSessionUnavailable("Selected sequential settlement is unavailable.")
                principal = require_personal_scope(session)
                if (
                    private_session_for_turn(
                        session.conversations, claimed.conversation_id, principal, claimed.turn_id
                    )
                    is None
                ):
                    raise AgentSessionNotFound("agent session was not found.")
                if not remote:
                    turns = PersonalTurnAccess(
                        session.personal_turns,
                        principal,
                        (claimed.execution_profile,),
                        writer_scope,
                    )
                current = turns.get(claimed.turn_id)
                _require_claim_identity(current, claimed)
                if remote:
                    # Settlement keeps the accepted attempt's custody. Route
                    # revocation prevents new work, not late terminal evidence.
                    require_private_turn_in_session(session, current)
                with (
                    atomic_write_command(session.transactions, scope)
                    if not readonly
                    else nullcontext()
                ):
                    yield SequentialTurnSession(
                        session,
                        scope,
                        turns,
                        session.brane_commands,
                        history,
                        current,
                        principal,
                    )
                session.history.require_current(history, scope=writer_scope)
            committed = not readonly
        if committed:
            cleanup = getattr(session, "_fact_cleanup_receipt", None)
            if cleanup is None or cleanup.confirmed is not True:
                raise TransactionCommittedCleanupError("Sequential turn cleanup is unconfirmed.")
    except TransactionOutcomeUnknownError, TransactionCommittedCleanupError:
        raise
    except BaseException as exc:
        if committed:
            raise TransactionCommittedCleanupError(
                "Committed sequential turn cleanup is unconfirmed."
            ) from exc
        raise


def _require_claim_identity(current, claimed):
    if current is None:
        raise AgentSessionNotFound("agent session turn was not found.")
    # Revision/state may advance through cancellation or acknowledged settlement.
    # The source conversation, request and accepted authority never do.
    immutable = (
        "conversation_id",
        "submitted_message_id",
        "submitted_content_object_id",
        "selection",
        "command_origin",
        "accepted_event_id",
        "accepted_event_sequence",
        "claimed_generation_id",
        "attachments",
        "attachment_egress_confirmed",
        "execution_profile",
        "conversation_authority_agent_provider_id",
        "conversation_authority_agent_provider_plugin_id",
        "web_presenter_session_id",
    )
    if any(getattr(current, name) != getattr(claimed, name) for name in immutable):
        raise AgentSessionConflict("durable sequential turn identity is inconsistent.")
    if claimed.job_id is not None and (
        current.job_id,
        current.run_id,
        current.agent_run_invocation_id,
    ) != (claimed.job_id, claimed.run_id, claimed.agent_run_invocation_id):
        raise AgentSessionConflict("durable sequential Run identity is inconsistent.")


def publish_sequential_output_in_current_transaction(
    context,
    *,
    app_home,
    claimed,
    generation_id,
    invocation_id,
    job_id,
    run_id,
    move_id,
    output_blocks,
    artifact_drafts,
    artifact_authority,
    construction_provenance,
    actor_id,
    timestamp,
):
    """Cancellation, output graph and terminal event share one writer boundary."""
    turns, registry, scope, events = (
        context.turns,
        context.registry,
        context.scope,
        context.session.events,
    )
    # Admission already acquired this canonical turn under the same writer.
    # The caller verifies its read interval before entering publication; the
    # terminal command still compares the revision and validates its new facts.
    current = context.current
    if current is not None and current.state is AgentSessionTurnState.CANCELLATION_REQUESTED:
        _require_current_generation(
            current,
            claimed=claimed,
            generation_id=generation_id,
        )
        return _cancel_current_turn(
            registry=registry,
            scope=scope,
            events=events,
            turns=turns,
            current=current,
            timestamp=timestamp,
            agent_run_invocation_id=invocation_id,
            job_id=job_id,
            run_id=run_id,
            move_id=move_id,
            actor_id=actor_id,
        )
    _require_current_claim(current, claimed=claimed, generation_id=generation_id)
    ownership, principal_scope = artifact_authority() if artifact_drafts else (None, None)
    try:
        stored_output = prepare_text_blocks_content(
            tuple(block["text"] for block in output_blocks),
        )
    except MessageGraphWriteError as exc:
        raise AgentSessionUnavailable("sequential Agent Run output could not be stored.") from exc
    try:
        objects = LocalObjectStore(root=app_home / "objects")
        stored_artifacts = tuple(objects.put(draft.content) for draft in artifact_drafts)
    except (OSError, ObjectStoreIntegrityError) as exc:
        raise AgentSessionUnavailable(
            "sequential Agent Run artifact output could not be stored."
        ) from exc
    completion = partial(
        completion_event_fields,
        current=current,
        actor_id=actor_id,
        invocation_id=invocation_id,
        job_id=job_id,
        run_id=run_id,
        move_id=move_id,
    )
    if not artifact_drafts:
        selected = publish_completed_turn_message(
            turns=turns,
            registry=registry,
            content_store=context.session.structured_content,
            events=events,
            scope=scope,
            current=current,
            content=stored_output,
            fields_for_message=completion,
            timestamp=timestamp,
            reason="Core completed the durable sequential turn.",
            job_id=job_id,
            run_id=run_id,
            move_id=move_id,
            construction_provenance=construction_provenance,
        )
        if selected is not NotImplemented:
            return selected
    output, output_artifacts = record_completed_message_graph(
        registry=registry,
        scope=scope,
        conversation_id=claimed.conversation_id,
        turn_id=claimed.turn_id,
        content=stored_output,
        content_store=context.session.structured_content,
        job_id=job_id,
        run_id=run_id,
        move_id=move_id,
        actor_id=actor_id,
        drafts=artifact_drafts,
        stored_objects=stored_artifacts,
        ownership=ownership,
        principal_scope=principal_scope,
    )
    if construction_provenance is not None:
        from branespace.kernel.domain.tools.agent.authority.response_construction import (
            CONSTRUCTION_EVENT,
        )

        events.append_in_current_transaction(
            scope=scope,
            event_type=CONSTRUCTION_EVENT,
            actor_id=actor_id,
            source=AGENT_SESSION_TURN_EVENT_SOURCE,
            payload={
                **construction_provenance,
                "output_message_id": output.message_id,
            },
        )
    fields = completion(output.message_id, output.content_object_id, output_artifacts)
    write = getattr(type(turns), "append_transition", None)
    if write is not None and scope is not None:
        selected = write(
            turns,
            scope=scope,
            events=events,
            previous=current,
            fields=fields,
            timestamp=timestamp,
            reason="Core completed the durable sequential turn.",
        )
        if selected is not NotImplemented:
            return selected
    event = events.append_in_current_transaction(scope=scope, **fields)
    return turns.mark_terminal(
        scope=scope,
        turn_id=claimed.turn_id,
        expected_revision=current.revision,
        state=AgentSessionTurnState.COMPLETED,
        event_id=event.id,
        event_sequence=event.sequence,
        reason_code="completed",
        reason="Core completed the durable sequential turn.",
        timestamp=timestamp,
        agent_run_invocation_id=invocation_id,
        job_id=job_id,
        run_id=run_id,
        move_id=move_id,
        output_message_id=output.message_id,
        output_content_object_id=output.content_object_id,
    )
