"""Native PostgreSQL persistence for one-use compatibility checks and exact receipts."""

from contextlib import contextmanager, nullcontext

from psycopg import Error
from psycopg.pq import TransactionStatus

from branespace.data_layer.postgresql.substrate.events import PostgreSQLEventStore
from branespace.data_layer.postgresql.substrate.graph import PostgreSQLBraneStore
from branespace.data_layer.postgresql.transactions.unit_of_work import (
    PostgreSQLUnitOfWork,
    postgresql_read_snapshot,
)
from branespace.kernel.domain.governance.scoped_permissions import scoped_authority_scope_digest
from branespace.kernel.domain.tools.agent.values.json_values import parse_bounded_json
from branespace.kernel.domain.tools.agent.values.primitives import (
    require_correlation_id,
    require_digest,
)
from branespace.kernel.domain.tools.capabilities.native_tool_checks import (
    MAX_SUPPORTED_NATIVE_TOOL_MODELS as _MAX_SUPPORTED_MODELS,
)
from branespace.kernel.domain.tools.capabilities.native_tool_checks import (
    NATIVE_TOOL_CHECK_ACTOR_ID as _ACTOR,
)
from branespace.kernel.domain.tools.capabilities.native_tool_checks import (
    NATIVE_TOOL_CHECK_BRANE_TYPE as _BRANE_TYPE,
)
from branespace.kernel.domain.tools.capabilities.native_tool_checks import (
    NATIVE_TOOL_CHECK_DISPATCHED_EVENT as _DISPATCHED,
)
from branespace.kernel.domain.tools.capabilities.native_tool_checks import (
    NATIVE_TOOL_CHECK_SETTLED_EVENT as _SETTLED,
)
from branespace.kernel.domain.tools.capabilities.native_tool_checks import (
    NATIVE_TOOL_CHECK_SOURCE as _SOURCE,
)
from branespace.kernel.domain.tools.capabilities.native_tool_checks import (
    NATIVE_TOOL_CHECK_TERMINAL_STATES as _TERMINAL_STATES,
)
from branespace.kernel.domain.tools.capabilities.native_tool_checks import (
    NativeToolCheckUnavailable as NativeToolCheckUnavailable,
)
from branespace.kernel.domain.tools.capabilities.native_tool_checks import (
    validate_native_tool_check_record as _record,
)
from branespace.kernel.domain.tools.capabilities.native_tool_checks import (
    validate_native_tool_check_scope as _scope,
)


def _invalid():
    return NativeToolCheckUnavailable("native_tool_check_unavailable")


