"""Closed native Oracle catalog for same-deployment Core recovery."""

import json
import re
from importlib import resources

from branespace.data_layer.oracle.database.connection import _SUBSTRATE_TABLES
from branespace.data_layer.oracle.database.migrations import (
    manifest_digest,
    require_migration_history,
)
from branespace.data_layer.oracle.database.statements import row, rows
from branespace.kernel.domain.substrate.storage import (
    CoreStorageUnavailable,
    storage_payload_digest,
)


def identifier(value):
    if type(value) is not str or re.fullmatch(r"[A-Z][A-Z0-9_$#]{0,127}", value) is None:
        raise CoreStorageUnavailable("Oracle recovery identifier is invalid.")
    return '"' + value + '"'


def sequence_states(connection):
    return rows(
        connection,
        "SELECT i.table_name,i.column_name,s.last_number FROM user_tab_identity_cols i "
        "JOIN user_sequences s ON s.sequence_name=i.sequence_name ORDER BY i.table_name,i.column_name",
    )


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


def read_catalog(connection):
    """Read complete definitions; normalize generated names, never application data."""
    if connection.version.split(".", 1)[0] != "23":
        raise CoreStorageUnavailable("Oracle recovery requires its admitted 23ai/26ai profile.")
    owner = row(
        connection, "SELECT USER AS name,SYS_CONTEXT('USERENV','CURRENT_SCHEMA') AS ns FROM dual"
    )
    if owner["name"] != owner["ns"]:
        raise CoreStorageUnavailable("Oracle recovery requires the exact namespace owner.")
    views = rows(
        connection,
        "SELECT view_name,text,bequeath,read_only FROM user_views ORDER BY view_name",
    )
    if (
        len(views) != 1
        or views[0]["view_name"] != "RELEVANCE_VECTOR_INDEX_METADATA"
        or views[0]["bequeath"] != "DEFINER"
        or views[0]["read_only"] != "Y"
    ):
        raise CoreStorageUnavailable("Oracle recovery has an unsupported view inventory.")
    tables = rows(
        connection,
        "SELECT table_name,temporary,partitioned,iot_type,nested,secondary FROM user_tables ORDER BY table_name",
    )
    if {item["table_name"] for item in tables} != set(_SUBSTRATE_TABLES) or any(
        (
            item["temporary"],
            item["partitioned"],
            item["iot_type"],
            item["nested"],
            item["secondary"],
        )
        != ("N", "NO", None, "NO", "N")
        for item in tables
    ):
        raise CoreStorageUnavailable("Oracle recovery has an unsupported table inventory.")
    columns = rows(
        connection,
        (
            "SELECT table_name,column_id,column_name,data_type,data_length,data_precision"
            ",data_scale,nullable,char_used,char_length,data_default,identity_column,virt"
            "ual_column,collation,vector_info FROM user_tab_cols WHERE hidden_column='NO' ORDER BY "
            "table_name,column_id"
        ),
    )
    if any(
        item["data_type"]
        not in {"VARCHAR2", "CHAR", "CLOB", "NUMBER", "BINARY_DOUBLE", "RAW", "VECTOR"}
        or item["virtual_column"] != "NO"
        for item in columns
    ):
        raise CoreStorageUnavailable("Oracle recovery contains an unsupported native value type.")
    for column in columns:
        if column["data_type"] == "VECTOR":
            vector_dimensions(column)
        elif column["vector_info"] is not None:
            raise CoreStorageUnavailable("Oracle recovery vector metadata is inconsistent.")
    constraints = rows(
        connection,
        (
            "SELECT table_name,constraint_name,constraint_type,search_condition,r_owner,r"
            "_constraint_name,delete_rule,status,deferrable,deferred,validated,generated,"
            "rely,index_name FROM user_constraints ORDER BY table_name,constraint_name"
        ),
    )
    for item in constraints:
        readonly_view = (
            item["constraint_type"] == "O"
            and item["table_name"] == "RELEVANCE_VECTOR_INDEX_METADATA"
        )
        # Oracle represents WITH READ ONLY as an enabled, not-validated
        # constraint. That exception belongs only to this exact static view.
        if (
            item["status"] != "ENABLED"
            or item["validated"] != ("NOT VALIDATED" if readonly_view else "VALIDATED")
            or (not readonly_view and item["constraint_type"] not in {"P", "U", "R", "C"})
            or item["r_owner"] not in {None, owner["name"]}
        ):
            raise CoreStorageUnavailable("Oracle recovery constraints are not admitted.")
    constraint_columns = rows(
        connection,
        (
            "SELECT table_name,constraint_name,column_name,position FROM "
            "user_cons_columns ORDER BY table_name,constraint_name,position"
        ),
    )
    indexes = rows(
        connection,
        (
            "SELECT table_name,index_name,index_type,uniqueness,status,partitioned,visibi"
            "lity,funcidx_status FROM user_indexes WHERE index_type<>'LOB' ORDER BY "
            "table_name,index_name"
        ),
    )
    if any(
        item["index_type"] not in {"NORMAL", "FUNCTION-BASED NORMAL"}
        or item["status"] != "VALID"
        or item["partitioned"] != "NO"
        or item["visibility"] != "VISIBLE"
        or item["funcidx_status"] not in {None, "ENABLED"}
        for item in indexes
    ):
        raise CoreStorageUnavailable("Oracle recovery indexes are not admitted.")
    index_columns = rows(
        connection,
        (
            "SELECT table_name,index_name,column_name,column_position,descend FROM "
            "user_ind_columns WHERE index_name NOT IN (SELECT index_name FROM user_lobs) "
            "ORDER BY index_name,column_position"
        ),
    )
    expressions = rows(
        connection,
        (
            "SELECT table_name,index_name,column_expression,column_position FROM "
            "user_ind_expressions ORDER BY index_name,column_position"
        ),
    )
    triggers = rows(
        connection,
        (
            "SELECT table_name,trigger_name,trigger_type,triggering_event,when_clause,sta"
            "tus,trigger_body FROM user_triggers ORDER BY table_name,trigger_name"
        ),
    )
    if any(item["status"] != "ENABLED" for item in triggers):
        raise CoreStorageUnavailable("Oracle recovery trigger enforcement is unavailable.")
    identities = rows(
        connection,
        (
            "SELECT i.table_name,i.column_name,i.generation_type,i.sequence_name,s.min_va"
            "lue,s.max_value,s.increment_by,s.cycle_flag,s.order_flag,s.cache_size,s.scal"
            "e_flag,s.extend_flag,s.sharded_flag,s.session_flag,s.keep_value FROM "
            "user_tab_identity_cols i JOIN user_sequences s ON "
            "s.sequence_name=i.sequence_name ORDER BY i.table_name,i.column_name"
        ),
    )
    if any(
        item["generation_type"] != "ALWAYS"
        or item["increment_by"] != 1
        or item["cycle_flag"] != "N"
        or item["order_flag"] != "N"
        or any(
            item[key] != "N"
            for key in ("scale_flag", "extend_flag", "sharded_flag", "session_flag", "keep_value")
        )
        for item in identities
    ):
        raise CoreStorageUnavailable("Oracle recovery identity sequence profile is unsupported.")
    lobs = rows(
        connection,
        (
            "SELECT table_name,column_name,segment_name,index_name,securefile FROM "
            "user_lobs ORDER BY table_name,column_name"
        ),
    )
    objects = rows(
        connection,
        "SELECT object_name,object_type,status,generated FROM user_objects ORDER BY object_type,object_name",
    )
    if any(
        item["object_type"] not in {"TABLE", "INDEX", "SEQUENCE", "TRIGGER", "LOB", "VIEW"}
        or item["status"] != "VALID"
        for item in objects
    ):
        raise CoreStorageUnavailable("Oracle recovery contains an unsupported native object.")
    # Generated constraint, LOB, identity and hidden expression names differ
    # between disposable namespaces. Their complete defining facts remain hashed.
    names = {}
    for item in constraints:
        if item["generated"] == "GENERATED NAME":
            key = {
                k: v
                for k, v in item.items()
                if k not in {"constraint_name", "index_name", "r_owner", "r_constraint_name"}
            }
            key["columns"] = [
                c["column_name"]
                for c in sorted(
                    (
                        value
                        for value in constraint_columns
                        if value["constraint_name"] == item["constraint_name"]
                    ),
                    key=lambda value: (
                        value["position"] is None,
                        value["position"] or 0,
                        value["column_name"],
                    ),
                )
            ]
            names[item["constraint_name"]] = "<constraint:" + storage_payload_digest(key) + ">"
    for item in identities:
        names[item["sequence_name"]] = (
            "<identity:" + item["table_name"] + "." + item["column_name"] + ">"
        )
    for item in lobs:
        for key in ("segment_name", "index_name"):
            names[item[key]] = (
                "<lob:" + item["table_name"] + "." + item["column_name"] + ":" + key + ">"
            )
    for item in index_columns:
        if item["column_name"].startswith("SYS_NC"):
            names[item["column_name"]] = (
                "<expression:" + item["index_name"] + ":" + str(item["column_position"]) + ">"
            )
    native = dict(
        oracle_major=23,
        tables=tables,
        columns=columns,
        constraints=constraints,
        constraint_columns=constraint_columns,
        indexes=indexes,
        index_columns=index_columns,
        expressions=expressions,
        triggers=triggers,
        identities=identities,
        lobs=lobs,
        objects=objects,
        views=views,
    )

    def normalize(value):
        if isinstance(value, dict):
            return {key: normalize(item) for key, item in value.items()}
        if isinstance(value, (tuple, list)):
            return [normalize(item) for item in value]
        if type(value) is str:
            if value == owner["name"]:
                return "<core>"
            value = value.replace('"' + owner["name"] + '".', '"<core>".')
            # Whole SQL identifiers only, including names in defaults and bodies.
            return re.sub(r"[A-Z][A-Z0-9_$#]*", lambda match: names.get(match[0], match[0]), value)
        return value

    result = normalize(native)
    for key, value in result.items():
        if isinstance(value, list):
            result[key] = sorted(value, key=lambda item: json.dumps(item, sort_keys=True))
    return result


def catalog_profile(catalog):
    return {
        "schema_version": 1,
        "oracle_major": 23,
        "migration_digest": manifest_digest(),
        "catalog_digest": storage_payload_digest(catalog),
        "tables": sorted(item["table_name"] for item in catalog["tables"]),
    }


def require_catalog(connection):
    require_migration_history(connection, complete=True)
    catalog = read_catalog(connection)
    try:
        expected = json.loads(
            resources.files(__package__).joinpath("fingerprint_profile.json").read_text()
        )
    except OSError, ValueError:
        raise CoreStorageUnavailable("Oracle recovery catalog profile is unavailable.") from None
    if catalog_profile(catalog) != expected:
        raise CoreStorageUnavailable("Oracle schema differs from its admitted recovery profile.")
    return catalog
