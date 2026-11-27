"""Bounded native readers used only by the record-page owner acquisition."""

from contextlib import closing, contextmanager

from branespace.kernel.domain.domain_records.pages import (
    MAX_RECORD_PAGE_EVIDENCE_BYTES,
    MAX_RECORD_PAGE_FACTS,
    RecordEvidenceBudgetExceeded,
    evidence_cost,
)
from branespace.kernel.domain.domain_records.storage import RecordFieldsIntegrityError


class PageBudget:
    def __init__(self):
        self.count = self.size = 0

    def add(self, value):
        count, size = evidence_cost(value)
        self.count += count
        self.size += size
        if self.count > MAX_RECORD_PAGE_FACTS or self.size > MAX_RECORD_PAGE_EVIDENCE_BYTES:
            raise RecordEvidenceBudgetExceeded("Record acquisition budget exceeded.")


class PageNative:
    def __init__(self, engine, store):
        if engine not in ("sqlite", "postgresql", "mysql", "oracle", "sqlserver"):
            raise RecordFieldsIntegrityError("Unknown native record page engine.")
        self.engine, self.store = engine, store
        self.connection = store._connection
        self.budget = PageBudget()

    def bind(self, name):
        return ":" + name if self.engine in ("sqlite", "oracle") else f"%({name})s"

    def identifier(self, value):
        # Layout identifiers are compiler products, still validate before interpolation.
        import re

        if not re.fullmatch(r"[a-z][a-z0-9_]*", value):
            raise RecordFieldsIntegrityError("Invalid native record page identifier.")
        if self.engine == "mysql":
            return "`" + value + "`"
        if self.engine == "sqlserver":
            return "[" + value + "]"
        if self.engine == "oracle":
            return '"' + value.upper() + '"'
        return '"' + value + '"'

    def table(self, value):
        return ("[__core__]." if self.engine == "sqlserver" else "") + self.identifier(value)

    def bounded(self, sql, limit):
        if self.engine in ("sqlite", "postgresql", "mysql"):
            return sql + f" LIMIT {limit}"
        if self.engine == "oracle":
            return sql + f" FETCH FIRST {limit} ROWS ONLY"
        return sql + f" OFFSET 0 ROWS FETCH NEXT {limit} ROWS ONLY"

    @contextmanager
    def _cursor_rows(self, sql, values):
        if self.engine in ("sqlite", "postgresql"):
            with closing(self.connection.execute(sql, values)) as cursor:
                yield (dict(row) for row in cursor)
        elif self.engine == "mysql":
            # This acquisition consumes each result completely before another query.
            from pymysql.cursors import SSDictCursor

            with self.connection.cursor(SSDictCursor) as cursor:
                cursor.execute(sql, values)
                yield cursor
        elif self.engine == "oracle":
            from branespace.data_layer.oracle.database.statements import iter_rows

            with closing(iter_rows(self.connection, sql, values)) as rows:
                yield rows
        else:
            from branespace.data_layer.sqlserver.database.statements import _cursor, _execute

            with _cursor(self.connection) as cursor:
                _execute(self.connection, cursor, sql, values)
                while cursor.description is None:
                    if not cursor.nextset():
                        raise RecordFieldsIntegrityError("Native record page returned no rows.")
                names = tuple(column[0].lower() for column in cursor.description)
                yield (dict(zip(names, row, strict=True)) for row in cursor)

    def rows(self, sql, values, *, limit, overflow=False):
        result = []
        with self._cursor_rows(self.bounded(sql, limit + 1), values) as rows:
            for row in rows:
                if len(result) >= limit:
                    error = RecordEvidenceBudgetExceeded if overflow else RecordFieldsIntegrityError
                    raise error("Native record acquisition row bound exceeded.")
                self.budget.add(row)
                result.append(row)
        return tuple(result)

    def by_ids(self, table, column, ids, *, columns="*", extra="", values=None):
        result = []
        for chunk in chunks(tuple(sorted(set(ids)))):
            bindings = dict(values or {})
            bindings.update({"id" + str(i): value for i, value in enumerate(chunk)})
            placeholders = ",".join(self.bind("id" + str(i)) for i in range(len(chunk)))
            sql = (
                f"SELECT {columns} FROM {self.table(table)} WHERE "
                f"{self.identifier(column)} IN ({placeholders}){extra} "
                f"ORDER BY {self.identifier(column)}"
            )
            result.extend(self.rows(sql, bindings, limit=len(chunk)))
        return tuple(result)

    @contextmanager
    def original_owner(self, fields=None):
        """Fence the complete acquisition, including overflow, to its original native owner."""
        from branespace.data_layer.common.transactions.phase import StorageObservationPhase
        from branespace.kernel.domain.governance.identity import PrincipalScope
        from branespace.kernel.ports.substrate.transactions import TransactionScopeError

        store, connection = self.store, self.connection
        transactions, ownership, principal = (
            store._transactions,
            store._ownership,
            store._principal_scope,
        )
        if (
            transactions is None
            or transactions._connection is not connection
            or ownership is None
            or ownership._connection is not connection
            or ownership._transactions is not transactions
            or type(principal) is not PrincipalScope
        ):
            raise TransactionScopeError("Record acquisition belongs to another native owner.")
        principal.__post_init__()
        coordinates = principal.principal_id, principal.private_space_id
        scope = transactions._scope
        phase = getattr(transactions, "_storage_phase", None)
        if phase is not None:
            if (
                type(phase) is not StorageObservationPhase
                or phase.session.transactions is not transactions
                or phase.session._connection is not connection
            ):
                raise TransactionScopeError("Record acquisition has a foreign observation owner.")
            for participant, supplied in (("domain_records", store), ("ownership", ownership)):
                registered = getattr(phase.session, participant)
                if (
                    type(registered) is not type(supplied)
                    or registered._connection is not connection
                    or registered._transactions is not transactions
                ):
                    raise TransactionScopeError("Record acquisition has a foreign participant.")
        if fields is not None and (
            fields._connection is not connection
            or fields._transactions is not transactions
            or fields._ownership is not ownership
            or fields._principal != principal
        ):
            raise TransactionScopeError("Record fields belong to another native owner.")
        witness = (
            phase.checkpoint(scope)
            if phase is not None
            else transactions._observation_witness()
            if scope is None
            else transactions.phase_checkpoint(scope)
        )
        if witness is None:
            raise TransactionScopeError(
                "Record acquisition requires its original native observation."
            )
        try:
            self.require_readable()
            yield
        finally:
            if (
                store._connection is not connection
                or store._transactions is not transactions
                or transactions._connection is not connection
                or store._ownership is not ownership
                or store._principal_scope is not principal
                or (principal.principal_id, principal.private_space_id) != coordinates
                or getattr(transactions, "_storage_phase", None) is not phase
                or fields is not None
                and (
                    fields._connection is not connection
                    or fields._transactions is not transactions
                    or fields._ownership is not ownership
                    or fields._principal != principal
                )
            ):
                raise TransactionScopeError(
                    "Record acquisition replaced its original native owner."
                )
            if phase is not None:
                phase.require_unchanged(scope, witness)
            elif scope is None:
                if transactions._observation_witness() != witness:
                    raise TransactionScopeError(
                        "Record acquisition changed its original observation."
                    )
            else:
                transactions.require_phase_unchanged(scope, witness)

    def require_readable(self):
        if self.store._principal_scope is None or self.store._ownership is None:
            raise RecordFieldsIntegrityError("Private record page scope is required.")
        if self.engine == "sqlite":
            if not self.connection.in_transaction:
                raise RecordFieldsIntegrityError("Record page requires a coherent transaction.")
        elif self.engine == "postgresql":
            from psycopg.pq import TransactionStatus

            if self.connection.info.transaction_status != TransactionStatus.INTRANS:
                raise RecordFieldsIntegrityError("Record page requires a coherent transaction.")
        else:
            self.store._transactions.require_readable(self.connection)
        self.store._ownership.require_private_scope(self.store._principal_scope)


def chunks(values, size=100):
    for offset in range(0, len(values), size):
        yield values[offset : offset + size]
