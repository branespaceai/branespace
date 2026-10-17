"""Bounded ordered HNSW execution shared by message and Memory nominations."""

from contextlib import contextmanager

from psycopg import sql

from branespace.kernel.ports.relevance.native_vector_layouts import NativeVectorLayoutUnavailable


@contextmanager
def query_settings(connection):
    # Savepoint rollback restores all planner/index settings without disturbing
    # the caller's snapshot or leaking tuning into subsequent storage operations.
    connection.execute("SAVEPOINT native_vector_query")
    try:
        connection.execute("SET LOCAL enable_seqscan=off")
        connection.execute("SET LOCAL plan_cache_mode=force_custom_plan")
        connection.execute("SET LOCAL hnsw.ef_search=64")
        connection.execute("SET LOCAL hnsw.iterative_scan='strict_order'")
        connection.execute("SET LOCAL hnsw.max_scan_tuples=20000")
        connection.execute("SET LOCAL hnsw.scan_mem_multiplier=1")
        connection.execute("SET LOCAL work_mem='4MB'")
        yield
    finally:
        connection.execute("ROLLBACK TO SAVEPOINT native_vector_query")
        connection.execute("RELEASE SAVEPOINT native_vector_query")


def require_ordered_plan(connection, statement, parameters, table):
    plan = connection.execute(sql.SQL("EXPLAIN (FORMAT JSON) ") + statement, parameters).fetchone()[
        "QUERY PLAN"
    ][0]["Plan"]
    # The source check remains a correlated filter (OFFSET 0 prevents conversion
    # to a hash semi-join). The bound must directly drive an ordered HNSW scan.
    children = plan.get("Plans", ())
    native = children[0] if plan.get("Node Type") == "Limit" and children else {}
    if (
        native.get("Node Type") != "Index Scan"
        or native.get("Index Name") != table + "_a"
        or native.get("Relation Name") != table
        or not native.get("Order By")
    ):
        raise NativeVectorLayoutUnavailable(
            "The native vector query did not select its bounded, ordered HNSW index."
        )
