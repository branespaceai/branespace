"""Native MySQL projection writes under the selected session's writer exclusion."""

from branespace.data_layer.mysql.database.statements import execute


def _column(value):
    return "`" + value + "`"


def insert(connection, table, values):
    return execute(
        connection,
        f"INSERT INTO {table} ({', '.join(_column(key) for key in values)}) "
        f"VALUES ({', '.join('%(field_' + key + ')s' for key in values)})",
        {"field_" + key: value for key, value in values.items()},
    )


def project(connection, transactions, table, values, *, keys):
    transactions.require_writable(connection)
    assignments = ", ".join(f"{_column(key)}=%(field_{key})s" for key in values if key not in keys)
    predicate = " AND ".join(f"{_column(key)}=%(field_{key})s" for key in keys)
    parameters = {"field_" + key: value for key, value in values.items()}
    with transactions.savepoint():
        # CLIENT_FOUND_ROWS is fixed on connection creation. Zero means absence,
        # including when an existing row would have unchanged projected values.
        changed = execute(
            connection, f"UPDATE {table} SET {assignments} WHERE {predicate}", parameters
        )
        if changed == 0:
            insert(connection, table, values)
        elif changed != 1:
            raise ValueError("MySQL projection identity is ambiguous.")


def update_matching(connection, table, values, *, expected):
    """Update a known row only while its identity and prior state still match."""
    parameters = {"field_" + key: value for key, value in values.items()}
    assignments = ", ".join(f"{_column(key)}=%(field_{key})s" for key in values)
    parameters.update({"prior_" + key: value for key, value in expected.items()})
    predicate = " AND ".join(f"{_column(key)}=%(prior_{key})s" for key in expected)
    return execute(connection, f"UPDATE {table} SET {assignments} WHERE {predicate}", parameters)
