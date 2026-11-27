"""Native authorization history, exact consent and metadata effect participants."""

from contextlib import closing, contextmanager

from psycopg import Connection

from branespace.data_layer.common.authorization_journal.ceremony.acquisition.connection_lookup import (
    authorization_coordinate,
    reservation_sql,
)
from branespace.data_layer.common.authorization_journal.ceremony.commands.ceremonies import (
    AuthorizationCeremonyJournal,
)
from branespace.data_layer.common.authorization_journal.ceremony.commands.current import (
    operation_reservation,
)
from branespace.data_layer.common.authorization_journal.ceremony.history.ceremony_fold import (
    NativeReplayFold,
)
from branespace.data_layer.common.authorization_journal.ceremony.history.ceremony_reads import (
    TransactionCeremonyReads,
    ordinary_reader,
)
from branespace.data_layer.common.authorization_journal.ceremony.history.ceremony_replay import (
    replay_ceremony,
)
from branespace.data_layer.common.authorization_journal.ceremony.history.dependencies import (
    require_single_identity,
)
from branespace.data_layer.common.authorization_journal.ceremony.projection.access import (
    current_projection,
)
from branespace.data_layer.common.authorization_journal.resource.resource_custody import (
    OAuthResourceUseUnavailable,
    require_valid_recipient_history,
)
from branespace.data_layer.common.transactions.connections.leased_handles import LeaseConnection
from branespace.data_layer.postgresql.governance.composition.reads import authority_snapshot
from branespace.data_layer.postgresql.governance.connections.store import PostgreSQLConnectionStore
from branespace.data_layer.postgresql.governance.permissions.scoped import (
    PostgreSQLScopedPermissionGrantStore,
)
from branespace.data_layer.postgresql.substrate.events import PostgreSQLEventStore, _event
from branespace.data_layer.postgresql.transactions.unit_of_work import PostgreSQLUnitOfWork
from branespace.kernel.domain.substrate.connections import validate_connection_id
from branespace.kernel.ports.external_authorizations.ceremonies import (
    AuthorizationCeremonyConflict,
    AuthorizationCeremonyUnavailable,
)
from branespace.kernel.ports.substrate.transactions import TransactionRollbackOutcomeUnknownError
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._journals.effect_events import (
    EFFECT_RESERVED_EVENT,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._operation_records.events import (
    OPERATION_RESERVED_EVENT,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._protocol.values import (
    digest,
)

from .authorization_graph import PostgreSQLAuthorizationCeremonyGraph, prefetch_graph
from .authorization_queries import require_refresh_grant
from .authorization_resources import (
    require_recipient_current,
    require_resources_idle,
    resource_uses,
)


class PostgreSQLAuthorizationCeremonyStore(TransactionCeremonyReads, AuthorizationCeremonyJournal):
    def __init__(
        self,
        connection,
        *,
        transactions,
        require_parents_current,
        require_presenter_decision,
        require_coordinator_start,
    ):
        if (
            type(transactions) is not PostgreSQLUnitOfWork
            or transactions._connection is not connection
        ):
            raise AuthorizationCeremonyUnavailable
        self._db, self._transactions = connection, transactions
        self._read_scope = None
        self._parents = require_parents_current
        self._decision, self._start = require_presenter_decision, require_coordinator_start
        if not all(callable(p) for p in (self._parents, self._decision, self._start)):
            raise AuthorizationCeremonyUnavailable
        self._events = PostgreSQLEventStore(connection, transactions)
        self._graph = PostgreSQLAuthorizationCeremonyGraph(connection, transactions)
        self._projection = current_projection(self, dialect="postgresql", event=_event)

    def authorization_id_for_connection(self, connection_id, authorization_profile_id):
        validate_connection_id(connection_id)
        with self._snapshot():
            return self._lookup_authorization_id(connection_id, authorization_profile_id)

    def get_for_binding_digest(self, binding_digest, *, _resource_source=False):
        """Read only an exact current binding; superseded generations are absent."""
        digest(binding_digest)
        if _resource_source:
            return self._projection.current(binding_digest=binding_digest, resource_source=True)
        return self._projection.current(binding_digest=binding_digest)

    _original_binding_reader = get_for_binding_digest

    def _lookup_authorization_id(self, connection_id, authorization_profile_id):
        query = reservation_sql("postgresql", "%s", "%s", "%s")
        parameters = (OPERATION_RESERVED_EVENT, connection_id, connection_id)
        with closing(self._db.execute(query, parameters)) as rows:
            return authorization_coordinate(rows, authorization_profile_id, _event)

    def find_pending_callback(self, state_digest):
        """State hash locates an attempt only; the caller still must prove issuer and state."""
        digest(state_digest)
        with self._snapshot():
            rows = self._db.execute(
                "SELECT DISTINCT (payload_json::jsonb->>'authorization_id') COLLATE \"C\" AS authorization_id "
                "FROM events WHERE event_type = %s "
                "AND (payload_json::jsonb#>>'{pending_record,state_digest}') COLLATE \"C\" = %s LIMIT 2",
                (EFFECT_RESERVED_EVENT, state_digest),
            ).fetchall()
            if len(rows) != 1:
                raise AuthorizationCeremonyUnavailable
            current = self._read(rows[0]["authorization_id"])[0]
            candidates = tuple(
                e
                for e in current.effects
                if e.pending is not None
                and e.pending.payload["state_digest"] == state_digest
                and e.record.kind == "browser_launch"
            )
            if len(candidates) != 1 or current.lease.unresolved:
                raise AuthorizationCeremonyUnavailable
            pending = candidates[0].pending
            op = next(
                o
                for o in current.operations
                if o.record.payload["operation_id"] == pending.payload["operation_id"]
            )
            if (
                op.state.stage != "pending_callback"
                or current.lease.operation_id != pending.payload["operation_id"]
            ):
                raise AuthorizationCeremonyUnavailable
            return current, pending

    def _require_single_identity(self, operation):
        value = operation.payload
        rows = self._db.execute(
            "SELECT * FROM events WHERE event_type = %s AND "
            "((payload_json::jsonb->>'connection_id') COLLATE \"C\" = %s OR "
            "(payload_json::jsonb#>>'{operation_record,connection_id}') COLLATE \"C\" = %s)",
            (OPERATION_RESERVED_EVENT, value["connection_id"], value["connection_id"]),
        )
        require_single_identity(operation, rows, _event)

    def _reservation(self, operation_id):
        rows = self._db.execute(
            "SELECT * FROM events WHERE oauth_ceremony_subject_id=%s ORDER BY sequence LIMIT 1",
            (operation_id,),
        ).fetchall()
        return operation_reservation(None if not rows else _event(rows[0]), operation_id)

    def _facts(self, authorization_id):
        rows = self._db.execute(
            "SELECT * FROM events WHERE (payload_json::jsonb->>'authorization_id') COLLATE \"C\" = %s "
            "OR (payload_json::jsonb#>>'{operation_record,authorization_id}') COLLATE \"C\" = %s ORDER BY sequence",
            (authorization_id, authorization_id),
        )
        return tuple(_event(row) for row in rows)

    def _ordinary_reader(self, *, _history=False):
        return ordinary_reader(
            self,
            store_type=PostgreSQLAuthorizationCeremonyStore,
            connection_type=(Connection, LeaseConnection),
            transaction_type=PostgreSQLUnitOfWork,
            event_type=PostgreSQLEventStore,
            graph_type=PostgreSQLAuthorizationCeremonyGraph,
            dialect="postgresql",
            event=_event,
            _history=_history,
        )

    def _history_dependencies(self, facts):
        if not self._ordinary_reader(_history=True):
            return self
        from branespace.data_layer.common.authorization_journal.ceremony.history.dependencies import (
            HistoryDependencies,
        )
        from branespace.data_layer.common.authorization_journal.ceremony.projection.access import (
            ProjectionAccess,
        )

        from .authorization_queries import decode_json

        access = ProjectionAccess(self._db, "postgresql", _event)
        return HistoryDependencies(
            self,
            facts,
            read=access.read,
            event=_event,
            bind=access.bind,
            dialect="postgresql",
            decode=decode_json,
        )

    def _audit_state(self, authorization_id, *, repair=False):
        from branespace.data_layer.common.authorization_journal.ceremony.history.ceremony_replay import (
            read_ceremony_state,
        )

        return read_ceremony_state(self, authorization_id, repair=repair, prefetch=prefetch_graph)

    def _replay(self, authorization_id, *, repair=False):
        return replay_ceremony(
            self,
            authorization_id,
            repair=repair,
            prefetch=prefetch_graph,
            fold_factory=None if repair else NativeReplayFold,
        )

    @contextmanager
    def _snapshot(self):
        with self._boundary(), authority_snapshot(self._db, self._transactions):
            yield

    @contextmanager
    def _mutation(self, scope):
        from branespace.data_layer.common.authorization_journal.phase.closed import (
            owns_whole_command,
        )

        self._transactions.require_active_for_connection(scope, connection=self._db)
        if owns_whole_command(self, scope):
            with self._boundary(), self._projection.mutation(scope):
                yield
            return
        with self._boundary():
            self._db.execute("SAVEPOINT authorization_ceremony_mutation")
            try:
                with self._projection.mutation(scope):
                    yield
                self._db.execute("RELEASE SAVEPOINT authorization_ceremony_mutation")
            except BaseException:
                try:
                    self._db.execute("ROLLBACK TO SAVEPOINT authorization_ceremony_mutation")
                    self._db.execute("RELEASE SAVEPOINT authorization_ceremony_mutation")
                except BaseException:
                    from branespace.data_layer.postgresql.transactions.unit_of_work import (
                        discard_after_unconfirmed_rollback,
                    )

                    discard_after_unconfirmed_rollback(self._db, transactions=self._transactions)
                    raise TransactionRollbackOutcomeUnknownError(
                        "authorization_ceremony_rollback_unknown"
                    ) from None
                raise

    def _connection_store(self):
        return PostgreSQLConnectionStore(self._db, self._transactions)

    def _scoped_grants(self):
        return PostgreSQLScopedPermissionGrantStore(self._db, self._transactions)

    def observe_current_facts(self, facts):
        return self._projection.observed_facts(facts)

    def _current_connection(self, connection_id):
        observed = self._projection.observed_connection(connection_id)
        if observed is not None:
            return observed
        return self._connection_store().get_active_with_event_revision(connection_id)

    def _require_refresh_grant(self, **kwargs):
        observed = self._projection.observed_refresh_grant(**kwargs)
        if observed is not None:
            return observed
        return require_refresh_grant(self._db, self._transactions, **kwargs)

    def require_recipient_current(self, binding_digest):
        if self._projection.observed_recipient_current(binding_digest):
            return
        with self._snapshot():
            require_recipient_current(self._db, self._transactions, binding_digest)
            require_valid_recipient_history(
                resource_uses(self._db, self._transactions, binding_digest)
            )

    def _effect_reservation_ids(self, effect_id):
        rows = self._db.execute(
            "SELECT id FROM events WHERE event_type = %s "
            "AND (payload_json::jsonb->>'effect_id') COLLATE \"C\" = %s LIMIT 2",
            (EFFECT_RESERVED_EVENT, effect_id),
        ).fetchall()
        return tuple(row["id"] for row in rows)

    def _require_resources_idle(self, binding_digest, *, replacement=False):
        try:
            if self._projection.observed_resources_idle(binding_digest, replacement=replacement):
                return
            require_resources_idle(
                self._db, self._transactions, binding_digest, replacement=replacement
            )
        except OAuthResourceUseUnavailable:
            raise AuthorizationCeremonyConflict from None
