"""Pure history reuse under an exact admitted writer; never memoize authority.

Adapters prove that the writer is still pristine. Every DML, repair, custom
reader or failed proof ends reuse; post-write results are never retained.
"""

from contextlib import contextmanager

from branespace.data_layer.authorization_journal.ceremony.projection.access import (
    ordinary_projection,
)
from branespace.kernel.ports.external_authorizations.ceremonies import AuthorizationCeremonyConflict


def ordinary_reader(
    journal,
    *,
    store_type,
    connection_type,
    transaction_type,
    event_type,
    graph_type,
    dialect,
    event,
    _history=False,
):
    return (
        type(journal) is store_type
        and set(vars(journal))
        == {
            "_db",
            "_transactions",
            "_read_scope",
            "_parents",
            "_decision",
            "_start",
            "_events",
            "_graph",
            "_projection",
        }
        and type(journal._db)
        in (connection_type if type(connection_type) is tuple else (connection_type,))
        and type(journal._transactions) is transaction_type
        and journal._transactions._connection is journal._db
        and type(journal._events) is event_type
        and vars(journal._events)
        == {"_connection": journal._db, "_transactions": journal._transactions}
        and type(journal._graph) is graph_type
        and journal._graph._db is journal._db
        and journal._graph._transactions is journal._transactions
        and journal._graph.for_replay() is not journal._graph
        and ordinary_projection(journal, dialect=dialect, event=event, _history=_history)
    )


class TransactionCeremonyReads:
    @contextmanager
    def coherent_reads(self, scope):
        """Reuse one pure replay only while this admitted writer has made no DML."""
        self._transactions.require_active_for_connection(scope, connection=self._db)
        if self._read_scope is not None:
            raise AuthorizationCeremonyConflict
        self._read_scope = scope
        try:
            yield
        finally:
            self._read_scope = None
            self._transactions.observations.clear()

    def _read_snapshot(self, authorization_id):
        return self._read(authorization_id)[0]

    def _read(self, authorization_id, *, repair=False):
        try:
            if self._read_scope is not None:
                self._transactions.require_active_for_connection(
                    self._read_scope, connection=self._db
                )
            if not repair and self._ordinary_reader():
                def replay():
                    from branespace.data_layer.agent_custody.graph_sets.observations import (
                        fixed_graph_reads,
                    )

                    phase = self._transactions._storage_phase
                    if phase is None:
                        return self._replay(authorization_id)
                    with fixed_graph_reads(phase.session):
                        return self._replay(authorization_id)
                return self._transactions.observations.read(
                    (type(self), authorization_id), replay
                )
            self._transactions.observations.invalidate()
            return self._replay(authorization_id, repair=repair)
        except BaseException:
            self._transactions.observations.invalidate()
            raise
