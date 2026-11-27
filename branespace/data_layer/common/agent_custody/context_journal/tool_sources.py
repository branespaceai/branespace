"""Persist a settled tool-source set in one fixed Context writer."""

from hashlib import sha256

from branespace.data_layer.common.transactions.canonical_commands import (
    capture_command_implementations,
)
from branespace.data_layer.common.transactions.observations import detached, prompt_domain_command
from branespace.data_layer.common.transactions.phase import (
    StorageObservationPhase,
    _ClosedCommandPhase,
)
from branespace.kernel.domain.governance.identity import ResourceAuthorityError
from branespace.kernel.domain.model_context.persistence import (
    CONTEXT_EVENT_SOURCE,
    CONTEXT_TOOL_SOURCE_BRANE,
    CONTEXT_TOOL_SOURCE_RECORDED,
    CONVERSATION_TOOL_SOURCE,
    TOOL_SOURCE_CONTENT,
    TOOL_SOURCE_FACT,
    TOOL_SOURCE_SCHEMA,
)
from branespace.kernel.ports.models.context_journal import ContextToolSourcesCommand
from branespace.kernel.ports.substrate.transactions import TransactionScopeError

from .publication_graph import ContextGraph, classify_context_commit, preserved_context_domains


def apply_tool_sources(session, command, *, scope, dialect):
    """Adopt no mutation between the host's checks and this fixed command."""
    admitted = session.transactions._storage_phase
    if (
        type(admitted) is not StorageObservationPhase
        or admitted.session is not session
        or scope is None
        or admitted.scope is not scope
        or session.transactions._scope is not scope
    ):
        raise TransactionScopeError("Tool sources require their original admitted writer.")
    fixed = None
    try:
        if type(command) is not ContextToolSourcesCommand:
            raise ValueError("Tool sources require their exact command.")
        command.__post_init__()
        command = detached(command)
        command.__post_init__()
        admitted.require_unchanged(scope, admitted._initial)
        session.ownership.require_private_scope(command.principal)
        if (
            session.ownership.get_owned(
                command.conversation_id,
                command.principal,
                brane_type="core.conversation",
            )
            is None
        ):
            raise ResourceAuthorityError("Context resource is unavailable.")
        admitted.require_unchanged(scope, admitted._initial)
        fixed = _ClosedCommandPhase(session, scope, admitted.observation, dialect, parent=admitted)
        fixed._event_appenders = (session.events,)
        session.transactions._storage_phase = fixed
        domains = preserved_context_domains(
            session, dialect, _COMMAND_IMPLEMENTATIONS, content=True
        )
        with prompt_domain_command(
            session.transactions,
            preserved=domains,
            fragments=(session.structured_content,),
        ):
            result = _write(fixed, command, dialect=dialect)
        classify_context_commit(fixed, dialect, admitted._initial[1], domains)
        session._require_read_participants()
        witness = fixed.witness()
        fixed.close()
        session.transactions._storage_phase = admitted
        admitted.require_scope(scope)
        admitted._accepted = admitted, witness
        return result
    except BaseException:
        admitted.close()
        raise
    finally:
        if fixed is not None:
            fixed.close()
        session.transactions._storage_phase = admitted


def _write(phase, command, *, dialect):
    graph = ContextGraph(phase, principal=command.principal, actor_id=None, dialect=dialect)
    result = []
    for source in command.sources:
        source_id = graph.owned_brane(CONTEXT_TOOL_SOURCE_BRANE)
        content = phase.session.structured_content.publish(
            brane_id=source_id,
            schema_id=TOOL_SOURCE_SCHEMA,
            content=source.content,
            scope=phase.scope,
        )
        content_id = str(content.object_id)
        graph.links(
            (
                (
                    CONVERSATION_TOOL_SOURCE,
                    (
                        ("conversation", "brane", command.conversation_id),
                        ("source", "brane", source_id),
                    ),
                ),
                (
                    TOOL_SOURCE_CONTENT,
                    (("source", "brane", source_id), ("content", "object", content_id)),
                ),
            )
        )
        fact = graph.append(
            CONTEXT_TOOL_SOURCE_RECORDED,
            CONTEXT_EVENT_SOURCE,
            {
                "source_id": source_id,
                "source_revision": content_id,
                "run_id": command.run_id,
                "turn_id": command.turn_id,
                "conversation_id": command.conversation_id,
                "model_call_id": source.model_call_id,
                "entry_count": source.entry_count,
                "disclosure_move_id": command.disclosure_move_id,
                "disclosure_invocation_id": command.disclosure_invocation_id,
                "disclosure_started_event_id": command.disclosure_started_event_id,
                "portable_schema": TOOL_SOURCE_SCHEMA,
                "content_digest": sha256(source.content).hexdigest(),
            },
        )
        graph.link(TOOL_SOURCE_FACT, ("source", "brane", source_id), ("fact", "event", fact.id))
        result.append((source_id, content_id))
    # Keep canonical event order; project only the rows from those exact facts.
    graph.flush()
    return tuple(result)


_COMMAND_IMPLEMENTATIONS = capture_command_implementations(globals())
