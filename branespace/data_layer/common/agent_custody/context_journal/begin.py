"""Create one Context operation under a private, callback-free native writer."""

from dataclasses import asdict
from uuid import uuid4

from branespace.data_layer.common.transactions.canonical_commands import (
    capture_command_implementations,
)
from branespace.data_layer.common.transactions.observations import detached, prompt_domain_command
from branespace.data_layer.common.transactions.phase import (
    StorageObservationPhase,
    _ClosedCommandPhase,
)
from branespace.kernel.domain.governance.identity import (
    RESOURCE_OWNERSHIP_RELATION_TYPE,
    ResourceAuthorityError,
)
from branespace.kernel.domain.model_context.persistence import (
    CONTEXT_EVENT_SOURCE,
    CONTEXT_OPERATION_BRANE,
    CONTEXT_OPERATION_STARTED,
    CONVERSATION_CONTEXT_OPERATION,
)
from branespace.kernel.domain.substrate.branes import (
    BRANE_CREATED_EVENT_TYPE,
    BRANE_EVENT_SOURCE,
    RELATION_CREATED_EVENT_TYPE,
    RELATION_EVENT_SOURCE,
    RelationParticipant,
    relation_participants_payload,
)
from branespace.kernel.ports.models.context_journal import ContextBeginCommand
from branespace.kernel.ports.substrate.transactions import (
    TransactionOutcomeUnknownError,
    TransactionScopeError,
)

from . import event_sets
from .event_sets import append_context_events
from .graph import project_operation
from .publication_graph import classify_context_commit, preserved_context_domains


def begin_context_operation(provider, command, *, dialect, expected_history=None):
    if type(command) is not ContextBeginCommand:
        raise ValueError("Context begin requires its exact command.")
    command.__post_init__()
    command = detached(command)
    command.__post_init__()
    committed = False
    try:
        with provider.phase_session(expected_history=expected_history) as owner:
            result = _execute(owner, command, dialect=dialect)
            committed = True
        cleanup = getattr(owner._session, "_fact_cleanup_receipt", None)
        if cleanup is not None and cleanup.confirmed is not True:
            raise TransactionOutcomeUnknownError("Context begin cleanup is unconfirmed.")
        return result
    except TransactionOutcomeUnknownError:
        raise
    except BaseException as error:
        if committed:
            raise TransactionOutcomeUnknownError(
                "Committed Context begin cleanup is unconfirmed."
            ) from error
        raise


def _execute(owner, command, *, dialect):
    with owner.admitted_transaction() as (session, scope, _):
        return apply_context_begin(session, command, scope=scope, dialect=dialect)


def apply_context_begin(session, command, *, scope, dialect):
    """Append the fixed start graph after host policy in the same writer."""
    admitted = session.transactions._storage_phase
    if (
        type(admitted) is not StorageObservationPhase
        or admitted.session is not session
        or scope is None
        or admitted.scope is not scope
        or session.transactions._scope is not scope
    ):
        raise TransactionScopeError("Context begin requires its original admitted writer.")
    fixed = None
    try:
        if type(command) is not ContextBeginCommand:
            raise ValueError("Context begin requires its exact command.")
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
        domains = preserved_context_domains(session, dialect, _COMMAND_IMPLEMENTATIONS)
        with prompt_domain_command(session.transactions, preserved=domains):
            result = _write(fixed, command, dialect=dialect)
        classify_context_commit(fixed, dialect, admitted._initial[1], domains)
        session._require_read_participants()
        witness = fixed.witness()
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
    operation_id = str(uuid4())

    facts = [
        (
            BRANE_CREATED_EVENT_TYPE,
            BRANE_EVENT_SOURCE,
            {
                "brane_id": operation_id,
                "brane_type": CONTEXT_OPERATION_BRANE,
            },
        )
    ]
    relations = []
    for kind, members in (
        (
            RESOURCE_OWNERSHIP_RELATION_TYPE,
            (
                ("resource", operation_id),
                ("owner", command.principal.principal_id),
                ("space", command.principal.private_space_id),
            ),
        ),
        (
            CONVERSATION_CONTEXT_OPERATION,
            (
                ("conversation", command.conversation_id),
                ("operation", operation_id),
            ),
        ),
    ):
        relation_id = str(uuid4())
        participants = tuple(
            RelationParticipant(role, "brane", identity, index)
            for index, (role, identity) in enumerate(members, 1)
        )
        facts.append(
            (
                RELATION_CREATED_EVENT_TYPE,
                RELATION_EVENT_SOURCE,
                {
                    "relation_id": relation_id,
                    "relation_type": kind,
                    "weight": 1.0,
                    "schema_version": 1,
                    "participants": relation_participants_payload(participants),
                },
            )
        )
        relations.append((relation_id, kind, participants))
    # Preserve the original four-event order. The fixed projection below uses
    # only these freshly appended canonical facts and the validated parent.
    facts.append(
        (
            CONTEXT_OPERATION_STARTED,
            CONTEXT_EVENT_SOURCE,
            {
                "operation_id": operation_id,
                "conversation_id": command.conversation_id,
                "turn_id": command.turn_id,
                "parent_operation_id": command.turn_id or command.routing_attempt_id,
                "routing_attempt_id": command.routing_attempt_id,
                "model_target": asdict(command.model_target),
                "compaction_provider_id": command.compaction_provider_id,
                "profile_revision": command.profile_revision,
                "process_generation": command.process_generation,
                "compaction_revision": command.compaction_revision,
            },
        )
    )
    if preserved_context_domains(phase.session, dialect, _COMMAND_IMPLEMENTATIONS):
        from branespace.data_layer.common.agent_custody.graph_sets.command import write_graph
        from branespace.data_layer.common.agent_custody.graph_sets.write import (
            RelationProjectionWriter,
        )
        from branespace.kernel.domain.substrate.branes import RelationDraft

        writer = RelationProjectionWriter(
            phase.session._connection, phase.session.transactions, dialect
        )
        fields = tuple(
            dict(event_type=kind, source=source, actor_id=command.actor_id, payload=payload)
            for kind, source, payload in facts
        )
        result = write_graph(
            writer,
            phase.session.events,
            fields,
            allowed=event_sets._ALLOWED,
            confirm_writer=True,
            nodes=((operation_id, CONTEXT_OPERATION_BRANE, 0),),
            links=tuple(
                (key, RelationDraft(kind, participants), i)
                for i, (key, kind, participants) in enumerate(relations, 1)
            ),
            owners=(
                (
                    operation_id,
                    command.principal.principal_id,
                    command.principal.private_space_id,
                    relations[0][0],
                    1,
                ),
            ),
        )
        if result is not NotImplemented:
            return operation_id
    creation, ownership, link, _started = append_context_events(
        phase, dialect, command.actor_id, facts
    )
    projected = tuple(
        (identity, kind, event, participants)
        for (identity, kind, participants), event in zip(relations, (ownership, link), strict=True)
    )
    project_operation(phase, command, operation_id, creation, projected, dialect=dialect)
    return operation_id


_COMMAND_IMPLEMENTATIONS = capture_command_implementations(globals())
