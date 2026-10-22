"""Closed native Oracle catalog for same-deployment Core recovery."""

import json
import re
from hashlib import sha256
from types import SimpleNamespace
from xml.etree import ElementTree

from branespace.data_layer.native_files import resources
from branespace.data_layer.oracle.agents.memory.initial_layout import InitialMemoryLayoutJournal
from branespace.data_layer.oracle.agents.memory.native_journal import MemoryLayoutJournal
from branespace.data_layer.oracle.agents.memory.native_layout import generation_definition
from branespace.data_layer.oracle.database.connection import _SUBSTRATE_TABLES
from branespace.data_layer.oracle.database.migrations import (
    manifest_digest,
    require_migration_history,
)
from branespace.data_layer.oracle.database.statements import row, rows
from branespace.data_layer.oracle.extensions.record_recovery import (
    fixed_record_catalog,
    manifest_objects,
    read_record_objects,
)
from branespace.data_layer.oracle.models.native_vector_catalog import (
    inspect_definition,
    inspect_table_grants,
)
from branespace.data_layer.oracle.models.native_vector_indexes import inspect_ivf_index
from branespace.data_layer.oracle.models.native_vector_journal import LayoutJournal
from branespace.data_layer.oracle.models.native_vector_layout import (
    INDEX_DIGEST,
    INDEX_KIND,
    INDEX_RECIPE,
    admitted_index_version,
)
from branespace.data_layer.oracle.substrate.events import OracleEventStore
from branespace.data_layer.oracle.transactions.unit_of_work import OracleUnitOfWork
from branespace.kernel.domain.models.model_embedding import ModelEmbeddingVectorSpace
from branespace.kernel.domain.substrate.json_values import to_json_compatible
from branespace.kernel.domain.substrate.storage import (
    CoreStorageUnavailable,
    storage_payload_digest,
)
from branespace.kernel.ports.relevance.native_vector_layouts import NativeVectorLayoutUnavailable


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


