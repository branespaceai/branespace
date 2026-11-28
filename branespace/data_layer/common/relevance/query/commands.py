"""Closed create/bind/consume writers own their exact receipt validation."""

from dataclasses import fields

from branespace.data_layer.common.transactions.admission import read_history_pin
from branespace.data_layer.common.transactions.canonical_commands.event_commands import _enter
from branespace.data_layer.common.transactions.fact_readers import (
    installed_fact_components,
)
from branespace.data_layer.common.transactions.observations import detached
from branespace.data_layer.common.transactions.phase import (
    _ClosedCommandPhase,
    closed_writer_phase,
    repository_write,
)
from branespace.kernel.domain.relevance.query_history import (
    QUERY_OPERATION_BRANE,
    QUERY_OPERATION_EVENT,
    QUERY_OPERATION_SOURCE,
    query_fact_payload,
    query_identity_matches,
    require_query_transition,
)
from branespace.kernel.domain.substrate.events import Event
from branespace.kernel.ports.relevance.query_commands import (
    QueryAuthorityBinding,
    QueryCommandIdentityUnavailable,
    QueryNonceConsumption,
    QueryOperationCreation,
)
from branespace.kernel.ports.relevance.relevance_queries import RelevanceQueryOperationConflict
from branespace.kernel.ports.substrate.transactions import (
    TransactionOutcomeUnknownError,
    TransactionScopeError,
)

from .command_facts import QueryCommandComponents

_COMMANDS = (QueryOperationCreation, QueryAuthorityBinding, QueryNonceConsumption)


def execute_relevance_query_command(provider, command, *, dialect):
    if type(command) not in _COMMANDS:
        raise ValueError("Query audit requires its exact command.")
    command.__post_init__()
    command = detached(command)
    command.__post_init__()
    history = read_history_pin(provider.expected_history, command.expected_history)
    attribute = {"mysql": "resources", "sqlserver": "connections"}.get(dialect, "connection_owner")
    selected = getattr(provider, attribute)
    common = (
        installed_fact_components(dialect)
        if selected is None
        else selected.fact_retention.components(dialect, lambda: installed_fact_components(dialect))
    )
    components = QueryCommandComponents(dialect, common=common)
    committed = False
    try:
        with closed_writer_phase(provider.phase_session(expected_history=history)) as owner:
            result = _execute(owner, command, components)
            committed = True
        cleanup = getattr(owner._session, "_fact_cleanup_receipt", None)
        if cleanup is None or cleanup.confirmed is not True:
            raise TransactionOutcomeUnknownError(
                "Query command physical completion is unconfirmed."
            )
        # Receipt facts were validated under the writer's mutation witness.
        # Only acknowledged commit and confirmed cleanup release them. Later
        # query dispatch/disclosure still admits its own current authority.
        return result
    except TransactionOutcomeUnknownError:
        raise
    except Exception as error:
        if committed:
            raise TransactionOutcomeUnknownError(
                "Query audit acknowledgement is uncertain."
            ) from error
        raise


def _execute(owner, command, components):
    session = _enter(owner, command.expected_history)
    phase = None
    try:
        if components.dialect == "sqlite":
            from branespace.data_layer.sqlite.transactions.snapshots import _admitted_writer

            boundary = _admitted_writer(session.transactions, defer_unstarted=False)
        else:
            boundary = session.transactions.transaction()
        with boundary as scope:
            original = session.transactions.phase_checkpoint(scope)
            observation, facts = components.read(session, command)
            _require_record(command, facts.record)
            command.__post_init__()
            session.transactions.require_phase_unchanged(scope, original)
            phase = _ClosedCommandPhase(session, scope, observation, components.dialect)
            session.transactions._storage_phase = phase
            try:
                with repository_write(session.events, scope):
                    result, event = _apply(session, command, facts)
                if result != facts.record and (
                    type(event) is not Event or event.sequence <= observation.cursor.sequence
                ):
                    raise RelevanceQueryOperationConflict(
                        "Query append did not advance its canonical prefix."
                    )
                original = phase.witness()
                _, receipt = components.read(
                    session,
                    command,
                    receipt=True,
                    expected_event=event,
                )
                if event not in receipt.events or receipt.record != result:
                    raise RelevanceQueryOperationConflict("Query audit receipt is unavailable.")
                if phase.witness() != original:
                    raise TransactionScopeError("Query receipt changed its original native writer.")
                session._require_read_participants()
                if owner._closed:
                    raise TransactionScopeError("Query command closed before commit.")
                witness = phase.witness()
                if phase._exit_owner is not None:
                    phase._exit_owner.seal(witness)
            finally:
                session.transactions._storage_phase = None
                phase.close()
        return result
    except BaseException:
        if session._idle_proof is not None:
            session._idle_proof.fail()
        raise
    finally:
        owner._entered = False


def _require_record(command, current):
    if type(command) is QueryOperationCreation:
        if current is not None:
            raise RelevanceQueryOperationConflict("Query creation already has canonical custody.")
        return
    if not query_identity_matches(command.record, current) or (
        command.record.authority_scope_digest is not None
        and command.record.authority_scope_digest != current.authority_scope_digest
    ):
        raise QueryCommandIdentityUnavailable("Query retained audit identity changed.")


def _apply(session, command, facts):
    store = session.relevance_queries
    record = command.record
    if type(command) is QueryOperationCreation:
        values = {
            field.name: getattr(record, field.name)
            for field in fields(record)
            if field.name
            not in {
                "authority_scope_digest",
                "state",
                "failure_code",
                "created_at",
                "updated_at",
                "nonce_consumed_at",
                "terminal_at",
                "availability_proven",
            }
        }
        method = type(store).create.__wrapped__
    else:
        values = dict(
            operation_id=record.operation_id,
            operation_nonce=record.operation_nonce,
            authority_scope_digest=command.authority_scope_digest,
        )
        method = type(store).bind_authority_scope.__wrapped__
        if type(command) is QueryNonceConsumption:
            method = type(store).consume_nonce.__wrapped__
            values["operation_kind"] = record.operation_kind
    # Only the existing fixed native reducer runs here. Generic repository
    # callers keep their journal validation and fragment savepoint unchanged.
    result = method(store, **values, now=command.now)
    if type(command) is QueryOperationCreation and result != record:
        raise RelevanceQueryOperationConflict("Query creation returned different coordinates.")
    if result == facts.record:
        return result, facts.head
    require_query_transition(facts.record, result)
    event = session.events.append(
        event_type=QUERY_OPERATION_EVENT,
        source=QUERY_OPERATION_SOURCE,
        actor_id=result.caller_plugin_id,
        payload=query_fact_payload(result, None if facts.head is None else facts.head.id),
    )
    if (
        type(event) is not Event
        or event.event_type != QUERY_OPERATION_EVENT
        or event.source != QUERY_OPERATION_SOURCE
        or event.actor_id != result.caller_plugin_id
        or event.payload
        != query_fact_payload(result, None if facts.head is None else facts.head.id)
    ):
        raise RelevanceQueryOperationConflict("Query command returned a different canonical event.")
    if facts.head is None:
        session.branes.create_brane(
            brane_id=result.operation_id, brane_type=QUERY_OPERATION_BRANE, source_event_id=event.id
        )
    return result, event
