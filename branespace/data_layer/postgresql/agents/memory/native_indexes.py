"""The same bounded PostgreSQL HNSW recipe for the distinct Memory corpus."""

from psycopg import sql

from branespace.data_layer.postgresql.models.native_vector_catalog import inspect_native_index
from branespace.data_layer.postgresql.models.native_vector_layout import (
    INDEX_DIGEST,
    INDEX_KIND,
    INDEX_RECIPE,
)


def recipe_identity():
    return {
        "index_kind_id": INDEX_KIND,
        "index_kind_digest": INDEX_DIGEST,
        "index_recipe": INDEX_RECIPE,
    }


def index_name(table):
    return table + "_a"


def inspect_index(connection, table):
    return inspect_native_index(connection, table, vector_column=5)


def create_index_sql(table, extension_schema):
    return sql.SQL(
        "CREATE INDEX {} ON {} USING hnsw (vector_data {}.vector_cosine_ops) WITH (m=16,ef_construction=64)"
    ).format(
        sql.Identifier(index_name(table)), sql.Identifier(table), sql.Identifier(extension_schema)
    )


def bound_build(connection):
    connection.execute("SET statement_timeout=60000")
    connection.execute("SET maintenance_work_mem='64MB'")
    connection.execute("SET max_parallel_maintenance_workers=0")
