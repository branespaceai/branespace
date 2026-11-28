"""One callback-free progress writer, with canonical ownership and native cleanup."""

from contextlib import ExitStack
from dataclasses import asdict, replace

from branespace.data_layer.common.transactions.canonical_commands import (
    capture_command_implementations,
)
from branespace.data_layer.common.transactions.canonical_commands.event_commands import _enter
from branespace.data_layer.common.transactions.connections import writer_connection_wait_expired
from branespace.data_layer.common.transactions.fact_retention import (
    initial_event_admission,
    remember_event_prefix,
)
from branespace.data_layer.common.transactions.observations import detached, prompt_domain_command
from branespace.data_layer.common.transactions.phase import _ClosedCommandPhase
from branespace.kernel.domain.governance.identity import ResourceAuthorityError
from branespace.kernel.domain.model_context.persistence import (
    CONTEXT_EVENT_SOURCE,
    CONTEXT_OPERATION_BRANE,
    CONTEXT_OPERATION_STATUS,
    CONVERSATION_CONTEXT_OPERATION,
    context_operation_status,
    context_progress_needs_append,
)
from branespace.kernel.domain.substrate.branes import RelationParticipant, RelationTargetType
from branespace.kernel.ports.models.context_journal import (
    ContextProgressAdmissionBusy,
    ContextProgressCommand,
)
from branespace.kernel.ports.substrate.transactions import (
    TransactionAdmissionBusy,
    TransactionOutcomeUnknownError,
    TransactionScopeError,
)
from branespace.kernel.services.branes.identity_facts import require_relation_fact

from .progress_reads import read_progress_events
from .publication_graph import classify_context_commit, preserved_context_domains

_READ_PROGRESS_EVENTS = read_progress_events


def record_context_progress(provider, command, *, dialect, pool, expected_history=None):
    if type(command) is not ContextProgressCommand:
        raise ValueError("Context progress requires its exact command.")
    command.__post_init__()
    command = detached(command)
    command.__post_init__()
    committed = False
    try:
        with ExitStack() as stack:
            owner = _open_progress_phase(stack, provider, expected_history, pool)
            result = _execute(owner, command, dialect=dialect)
            committed = True
        cleanup = getattr(owner._session, "_fact_cleanup_receipt", None)
        if cleanup is not None and cleanup.confirmed is not True:
            raise TransactionOutcomeUnknownError("Context progress cleanup is unconfirmed.")
        return result
    except TransactionOutcomeUnknownError:
        raise
    except BaseException as error:
        if committed:
            raise TransactionOutcomeUnknownError(
                "Committed Context progress cleanup is unconfirmed."
            ) from error
        raise


def _open_progress_phase(stack, provider, expected_history, pool):
    # Only the physical owner's expired FIFO ticket is safe to requeue. Keep
    # statement execution, acknowledgement and cleanup outside this catch.
    for attempt in range(2):
        try:
            return stack.enter_context(provider.phase_session(expected_history=expected_history))
        except TransactionAdmissionBusy as error:
            if not writer_connection_wait_expired(error, pool):
                raise
            if attempt == 1:
                raise ContextProgressAdmissionBusy(
                    "Storage was busy before recording context progress."
                ) from error


def _native_witness(transactions, dialect):
    value = (
        transactions.mutation_witness() if dialect == "sqlite" else transactions._callback_witness()
    )
    if value is None:
        raise TransactionScopeError("Context progress has no native writer witness.")
    return value


