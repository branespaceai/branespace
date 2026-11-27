"""Persist one canonical resource event's three compare-and-set projections in its append savepoint."""

import json

from branespace.data_layer.common.authorization_journal.ceremony.projection.access import (
    native_access_current,
)

from .current_facts import CURRENT_COLUMNS
from .current_projection import (
    BINDING_COLUMNS,
    BINDINGS,
    CURRENT,
    GLOBAL,
    _change_statement,
    _persist,
)
from .resource_custody import OAuthResourceUseUnavailable

_COLUMNS = (
    (CURRENT, CURRENT_COLUMNS),
    (BINDINGS, BINDING_COLUMNS),
    (GLOBAL, ("singleton", "last_event_id", "last_sequence")),
)


def persist_resource_event(access, changes):
    if not native_access_current():
        for change in changes:
            _persist(access, *change)
        return
    try:
        _write_native(access, changes)
    except Exception as error:
        if "Resource projection changed" in str(error):
            raise OAuthResourceUseUnavailable from error
        raise


def _write_native(access, changes):
    if access.dialect in ("sqlite", "mysql"):
        documents = []
        for (table, before, after), (expected, fields) in zip(changes, _COLUMNS, strict=True):
            if table != expected:
                raise OAuthResourceUseUnavailable
            for row in (before, after):
                documents.append(
                    None
                    if row is None
                    else json.dumps([row[key] for key in fields], separators=(",", ":"))
                )
        parameters = {"r" + str(index): value for index, value in enumerate(documents)}
        bindings = ",".join(map(access.bind, parameters))
        sql = (
            "INSERT INTO oauth_resource_projection_commands VALUES ("
            if access.dialect == "sqlite"
            else "CALL core_project_oauth_resource_event("
        )
        access.write(sql + bindings + ")", parameters)
        return

    statements, parameters = [], {}
    for index, (table, before, after) in enumerate(changes):
        if access.dialect == "sqlserver":
            table = "[__core__].[" + table + "]"
        sql, binds = _change_statement(access, table, before, after, f"r{index}_")
        parameters.update(binds)
        statements.append(sql)
    if access.dialect == "postgresql":
        ctes = [f"change_{i} AS ({sql} RETURNING 1)" for i, sql in enumerate(statements)]
        counts = ",".join(f"(SELECT COUNT(*) FROM change_{i}) AS n{i}" for i in range(len(ctes)))
        rows = access.read("WITH " + ",".join(ctes) + " SELECT " + counts, parameters, 1)
        if len(rows) != 1 or any(rows[0][f"n{i}"] != 1 for i in range(len(ctes))):
            raise OAuthResourceUseUnavailable
        return
    if access.dialect == "oracle":
        check = "; IF SQL%ROWCOUNT<>1 THEN RAISE_APPLICATION_ERROR(-20001,'Resource projection changed'); END IF;"
        access.write("BEGIN " + " ".join(sql + check for sql in statements) + " END;", parameters)
        return
    if access.dialect == "sqlserver":
        check = "; IF @@ROWCOUNT<>1 THROW 50001,'Resource projection changed',1;"
        applied = access.read(
            " ".join(sql + check for sql in statements) + " SELECT 1 AS applied", parameters, 1
        )
        if len(applied) != 1 or applied[0]["applied"] != 1:
            raise OAuthResourceUseUnavailable
        return
    raise OAuthResourceUseUnavailable
