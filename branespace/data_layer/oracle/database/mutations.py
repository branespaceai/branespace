"""Native DML readback under the caller's serialized Oracle writer."""

from branespace.data_layer.oracle.database.statements import execute, row


def mutate_returning(
    connection,
    transactions,
    statement,
    parameters,
    *,
    select,
    select_bindings,
    deleting=False,
    clob_parameters=(),
):
    """Return the exact affected projection without releasing writer custody.

    The caller supplies closed native statements and bound coordinates. Oracle
    uses a separate projection read; the existing writer lock
    keeps the predicate, mutation and readback in one serialization interval.
    """
    transactions.require_writable(connection)
    parameters = {str(index): value for index, value in enumerate(parameters, 1)}
    select_parameters = {name: parameters[name] for name in select_bindings}
    with transactions.savepoint():
        before = row(connection, select, select_parameters) if deleting else None
        changed = execute(connection, statement, parameters, clob_parameters=clob_parameters)
        if changed == 0:
            return None
        if changed != 1:
            raise ValueError("Oracle mutation affected an ambiguous projection.")
        result = before if deleting else row(connection, select, select_parameters)
        if result is None:
            raise ValueError("Oracle mutation readback is unavailable.")
        return result
