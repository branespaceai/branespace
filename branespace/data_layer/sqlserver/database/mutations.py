"""Native DML readback under the caller's serialized SQL Server writer."""

from branespace.data_layer.sqlserver.database.statements import execute, row, rows


def write_and_read(connection, statement, parameters, *, select):
    """Execute one DML and its post-trigger readback in the same ODBC submission."""
    # The two predicates are distinct: a conditional UPDATE can touch zero
    # rows even when the selected projection exists. Capture the mutation's
    # count immediately. The scalar header also distinguishes a missing row.
    result = rows(
        connection,
        statement + "; DECLARE @affected int=@@ROWCOUNT; "
        "SELECT @affected AS core_write_count, found.* FROM (SELECT 1 AS anchor) h "
        "OUTER APPLY (SELECT checked.*,1 AS core_projection_present FROM ("
        + select
        + ") checked WHERE @affected=1) found",
        parameters,
    )
    if len(result) == 1:
        values = result[0]
        affected = values.pop("core_write_count")
        present = values.pop("core_projection_present")
        if affected == 0:
            return None
        if affected == 1 and present == 1:
            return values
    raise ValueError("SQL Server mutation returned an incomplete or ambiguous projection.")


def mutate_returning(
    connection,
    transactions,
    statement,
    parameters,
    *,
    select,
    select_bindings,
    deleting=False,
):
    """Return the exact affected projection without releasing writer custody.

    The caller supplies closed native statements and bound coordinates. Reads
    after a mutation include trigger effects under the original writer lock.
    """
    transactions.require_writable(connection)
    parameters = {str(index): value for index, value in enumerate(parameters, 1)}
    select_parameters = {name: parameters[name] for name in select_bindings}
    with transactions.savepoint():
        if not deleting:
            return write_and_read(connection, statement, parameters, select=select)
        before = row(connection, select, select_parameters)
        changed = execute(connection, statement, parameters)
        if changed == 0:
            return None
        if changed != 1:
            raise ValueError("SQL Server mutation affected an ambiguous projection.")
        if before is None:
            raise ValueError("SQL Server mutation readback is unavailable.")
        return before
