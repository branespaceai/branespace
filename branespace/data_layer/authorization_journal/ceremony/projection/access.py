"""Explicit native statement access supplied by each admitted ceremony adapter."""

from branespace.kernel.ports.external_authorizations.ceremonies import (
    AuthorizationCeremonyUnavailable,
)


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
        raise AuthorizationCeremonyUnavailable
    return statements


class ProjectionAccess:
    """No transaction ownership; the enclosing adapter owns every statement."""

    def __init__(self, connection, dialect, event):
        self.connection, self.dialect, self.event = connection, dialect, event
        self.statements = _native_statements(dialect)

    def bind(self, name):
        if not name.isidentifier():
            raise AuthorizationCeremonyUnavailable
        return f":{name}" if self.dialect in ("sqlite", "oracle") else f"%({name})s"

    def read(self, statement, parameters, maximum_rows, *, clob_parameters=()):
        if type(maximum_rows) is not int or maximum_rows < 1:
            raise AuthorizationCeremonyUnavailable
        if self.statements is not None:
            # Native current queries impose their own SQL result bound before
            # these established cursor helpers materialize the result.
            options = {"clob_parameters": clob_parameters} if self.dialect == "oracle" else {}
            result = self.statements.rows(self.connection, statement, parameters, **options)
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
            raise AuthorizationCeremonyUnavailable
        return result

    def write(self, statement, parameters):
        if self.statements is not None:
            return self.statements.execute(self.connection, statement, parameters)
        cursor = self.connection.execute(statement, parameters)
        try:
            return cursor.rowcount
        finally:
            cursor.close()


def current_projection(journal, *, dialect, event):
    from .owner import CurrentCeremonyProjection

    access = ProjectionAccess(journal._db, dialect, event)
    return CurrentCeremonyProjection(
        journal,
        read=access.read,
        write=access.write,
        event=access.event,
        bind=access.bind,
        dialect=dialect,
    )


def ordinary_projection(journal, *, dialect, event, _history=False):
    """Reuse requires this exact native owner; full audit can retain its writer."""
    from types import MethodType

    from .graph import CurrentCeremonyGraph
    from .owner import CurrentCeremonyProjection

    projection = journal._projection
    if (
        type(projection) is not CurrentCeremonyProjection
        or type(projection._read) is not MethodType
    ):
        return False
    access = projection._read.__self__
    if (
        type(access) is not ProjectionAccess
        or access.connection is not journal._db
        or access.event is not event
        or vars(access)
        != {
            "connection": journal._db,
            "dialect": dialect,
            "event": event,
            "statements": _native_statements(dialect),
        }
    ):
        return False
    graph = projection._graph
    scope, depth, entries = None, 0, {}
    if _history and projection._scope is not None:
        scope, depth, entries = projection._scope, projection._depth, projection._entries
        if type(depth) is not int or depth < 1 or type(entries) is not dict:
            return False
        journal._transactions.require_active_for_connection(scope, connection=journal._db)
    return (
        type(graph) is CurrentCeremonyGraph
        and graph._journal is journal
        and projection._journal is journal
        and projection._event is event
        and all(
            getattr(projection, name) is None
            for name in (
                "_observed_phase",
                "_source_phase",
                "_observed_authority",
                "_observed_inputs",
                "_observed_idle",
                "_observed_evidence",
            )
        )
        and vars(graph)
        == {"_journal": journal, "_read": access.read, "_bind": access.bind, "_dialect": dialect}
        and vars(projection)
        == {
            "_journal": journal,
            "_read": access.read,
            "_write": access.write,
            "_event": event,
            "_bind": access.bind,
            "_dialect": dialect,
            "_scope": scope,
            "_depth": depth,
            "_entries": entries,
            "_observed_phase": None,
            "_source_phase": None,
            "_observed_authority": None,
            "_observed_inputs": None,
            "_observed_idle": None,
            "_observed_used_subjects": set(),
            "_observed_evidence": None,
            "_graph": graph,
        }
    )
