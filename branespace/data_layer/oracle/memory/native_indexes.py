"""Adapter-owned Memory IVF recipe; no plugin-provided SQL or object names."""

from branespace.data_layer.oracle.models.native_vector_indexes import (
    create_ivf_index_sql,
    inspect_ivf_index,
)
from branespace.data_layer.oracle.models.native_vector_layout import (
    INDEX_DIGEST,
    INDEX_KIND,
    INDEX_RECIPE,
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
