"""Native schedule collection reads, bounded by exact selectors and row counts."""

import json
import re
from contextlib import closing, contextmanager

from branespace.kernel.domain.agents.scheduling.records import ScheduleConflict
from branespace.kernel.domain.substrate.branes import Brane, Relation, RelationParticipant
from branespace.kernel.domain.substrate.events import Event, validate_decoded_payload
from branespace.kernel.domain.substrate.json_values import json_object_without_duplicate_keys


def chunks(values, size=100):
    for offset in range(0, len(values), size):
        yield values[offset : offset + size]


class ScheduleCollectionReader:
    def __init__(self, store, engine):
        if engine not in ("sqlite", "postgresql", "mysql", "oracle", "sqlserver"):
            raise ScheduleConflict("Unknown schedule collection adapter.")
        self.store, self.engine, self.connection = store, engine, store._connection
        self.rows_read = self.text_bytes_read = 0
        if engine == "sqlite":
            active = self.connection.in_transaction
        elif engine == "postgresql":
            from psycopg.pq import TransactionStatus

            active = self.connection.info.transaction_status == TransactionStatus.INTRANS
        else:
            store._transactions.require_readable(self.connection)
            active = True
        if not active:
            raise ScheduleConflict("Schedule collection requires a coherent transaction.")

    def bind(self, name):
        return ":" + name if self.engine in ("sqlite", "oracle") else f"%({name})s"

    def table(self, value):
        if not re.fullmatch(r"[a-z][a-z0-9_]*", value):
            raise ScheduleConflict("Invalid schedule collection table.")
        return "[__core__].[" + value + "]" if self.engine == "sqlserver" else value

    def bounded(self, sql, limit):
        if self.engine == "sqlserver":
            return sql + f" OFFSET 0 ROWS FETCH NEXT {limit} ROWS ONLY"
        if self.engine == "oracle":
            return sql + f" FETCH FIRST {limit} ROWS ONLY"
        return sql + f" LIMIT {limit}"

    @contextmanager
    def cursor(self, sql, parameters):
        if self.engine in ("sqlite", "postgresql"):
            with closing(self.connection.execute(sql, parameters)) as cursor:
                yield (dict(row) for row in cursor)
        elif self.engine == "mysql":
            from pymysql.cursors import SSDictCursor

            with self.connection.cursor(SSDictCursor) as cursor:
                cursor.execute(sql, parameters)
                yield cursor
        elif self.engine == "oracle":
            from branespace.data_layer.oracle.database.statements import iter_rows

            with closing(iter_rows(self.connection, sql, parameters)) as rows:
                yield rows
        else:
            from branespace.data_layer.sqlserver.database.statements import _cursor, _execute

            with _cursor(self.connection) as cursor:
                _execute(self.connection, cursor, sql, parameters)
                while cursor.description is None:
                    if not cursor.nextset():
                        raise ScheduleConflict("Schedule collection returned no row set.")
                names = tuple(column[0].lower() for column in cursor.description)
                yield (dict(zip(names, row, strict=True)) for row in cursor)

    def read(self, sql, parameters, *, limit):
        result = []
        with self.cursor(self.bounded(sql, limit + 1), parameters) as rows:
            for row in rows:
                if len(result) >= limit:
                    raise ScheduleConflict("Schedule collection exceeds its row bound.")
                self.rows_read += 1
                self.text_bytes_read += sum(
                    len(value.encode()) for value in row.values() if type(value) is str
                )
                result.append(row)
        return tuple(result)

    def selected(
        self,
        table,
        key,
        ids,
        *,
        columns="*",
        joins="",
        extra="",
        parameters=None,
        per_identity=1,
        order=None,
    ):
        result = []
        for chunk in chunks(tuple(sorted(set(ids)))):
            bindings = dict(parameters or {})
            bindings.update({"id" + str(i): value for i, value in enumerate(chunk)})
            placeholders = ",".join(self.bind("id" + str(i)) for i in range(len(chunk)))
            sql = (
                f"SELECT {columns} FROM {self.table(table)} t {joins} "
                f"WHERE t.{key} IN ({placeholders}){extra} ORDER BY {order or 't.' + key}"
            )
            result.extend(self.read(sql, bindings, limit=len(chunk) * per_identity))
        return tuple(result)

    def events(self, ids):
        result = {}
        for row in self.selected(
            "events",
            "id",
            ids,
            columns="t.sequence,t.id,t.event_type,t.actor_id,t.source,t.payload_json,t.created_at",
        ):
            try:
                payload = validate_decoded_payload(
                    json.loads(
                        row.pop("payload_json"),
                        object_pairs_hook=json_object_without_duplicate_keys,
                    )
                )
            except ValueError, TypeError, RecursionError:
                payload = None
            if payload is None:
                raise ScheduleConflict("Schedule collection event payload is invalid.")
            event = Event(**row, payload=payload)
            result[event.id] = event
        return result

    def branes(self, ids):
        return {row["id"]: Brane(**row) for row in self.selected("branes", "id", ids)}

    def relations(self, ids):
        grouped = {}
        for row in self.selected(
            "relations",
            "id",
            ids,
            columns="t.id,t.relation_type,t.source_event_id,t.created_at,t.weight,t.schema_version,"
            "p.position,p.role,p.target_type,p.target_id",
            joins=f"LEFT JOIN {self.table('relation_participants')} p ON p.relation_id=t.id",
            per_identity=2,
            order="t.id,p.position",
        ):
            grouped.setdefault(row["id"], []).append(row)
        return {
            key: Relation(
                **{
                    name: rows[0][name]
                    for name in (
                        "id",
                        "relation_type",
                        "source_event_id",
                        "created_at",
                        "weight",
                        "schema_version",
                    )
                },
                participants=tuple(
                    RelationParticipant(
                        **{
                            name: row[name]
                            for name in (
                                "position",
                                "role",
                                "target_type",
                                "target_id",
                            )
                        }
                    )
                    for row in rows
                ),
            )
            for key, rows in grouped.items()
        }
