"""Fixed initial-sign-in facts, acquired without an application callback.

The native owner keeps its transport private. It releases validated immutable
facts only after snapshot cleanup. The caller must independently confirm the
source frontier and apply current runtime/policy/deadline checks before effects.
"""

from dataclasses import dataclass
from threading import get_ident

from branespace.data_layer.authorization_journal.ceremony.acquisition.current import load
from branespace.data_layer.authorization_journal.ceremony.projection import codec, schema
from branespace.data_layer.authorization_journal.ceremony.projection.ceremony_records import (
    AuthorizationCurrentFacts,
)
from branespace.data_layer.authorization_journal.ceremony.projection.graph import (
    CurrentCeremonyGraph,
)
from branespace.data_layer.authorization_journal.phase.source_observation import SourcePhaseReader
from branespace.data_layer.transactions.phase import DeferredStorageSession, fixed_read_boundary
from branespace.kernel.ports.external_authorizations.ceremonies import (
    AuthorizationCeremonyUnavailable,
)
from branespace.kernel.ports.substrate.transactions import TransactionScopeError
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._protocol.values import (
    identity,
)


@dataclass(frozen=True, slots=True)
class SourceReadResult:
    current: AuthorizationCurrentFacts
    facts: object


def read_current(owner, *, operation_id, plugin_ids, runtime_cursor, **selectors):
    identity(operation_id)
    if (
        type(owner) is not DeferredStorageSession or not owner._source_only
        or owner._refresh_only or owner._closed or owner._entered
        or owner._thread != get_ident()
    ):
        raise TransactionScopeError("Fixed sign-in read requires its private source owner.")
    session = owner._session
    if session.transactions._storage_phase is not None:
        raise TransactionScopeError("Fixed sign-in read requires a fresh snapshot.")
    owner._entered = owner._used = True
    proof = session._idle_proof
    try:
        session._require_read_participants()
        if owner._oauth_source_reader is None:
            owner._oauth_source_reader = session.oauth_source_reader()
        reader = owner._oauth_source_reader
        if type(reader) is not SourcePhaseReader:
            raise AuthorizationCeremonyUnavailable
        if proof is not None:
            proof.begin_snapshot()
        arguments = dict(
            operation_id=operation_id, plugin_ids=plugin_ids,
            runtime_cursor=runtime_cursor, **selectors,
        )
        if reader._components.dialect == "oracle":
            from branespace.data_layer.oracle.transactions.refresh_reads import read_source_current

            result = read_source_current(owner, **arguments)
        elif reader._components.dialect == "mysql":
            from branespace.data_layer.mysql.transactions.refresh_reads import read_source_current

            result = read_source_current(owner, **arguments)
        elif reader._components.dialect == "sqlserver":
            from branespace.data_layer.sqlserver.transactions.refresh_reads import (
                read_source_current,
            )

            result = read_source_current(owner, **arguments)
        else:
            with fixed_read_boundary(session, reader._components.dialect):
                result = _read_source_facts(session, reader, **arguments)
        session._require_read_participants()
        if owner._closed:
            raise TransactionScopeError("Fixed sign-in owner closed during its read.")
        if proof is not None:
            proof.settle_snapshot()
        return result
    except BaseException:
        if proof is not None:
            proof.fail()
        raise
    finally:
        owner._entered = False


def _read_source_facts(session, reader, *, operation_id, plugin_ids, runtime_cursor, **selectors):
    """Fixed acquisition; the exact native entry point owns snapshot cleanup."""
    _, facts = SourcePhaseReader.acquire(
        reader, session, plugin_ids=plugin_ids, runtime_cursor=runtime_cursor, **selectors
    )
    access = reader._components.access(session._connection)
    rows, events, graph = load(
        operation_id=operation_id, read=access.read, event=access.event,
        bind=access.bind, dialect=access.dialect,
    )
    if len(rows[schema.HEAD]) != 1:
        raise AuthorizationCeremonyUnavailable
    authorization_id = next(iter(rows[schema.HEAD]))
    state = codec.decode_state(rows, events, authorization_id=authorization_id)
    CurrentCeremonyGraph(
        None, read=access.read, bind=access.bind, dialect=access.dialect
    ).validate(state, facts=graph)
    return SourceReadResult(
        AuthorizationCurrentFacts.from_state(authorization_id, state), facts
    )
