"""Explicit native statement access for the routing Profile projection owner."""

from branespace.kernel.domain.substrate.objects import ObjectStoreIntegrityError


def _native_statements(dialect):
    if dialect == "mysql":
        from branespace.data_layer.mysql.database import statements
    elif dialect == "oracle":
        from branespace.data_layer.oracle.database import statements
    elif dialect == "sqlserver":
        from branespace.data_layer.sqlserver.database import statements
    elif dialect in ("sqlite", "postgresql"):
        return None
    else:
        raise ObjectStoreIntegrityError("Routing Profile storage dialect is unavailable.")
    return statements


def _types(dialect):
    # These are the five admitted native implementations, selected by their
    # concrete adapter. No feature provider or caller supplies an import path.
    if dialect == "sqlite":
        from branespace.data_layer.sqlite.agents.routing_presets.fields import RoutingProfileFields
        from branespace.data_layer.sqlite.substrate.events.store import event_from_row as event
        from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork

        unit_of_work = SQLiteUnitOfWork
    elif dialect == "postgresql":
        from branespace.data_layer.postgresql.agents.profiles.routing_fields import (
            RoutingProfileFields,
        )
        from branespace.data_layer.postgresql.substrate.events import _event as event
        from branespace.data_layer.postgresql.transactions.unit_of_work import PostgreSQLUnitOfWork

        unit_of_work = PostgreSQLUnitOfWork
    elif dialect == "oracle":
        from branespace.data_layer.oracle.agents.profiles.routing_fields import RoutingProfileFields
        from branespace.data_layer.oracle.substrate.events import _event as event
        from branespace.data_layer.oracle.transactions.unit_of_work import OracleUnitOfWork

        unit_of_work = OracleUnitOfWork
    elif dialect == "mysql":
        from branespace.data_layer.mysql.agents.profiles.routing_fields import RoutingProfileFields
        from branespace.data_layer.mysql.substrate.events import _event as event
        from branespace.data_layer.mysql.transactions.unit_of_work import MySQLUnitOfWork

        unit_of_work = MySQLUnitOfWork
    elif dialect == "sqlserver":
        from branespace.data_layer.sqlserver.agents.profiles.routing_fields import (
            RoutingProfileFields,
        )
        from branespace.data_layer.sqlserver.substrate.events import _event as event
        from branespace.data_layer.sqlserver.transactions.unit_of_work import SQLServerUnitOfWork

        unit_of_work = SQLServerUnitOfWork
    else:
        raise ObjectStoreIntegrityError("Routing Profile storage dialect is unavailable.")
    return RoutingProfileFields, unit_of_work, event


def components(connection, dialect):
    fields_type, unit_of_work, _ = _types(dialect)
    transactions = unit_of_work(connection)
    return fields_type(connection, transactions), transactions


class RoutingAccess:
    """The enclosing adapter retains transaction ownership and native semantics."""

    def __init__(self, connection, dialect):
        self.connection, self.dialect = connection, dialect
        self.event = _types(dialect)[2]
        self.statements = _native_statements(dialect)

    def bind(self, name):
        if not name.isidentifier():
            raise ObjectStoreIntegrityError("Routing Profile statement binding is invalid.")
        return f":{name}" if self.dialect in ("sqlite", "oracle") else f"%({name})s"

    def read(self, statement, parameters, maximum_rows):
        if type(maximum_rows) is not int or maximum_rows < 1:
            raise ObjectStoreIntegrityError("Routing Profile read bound is invalid.")
        if self.statements is not None:
            # Callers bound native SQL before these established cursor helpers
            # materialize it; this check also rejects a mismatched query shape.
            result = self.statements.rows(self.connection, statement, parameters)
        else:
            cursor = self.connection.execute(statement, parameters)
            try:
                names = tuple(column[0] for column in cursor.description)
                result = tuple(
                    dict(row) if hasattr(row, "keys") else dict(zip(names, row, strict=True))
                    for row in cursor.fetchmany(maximum_rows + 1)
                )
            finally:
                cursor.close()
        if len(result) > maximum_rows:
            raise ObjectStoreIntegrityError("Routing Profile read exceeded its bound.")
        return result

    def write(self, statement, parameters):
        if self.statements is not None:
            return self.statements.execute(self.connection, statement, parameters)
        cursor = self.connection.execute(statement, parameters)
        try:
            return cursor.rowcount
        finally:
            cursor.close()
