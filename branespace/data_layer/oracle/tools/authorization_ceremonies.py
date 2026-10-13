"""Native authorization history, exact consent and metadata effect participants."""

from contextlib import closing, contextmanager

from branespace.data_layer.authorization_journal.ceremonies import AuthorizationCeremonyJournal
from branespace.data_layer.authorization_journal.ceremony_replay import replay_ceremony
from branespace.data_layer.authorization_journal.publications import BINDING_PUBLISHED
from branespace.data_layer.authorization_journal.resource_custody import OAuthResourceUseUnavailable
from branespace.data_layer.oracle.database.snapshots import authority_snapshot
from branespace.data_layer.oracle.database.statements import iter_rows
from branespace.data_layer.oracle.database.statements import rows as native_rows
from branespace.data_layer.oracle.governance.connections.store import OracleConnectionStore
from branespace.data_layer.oracle.governance.permissions.scoped import (
    OracleScopedPermissionGrantStore,
)
from branespace.data_layer.oracle.substrate.events import OracleEventStore, _event
from branespace.data_layer.oracle.transactions.unit_of_work import OracleUnitOfWork
from branespace.kernel.domain.substrate.connections import validate_connection_id
from branespace.kernel.ports.external_authorizations.ceremonies import (
    AuthorizationCeremonyConflict,
    AuthorizationCeremonyUnavailable,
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

from .authorization_graph import OracleAuthorizationCeremonyGraph
from .authorization_queries import require_refresh_grant
from .authorization_resources import require_recipient_current, require_resources_idle


class OracleAuthorizationCeremonyStore(AuthorizationCeremonyJournal):
    def __init__(
        self,
        connection,
        *,
        transactions,
        require_parents_current,
        require_presenter_decision,
        require_coordinator_start,
    ):
        if type(transactions) is not OracleUnitOfWork or transactions._connection is not connection:
            raise AuthorizationCeremonyUnavailable
        self._db, self._transactions = (connection, transactions)
        self._read_scope = None
        self._parents = require_parents_current
        self._decision, self._start = (require_presenter_decision, require_coordinator_start)
        if not all(callable(p) for p in (self._parents, self._decision, self._start)):
            raise AuthorizationCeremonyUnavailable
        self._events = OracleEventStore(connection, transactions)
        self._graph = OracleAuthorizationCeremonyGraph(connection, transactions)

    def authorization_id_for_connection(self, connection_id, authorization_profile_id):
        validate_connection_id(connection_id)
        with self._snapshot():
            return self._lookup_authorization_id(connection_id, authorization_profile_id)

    def get_for_binding_digest(self, binding_digest):
        """Locate an exact publication, then replay and require its current pointer."""
        digest(binding_digest)
        with self._snapshot():
            rows = native_rows(
                self._db,
                "SELECT (JSON_VALUE(payload_json, '$.authorization_id.stringOnly()' RETURNING VARCHAR2(4000))) "
                "AS identity FROM events WHERE event_type = :1 AND (JSON_VALUE(payload_json, "
                "'$.binding_digest.stringOnly()' RETURNING VARCHAR2(4000))) = :2 FETCH FIRST 2 ROWS ONLY",
                (BINDING_PUBLISHED, binding_digest),
            )
            if len(rows) > 1:
                raise AuthorizationCeremonyUnavailable
            if not rows:
                return None
            snapshot = self._read_snapshot(rows[0]["identity"])
            if (
                snapshot is None
                or snapshot.binding is None
                or snapshot.pointer is None
                or (snapshot.pointer["binding_digest"] != binding_digest)
            ):
                return None
            return snapshot

    def _lookup_authorization_id(self, connection_id, authorization_profile_id):
        identities = set()
        rows = iter_rows(
            self._db,
            "SELECT * FROM events WHERE event_type = :1 AND ((JSON_VALUE(payload_json, "
            "'$.connection_id.stringOnly()' RETURNING VARCHAR2(4000))) = :2 OR (JSON_VALUE(payload_json, "
            "'$.operation_record.connection_id.stringOnly()' RETURNING VARCHAR2(4000))) = :3)",
            (OPERATION_RESERVED_EVENT, connection_id, connection_id),
        )
        with closing(rows):
            for row in rows:
                fact = _event(row)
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
            rows = native_rows(
                self._db,
                "SELECT DISTINCT (JSON_VALUE(payload_json, '$.authorization_id.stringOnly()' RETURNING "
                "VARCHAR2(4000))) AS authorization_id FROM events WHERE event_type = :1 AND "
                "(JSON_VALUE(payload_json, '$.pending_record.state_digest.stringOnly()' RETURNING "
                "VARCHAR2(4000))) = :2 FETCH FIRST 2 ROWS ONLY",
                (EFFECT_RESERVED_EVENT, state_digest),
            )
            if len(rows) != 1:
                raise AuthorizationCeremonyUnavailable
            current = self._read(rows[0]["authorization_id"])[0]
            candidates = tuple(
                e
                for e in current.effects
                if e.pending is not None
                and e.pending.payload["state_digest"] == state_digest
                and (e.record.kind == "browser_launch")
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
            return (current, pending)

    def _require_single_identity(self, operation):
        value = operation.payload
        rows = iter_rows(
            self._db,
            "SELECT * FROM events WHERE event_type = :1 AND ((JSON_VALUE(payload_json, "
            "'$.connection_id.stringOnly()' RETURNING VARCHAR2(4000))) = :2 OR (JSON_VALUE(payload_json, "
            "'$.operation_record.connection_id.stringOnly()' RETURNING VARCHAR2(4000))) = :3)",
            (OPERATION_RESERVED_EVENT, value["connection_id"], value["connection_id"]),
        )
        with closing(rows):
            for row in rows:
                fact = _event(row)
                if (fact.source, fact.actor_id) != (
                    OPERATION_EVENT_SOURCE,
                    "ai.branespace.core.connections"
                    if fact.payload.get("operation_kind") == "refresh"
                    else "local.node.operator",
                ):
                    raise AuthorizationCeremonyUnavailable
                old = replay_operation_event(
                    None,
                    OPERATION_RESERVED_EVENT,
                    parse_protocol_json(row["payload_json"].encode(), maximum_bytes=16384),
                ).record.payload
                if (
                    old["authorization_profile_id"] == value["authorization_profile_id"]
                    and old["authorization_id"] != value["authorization_id"]
                ):
                    raise AuthorizationCeremonyConflict

    def _reservation(self, operation_id):
        rows = native_rows(
            self._db,
            "SELECT * FROM events WHERE event_type = :1 AND ((JSON_VALUE(payload_json, "
            "'$.operation_id.stringOnly()' RETURNING VARCHAR2(4000))) = :2 OR (JSON_VALUE(payload_json, "
            "'$.operation_record.operation_id.stringOnly()' RETURNING VARCHAR2(4000))) = :3) ORDER BY "
            "sequence FETCH FIRST 2 ROWS ONLY",
            (OPERATION_RESERVED_EVENT, operation_id, operation_id),
        )
        if len(rows) > 1:
            raise AuthorizationCeremonyUnavailable
        return None if not rows else _event(rows[0])

    def _facts(self, authorization_id):
        rows = iter_rows(
            self._db,
            "SELECT * FROM events WHERE (JSON_VALUE(payload_json, '$.authorization_id.stringOnly()' "
            "RETURNING VARCHAR2(4000))) = :1 OR (JSON_VALUE(payload_json, "
            "'$.operation_record.authorization_id.stringOnly()' RETURNING VARCHAR2(4000))) = :2 ORDER BY "
            "sequence",
            (authorization_id, authorization_id),
        )
        with closing(rows):
            return tuple(_event(row) for row in rows)

    @contextmanager
    def coherent_reads(self, scope):
        self._transactions.require_active_for_connection(scope, connection=self._db)
        if self._read_scope is not None:
            raise AuthorizationCeremonyConflict
        self._read_scope = scope
        try:
            yield
        finally:
            self._read_scope = None

    def _read_snapshot(self, authorization_id):
        return self._read(authorization_id)[0]

    def _read(self, authorization_id, *, repair=False):
        if self._read_scope is not None:
            self._transactions.require_active_for_connection(self._read_scope, connection=self._db)
        return replay_ceremony(self, authorization_id, repair=repair)

    @contextmanager
    def _snapshot(self):
        with self._boundary(), authority_snapshot(self._db, self._transactions):
            yield

    @contextmanager
    def _mutation(self, scope):
        self._transactions.require_active_for_connection(scope, connection=self._db)
        with self._boundary(), self._transactions.savepoint():
            yield

    def _connection_store(self):
        return OracleConnectionStore(self._db, self._transactions)

    def _scoped_grants(self):
        return OracleScopedPermissionGrantStore(self._db, self._transactions)

    def _require_refresh_grant(self, **kwargs):
        return require_refresh_grant(self._db, self._transactions, **kwargs)

    def require_recipient_current(self, binding_digest):
        require_recipient_current(self._db, self._transactions, binding_digest)

    def _effect_reservation_ids(self, effect_id):
        rows = native_rows(
            self._db,
            "SELECT id FROM events WHERE event_type = :1 AND (JSON_VALUE(payload_json, "
            "'$.effect_id.stringOnly()' RETURNING VARCHAR2(4000))) = :2 FETCH FIRST 2 ROWS ONLY",
            (EFFECT_RESERVED_EVENT, effect_id),
        )
        return tuple(row["id"] for row in rows)

    def _require_resources_idle(self, binding_digest, *, replacement=False):
        try:
            require_resources_idle(
                self._db, self._transactions, binding_digest, replacement=replacement
            )
        except OAuthResourceUseUnavailable:
            raise AuthorizationCeremonyConflict from None
