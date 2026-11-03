"""Canonical OAuth ceremonies with one leased writer and explicit host participants."""

from __future__ import annotations

from contextlib import contextmanager
from itertools import islice

from branespace.data_layer.authorization_journal.ceremony.commands.ceremonies import (
    AuthorizationCeremonyJournal,
)
from branespace.data_layer.authorization_journal.ceremony.commands.current import (
    operation_reservation,
)
from branespace.data_layer.authorization_journal.ceremony.history.ceremony_replay import (
    replay_ceremony as replay_history,
)
from branespace.data_layer.authorization_journal.ceremony.history.dependencies import (
    require_single_identity,
)
from branespace.data_layer.authorization_journal.ceremony.projection.access import (
    current_projection,
)
from branespace.data_layer.sqlite.governance.authorizations.ceremony_graph import (
    AuthorizationCeremonyGraph,
)
from branespace.data_layer.sqlite.governance.connections.store import SQLiteConnectionStore
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore, event_from_row
from branespace.data_layer.sqlite.transactions.unit_of_work import (
    is_sqlite_unit_of_work,
)
from branespace.kernel.domain.substrate.connections import (
    validate_connection_id,
)
from branespace.kernel.ports.external_authorizations.ceremonies import (
    AuthorizationCeremonyConflict,
    AuthorizationCeremonyUnavailable,
)
from branespace.kernel.ports.substrate.transactions import (
    TransactionRollbackOutcomeUnknownError,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._journals.effect_events import (
    EFFECT_RESERVED_EVENT,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._operation_records.events import (
    OPERATION_EVENT_SOURCE,
    OPERATION_RESERVED_EVENT,
    replay_operation_event,
)
from branespace.plugin_api.contracts.connection_authorization_oauth_v1._protocol.values import (
    digest,
    parse_protocol_json,
)

from .ceremony_graph import prefetch_graph
from .ceremony_read_memo import (
    ReplayFold,
    _ordinary_journal,
    lookup_unchanged,
    replay_for_repair,
    replay_unchanged,
    replayed_fact_prefix,
)


def replay_ceremony(journal, authorization_id, *, repair=False):
    def replay(journal, authorization_id, *, repair=False):
        return replay_history(
            journal,
            authorization_id,
            repair=repair,
            fold_factory=ReplayFold,
            prefetch=prefetch_graph,
        )

    if repair:
        return replay_for_repair(journal, authorization_id, replay)
    return replay(journal, authorization_id)


class SQLiteAuthorizationCeremonyStore(AuthorizationCeremonyJournal):
    def __init__(
        self,
        connection,
        *,
        transactions,
        require_parents_current,
        require_presenter_decision,
        require_coordinator_start,
    ):
        self._db, self._transactions = connection, transactions
        self._read_scope = None
        self._parents = require_parents_current
        self._decision, self._start = require_presenter_decision, require_coordinator_start
        if not all(callable(p) for p in (self._parents, self._decision, self._start)):
            raise AuthorizationCeremonyUnavailable
        self._events, self._graph = (
            SQLiteEventStore(connection),
            AuthorizationCeremonyGraph(connection),
        )
        self._projection = current_projection(self, dialect="sqlite", event=event_from_row)

    def get_for_binding_digest(self, binding_digest):
        """Read only an exact current binding; superseded generations are absent."""
        digest(binding_digest)
        return self._projection.current(binding_digest=binding_digest)

    def authorization_id_for_connection(self, connection_id, authorization_profile_id):
        """Read a unique canonical lookup coordinate; this does not prove readiness."""
        validate_connection_id(connection_id)
        with self._snapshot():
            return lookup_unchanged(self, connection_id, authorization_profile_id)

    def _lookup_authorization_id(self, connection_id, authorization_profile_id):
        identities = set()
        rows = self._db.execute(
            "SELECT * FROM events WHERE event_type = ? AND "
            "(json_extract(payload_json, '$.connection_id') = ? OR "
            "json_extract(payload_json, '$.operation_record.connection_id') = ?)",
            (OPERATION_RESERVED_EVENT, connection_id, connection_id),
        )
        for row in rows:
            fact = event_from_row(row)
            if (fact.source, fact.actor_id) != (
                OPERATION_EVENT_SOURCE,
                "ai.branespace.core.connections"
                if fact.payload.get("operation_kind") == "refresh"
                else "local.node.operator",
            ):
                raise AuthorizationCeremonyUnavailable
            value = replay_operation_event(
                None,
                OPERATION_RESERVED_EVENT,
                parse_protocol_json(row["payload_json"].encode(), maximum_bytes=16384),
            ).record.payload
            if value["authorization_profile_id"] == authorization_profile_id:
                identities.add(value["authorization_id"])
        if len(identities) > 1:
            raise AuthorizationCeremonyUnavailable
        return None if not identities else identities.pop()

    def find_pending_callback(self, state_digest):
        """State hash locates an attempt only; the caller still must prove issuer and state."""
        digest(state_digest)
        with self._snapshot():
            rows = self._db.execute(
                "SELECT DISTINCT json_extract(payload_json, '$.authorization_id') AS authorization_id "
                "FROM events WHERE event_type = ? "
                "AND json_extract(payload_json, '$.pending_record.state_digest') = ? LIMIT 2",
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
            "SELECT * FROM events WHERE event_type = ? AND "
            "(json_extract(payload_json, '$.connection_id') = ? OR "
            "json_extract(payload_json, '$.operation_record.connection_id') = ?)",
            (OPERATION_RESERVED_EVENT, value["connection_id"], value["connection_id"]),
        )
        require_single_identity(operation, rows, event_from_row)

    def _reservation(self, operation_id):
        rows = self._db.execute(
            "SELECT * FROM events WHERE oauth_ceremony_subject_id=? ORDER BY sequence LIMIT 1",
            (operation_id,),
        ).fetchall()
        return operation_reservation(None if not rows else event_from_row(rows[0]), operation_id)

    def _facts(self, authorization_id):
        rows = self._db.execute(
            "SELECT * FROM events WHERE json_extract(payload_json, '$.authorization_id') = ? "
            "OR json_extract(payload_json, '$.operation_record.authorization_id') = ? ORDER BY sequence",
            (authorization_id, authorization_id),
        )
        prefix = replayed_fact_prefix(self, authorization_id)
        if prefix is not None:
            return prefix + tuple(event_from_row(row) for row in islice(rows, len(prefix), None))
        return tuple(event_from_row(row) for row in rows)

    @contextmanager
    def coherent_reads(self, scope):
        """Reuse canonical replay only inside this exact writer, until any local write."""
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
            if (
                not repair
                and _ordinary_journal(self)
                and is_sqlite_unit_of_work(self._transactions)
            ):
                return self._transactions.observations.read(
                    (SQLiteAuthorizationCeremonyStore, authorization_id),
                    lambda: self._replay(authorization_id),
                )
            self._transactions.observations.invalidate()
            return self._replay(authorization_id, repair=repair)
        except BaseException:
            self._transactions.observations.invalidate()
            raise

    def _audit_state(self, authorization_id, *, repair=False):
        from branespace.data_layer.authorization_journal.ceremony.history.ceremony_replay import (
            read_ceremony_state,
        )

        return read_ceremony_state(
            self, authorization_id, repair=repair, prefetch=prefetch_graph
        )

    def _ordinary_reader(self, *, _history=False):
        return _ordinary_journal(self, _history=_history)

    def _history_dependencies(self, facts):
        from .ceremony_read_memo import history_dependencies

        return history_dependencies(self, facts)

    def _replay(self, authorization_id, *, repair=False):
        if repair or type(self) is not SQLiteAuthorizationCeremonyStore:
            return replay_ceremony(self, authorization_id, repair=repair)
        return replay_unchanged(self, authorization_id, replay_ceremony)

    @contextmanager
    def _snapshot(self):
        owns = not self._db.in_transaction
        with self._boundary():
            try:
                if owns:
                    self._db.execute("BEGIN")
                yield
            finally:
                if owns and self._db.in_transaction:
                    self._db.execute("ROLLBACK")

    @contextmanager
    def _mutation(self, scope):
        from branespace.data_layer.authorization_journal.phase.closed import owns_whole_command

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
                    from branespace.data_layer.sqlite.transactions.unit_of_work import (
                        discard_after_unconfirmed_rollback,
                    )

                    discard_after_unconfirmed_rollback(self._db, transactions=self._transactions)
                    raise TransactionRollbackOutcomeUnknownError(
                        "authorization_ceremony_rollback_unknown"
                    ) from None
                raise

    def _connection_store(self):
        return SQLiteConnectionStore(self._db)

    def _scoped_grants(self):
        from branespace.data_layer.sqlite.governance.permissions.scoped_store import (
            SQLiteScopedPermissionGrantStore,
        )

        return SQLiteScopedPermissionGrantStore(self._db)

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
        from .refresh import require_refresh_grant

        return require_refresh_grant(self._db, **kwargs)

    def require_recipient_current(self, binding_digest):
        if self._projection.observed_recipient_current(binding_digest):
            return
        from .resource_use import require_recipient_current

        with self._snapshot():
            require_recipient_current(self._db, self._transactions, binding_digest)

    def _effect_reservation_ids(self, effect_id):
        rows = self._db.execute(
            "SELECT id FROM events WHERE event_type = ? "
            "AND json_extract(payload_json, '$.effect_id') = ? LIMIT 2",
            (EFFECT_RESERVED_EVENT, effect_id),
        ).fetchall()
        return tuple(row["id"] for row in rows)

    def _require_resources_idle(self, binding_digest, *, replacement=False):
        from .resource_use import OAuthResourceUseUnavailable, require_no_active_resource_uses

        try:
            if self._projection.observed_resources_idle(binding_digest, replacement=replacement):
                return
            require_no_active_resource_uses(
                self._db, self._transactions, binding_digest, replacement=replacement
            )
        except OAuthResourceUseUnavailable:
            raise AuthorizationCeremonyConflict from None
