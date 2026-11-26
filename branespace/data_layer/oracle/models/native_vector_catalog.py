"""Reconcile exact native definitions, not just object names or old receipts."""

import re

from branespace.data_layer.oracle.database.statements import row, rows
from branespace.data_layer.oracle.models.native_vector_indexes import index_name, inspect_index
from branespace.data_layer.oracle.models.native_vector_layout import layout_name
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.ports.relevance.native_vector_layouts import NativeVectorLayoutUnavailable


def _require(condition):
    if not condition:
        raise NativeVectorLayoutUnavailable("Native vector layout catalog differs from its intent.")


def _condition(value):
    # Normalize SQL tokens, never the case-sensitive UUID string literal.
    parts = (value or "").split("'")
    return "'".join(
        "".join(part.replace('"', "").split()).upper() if i % 2 == 0 else part
        for i, part in enumerate(parts)
    )


def inspect_layout(connection, request, *, allow_index=False):
    """Return False only for absence; any partial/conflicting definition fails."""
    origin = row(
        connection,
        "SELECT scope_digest FROM relevance_native_vector_slots WHERE origin_job_id=:job",
        {"job": request.job_id},
    )
    if origin is None:
        raise NativeVectorLayoutUnavailable("Native slot origin is unavailable.")
    return inspect_definition(
        connection,
        table=layout_name(request.job_id),
        columns=(
            ("SCOPE_DIGEST", "VARCHAR2", 71),
            ("MESSAGE_ID", "VARCHAR2", 36),
            ("ARTIFACT_DIGEST", "VARCHAR2", 71),
            ("VECTOR_DATA", "VECTOR", request.vector_space.dimensions),
        ),
        checks={
            "S": "SCOPE_DIGEST IS NOT NULL",
            "M": "MESSAGE_ID IS NOT NULL",
            "A": "ARTIFACT_DIGEST IS NOT NULL",
            "V": "VECTOR_DATA IS NOT NULL",
            "C": "SCOPE_DIGEST='" + origin["scope_digest"] + "'",
        },
        key_columns=("SCOPE_DIGEST", "MESSAGE_ID"),
        referenced_table=None,
        foreign_keys={
            "F": (
                "RELEVANCE_VECTOR_PAYLOADS",
                ("ARTIFACT_DIGEST", "MESSAGE_ID"),
                ("ARTIFACT_DIGEST", "VERSION_ID"),
                "CASCADE",
            ),
            "G": (
                "RELEVANCE_VECTOR_ARTIFACTS",
                ("ARTIFACT_DIGEST", "SCOPE_DIGEST"),
                ("ARTIFACT_DIGEST", "SCOPE_DIGEST"),
                "NO ACTION",
            ),
        },
        vector_index_name=index_name(request.job_id) if allow_index else None,
        inspect_vector_index=lambda: inspect_index(connection, request),
    )


