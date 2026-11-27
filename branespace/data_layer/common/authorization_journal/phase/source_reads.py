"""Fixed initial-sign-in facts, acquired without an application callback.

The native owner keeps its transport private. It releases validated immutable
facts only after snapshot cleanup. Fixed host validators use that observation;
callback-bearing consumers independently confirm the source frontier. Every
effect boundary still applies current runtime, policy and deadline checks.
"""

from dataclasses import dataclass
from threading import get_ident

from branespace.data_layer.common.authorization_journal.ceremony.acquisition import (
    current as ceremony,
)
from branespace.data_layer.common.authorization_journal.ceremony.projection import codec, schema
from branespace.data_layer.common.authorization_journal.ceremony.projection.ceremony_records import (
    AuthorizationCurrentFacts,
)
from branespace.data_layer.common.authorization_journal.ceremony.projection.graph import (
    CurrentCeremonyGraph,
)
from branespace.data_layer.common.authorization_journal.phase import queries
from branespace.data_layer.common.authorization_journal.phase.source_observation import (
    SourcePhaseReader,
)
from branespace.data_layer.common.transactions.phase import (
    DeferredStorageSession,
    fixed_read_boundary,
)
from branespace.kernel.domain.substrate.connections import connection_binding_digest
from branespace.kernel.ports.external_authorizations.ceremonies import (
    AuthorizationCeremonyConflict,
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

    def require_live(self, operation, approval):
        """Use the journal's deadline rule over this exact acquired source.

        This is pure validation after native cleanup. The host separately
        validates its reviewed parent expectations and runtime/current policy.
        """
        from branespace.data_layer.common.authorization_journal.ceremony.commands.ceremonies import (
            AuthorizationCeremonyJournal,
        )

        self.facts.require_issued()
        value, inputs = operation.record.payload, self.facts.inputs
        if (
            operation not in self.current.operations
            or approval not in self.current.approvals
            or self.current.disconnect_requested
            or inputs.connection.connection_id != value["connection_id"]
            or inputs.connection_revision != value["expected_connection_revision"]
            or connection_binding_digest(inputs.connection) != value["connection_binding_digest"]
        ):
            raise AuthorizationCeremonyConflict
        AuthorizationCeremonyJournal._unexpired(operation.record, approval)


def read_current(owner, *, operation_id, plugin_ids, runtime_cursor, **selectors):
    identity(operation_id)
    if (
        type(owner) is not DeferredStorageSession
        or not owner._source_only
        or owner._refresh_only
        or owner._closed
        or owner._entered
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
            operation_id=operation_id,
            plugin_ids=plugin_ids,
            runtime_cursor=runtime_cursor,
            **selectors,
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
    access = reader._components.access(session._connection)
    if access.dialect in ("mysql", "oracle", "sqlserver"):
        # MySQL/SQL Server stage the finite ceremony graph to avoid repeatedly
        # expanding its dependency tree in the native planner. Oracle
        # keeps its separate bounded statement: the combined plan costs fewer
        # submissions but substantially more time in the complete sign-in.
        _, facts = SourcePhaseReader.acquire(
            reader, session, plugin_ids=plugin_ids, runtime_cursor=runtime_cursor, **selectors
        )
        rows, events, graph = ceremony.load(
            operation_id=operation_id,
            read=access.read,
            event=access.event,
            bind=access.bind,
            dialect=access.dialect,
        )
    else:
        roots = reader._roots(session, plugin_ids, runtime_cursor, selectors)
        part = ceremony.current_query_parts(
            operation_id=operation_id,
            bind=access.bind,
            dialect=access.dialect,
        )
        records = reader._records(
            session._connection,
            roots,
            plugin_ids,
            runtime_cursor,
            extra_parts=(part,),
        )
        grouped = queries.split_records(records)
        _, facts = reader._decode(
            session._connection,
            tuple(row for name, values in grouped.items() if name != "ceremony" for row in values),
            roots,
            plugin_ids,
            runtime_cursor,
        )
        rows, events, graph = ceremony.decode_current_records(
            grouped["ceremony"],
            event=access.event,
            parameters=part[4],
        )
    if len(rows[schema.HEAD]) != 1:
        raise AuthorizationCeremonyUnavailable
    authorization_id = next(iter(rows[schema.HEAD]))
    state = codec.decode_state(rows, events, authorization_id=authorization_id)
    CurrentCeremonyGraph(None, read=access.read, bind=access.bind, dialect=access.dialect).validate(
        state, facts=graph
    )
    return SourceReadResult(AuthorizationCurrentFacts.from_state(authorization_id, state), facts)
