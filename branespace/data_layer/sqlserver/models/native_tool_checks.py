"""Native one-use compatibility checks and exact receipts."""

from contextlib import contextmanager

from branespace.data_layer.sqlserver.database.event_queries import identity_key, identity_match
from branespace.data_layer.sqlserver.database.snapshots import authority_snapshot
from branespace.data_layer.sqlserver.database.statements import rows as native_rows
from branespace.data_layer.sqlserver.substrate.branes import SQLServerBraneStore
from branespace.data_layer.sqlserver.substrate.events import SQLServerEventStore
from branespace.data_layer.sqlserver.transactions.unit_of_work import SQLServerUnitOfWork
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


class SQLServerNativeToolCheckStore:
    def __init__(self, connection, *, transactions=None):
        self._connection = self._db = connection
        self._transactions = (
            SQLServerUnitOfWork(connection) if transactions is None else transactions
        )
        self._events = SQLServerEventStore(connection, self._transactions)
        self._branes = SQLServerBraneStore(connection, self._transactions)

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
                return (False, current)
            event = self._append(_DISPATCHED, record)
            self._branes.create_brane(
                brane_id=operation_id, brane_type=_BRANE_TYPE, source_event_id=event.id
            )
            if self._read(operation_id) != (record, False):
                raise _invalid()
        return (True, record)

    def get(self, operation_id):
        require_correlation_id(operation_id)
        with authority_snapshot(self._db, self._transactions):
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
        with authority_snapshot(self._db, self._transactions):
            records = native_rows(
                self._db,
                (
                    f"WITH latest AS (SELECT MAX(sequence) AS sequence FROM events WHERE "
                    f"event_type=%(kind)s AND "
                    f"{identity_match('scope.route_digest', 'route_digest')}"
                    + (
                        " AND " + identity_match("scope.model_id", "model_id")
                        if model_id is not None
                        else ""
                    )
                    + f" AND ((CASE [__core__].core_json_type(payload_json,N'$',N'state') WHEN 0 "
                    f"THEN 'null' WHEN 1 THEN 'string' WHEN 2 THEN 'number' WHEN 3 THEN "
                    f"'boolean' WHEN 4 THEN 'array' WHEN 5 THEN 'object' END)='string' AND "
                    f"CONVERT(varbinary(max),([__core__].core_json_scalar(payload_json,N'$',N'st"
                    f"ate',N'1') COLLATE Latin1_General_100_BIN2_UTF8))=CONVERT(varbinary(max),N"
                    f"'supported')) GROUP BY CASE WHEN ((CASE "
                    f"[__core__].core_json_type(payload_json,N'$.scope',N'model_id') WHEN 0 "
                    f"THEN 'null' WHEN 1 THEN 'string' WHEN 2 THEN 'number' WHEN 3 THEN "
                    f"'boolean' WHEN 4 THEN 'array' WHEN 5 THEN 'object' END)='string') THEN "
                    f"CASE WHEN (LEN((([__core__].core_json_scalar(payload_json,N'$.scope',N'mod"
                    f"el_id',N'1,2,3') COLLATE Latin1_General_100_BIN2_UTF8))+N'#')-1)<=1020 "
                    f"THEN ([__core__].core_json_scalar(payload_json,N'$.scope',N'model_id',N'1,"
                    f"2,3') COLLATE Latin1_General_100_BIN2_UTF8) END END ORDER BY sequence "
                    f"DESC OFFSET 0 ROWS FETCH NEXT %(limit)s ROWS ONLY) SELECT "
                    f"{identity_key('operation_id')}"
                    f" AS operation_id FROM events JOIN latest ON "
                    f"events.sequence=latest.sequence"
                ),
                {
                    "kind": _SETTLED,
                    "route_digest": route_digest,
                    "limit": maximum,
                    **({"model_id": model_id} if model_id is not None else {}),
                },
            )
            if len(records) > _MAX_SUPPORTED_MODELS:
                raise _invalid()
            models = set()
            for item in records:
                current, terminal = self._read(item["operation_id"])
                if (
                    current is None
                    or not terminal
                    or (model_id is not None and current["scope"]["model_id"] != model_id)
                    or current["state"] != "supported"
                    or (current["scope"]["route_digest"] != route_digest)
                ):
                    raise _invalid()
                models.add(current["scope"]["model_id"])
            return frozenset(models)

    def _read(self, operation_id):
        rows = native_rows(
            self._db,
            (
                f"SELECT sequence,id,event_type,actor_id,source,payload_json FROM events WHERE "
                f"event_type IN (%(dispatched)s,%(settled)s) AND "
                f"{identity_match('operation_id')}"
                f" ORDER BY sequence OFFSET 0 ROWS FETCH NEXT 3 ROWS ONLY"
            ),
            {"dispatched": _DISPATCHED, "settled": _SETTLED, "operation_id": operation_id},
        )
        brane = self._branes.get_brane(operation_id)
        if not rows:
            if brane is not None:
                raise _invalid()
            return (None, False)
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
                or (index and row["sequence"] <= rows[index - 1]["sequence"])
            ):
                raise _invalid()
            try:
                record = _record(
                    parse_bounded_json(row["payload_json"], maximum_bytes=8192), operation_id
                )
            except TypeError, ValueError:
                raise _invalid() from None
            if not index and record["state"] != "outcome_unknown":
                raise _invalid()
            if index and any(record[key] != records[0][key] for key in ("scope", "scope_digest")):
                raise _invalid()
            records.append(record)
        return (records[-1], len(rows) == 2)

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
        with self._transactions.savepoint():
            yield
