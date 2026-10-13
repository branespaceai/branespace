"""Native projection writes inside an already serialized Oracle transaction."""

from oracledb import DB_TYPE_CLOB

from branespace.data_layer.oracle.database.statements import execute


def _column(value):
    # Closed projection field names may coincide with native reserved words.
    return '"' + value.upper() + '"'


def insert(connection, table, values):
    # Table and column names are closed adapter constants. Values stay bound.
    return execute(
        connection,
        f"INSERT INTO {table} ({', '.join(_column(key) for key in values)}) "
        f"VALUES ({', '.join(':field_' + key for key in values)})",
        {"field_" + key: value for key, value in values.items()},
    )


def project(connection, transactions, table, values, *, keys, clob_parameters=()):
    transactions.require_writable(connection)
    # An empty CLOB is distinct from NULL. A plain empty Python string bound as
    # VARCHAR2 would erase that distinction even when the destination is CLOB.
    values = values | {
        key: connection.createlob(DB_TYPE_CLOB, values[key])
        for key in clob_parameters
        if values[key] is not None
    }
    # Bind names also have native reserved words; never reuse a column name as
    # an unprefixed bind (for example :mode).
    assignments = ", ".join(f"{_column(key)}=:field_{key}" for key in values if key not in keys)
    predicate = " AND ".join(f"{_column(key)}=:field_{key}" for key in keys)
    parameters = {"field_" + key: value for key, value in values.items()}
    # UPDATE then INSERT uses the existing database writer exclusion. Keeping
    # large payloads in DML binds avoids Oracle SELECT/MERGE scalar bind limits.
    with transactions.savepoint():
        changed = execute(
            connection, f"UPDATE {table} SET {assignments} WHERE {predicate}", parameters
        )
        if changed == 0:
            insert(connection, table, values)
        elif changed != 1:
            raise ValueError("Oracle projection identity is ambiguous.")
