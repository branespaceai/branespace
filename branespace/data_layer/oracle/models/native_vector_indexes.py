"""Fixed host HNSW and independent private-Memory IVF recipes and owner-scoped native catalog reconciliation."""

import re
from xml.etree import ElementTree

import oracledb

from branespace.data_layer.oracle.database.statements import row, rows
from branespace.data_layer.oracle.models.native_vector_layout import INDEX_RECIPE, layout_name
from branespace.kernel.domain.models.model_embedding import ModelEmbeddingVectorSpace
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.ports.relevance.native_vector_layouts import (
    NativeVectorLayoutPreconditionUnavailable,
    NativeVectorLayoutUnavailable,
)


def hnsw_resource_configuration_ready(connection):
    """Observe whether memory is provably disabled, using owner-only reads.

    A PDB's zero vector value also represents automatic growth. Its positive SGA
    target permits that mode; it is not a reservation or a promise of build success.
    A global zero vector setting, or both local targets at zero, cannot support HNSW.
    Other containers' limits and concurrent allocations can still reject a build.
    """
    try:
        values = rows(
            connection,
            "SELECT name,value,con_id FROM SYS.V_$SYSTEM_PARAMETER "
            "WHERE name IN ('vector_memory_size','sga_target')",
        )
    except oracledb.Error as error:
        if getattr(error.args[0], "code", None) in {942, 1031}:
            raise NativeVectorLayoutPreconditionUnavailable(
                "Native HNSW preparation requires owner access to its resource configuration."
            ) from None
        raise
    settings = {}
    for item in values:
        name, value, container = item["name"], item["value"], item["con_id"]
        if (
            name not in {"vector_memory_size", "sga_target"}
            or name in settings
            or type(value) is not str
            or not value.isascii()
            or not value.isdecimal()
            or len(value) > 19
            or int(value) > (1 << 63) - 1
            or type(container) is not int
            or container < 0
        ):
            raise NativeVectorLayoutPreconditionUnavailable(
                "Native HNSW resource configuration is unavailable."
            )
        settings[name] = int(value), container
    if settings.keys() != {"vector_memory_size", "sga_target"}:
        raise NativeVectorLayoutPreconditionUnavailable(
            "Native HNSW resource configuration is incomplete."
        )
    vector, container = settings["vector_memory_size"]
    return vector != 0 or (container != 0 and settings["sga_target"][0] != 0)


def require_hnsw_resource_configuration(connection):
    if not hnsw_resource_configuration_ready(connection):
        raise NativeVectorLayoutPreconditionUnavailable(
            "Native HNSW preparation requires a configured Vector Pool or automatic-growth SGA target."
        )


def index_name(job_id):
    return layout_name(job_id) + "_A"


def create_index_sql(request):
    return create_hnsw_index_sql(layout_name(request.job_id))