def _execute(owner, command, *, dialect):
    session = _enter(owner, owner._session._expected_history)
    transactions, phase = session.transactions, None
    try:
        with transactions.transaction() as scope:
            original = _native_witness(transactions, dialect)
            # The selected factory's native acquisition validates its original
            # store, revision and history pins inside this serialized writer.
            # Read repositories retain their ordinary behavior; the fixed
            # command phase owns only the subsequent event append.
            with initial_event_admission(transactions):
                selected = NotImplemented
                if read_progress_events is _READ_PROGRESS_EVENTS:
                    selected = read_progress_events(
                        session,
                        command.principal,
                        command.conversation_id,
                        command.progress.operation_id,
                        None,
                        dialect=dialect,
                        implementations=_COMMAND_IMPLEMENTATIONS,
                        entry=owner,
                    )
                if selected is NotImplemented:
                    observation = owner._acquire_current()
                else:
                    observation, events = selected
                remember_event_prefix(transactions, observation)
            if selected is NotImplemented:
                events = read_progress_events(
                    session,
                    command.principal,
                    command.conversation_id,
                    command.progress.operation_id,
                    observation,
                    dialect=dialect,
                    implementations=_COMMAND_IMPLEMENTATIONS,
                )
            if events is NotImplemented:
                _require_operation(session, command)
                events = session.events.list_events_by_type(
                    event_types=(CONTEXT_OPERATION_STATUS,),
                    operation_id=command.progress.operation_id,
                )
            previous = context_operation_status(events, command.progress.operation_id)
            append = context_progress_needs_append(previous, command.progress)
            session._require_read_participants()
            if _native_witness(transactions, dialect) != original:
                raise TransactionScopeError("Context progress acquisition changed its own writer.")
            phase = _ClosedCommandPhase(session, scope, observation, dialect)
            phase._event_appenders = (session.events,)
            transactions._storage_phase = phase
            try:
                if append:
                    payload = {
                        key: value
                        for key, value in asdict(command.progress).items()
                        if value is not None and key != "revision"
                    }
                    domains = preserved_context_domains(session, dialect, _COMMAND_IMPLEMENTATIONS)
                    with prompt_domain_command(transactions, preserved=domains):
                        event = session.events.append_in_current_transaction(
                            scope=scope,
                            event_type=CONTEXT_OPERATION_STATUS,
                            actor_id=command.actor_id,
                            source=CONTEXT_EVENT_SOURCE,
                            payload=payload,
                        )
                    result = replace(command.progress, revision=event.sequence)
                else:
                    result = previous
                if append:
                    classify_context_commit(phase, dialect, original, domains)
                session._require_read_participants()
                witness = phase.witness()
                if owner._closed:
                    raise TransactionScopeError("Context progress owner closed before commit.")
                if phase._exit_owner is not None:
                    phase._exit_owner.seal(witness)
            finally:
                transactions._storage_phase = None
                phase.close()
        return result
    except BaseException:
        if session._idle_proof is not None:
            session._idle_proof.fail()
        raise
    finally:
        owner._entered = False


def _require_operation(session, command, *, operation_id=None):
    operation_id = command.progress.operation_id if operation_id is None else operation_id
    session.ownership.require_private_scope(command.principal)
    for resource_id, kind in (
        (command.conversation_id, "core.conversation"),
        (operation_id, CONTEXT_OPERATION_BRANE),
    ):
        if session.ownership.get_owned(resource_id, command.principal, brane_type=kind) is None:
            raise ResourceAuthorityError("Context resource is unavailable.")
    _require_operation_link(session, command.conversation_id, operation_id)


def _require_operation_link(session, conversation_id, operation_id):
    entries = session.relations.read_adjacency_window(
        anchor_target_type="brane",
        anchor_target_id=operation_id,
        relation_type=CONVERSATION_CONTEXT_OPERATION,
        limit=2,
    )
    relation_ids = {entry.relation_id for entry in entries}
    if len(relation_ids) != 1:
        raise ResourceAuthorityError("Context operation is unavailable.")
    relation_id = next(iter(relation_ids))
    relation = session.relations.get_relations((relation_id,)).get(relation_id)
    if relation is not None and relation.id != relation_id:
        raise ResourceAuthorityError("Context operation is unavailable.")
    require_relation_fact(
        relation,
        None if relation is None else session.events.get_event(relation.source_event_id),
        relation_type=CONVERSATION_CONTEXT_OPERATION,
        participants=(
            RelationParticipant("conversation", RelationTargetType.BRANE, conversation_id, 1),
            RelationParticipant("operation", RelationTargetType.BRANE, operation_id, 2),
        ),
    )


_COMMAND_IMPLEMENTATIONS = capture_command_implementations(globals())