def inspect_definition(
    connection,
    *,
    table,
    columns,
    checks,
    key_columns,
    referenced_table,
    foreign_keys=None,
    vector_index_name=None,
    inspect_vector_index=None,
):
    """Adapter-owned definitions only; this is not a plugin catalog API."""
    if foreign_keys is None:
        foreign_keys = {"F": (referenced_table, key_columns, key_columns, "CASCADE")}
    objects = rows(
        connection,
        "SELECT object_type,status FROM user_objects WHERE object_name=:name",
        {"name": table},
    )
    if not objects:
        return False
    _require(objects == ({"object_type": "TABLE", "status": "VALID"},))
    _require(
        row(
            connection,
            "SELECT temporary,partitioned,iot_type,nested,secondary FROM user_tables WHERE table_name=:name",
            {"name": table},
        )
        == {
            "temporary": "N",
            "partitioned": "NO",
            "iot_type": None,
            "nested": "NO",
            "secondary": "N",
        }
    )
    actual_columns = rows(
        connection,
        "SELECT column_name,data_type,char_length,char_used,nullable,hidden_column,"
        "virtual_column,default_length,vector_info,data_precision,data_scale "
        "FROM user_tab_cols WHERE table_name=:name "
        "ORDER BY column_id",
        {"name": table},
    )
    _require(len(actual_columns) == len(columns))
    for column, (name, kind, size) in zip(actual_columns, columns, strict=True):
        _require(
            column["column_name"] == name
            and column["nullable"] == "N"
            and column["hidden_column"] == "NO"
            and column["virtual_column"] == "NO"
            and column["default_length"] is None
        )
        if kind == "VARCHAR2":
            _require(
                column["data_type"] == "VARCHAR2"
                and column["char_length"] == size
                and column["char_used"] == "C"
                and column["vector_info"] is None
            )
        elif kind == "NUMBER":
            _require(
                column["data_type"] == "NUMBER"
                and column["data_precision"] == size
                and column["data_scale"] == 0
                and column["vector_info"] is None
            )
        else:
            _require(kind == "VECTOR")
            _require(
                column["data_type"] == "VECTOR"
                and column["vector_info"] == f"VECTOR({size},FLOAT32,DENSE)"
            )
    constraints = rows(
        connection,
        "SELECT c.constraint_name,c.constraint_type,c.status,c.validated,c.deferrable,"
        "c.delete_rule,c.search_condition_vc,r.table_name AS referenced_table,"
        "r.owner AS referenced_owner,r.constraint_name AS referenced_constraint "
        "FROM user_constraints c LEFT JOIN all_constraints r "
        "ON r.owner=c.r_owner AND r.constraint_name=c.r_constraint_name "
        "WHERE c.table_name=:name",
        {"name": table},
    )
    by_name = {item["constraint_name"]: item for item in constraints}
    _require(set(by_name) == {table + "_" + suffix for suffix in (*checks, "P", *foreign_keys)})
    for item in constraints:
        _require(
            item["status"] == "ENABLED"
            and item["validated"] == "VALIDATED"
            and item["deferrable"] == "NOT DEFERRABLE"
        )
    for suffix, condition in checks.items():
        item = by_name[table + "_" + suffix]
        _require(item["constraint_type"] == "C")
        _require(_condition(item["search_condition_vc"]) == _condition(condition))
    _require(by_name[table + "_P"]["constraint_type"] == "P")

    def constraint_columns(name):
        return tuple(
            item["column_name"]
            for item in rows(
                connection,
                "SELECT column_name FROM user_cons_columns WHERE constraint_name=:name ORDER BY position",
                {"name": name},
            )
        )

    _require(constraint_columns(table + "_P") == key_columns)
    namespace = row(connection, "SELECT USER AS name FROM dual")["name"]
    for suffix, (target, local_columns, target_columns, deletion) in foreign_keys.items():
        foreign = by_name[table + "_" + suffix]
        _require(
            foreign["constraint_type"] == "R"
            and foreign["referenced_table"] == target
            and foreign["referenced_owner"] == namespace
            and foreign["delete_rule"] == deletion
        )
        _require(constraint_columns(table + "_" + suffix) == local_columns)
        _require(constraint_columns(foreign["referenced_constraint"]) == target_columns)
    indexes = rows(
        connection,
        "SELECT index_name,index_type,uniqueness,status FROM user_indexes WHERE table_name=:name",
        {"name": table},
    )
    vector_lobs = rows(
        connection,
        "SELECT index_name FROM user_lobs WHERE table_name=:name AND column_name='VECTOR_DATA'",
        {"name": table},
    )
    _require(len(vector_lobs) == 1)
    _require(
        {
            "index_name": vector_lobs[0]["index_name"],
            "index_type": "LOB",
            "uniqueness": "UNIQUE",
            "status": "VALID",
        }
        in indexes
    )
    indexes = tuple(item for item in indexes if item["index_name"] != vector_lobs[0]["index_name"])
    if vector_index_name is not None and any(
        item["index_name"] == vector_index_name for item in indexes
    ):
        _require(inspect_vector_index())
        indexes = tuple(item for item in indexes if item["index_name"] != vector_index_name)
    _require(
        indexes
        == (
            {
                "index_name": table + "_P",
                "index_type": "NORMAL",
                "uniqueness": "UNIQUE",
                "status": "VALID",
            },
        )
    )
    _require(
        row(connection, "SELECT 1 FROM user_triggers WHERE table_name=:name", {"name": table})
        is None
    )
    return True


def inspect_grants(connection, request, runtime_user):
    return inspect_table_grants(connection, layout_name(request.job_id), runtime_user)


def inspect_table_grants(
    connection, table, runtime_user, *, privileges=("SELECT", "INSERT", "DELETE")
):
    actual = rows(
        connection,
        "SELECT grantee,privilege,grantable FROM user_tab_privs_made WHERE table_name=:name",
        {"name": table},
    )
    expected = {(runtime_user, privilege, "NO") for privilege in privileges}
    grants = {(item["grantee"], item["privilege"], item["grantable"]) for item in actual}
    _require(grants <= expected)
    # One Oracle GRANT installs the complete set. A partial set is neither
    # absence nor proof of that statement; do not overwrite external changes.
    _require(not grants or grants == expected)
    _require(
        not rows(
            connection,
            "SELECT 1 FROM user_col_privs_made WHERE table_name=:name",
            {"name": table},
        )
    )
    return grants == expected


def vector_dimensions(column):
    """Accept only the dense float32 representation used by selected storage."""
    info = column.get("vector_info")
    match = (
        re.fullmatch(r"VECTOR\((\*|[1-9][0-9]*),FLOAT32,DENSE\)", info)
        if type(info) is str and column.get("data_type") == "VECTOR"
        else None
    )
    if match is None:
        raise CoreStorageUnavailable("Oracle recovery vector representation is unsupported.")
    dimensions = None if match[1] == "*" else int(match[1])
    if dimensions is not None and not 1 <= dimensions <= 8192:
        raise CoreStorageUnavailable("Oracle recovery vector dimensions exceed their bound.")
    return dimensions
