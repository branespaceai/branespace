"""Native projection writes inside an already serialized Oracle transaction."""

from branespace.data_layer.oracle.database.statements import dml_parameters, execute


def _column(value):
    # Closed projection field names may coincide with native reserved words.
    return '"' + value.upper() + '"'


def _parameters(connection, values, clob_parameters, *, keys=()):
    # EMPTY_CLOB is a SQL value, not a client-owned temporary locator. Keep
    # nullable values as NULL and leave unusual key bindings on their old path.
    empty = frozenset(
        key
        for key in clob_parameters
        if key not in keys and type(values[key]) is str and values[key] == ""
    )
    values = dml_parameters(
        connection, values, tuple(key for key in clob_parameters if key not in empty)
    )
    parameters = {"field_" + key: value for key, value in values.items() if key not in empty}
    return values, parameters, empty


def _value(key, empty):
    return "EMPTY_CLOB()" if key in empty else ":field_" + key


def insert(connection, table, values, *, clob_parameters=()):
    # Table and column names are closed adapter constants. Values stay bound.
    values, parameters, empty = _parameters(connection, values, clob_parameters)
    return execute(
        connection,
        f"INSERT INTO {table} ({', '.join(_column(key) for key in values)}) "
        f"VALUES ({', '.join(_value(key, empty) for key in values)})",
        parameters,
    )


def project(connection, transactions, table, values, *, keys, clob_parameters=()):
    transactions.require_writable(connection)
    values, parameters, empty = _parameters(connection, values, clob_parameters, keys=keys)
    # Bind names also have native reserved words; never reuse a column name as
    # an unprefixed bind (for example :mode).
    assignments = ", ".join(
        f"{_column(key)}={_value(key, empty)}" for key in values if key not in keys
    )
    predicate = " AND ".join(f"{_column(key)}=:field_{key}" for key in keys)
    # UPDATE then INSERT uses the existing database writer exclusion. Keeping
    # large payloads in DML binds avoids Oracle SELECT/MERGE scalar bind limits.
    with transactions.savepoint():
        changed = execute(
            connection, f"UPDATE {table} SET {assignments} WHERE {predicate}", parameters
        )
        if changed == 0:
            insert(connection, table, values, clob_parameters=tuple(empty))
        elif changed != 1:
            raise ValueError("Oracle projection identity is ambiguous.")


def update_matching(connection, table, values, *, expected, clob_parameters=()):
    """Update a known row only while its identity and prior state still match."""
    values, parameters, empty = _parameters(connection, values, clob_parameters)
    assignments = ", ".join(f"{_column(key)}={_value(key, empty)}" for key in values)
    parameters.update({"prior_" + key: value for key, value in expected.items()})
    predicate = " AND ".join(f"{_column(key)}=:prior_{key}" for key in expected)
    return execute(connection, f"UPDATE {table} SET {assignments} WHERE {predicate}", parameters)