def create_hnsw_index_sql(table):
    return (
        f'CREATE VECTOR INDEX "{table}_A" ON "{table}" (vector_data) '
        "ORGANIZATION INMEMORY NEIGHBOR GRAPH DISTANCE COSINE "
        f"WITH TARGET ACCURACY {INDEX_RECIPE['target_accuracy']} "
        f"PARAMETERS(TYPE HNSW, NEIGHBORS {INDEX_RECIPE['neighbors']}, "
        f"EFCONSTRUCTION {INDEX_RECIPE['ef_construction']}) PARALLEL 1 ONLINE"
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
    return inspect_hnsw_index(connection, layout_name(request.job_id))


def inspect_hnsw_index(connection, table):
    return _inspect_index(
        connection,
        table=table,
        index=table + "_A",
        subtype="INMEMORY_NEIGHBOR_GRAPH_HNSW",
        validate=lambda metadata, owner: require_hnsw_recipe(metadata, owner, table),
    )


def inspect_ivf_index(connection, *, table, index, recipe, empty_at_build=None):
    return _inspect_index(
        connection,
        table=table,
        index=index,
        subtype="NEIGHBOR_PARTITIONS_IVF",
        validate=lambda metadata, owner: require_ivf_recipe(
            metadata,
            owner,
            table=table,
            index=index,
            recipe=recipe,
            empty=(
                row(connection, f'SELECT 1 FROM "{table}" FETCH FIRST 1 ROW ONLY') is None
                if empty_at_build is None
                else empty_at_build
            ),
        ),
    )


def _inspect_index(connection, *, table, index, subtype, validate):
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
            "index_subtype": subtype,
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
    validate(metadata, row(connection, "SELECT USER AS name FROM dual")["name"])
    return True


def require_index_recipe(metadata, owner, job_id):
    require_hnsw_recipe(metadata, owner, layout_name(job_id))


def require_hnsw_recipe(metadata, owner, table):
    expected = (
        f'CREATE VECTOR INDEX "{owner}"."{table}_A" '
        f'ON "{owner}"."{table}" ("VECTOR_DATA") '
        "ORGANIZATION INMEMORY NEIGHBOR GRAPH WITH DISTANCE COSINE "
        f"WITH TARGET ACCURACY {INDEX_RECIPE['target_accuracy']} "
        f"PARAMETERS (TYPE HNSW, NEIGHBORS {INDEX_RECIPE['neighbors']}, "
        f"EFCONSTRUCTION {INDEX_RECIPE['ef_construction']}) PARALLEL 1"
    )
    if (
        type(metadata) is not str
        or len(metadata.encode("utf-8")) > 16_384
        or "".join(metadata.split()) != "".join(expected.split())
    ):
        raise NativeVectorLayoutUnavailable("Native vector index recipe differs from its intent.")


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


def _require_recovery(condition):
    if not condition:
        raise CoreStorageUnavailable("Oracle native vector recovery facts are inconsistent.")


def ivf_auxiliaries(connection, obj):
    """Bind only this owner's admitted global IVF internals, not a VECTOR$ prefix."""
    table, index = obj["table"], obj["table"] + "_A"
    text = row(
        connection,
        "SELECT DBMS_METADATA.GET_XML('VECTOR_INDEX',:name) AS definition FROM dual",
        {"name": index},
    )["definition"]
    _require_recovery(
        type(text) is str
        and len(text) <= 1024 * 1024
        and "<!DOCTYPE" not in text.upper()
        and "<!ENTITY" not in text.upper()
    )
    try:
        root = ElementTree.fromstring(text)
        nodes = root.findall("./ROW/VECTOR_INDEX_T")
        _require_recovery(len(nodes) == 1)
        node = nodes[0]

        def value(path):
            found = node.findall(path)
            _require_recovery(len(found) == 1 and found[0].text is not None)
            return found[0].text.strip()

        owner = row(connection, "SELECT USER AS name FROM dual")["name"]
        _require_recovery(
            value("IDX_NAME") == index
            and value("BASE_OBJ/NAME") == table
            and value("BASE_OBJ/OWNER_NAME") == owner
            and value("SCHEMA_OBJ/OWNER_NAME") == owner
        )
        _require_recovery(
            value("TYPE") == "IVF_FLAT"
            and value("DISTANCE") == "COSINE"
            and value("VEC_TYPE") == "FLOAT32"
            and value("ACCURACY") == "95"
            and value("PARALLEL") == "1"
        )
        _require_recovery(
            int(value("VEC_DIMENSION"))
            == ModelEmbeddingVectorSpace.from_payload(obj["vector_space"]).dimensions
        )
        partitions = int(value("TARGET_CENTROIDS"))
        _require_recovery(partitions in (1, 8))
        base_id, index_id = int(value("BASE_OBJ_NUM")), int(value("IDX_OBJNUM"))
        for name, kind, oid in ((table, "TABLE", base_id), (index, "INDEX", index_id)):
            _require_recovery(
                row(
                    connection,
                    "SELECT object_id FROM user_objects WHERE object_name=:name AND object_type=:kind",
                    {"name": name, "kind": kind},
                )
                == {"object_id": oid}
            )
        prefix = f"VECTOR${index}${base_id}_{index_id}_0$IVF_FLAT_"
        centroids, members = prefix + "CENTROIDS", prefix + "CENTROID_PARTITIONS"
        _require_recovery(value("CENTROIDS_NAME") == centroids)
        _require_recovery(
            row(
                connection,
                "SELECT object_id FROM user_objects WHERE object_name=:name AND object_type='TABLE'",
                {"name": centroids},
            )
            == {"object_id": int(value("CENTROIDS_OBJN"))}
        )
    except ElementTree.ParseError, ValueError, TypeError:
        raise CoreStorageUnavailable("Oracle IVF recovery metadata is invalid.") from None
    # The global-IVF profile names the second table using the exact XML-bound
    # base/index object IDs. Inspect its shape too; unknown objects remain fatal.
    for name, expected in (
        (centroids, (("CENTROID_ID", "NUMBER"), ("CENTROID_VECTOR", "VECTOR"))),
        (
            members,
            (("BASE_TABLE_ROWID", "ROWID"), ("CENTROID_ID", "NUMBER"), ("DATA_VECTOR", "VECTOR")),
        ),
    ):
        actual = rows(
            connection,
            "SELECT column_name,data_type FROM user_tab_cols WHERE table_name=:name ORDER BY column_id",
            {"name": name},
        )
        _require_recovery(tuple((c["column_name"], c["data_type"]) for c in actual) == expected)
        _require_recovery(
            row(
                connection,
                "SELECT temporary,partitioned,iot_type,nested,secondary FROM user_tables WHERE table_name=:name",
                {"name": name},
            )
            == dict(
                temporary="N",
                partitioned="YES" if name == members else "NO",
                iot_type=None,
                nested="NO",
                secondary="N",
            )
        )
        _require_recovery(
            not rows(
                connection, "SELECT 1 FROM user_triggers WHERE table_name=:name", {"name": name}
            )
        )
        _require_recovery(
            not rows(
                connection, "SELECT 1 FROM user_tab_privs WHERE table_name=:name", {"name": name}
            )
        )
        constraints = rows(
            connection,
            "SELECT constraint_type,status,validated FROM user_constraints WHERE table_name=:name",
            {"name": name},
        )
        _require_recovery(
            sum(c["constraint_type"] == "P" for c in constraints) == 1
            and all(
                c["constraint_type"] in ("P", "C")
                and c["status"] == "ENABLED"
                and c["validated"] == "VALIDATED"
                for c in constraints
            )
        )
    obj["partitions"] = partitions
    return {centroids, members}


def hnsw_auxiliaries(connection, obj):
    """Inspect engine-owned HNSW objects bound to the exact admitted index IDs."""
    table, index = obj["table"], obj["table"] + "_A"
    metadata = row(
        connection,
        "SELECT DBMS_METADATA.GET_XML('VECTOR_INDEX',:name) AS definition FROM dual",
        {"name": index},
    )["definition"]
    _require_recovery(
        type(metadata) is str
        and len(metadata.encode("utf-8")) <= 1024 * 1024
        and "<!DOCTYPE" not in metadata.upper()
        and "<!ENTITY" not in metadata.upper()
    )
    try:
        nodes = ElementTree.fromstring(metadata).findall("./ROW/VECTOR_INDEX_T")
        _require_recovery(len(nodes) == 1)

        def value(path):
            values = nodes[0].findall(path)
            _require_recovery(len(values) == 1 and values[0].text is not None)
            return values[0].text.strip()

        owner = row(connection, "SELECT USER AS name FROM dual")["name"]
        dimensions = ModelEmbeddingVectorSpace.from_payload(obj["vector_space"]).dimensions
        expected = {
            "IDX_NAME": index,
            "BASE_OBJ/NAME": table,
            "BASE_OBJ/OWNER_NAME": owner,
            "SCHEMA_OBJ/OWNER_NAME": owner,
            "TYPE": "HNSW",
            "DISTANCE": "COSINE",
            "VEC_TYPE": "FLOAT32",
            "ACCURACY": "95",
            "PARALLEL": "1",
            "NUM_NEIGHBORS": "16",
            "EFCONSTRUCTION": "64",
            "VEC_DIMENSION": str(dimensions),
        }
        _require_recovery(all(value(key) == wanted for key, wanted in expected.items()))
        base_id, index_id = int(value("BASE_OBJ_NUM")), int(value("IDX_OBJNUM"))
        _require_recovery(base_id > 0 and index_id > 0)
        for name, kind, oid in ((table, "TABLE", base_id), (index, "INDEX", index_id)):
            _require_recovery(
                row(
                    connection,
                    "SELECT object_id FROM user_objects WHERE object_name=:name AND object_type=:kind",
                    {"name": name, "kind": kind},
                )
                == {"object_id": oid}
            )
    except ElementTree.ParseError, ValueError, TypeError:
        raise CoreStorageUnavailable("Oracle HNSW recovery metadata is invalid.") from None
    object_ids = f"${base_id}_{index_id}_"

    def auxiliary_name(generation, suffix):
        # Oracle retains the object IDs and role in full, shortening only the
        # ASCII index name when a generated identifier would exceed 128 bytes.
        tail = f"{object_ids}{generation}$HNSW_{suffix}"
        return "VECTOR$" + index[: 128 - len("VECTOR$") - len(tail)] + tail

    # Oracle refreshes the row map independently of the stable index object.
    # Resolve its single current generation, still bound to both exact object
    # IDs. A name alone never admits it: every definition is checked below.
    names = {
        item["table_name"]
        for item in rows(
            connection,
            "SELECT table_name FROM user_tables WHERE table_name LIKE 'VECTOR$%' "
            "AND INSTR(table_name,:object_ids)>0 "
            "ORDER BY table_name FETCH FIRST 4 ROWS ONLY",
            {"object_ids": object_ids},
        )
    }
    maps = names - {
        auxiliary_name(0, "CHECKPOINTS"),
        auxiliary_name(0, "SHARED_JOURNAL_CHANGE_LOG"),
    }
    _require_recovery(len(names) == 3 and len(maps) == 1)
    map_name = next(iter(maps))
    generation = re.search(
        re.escape(object_ids) + r"(0|[1-9][0-9]{0,18})\$HNSW_ROWID_VID_MAP\Z", map_name
    )
    _require_recovery(
        generation is not None
        and int(generation[1]) < 2**63
        and map_name == auxiliary_name(generation[1], "ROWID_VID_MAP")
    )
    definitions = {
        "CHECKPOINTS": (
            ("CHECKPOINT_ID", "NUMBER", "N"),
            ("LAYER", "NUMBER", "N"),
            ("UNIT_ID", "NUMBER", "Y"),
            ("FLAG", "NUMBER", "N"),
            ("DATA", "BLOB", "Y"),
        ),
        "ROWID_VID_MAP": (("BASE_TABLE_ROWID", "ROWID", "Y"), ("VERTEX_ID", "NUMBER", "Y")),
        "SHARED_JOURNAL_CHANGE_LOG": tuple(
            (name, kind, nullable)
            for name, kind, nullable in (
                ("USN", "NUMBER", "N"),
                ("SLOT", "NUMBER", "N"),
                ("SEQ", "NUMBER", "N"),
                ("XCN", "NUMBER", "N"),
                ("BASE_TABLE_ROWID", "ROWID", "N"),
                ("DML_OP", "VARCHAR2", "N"),
                ("DATA_VECTOR", "VECTOR", "Y"),
            )
        ),
    }
    for suffix, columns in definitions.items():
        selected_generation = generation[1] if suffix == "ROWID_VID_MAP" else 0
        _hnsw_table(
            connection, auxiliary_name, selected_generation, suffix, columns, dimensions, index_id
        )
    return names


def _hnsw_table(connection, auxiliary_name, generation, suffix, columns, dimensions, index_id):
    name = auxiliary_name(generation, suffix)
    partitioned = "YES" if suffix == "SHARED_JOURNAL_CHANGE_LOG" else "NO"
    _require_recovery(
        row(
            connection,
            "SELECT temporary,partitioned,iot_type,nested,secondary FROM user_tables WHERE table_name=:name",
            {"name": name},
        )
        == dict(temporary="N", partitioned=partitioned, iot_type=None, nested="NO", secondary="N")
    )
    actual = rows(
        connection,
        "SELECT column_name,data_type,nullable,data_length,data_precision,data_scale,"
        "hidden_column,virtual_column,vector_info "
        "FROM user_tab_cols WHERE table_name=:name ORDER BY column_id",
        {"name": name},
    )
    _require_recovery(
        tuple((c["column_name"], c["data_type"], c["nullable"]) for c in actual) == columns
    )
    for c in actual:
        _require_recovery(
            c["hidden_column"] == c["virtual_column"] == "NO"
            and c["data_precision"] is None
            and c["data_scale"] is None
        )
        if c["data_type"] == "VECTOR":
            _require_recovery(c["vector_info"] == f"VECTOR({dimensions},FLOAT32,DENSE)")
        else:
            _require_recovery(
                c["vector_info"] is None
                and c["data_length"]
                == {"NUMBER": 22, "ROWID": 10, "VARCHAR2": 10, "BLOB": 4000}[c["data_type"]]
            )
    for view in ("user_triggers", "user_tab_privs", "user_col_privs_made"):
        _require_recovery(
            not rows(connection, f"SELECT 1 FROM {view} WHERE table_name=:name", {"name": name})
        )
    _hnsw_constraints(connection, name, columns, index_id)
    lobs = rows(
        connection,
        "SELECT column_name,segment_name,index_name FROM user_lobs WHERE table_name=:name",
        {"name": name},
    )
    expected_lobs = (
        {"DATA"} if suffix == "CHECKPOINTS" else {"DATA_VECTOR"} if partitioned == "YES" else set()
    )
    _require_recovery(
        len(lobs) == len(expected_lobs) and {c["column_name"] for c in lobs} == expected_lobs
    )
    indexes = rows(
        connection,
        "SELECT index_name,index_type,uniqueness,status,partitioned,visibility "
        "FROM user_indexes WHERE table_name=:name",
        {"name": name},
    )
    expected = {c["index_name"]: ("LOB", "UNIQUE") for c in lobs}
    column_map = {}
    if suffix == "ROWID_VID_MAP":
        column_map[auxiliary_name(generation, "ROWID_VID_IDX")] = ("BASE_TABLE_ROWID",)
    elif partitioned == "YES":
        column_map[auxiliary_name(generation, "SHARED_JOURNAL_IDX")] = (
            "USN",
            "SLOT",
            "SEQ",
            "DML_OP",
        )
    expected.update({key: ("NORMAL", "NONUNIQUE") for key in column_map})
    _require_recovery(
        len(indexes) == len(expected) and {c["index_name"] for c in indexes} == set(expected)
    )
    for item in indexes:
        _require_recovery(
            (item["index_type"], item["uniqueness"]) == expected[item["index_name"]]
            and item["partitioned"] == partitioned
            and item["visibility"] == "VISIBLE"
            and item["status"] == ("N/A" if partitioned == "YES" else "VALID")
        )
    actual_columns = rows(
        connection,
        "SELECT index_name,column_name,column_position,descend FROM user_ind_columns "
        "WHERE table_name=:name ORDER BY index_name,column_position",
        {"name": name},
    )
    _require_recovery(
        actual_columns
        == tuple(
            dict(index_name=key, column_name=column, column_position=position, descend="ASC")
            for key, values in sorted(column_map.items())
            for position, column in enumerate(values, 1)
        )
    )

    _hnsw_partitions(connection, name, partitioned, indexes, column_map)


def _hnsw_partitions(connection, name, partitioned, indexes, column_map):
    actual = row(
        connection,
        "SELECT partitioning_type,subpartitioning_type,partitioning_key_count,subpartitioning_key_count "
        "FROM user_part_tables WHERE table_name=:name",
        {"name": name},
    )
    if partitioned == "NO":
        _require_recovery(actual is None)
        return
    shape = dict(
        partitioning_type="REFERENCE",
        subpartitioning_type="NONE",
        partitioning_key_count=3,
        subpartitioning_key_count=0,
    )
    _require_recovery(actual == shape)
    partition_indexes = rows(
        connection,
        "SELECT index_name,partitioning_type,subpartitioning_type,partitioning_key_count,"
        "subpartitioning_key_count,locality,alignment FROM user_part_indexes "
        "WHERE index_name IN (SELECT index_name FROM user_indexes WHERE table_name=:name) ORDER BY index_name",
        {"name": name},
    )
    _require_recovery(
        partition_indexes
        == tuple(
            dict(
                shape,
                index_name=item["index_name"],
                locality="LOCAL",
                alignment="PREFIXED" if item["index_type"] == "NORMAL" else "NON_PREFIXED",
            )
            for item in sorted(indexes, key=lambda v: v["index_name"])
        )
    )
    normal_index = next(iter(column_map))
    keys = rows(
        connection,
        "SELECT name,object_type,column_name,column_position FROM user_part_key_columns "
        "WHERE name IN (:name,:index_name) ORDER BY name,object_type,column_position",
        {"name": name, "index_name": normal_index},
    )
    expected_keys = tuple(
        dict(name=key, object_type=kind, column_name=column, column_position=position)
        for key, kind in sorted(((name, "TABLE"), (normal_index, "INDEX")))
        for position, column in enumerate(("USN", "SLOT", "SEQ"), 1)
    )
    _require_recovery(keys == expected_keys)
    _require_recovery(
        not rows(
            connection,
            "SELECT 1 FROM user_subpart_key_columns WHERE name IN (:name,:index_name)",
            {"name": name, "index_name": normal_index},
        )
    )
    _require_recovery(
        not rows(
            connection,
            "SELECT 1 FROM user_tab_subpartitions WHERE table_name=:name",
            {"name": name},
        )
    )


def _hnsw_constraints(connection, name, columns, index_id):
    actual = rows(
        connection,
        "SELECT constraint_name,constraint_type,status,validated,deferrable,delete_rule,search_condition_vc,"
        "r_owner,r_constraint_name FROM user_constraints WHERE table_name=:name",
        {"name": name},
    )
    not_null = {column for column, _, nullable in columns if nullable == "N"}
    journal = name.endswith("$HNSW_SHARED_JOURNAL_CHANGE_LOG")
    _require_recovery(len(actual) == len(not_null) + int(journal))
    expected_columns = []
    for item in actual:
        _require_recovery(
            item["status"] == "ENABLED"
            and item["validated"] == "VALIDATED"
            and item["deferrable"] == "NOT DEFERRABLE"
        )
        if item["constraint_type"] == "C":
            matched = [
                column
                for column in not_null
                if item["search_condition_vc"] == f'"{column}" IS NOT NULL'
            ]
            _require_recovery(
                len(matched) == 1
                and item["delete_rule"] is None
                and item["r_owner"] is None
                and item["r_constraint_name"] is None
            )
            column = matched[0]
            not_null.remove(column)
            expected_columns.append(
                dict(constraint_name=item["constraint_name"], column_name=column, position=None)
            )
        else:
            _require_recovery(
                journal
                and item["constraint_type"] == "R"
                and item["constraint_name"] == f"FK_XID_{index_id}"
                and item["r_owner"] == "SYS"
                and item["r_constraint_name"] == "COMMIT_SCN_LOG_PK"
                and item["delete_rule"] == "NO ACTION"
                and item["search_condition_vc"] is None
            )
            expected_columns.extend(
                dict(constraint_name=item["constraint_name"], column_name=column, position=position)
                for position, column in enumerate(("USN", "SLOT", "SEQ"), 1)
            )
    _require_recovery(not not_null)
    actual_columns = rows(
        connection,
        "SELECT constraint_name,column_name,position FROM user_cons_columns "
        "WHERE table_name=:name ORDER BY constraint_name,position",
        {"name": name},
    )
    _require_recovery(
        actual_columns
        == tuple(sorted(expected_columns, key=lambda c: (c["constraint_name"], c["position"] or 0)))
    )
    if journal:
        # Only catalog definitions, never Oracle's transaction journal contents.
        reference = rows(
            connection,
            "SELECT c.table_name,cc.column_name,cc.position FROM all_constraints c "
            "JOIN all_cons_columns cc ON cc.owner=c.owner AND cc.constraint_name=c.constraint_name "
            "WHERE c.owner='SYS' AND c.constraint_name='COMMIT_SCN_LOG_PK' ORDER BY cc.position",
        )
        _require_recovery(
            reference
            == tuple(
                dict(table_name="COMMIT_SCN_LOG$", column_name=column, position=position)
                for position, column in enumerate(("USN", "SLOT", "SQN"), 1)
            )
        )
