"""Adapter-owned Memory IVF recipe; no plugin-provided SQL or object names."""

from branespace.data_layer.oracle.models.native_vector_indexes import (
    create_ivf_index_sql,
    inspect_ivf_index,
)
from branespace.data_layer.oracle.models.native_vector_layout import (
    IVF_INDEX_DIGEST as INDEX_DIGEST,
)
from branespace.data_layer.oracle.models.native_vector_layout import (
    IVF_INDEX_KIND as INDEX_KIND,
)
from branespace.data_layer.oracle.models.native_vector_layout import (
    IVF_INDEX_RECIPE as INDEX_RECIPE,
)


def recipe_identity():
    return {"index_kind_id": INDEX_KIND, "index_kind_digest": INDEX_DIGEST}


def index_name(table):
    return table + "_A"


def create_index_sql(table):
    return create_ivf_index_sql(table=table, index=index_name(table), recipe=INDEX_RECIPE)


def inspect_index(connection, table, *, empty_at_build=False):
    return inspect_ivf_index(
        connection,
        table=table,
        index=index_name(table),
        recipe=INDEX_RECIPE,
        empty_at_build=empty_at_build,
    )


def require_readable_index(connection, table, dimensions):
    """Settle only fresh read snapshots after DDL, never replay construction."""
    import time
    from array import array

    from oracledb import DatabaseError

    from branespace.data_layer.oracle.database.statements import rows
    from branespace.data_layer.oracle.transactions.unit_of_work import OracleUnitOfWork
    from branespace.kernel.ports.memory.native_vector_layouts import (
        MemoryNativeVectorReadinessUnavailable,
    )

    deadline = time.monotonic() + 5
    previous_timeout = connection.call_timeout
    transactions = OracleUnitOfWork(connection, readonly=True)
    statement = (
        f"SELECT /*+ IVF_ITERATION VECTOR_INDEX_TRANSFORM(v {index_name(table)} "
        f'PRE_FILTER_WITHOUT_JOIN_BACK) */ 1 FROM "{table}" v '
        "ORDER BY VECTOR_DISTANCE(v.vector_data,:query,COSINE) "
        f"FETCH FIRST 1 TO 1 ROWS ONLY WITH TARGET ACCURACY {INDEX_RECIPE['target_accuracy']}"
    )
    try:
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise MemoryNativeVectorReadinessUnavailable(
                    "Memory native index read readiness timed out."
                )
            connection.call_timeout = max(1, int(remaining * 1000))
            try:
                with transactions.read_snapshot():
                    rows(connection, statement, {"query": array("f", [1] + [0] * (dimensions - 1))})
                return
            except DatabaseError as error:
                code = getattr(error.args[0], "code", None) if error.args else None
                if code != 1466 or time.monotonic() >= deadline:
                    raise MemoryNativeVectorReadinessUnavailable(
                        "Memory native index read readiness failed."
                    ) from error
                time.sleep(min(0.05, max(0, deadline - time.monotonic())))
            except Exception as error:
                raise MemoryNativeVectorReadinessUnavailable(
                    "Memory native index read readiness failed."
                ) from error
    finally:
        connection.call_timeout = previous_timeout