def read_catalog(connection, *, transactions=None, captured_grants=None, fixed_tables=None):
    """Read complete definitions; normalize generated names, never application data."""
    if connection.version.split(".", 1)[0] != "23":
        raise CoreStorageUnavailable("Oracle recovery requires its admitted 23ai/26ai profile.")
    owner = row(
        connection, "SELECT USER AS name,SYS_CONTEXT('USERENV','CURRENT_SCHEMA') AS ns FROM dual"
    )
    if owner["name"] != owner["ns"]:
        raise CoreStorageUnavailable("Oracle recovery requires the exact namespace owner.")
    native_vectors, auxiliary_tables = read_native_objects(
        connection,
        transactions=transactions,
        captured_grants=None
        if captured_grants is None
        else captured_grants.get("native_vectors", []),
    )
    record_fields = read_record_objects(
        connection,
        transactions=transactions,
        captured_grants=None
        if captured_grants is None
        else captured_grants.get("record_fields", []),
    )
    auxiliary_objects = {
        (name, kind) for name in auxiliary_tables for kind in ("TABLE", "TABLE PARTITION")
    }
    for item in rows(
        connection, "SELECT table_name,index_name,index_type,status FROM user_indexes"
    ):
        if item["table_name"] in auxiliary_tables:
            _require_native(
                item["index_type"] in {"NORMAL", "LOB"} and item["status"] in {"VALID", "N/A"}
            )
            auxiliary_objects.update(
                (item["index_name"], kind) for kind in ("INDEX", "INDEX PARTITION")
            )
    for item in rows(connection, "SELECT table_name,segment_name FROM user_lobs"):
        if item["table_name"] in auxiliary_tables:
            auxiliary_objects.update(
                (item["segment_name"], kind) for kind in ("LOB", "LOB PARTITION")
            )

    def catalog_rows(*args):
        values = rows(*args)
        for item in values:
            if (item.get("object_name"), item.get("object_type")) in auxiliary_objects:
                _require_native(item["status"] == "VALID")
        return tuple(
            item
            for item in values
            if item.get("table_name") not in auxiliary_tables
            and (item.get("object_name"), item.get("object_type")) not in auxiliary_objects
        )

    views = catalog_rows(
        connection,
        "SELECT view_name,text,bequeath,read_only FROM user_views ORDER BY view_name",
    )
    if {v["view_name"] for v in views} != _VIEWS or any(
        v["bequeath"] != "DEFINER" or v["read_only"] != "Y" for v in views
    ):
        raise CoreStorageUnavailable("Oracle recovery has an unsupported view inventory.")
    tables = catalog_rows(
        connection,
        "SELECT table_name,temporary,partitioned,iot_type,nested,secondary FROM user_tables ORDER BY table_name",
    )
    validate_native_manifest(
        native_vectors,
        table_names=[item["table_name"] for item in tables],
        record_fields=record_fields,
        fixed_tables=fixed_tables,
    )
    if any(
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
    columns = catalog_rows(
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
    constraints = catalog_rows(
        connection,
        (
            "SELECT table_name,constraint_name,constraint_type,search_condition,r_owner,r"
            "_constraint_name,delete_rule,status,deferrable,deferred,validated,generated,"
            "rely,index_name FROM user_constraints ORDER BY table_name,constraint_name"
        ),
    )
    for item in constraints:
        readonly_view = item["constraint_type"] == "O" and item["table_name"] in _VIEWS
        # Oracle represents WITH READ ONLY as an enabled, not-validated
        # constraint. That exception belongs only to these exact static views.
        if (
            item["status"] != "ENABLED"
            or item["validated"] != ("NOT VALIDATED" if readonly_view else "VALIDATED")
            or (not readonly_view and item["constraint_type"] not in {"P", "U", "R", "C"})
            or item["r_owner"] not in {None, owner["name"]}
        ):
            raise CoreStorageUnavailable("Oracle recovery constraints are not admitted.")
    constraint_columns = catalog_rows(
        connection,
        (
            "SELECT table_name,constraint_name,column_name,position FROM "
            "user_cons_columns ORDER BY table_name,constraint_name,position"
        ),
    )
    indexes = catalog_rows(
        connection,
        (
            "SELECT table_name,index_name,index_type,uniqueness,status,partitioned,visibi"
            "lity,funcidx_status FROM user_indexes WHERE index_type<>'LOB' ORDER BY "
            "table_name,index_name"
        ),
    )
    if any(
        item["index_type"]
        not in (
            {"NORMAL", "FUNCTION-BASED NORMAL", "VECTOR"}
            if item["index_name"]
            in {obj["table"] + "_A" for obj in native_vectors if obj["indexed"]}
            else {"NORMAL", "FUNCTION-BASED NORMAL"}
        )
        or item["status"] != "VALID"
        or item["partitioned"] != "NO"
        or item["visibility"] != "VISIBLE"
        or item["funcidx_status"] not in {None, "ENABLED"}
        for item in indexes
    ):
        raise CoreStorageUnavailable("Oracle recovery indexes are not admitted.")
    index_columns = catalog_rows(
        connection,
        (
            "SELECT table_name,index_name,column_name,column_position,descend FROM "
            "user_ind_columns WHERE index_name NOT IN (SELECT index_name FROM user_lobs) "
            "ORDER BY index_name,column_position"
        ),
    )
    expressions = catalog_rows(
        connection,
        (
            "SELECT table_name,index_name,column_expression,column_position FROM "
            "user_ind_expressions ORDER BY index_name,column_position"
        ),
    )
    triggers = catalog_rows(
        connection,
        (
            "SELECT table_name,trigger_name,trigger_type,triggering_event,when_clause,sta"
            "tus,trigger_body FROM user_triggers ORDER BY table_name,trigger_name"
        ),
    )
    if any(item["status"] != "ENABLED" for item in triggers):
        raise CoreStorageUnavailable("Oracle recovery trigger enforcement is unavailable.")
    identities = catalog_rows(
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
    lobs = catalog_rows(
        connection,
        (
            "SELECT table_name,column_name,segment_name,index_name,securefile FROM "
            "user_lobs ORDER BY table_name,column_name"
        ),
    )
    objects = catalog_rows(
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
            # Hidden column names repeat across tables and can be reassigned
            # during native import. Their identity belongs to this exact index.
            item["column_name"] = (
                "<expression:" + item["index_name"] + ":" + str(item["column_position"]) + ">"
            )
    for item in triggers:
        # Data Pump appends a line ending after the complete PL/SQL definition.
        # Preserve every token and all interior whitespace/literal contents.
        item["trigger_body"] = item["trigger_body"].rstrip("\r\n")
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
    if native_vectors:
        result["native_vectors"] = native_vectors
    if record_fields:
        result["record_fields"] = record_fields
    return result


def catalog_profile(catalog, *, migrations=None):
    catalog = fixed_catalog(catalog)
    return {
        "schema_version": 1,
        "oracle_major": 23,
        "migration_digest": manifest_digest(migrations),
        "catalog_digest": storage_payload_digest(catalog),
        "tables": sorted(item["table_name"] for item in catalog["tables"]),
    }


def require_catalog(
    connection, *, transactions=None, migrations=None, expected_profile=None, captured_grants=None
):
    require_migration_history(connection, complete=True, migrations=migrations)
    catalog = read_catalog(
        connection,
        transactions=transactions,
        captured_grants=captured_grants,
        fixed_tables=None if expected_profile is None else expected_profile["tables"],
    )
    try:
        expected = json.loads(
            resources.files(__package__).joinpath("fingerprint_profile.json").read_text()
        )
    except OSError, ValueError:
        raise CoreStorageUnavailable("Oracle recovery catalog profile is unavailable.") from None
    if catalog_profile(catalog, migrations=migrations) != (
        expected if expected_profile is None else expected_profile
    ):
        raise CoreStorageUnavailable("Oracle schema differs from its admitted recovery profile.")
    return catalog


_NATIVE_FAMILIES = {
    "message": (LayoutJournal, "BNV_"),
    "memory-rebuild": (MemoryLayoutJournal, "BMV_"),
    "memory-initial": (InitialMemoryLayoutJournal, "BMO_"),
}
_NATIVE_FIELDS = {
    "family",
    "identity",
    "table",
    "vector_space",
    "runtime_user",
    "present",
    "granted",
    "indexed",
    "partitions",
    "request_digest",
    "scope_key",
    "generation_pin",
}
_VIEWS = {
    "RELEVANCE_VECTOR_INDEX_METADATA",
    "MEMORY_VECTOR_INDEX_METADATA",
    "PLUGIN_RECORD_OBJECT_METADATA",
}


def _require_native(condition):
    if not condition:
        raise CoreStorageUnavailable("Oracle native vector recovery facts are inconsistent.")


def validate_native_manifest(
    objects, *, table_names=None, runtime_user=None, record_fields=None, fixed_tables=None
):
    """Closed inert facts; neither archive nor plugin supplies SQL identifiers."""
    _require_native(type(objects) is list)
    names = set()
    for obj in objects:
        _require_native(type(obj) is dict and set(obj) == _NATIVE_FIELDS)
        _require_native(type(obj["family"]) is str and obj["family"] in _NATIVE_FAMILIES)
        identity = obj["identity"]
        _require_native(type(identity) is str and re.fullmatch(r"[A-Za-z0-9_.:-]{1,256}", identity))
        table = (
            _NATIVE_FAMILIES[obj["family"]][1]
            + sha256(identity.encode("ascii")).hexdigest()[:24].upper()
        )
        _require_native(obj["table"] == table and table not in names)
        names.add(table)
        try:
            space = ModelEmbeddingVectorSpace.from_payload(obj["vector_space"])
        except ValueError, TypeError, KeyError:
            raise CoreStorageUnavailable("Oracle recovery vector space is invalid.") from None
        _require_native(
            space.payload["distance_metric"] == "cosine" and 1 <= space.dimensions <= 8192
        )
        _require_native(
            type(obj["runtime_user"]) is str
            and re.fullmatch(r"[A-Z][A-Z0-9_]{0,127}", obj["runtime_user"])
        )
        _require_native(
            type(obj["request_digest"]) is str
            and re.fullmatch(r"sha256:[0-9a-f]{64}", obj["request_digest"])
        )
        _require_native(all(type(obj[key]) is bool for key in ("present", "granted", "indexed")))
        _require_native(obj["present"] or not (obj["granted"] or obj["indexed"]))
        _require_native(not obj["indexed"] or obj["granted"])
        _require_native(
            (type(obj["partitions"]) is int and obj["partitions"] in (1, 8))
            if obj["indexed"]
            else obj["partitions"] is None
        )
        if obj["family"] == "message":
            _require_native(
                re.fullmatch(r"[0-9a-f-]{36}", identity)
                and obj["scope_key"] is None
                and obj["generation_pin"] is None
            )
        else:
            _require_native(
                type(obj["scope_key"]) is str and re.fullmatch(r"[0-9a-f]{64}", obj["scope_key"])
            )
            _require_native(
                type(obj["generation_pin"]) is str
                and 1 <= len(obj["generation_pin"]) <= 255
                and "\x00" not in obj["generation_pin"]
            )
        if runtime_user is not None:
            _require_native(obj["runtime_user"] == runtime_user)
    if table_names is not None:
        record_tables = {
            obj.name
            for obj, _, _ in manifest_objects([] if record_fields is None else record_fields)
            if obj.kind == "table"
        }
        _require_native(
            len(table_names) == len(set(table_names))
            and set(table_names)
            == set(_SUBSTRATE_TABLES if fixed_tables is None else fixed_tables)
            | {obj["table"] for obj in objects if obj["present"]}
            | record_tables
        )
    _require_native(objects == sorted(objects, key=lambda obj: obj["table"]))
    return objects


def native_definition(obj):
    space = ModelEmbeddingVectorSpace.from_payload(obj["vector_space"])
    table = obj["table"]
    if obj["family"] != "message":
        return generation_definition(
            table,
            obj["scope_key"],
            SimpleNamespace(vector_space=space, generation_pin=obj["generation_pin"]),
        )
    return dict(
        table=table,
        columns=(
            ("JOB_ID", "VARCHAR2", 36),
            ("MESSAGE_ID", "VARCHAR2", 36),
            ("VECTOR_DATA", "VECTOR", space.dimensions),
        ),
        checks={
            "J": "JOB_ID IS NOT NULL",
            "M": "MESSAGE_ID IS NOT NULL",
            "V": "VECTOR_DATA IS NOT NULL",
            "S": "JOB_ID='" + obj["identity"] + "'",
        },
        key_columns=("JOB_ID", "MESSAGE_ID"),
        referenced_table="RELEVANCE_MESSAGE_VECTORS",
    )


def _native_one(connection, transactions, family, identity, journal_type, captured_grants=None):
    request = SimpleNamespace(**{journal_type.identity_column: identity})
    retained = row(
        connection,
        f"SELECT intent_event_id FROM {journal_type.steps_table} "
        f"WHERE {journal_type.identity_column}=:id AND step='table'",
        {"id": identity},
    )
    _require_native(retained is not None)
    event = OracleEventStore(connection, transactions).get_event(retained["intent_event_id"])
    _require_native(event is not None)
    facts = to_json_compatible(
        {k: v for k, v in event.payload.items() if k not in {"request_digest", "step"}}
    )
    _require_native(facts.get(journal_type.identity_column) == identity)
    if family == "message":
        _require_native(facts.get("index_recipe") == INDEX_RECIPE)
    else:
        _require_native(
            facts.get("corpus") == "memory"
            and facts.get("index_kind_id") == INDEX_KIND
            and facts.get("index_kind_digest") == INDEX_DIGEST
        )
    journal = journal_type(connection, transactions, request, facts)
    steps = {step: journal.read(step) for step in ("table", "grant", "index")}
    _require_native(steps["table"] is not None)
    obj = dict(
        family=family,
        identity=identity,
        table=_NATIVE_FAMILIES[family][1]
        + sha256(identity.encode("ascii")).hexdigest()[:24].upper(),
        vector_space=facts["vector_space"],
        runtime_user=facts["runtime_user"],
        request_digest=journal.digest,
        scope_key=facts.get("scope_key"),
        generation_pin=facts.get("generation_pin"),
        present=False,
        granted=False,
        indexed=False,
        partitions=None,
    )
    validate_native_manifest([obj])
    table = obj["table"]

    # A valid empty-built IVF can later hold rows. Preserve the observed target
    # partition count, rather than infer its build-time size from today's rows.
    def inspect_index():
        return inspect_ivf_index(
            connection, table=table, index=table + "_A", recipe=INDEX_RECIPE, empty_at_build=True
        )

    obj["present"] = inspect_definition(
        connection,
        **native_definition(obj),
        vector_index_name=table + "_A" if steps["index"] else None,
        inspect_vector_index=inspect_index,
    )
    obj["granted"] = obj["present"] and inspect_table_grants(connection, table, obj["runtime_user"])
    if captured_grants is not None:
        _require_native(not obj["granted"])
        obj["granted"] = captured_grants.get(table, False)
    obj["indexed"] = obj["present"] and inspect_index()
    retirement = journal.read("retire") if family == "message" else None
    if retirement is not None:
        _require_native(retirement["completion_event_id"] is None or not obj["present"])
    native = dict(table=obj["present"], grant=obj["granted"], index=obj["indexed"])
    previous = None
    for step in ("table", "grant", "index"):
        record = steps[step]
        if record is None:
            _require_native(not native[step])
        else:
            _require_native(
                previous is None
                or (
                    steps[previous] is not None
                    and steps[previous]["completion_event_id"] is not None
                )
            )
            _require_native(
                record["completion_event_id"] is None
                or native[step]
                or (retirement is not None and not obj["present"])
            )
        previous = step
    return obj


def _ivf_auxiliaries(connection, obj):
    """Bind only this owner's admitted global IVF internals, not a VECTOR$ prefix."""
    table, index = obj["table"], obj["table"] + "_A"
    text = row(
        connection,
        "SELECT DBMS_METADATA.GET_XML('VECTOR_INDEX',:name) AS definition FROM dual",
        {"name": index},
    )["definition"]
    _require_native(
        type(text) is str
        and len(text) <= 1024 * 1024
        and "<!DOCTYPE" not in text.upper()
        and "<!ENTITY" not in text.upper()
    )
    try:
        root = ElementTree.fromstring(text)
        nodes = root.findall("./ROW/VECTOR_INDEX_T")
        _require_native(len(nodes) == 1)
        node = nodes[0]

        def value(path):
            found = node.findall(path)
            _require_native(len(found) == 1 and found[0].text is not None)
            return found[0].text.strip()

        owner = row(connection, "SELECT USER AS name FROM dual")["name"]
        _require_native(
            value("IDX_NAME") == index
            and value("BASE_OBJ/NAME") == table
            and value("BASE_OBJ/OWNER_NAME") == owner
            and value("SCHEMA_OBJ/OWNER_NAME") == owner
        )
        _require_native(
            value("TYPE") == "IVF_FLAT"
            and value("DISTANCE") == "COSINE"
            and value("VEC_TYPE") == "FLOAT32"
            and value("ACCURACY") == "95"
            and value("PARALLEL") == "1"
        )
        _require_native(
            int(value("VEC_DIMENSION"))
            == ModelEmbeddingVectorSpace.from_payload(obj["vector_space"]).dimensions
        )
        partitions = int(value("TARGET_CENTROIDS"))
        _require_native(partitions in (1, 8))
        base_id, index_id = int(value("BASE_OBJ_NUM")), int(value("IDX_OBJNUM"))
        for name, kind, oid in ((table, "TABLE", base_id), (index, "INDEX", index_id)):
            _require_native(
                row(
                    connection,
                    "SELECT object_id FROM user_objects WHERE object_name=:name AND object_type=:kind",
                    {"name": name, "kind": kind},
                )
                == {"object_id": oid}
            )
        prefix = f"VECTOR${index}${base_id}_{index_id}_0$IVF_FLAT_"
        centroids, members = prefix + "CENTROIDS", prefix + "CENTROID_PARTITIONS"
        _require_native(value("CENTROIDS_NAME") == centroids)
        _require_native(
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
        _require_native(tuple((c["column_name"], c["data_type"]) for c in actual) == expected)
        _require_native(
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
        _require_native(
            not rows(
                connection, "SELECT 1 FROM user_triggers WHERE table_name=:name", {"name": name}
            )
        )
        _require_native(
            not rows(
                connection, "SELECT 1 FROM user_tab_privs WHERE table_name=:name", {"name": name}
            )
        )
        constraints = rows(
            connection,
            "SELECT constraint_type,status,validated FROM user_constraints WHERE table_name=:name",
            {"name": name},
        )
        _require_native(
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


def read_native_objects(connection, *, transactions=None, captured_grants=None):
    if transactions is None:
        transactions = OracleUnitOfWork(connection, readonly=True)
        with transactions.read_snapshot():
            return read_native_objects(
                connection, transactions=transactions, captured_grants=captured_grants
            )
    transactions.require_readable(connection)
    grants = (
        None
        if captured_grants is None
        else {obj["table"]: obj["granted"] for obj in validate_native_manifest(captured_grants)}
    )
    result, auxiliaries = [], set()
    try:
        for family, (journal, _prefix) in _NATIVE_FAMILIES.items():
            identities = rows(
                connection,
                f"SELECT {journal.identity_column} AS identity FROM {journal.layouts_table}",
            )
            for item in identities:
                obj = _native_one(
                    connection, transactions, family, item["identity"], journal, grants
                )
                if obj["indexed"]:
                    _require_native(admitted_index_version(connection.version))
                    auxiliaries.update(_ivf_auxiliaries(connection, obj))
                result.append(obj)
        result = validate_native_manifest(sorted(result, key=lambda obj: obj["table"]))
        _require_native(captured_grants is None or result == captured_grants)
        return result, auxiliaries
    except KeyError, ValueError, TypeError, NativeVectorLayoutUnavailable:
        raise CoreStorageUnavailable(
            "Oracle native vector recovery facts are inconsistent."
        ) from None


def fixed_catalog(catalog):
    """Strip only inspected derived objects when checking the fixed migration profile."""
    catalog = fixed_record_catalog(catalog)
    tables = {obj["table"] for obj in catalog.get("native_vectors", ()) if obj["present"]}
    related = tables | {
        obj["index_name"] for obj in catalog["indexes"] if obj["table_name"] in tables
    }
    for item in catalog["lobs"]:
        if item["table_name"] in tables:
            related.update((item["segment_name"], item["index_name"]))
    result = {key: value for key, value in catalog.items() if key != "native_vectors"}
    for key, value in result.items():
        if isinstance(value, list):
            result[key] = [
                item
                for item in value
                if item.get("table_name") not in tables
                and not (key == "objects" and item["object_name"] in related)
            ]
    return result