class PostgreSQLNativeToolCheckStore:
    def __init__(self, connection, *, transactions=None):
        self._db = connection
        self._transactions = (
            PostgreSQLUnitOfWork(connection) if transactions is None else transactions
        )
        self._events = PostgreSQLEventStore(connection, self._transactions)
        self._branes = PostgreSQLBraneStore(connection, self._transactions)

    def reserve(self, operation_id, scope, *, transaction_scope=None):
        """Consume dispatch once; no reservation is replayable after restart."""
        require_correlation_id(operation_id)
        scope = _scope(scope)
        record = {
            "operation_id": operation_id,
            "scope": scope,
            "scope_digest": scoped_authority_scope_digest(scope),
            "state": "outcome_unknown",
        }
        with self._mutation(transaction_scope):
            current, _ = self._read(operation_id)
            if current is not None:
                if current["scope"] != scope:
                    raise NativeToolCheckUnavailable("native_tool_check_conflict")
                return False, current
            event = self._append(_DISPATCHED, record)
            self._branes.create_brane(
                brane_id=operation_id, brane_type=_BRANE_TYPE, source_event_id=event.id
            )
            if self._read(operation_id) != (record, False):
                raise _invalid()
        return True, record

    def get(self, operation_id):
        require_correlation_id(operation_id)
        with (
            nullcontext()
            if self._db.info.transaction_status != TransactionStatus.IDLE
            else postgresql_read_snapshot(self._db)
        ):
            return self._read(operation_id)[0]

    def settle(self, operation_id, scope_digest, state, *, transaction_scope=None):
        require_correlation_id(operation_id)
        require_digest(scope_digest)
        if type(state) is not str or state not in _TERMINAL_STATES:
            raise _invalid()
        with self._mutation(transaction_scope):
            current, terminal = self._read(operation_id)
            if current is None or current["scope_digest"] != scope_digest:
                raise NativeToolCheckUnavailable("native_tool_check_conflict")
            if terminal:
                if current["state"] != state:
                    raise NativeToolCheckUnavailable("native_tool_check_conflict")
                return current
            record = {**current, "state": state}
            self._append(_SETTLED, record)
            if self._read(operation_id) != (record, True):
                raise _invalid()
        return record

    def supported_models(self, route_digest, *, model_id=None, first_page=False):
        require_digest(route_digest)
        if model_id is not None and (type(model_id) is not str or not model_id):
            raise _invalid()
        maximum = _MAX_SUPPORTED_MODELS if first_page else _MAX_SUPPORTED_MODELS + 1
        with (
            nullcontext()
            if self._db.info.transaction_status != TransactionStatus.IDLE
            else postgresql_read_snapshot(self._db)
        ):
            # Bound distinct models, not repeated successful checks of one model.
            # The latest supported receipt must prove its complete lineage; a
            # corrupt latest receipt cannot fall back to an older success.
            rows = self._db.execute(
                """SELECT (receipt.payload_json::jsonb #>> '{operation_id}') AS operation_id
                   FROM events AS receipt JOIN (
                       SELECT MAX(sequence) AS sequence FROM events WHERE event_type = %s
                       AND (payload_json::jsonb #>> '{scope,route_digest}') = %s """
                + (
                    "AND (payload_json::jsonb #>> '{scope,model_id}') = %s "
                    if model_id is not None
                    else ""
                )
                + """
                       AND (payload_json::jsonb #>> '{state}') = 'supported'
                       GROUP BY (payload_json::jsonb #>> '{scope,model_id}')
                       ORDER BY sequence DESC LIMIT %s
                   ) AS latest ON receipt.sequence = latest.sequence""",
                (
                    _SETTLED,
                    route_digest,
                    *((model_id,) if model_id is not None else ()),
                    maximum,
                ),
            ).fetchall()
            if len(rows) > _MAX_SUPPORTED_MODELS:
                raise _invalid()
            models = set()
            for row in rows:
                current, terminal = self._read(row["operation_id"])
                if (
                    current is None
                    or not terminal
                    or (model_id is not None and current["scope"]["model_id"] != model_id)
                    or current["state"] != "supported"
                    or current["scope"]["route_digest"] != route_digest
                ):
                    raise _invalid()
                models.add(current["scope"]["model_id"])
            return frozenset(models)

    def _read(self, operation_id):
        rows = self._db.execute(
            """SELECT sequence, id, event_type, actor_id, source, payload_json
               FROM events WHERE event_type IN (%s, %s)
               AND (payload_json::jsonb #>> '{operation_id}') = %s
               ORDER BY sequence LIMIT 3""",
            (_DISPATCHED, _SETTLED, operation_id),
        ).fetchall()
        brane = self._branes.get_brane(operation_id)
        if not rows:
            if brane is not None:
                raise _invalid()
            return None, False
        if (
            len(rows) > 2
            or brane is None
            or (brane.brane_type != _BRANE_TYPE or brane.source_event_id != rows[0]["id"])
        ):
            raise _invalid()
        records = []
        for index, row in enumerate(rows):
            if (
                row["event_type"] != (_DISPATCHED if index == 0 else _SETTLED)
                or row["source"] != _SOURCE
                or row["actor_id"] != _ACTOR
                or index
                and row["sequence"] <= rows[index - 1]["sequence"]
            ):
                raise _invalid()
            try:
                record = _record(
                    parse_bounded_json(row["payload_json"], maximum_bytes=8_192), operation_id
                )
            except TypeError, ValueError:
                raise _invalid() from None
            if not index and record["state"] != "outcome_unknown":
                raise _invalid()
            if index and any(record[key] != records[0][key] for key in ("scope", "scope_digest")):
                raise _invalid()
            records.append(record)
        return records[-1], len(rows) == 2

    def _append(self, event_type, record):
        return self._events.append(
            event_type=event_type, actor_id=_ACTOR, source=_SOURCE, payload=record
        )

    @contextmanager
    def _mutation(self, scope):
        if scope is None:
            with self._transactions.transaction():
                yield
            return
        self._transactions.require_active_for_connection(scope, connection=self._db)
        self._db.execute("SAVEPOINT native_tool_check")
        try:
            yield
            self._db.execute("RELEASE SAVEPOINT native_tool_check")
        except BaseException:
            try:
                self._db.execute("ROLLBACK TO SAVEPOINT native_tool_check")
                self._db.execute("RELEASE SAVEPOINT native_tool_check")
            except Error:
                raise NativeToolCheckUnavailable("native_tool_check_rollback_uncertain") from None
            raise
