"""One bounded IVF index recipe and owner-scoped native catalog reconciliation."""

from branespace.data_layer.oracle.database.statements import row, rows
from branespace.data_layer.oracle.models.native_vector_layout import INDEX_RECIPE, layout_name
from branespace.kernel.ports.relevance.native_vector_layouts import NativeVectorLayoutUnavailable


def index_name(job_id):
    return layout_name(job_id) + "_A"


def create_index_sql(request):
    return create_ivf_index_sql(
        table=layout_name(request.job_id), index=index_name(request.job_id), recipe=INDEX_RECIPE
    )


def create_ivf_index_sql(*, table, index, recipe):
    return (
        f'CREATE VECTOR INDEX "{index}" '
        f'ON "{table}" (vector_data) '
        "ORGANIZATION NEIGHBOR PARTITIONS DISTANCE COSINE "
        f"WITH TARGET ACCURACY {recipe['target_accuracy']} "
        f"PARAMETERS(TYPE IVF, NEIGHBOR PARTITIONS {recipe['neighbor_partitions']}) "
        "PARALLEL 1 ONLINE"
    )


def inspect_index(connection, request):
    """Only absence returns False; partial or changed native definitions fail."""
    return inspect_ivf_index(
        connection,
        table=layout_name(request.job_id),
        index=index_name(request.job_id),
        recipe=INDEX_RECIPE,
    )


def inspect_ivf_index(connection, *, table, index, recipe, empty_at_build=None):
    name = index
    objects = rows(
        connection,
        "SELECT object_type,status FROM user_objects WHERE object_name=:name",
        {"name": name},
    )
    if not objects:
        return False
    expected = {"object_type": "INDEX", "status": "VALID"}
    if objects != (expected,):
        raise NativeVectorLayoutUnavailable("Native vector index object differs from its intent.")
    actual = row(
        connection,
        "SELECT table_name,index_type,index_subtype,status,visibility,uniqueness,degree "
        "FROM user_indexes WHERE index_name=:name",
        {"name": name},
    )
    if (
        actual is None
        or {key: value for key, value in actual.items() if key != "degree"}
        != {
            "table_name": table,
            "index_type": "VECTOR",
            "index_subtype": "NEIGHBOR_PARTITIONS_IVF",
            "status": "VALID",
            "visibility": "VISIBLE",
            "uniqueness": "NONUNIQUE",
        }
        or actual["degree"].strip() != "1"
    ):
        raise NativeVectorLayoutUnavailable("Native vector index catalog differs from its intent.")
    columns = rows(
        connection,
        "SELECT table_name,column_name,column_position FROM user_ind_columns "
        "WHERE index_name=:name ORDER BY column_position",
        {"name": name},
    )
    if columns != ({"table_name": table, "column_name": "VECTOR_DATA", "column_position": 1},):
        raise NativeVectorLayoutUnavailable("Native vector index column differs from its intent.")
    # GET_DDL('INDEX', ...) omits vector semantics. The vector-specific object
    # type exposes the actual metric/algorithm/accuracy/target partition count.
    # Read only the connected owner's exact index. Never execute returned DDL.
    metadata = row(
        connection,
        "SELECT DBMS_METADATA.GET_DDL('VECTOR_INDEX',:name) AS definition FROM dual",
        {"name": name},
    )["definition"]
    require_ivf_recipe(
        metadata,
        row(connection, "SELECT USER AS name FROM dual")["name"],
        table=table,
        index=name,
        recipe=recipe,
        empty=(
            row(connection, f'SELECT 1 FROM "{table}" FETCH FIRST 1 ROW ONLY') is None
            if empty_at_build is None
            else empty_at_build
        ),
    )
    return True


def require_index_recipe(metadata, owner, job_id, *, empty):
    require_ivf_recipe(
        metadata,
        owner,
        table=layout_name(job_id),
        index=index_name(job_id),
        recipe=INDEX_RECIPE,
        empty=empty,
    )


def require_ivf_recipe(metadata, owner, *, table, index, recipe, empty):
    name = index
    expected_ddl = (
        f'CREATE VECTOR INDEX "{owner}"."{name}" ON "{owner}"."{table}" ("VECTOR_DATA") '
        "ORGANIZATION NEIGHBOR PARTITIONS WITH DISTANCE COSINE "
        f"WITH TARGET ACCURACY {recipe['target_accuracy']} "
        f"PARAMETERS (TYPE IVF, NEIGHBOR PARTITIONS {recipe['neighbor_partitions']}) PARALLEL 1"
    )
    accepted = {"".join(expected_ddl.split())}
    if empty:
        # Oracle 23.26.3 rewrites the target to one partition for an empty
        # table. Never admit that normalization for a populated generation.
        accepted.add(
            "".join(
                expected_ddl.replace(
                    f"NEIGHBOR PARTITIONS {recipe['neighbor_partitions']}",
                    f"NEIGHBOR PARTITIONS {recipe['empty_catalog_partitions']}",
                ).split()
            )
        )
    if (
        type(metadata) is not str
        or len(metadata.encode("utf-8")) > 16_384
        or "".join(metadata.split()) not in accepted
    ):
        raise NativeVectorLayoutUnavailable("Native vector index recipe differs from its intent.")
