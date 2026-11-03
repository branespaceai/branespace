"""Create one Context operation under a private, callback-free native writer."""

from dataclasses import asdict
from uuid import uuid4

from branespace.data_layer.transactions.event_commands import _enter
from branespace.data_layer.transactions.observations import detached
from branespace.data_layer.transactions.phase import _ClosedCommandPhase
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

from .graph import project_operation
from .progress import _native_witness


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
            raise TransactionOutcomeUnknownError("Committed Context begin cleanup is unconfirmed.") from error
        raise


def _execute(owner, command, *, dialect):
    session = _enter(owner, owner._session._expected_history)
    transactions = session.transactions
    try:
        with transactions.transaction() as scope:
            original = _native_witness(transactions, dialect)
            observation = owner._acquire_current()
            session.ownership.require_private_scope(command.principal)
            if session.ownership.get_owned(
                command.conversation_id, command.principal, brane_type="core.conversation",
            ) is None:
                raise ResourceAuthorityError("Context resource is unavailable.")
            session._require_read_participants()
            if _native_witness(transactions, dialect) != original:
                raise TransactionScopeError("Context begin acquisition changed its own writer.")
            phase = _ClosedCommandPhase(session, scope, observation, dialect)
            phase._event_appenders = (session.events,)
            transactions._storage_phase = phase
            try:
                operation_id = _write(phase, command, dialect=dialect)
                session._require_read_participants()
                witness = phase.witness()
                if owner._closed:
                    raise TransactionScopeError("Context begin owner closed before commit.")
                if phase._exit_owner is not None:
                    phase._exit_owner.seal(witness)
            finally:
                transactions._storage_phase = None
                phase.close()
        return operation_id
    except BaseException:
        if session._idle_proof is not None:
            session._idle_proof.fail()
        raise
    finally:
        owner._entered = False


def _write(phase, command, *, dialect):
    operation_id = str(uuid4())

    def append(kind, source, payload):
        return phase.session.events.append_in_current_transaction(
            scope=phase.scope, event_type=kind, actor_id=command.actor_id,
            source=source, payload=payload,
        )

    creation = append(BRANE_CREATED_EVENT_TYPE, BRANE_EVENT_SOURCE, {
        "brane_id": operation_id, "brane_type": CONTEXT_OPERATION_BRANE,
    })
    relations = []
    for kind, members in (
        (RESOURCE_OWNERSHIP_RELATION_TYPE, (
            ("resource", operation_id), ("owner", command.principal.principal_id),
            ("space", command.principal.private_space_id),
        )),
        (CONVERSATION_CONTEXT_OPERATION, (
            ("conversation", command.conversation_id), ("operation", operation_id),
        )),
    ):
        relation_id = str(uuid4())
        participants = tuple(
            RelationParticipant(role, "brane", identity, index)
            for index, (role, identity) in enumerate(members, 1)
        )
        event = append(RELATION_CREATED_EVENT_TYPE, RELATION_EVENT_SOURCE, {
            "relation_id": relation_id, "relation_type": kind, "weight": 1.0,
            "schema_version": 1, "participants": relation_participants_payload(participants),
        })
        relations.append((relation_id, kind, event, participants))
    # Preserve the original four-event order. The fixed projection below uses
    # only these freshly appended canonical facts and the validated parent.
    append(CONTEXT_OPERATION_STARTED, CONTEXT_EVENT_SOURCE, {
        "operation_id": operation_id, "conversation_id": command.conversation_id,
        "turn_id": command.turn_id, "parent_operation_id": command.turn_id or command.routing_attempt_id,
        "routing_attempt_id": command.routing_attempt_id, "model_target": asdict(command.model_target),
        "compaction_provider_id": command.compaction_provider_id,
        "profile_revision": command.profile_revision, "process_generation": command.process_generation,
        "compaction_revision": command.compaction_revision,
    })
    project_operation(phase, command, operation_id, creation, tuple(relations), dialect=dialect)
    return operation_id
