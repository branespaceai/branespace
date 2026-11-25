"""Closed native Oracle catalog for same-deployment Core recovery."""

import json
import re
from hashlib import sha256
from types import SimpleNamespace

from branespace.data_layer.native_files import resources
from branespace.data_layer.oracle.agents.memory.initial_layout import InitialMemoryLayoutJournal
from branespace.data_layer.oracle.agents.memory.native_journal import MemoryLayoutJournal
from branespace.data_layer.oracle.agents.memory.native_layout import generation_definition
from branespace.data_layer.oracle.database.connection import _SUBSTRATE_TABLES
from branespace.data_layer.oracle.database.migrations import (
    manifest_digest,
    require_migration_history,
)
from branespace.data_layer.oracle.database.snapshots import decode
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
from branespace.data_layer.oracle.models.native_vector_indexes import (
    hnsw_auxiliaries,
    inspect_index,
    inspect_ivf_index,
    ivf_auxiliaries,
)
from branespace.data_layer.oracle.models.native_vector_journal import LayoutJournal
from branespace.data_layer.oracle.models.native_vector_layout import (
    INDEX_RECIPE,
    IVF_INDEX_DIGEST,
    IVF_INDEX_KIND,
    IVF_INDEX_RECIPE,
    admitted_index_version,
)
from branespace.data_layer.oracle.runtime.privileges import fact_routine_inventory
from branespace.data_layer.oracle.substrate.events import OracleEventStore
from branespace.data_layer.oracle.transactions.unit_of_work import OracleUnitOfWork
from branespace.kernel.domain.models.model_embedding import ModelEmbeddingVectorSpace
from branespace.kernel.domain.substrate.json_values import to_json_compatible
from branespace.kernel.domain.substrate.storage import (
    CoreHistoryAdmission,
    CoreStorageUnavailable,
    CoreStoreIdentity,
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
    expected_views = _VIEWS
    if fixed_tables is not None and "MESSAGE_EMBEDDING_SPACES" not in fixed_tables:
        expected_views = _VIEWS - {"MESSAGE_EMBEDDING_INDEXES"}
    if {v["view_name"] for v in views} != expected_views or any(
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
        not in {"VARCHAR2", "CHAR", "CLOB", "NUMBER", "BINARY_DOUBLE", "RAW", "VECTOR", "BLOB"}
        or (
            item["table_name"] == "RELEVANCE_HOST_PROJECTION_COORDINATION"
            and item["column_name"] == "SOURCE_PLUGIN_KEY"
            and (
                item["data_type"] != "RAW"
                or item["data_length"] != 32
                or item["virtual_column"] != "YES"
            )
        )
        or (
            item["data_type"] == "BLOB"
            and (item["table_name"], item["column_name"])
            not in {
                ("RELEVANCE_VECTOR_PAYLOADS", "VECTOR_DATA"),
                ("RELEVANCE_MESSAGE_VECTORS", "VECTOR_DATA"),
                ("RELEVANCE_RECORD_VECTORS", "VECTOR_DATA"),
            }
        )
        or (
            item["virtual_column"] != "NO"
            and not (
                item["table_name"] == "EVENTS"
                and item["column_name"]
                in {
                    "OAUTH_SLOT_DIGEST",
                    "OAUTH_SELECTION_ID",
                    "REMOTE_SOURCE_ID",
                    "OAUTH_CONNECTION_ID",
                    "OAUTH_RESOURCE_IDENTITY",
                    "OAUTH_CEREMONY_SUBJECT_ID",
                    "OAUTH_CEREMONY_AUTHORIZATION_ID",
                    "OAUTH_CEREMONY_CONNECTION_ID",
                    "OAUTH_CEREMONY_PROFILE_ID",
                    "OAUTH_REFRESH_SCOPE_DIGEST",
                    "OAUTH_USE_KIND",
                    "OAUTH_USE_IDENTITY",
                    "OAUTH_USE_BINDING",
                    "OAUTH_USE_PRESENT",
                    "ROUTING_PROFILE_ID",
                    "STORAGE_EFFECTIVE_ADMISSION",
                    "CONTEXT_OPERATION_KEY",
                }
                and item["virtual_column"] == "YES"
            )
            and not (
                item["table_name"] == "RELEVANCE_HOST_PROJECTION_COORDINATION"
                and item["column_name"] == "SOURCE_COORDINATE_KEY"
                and item["virtual_column"] == "YES"
            )
            and not (
                item["table_name"] == "RELEVANCE_HOST_PROJECTION_COORDINATION"
                and item["column_name"] == "SOURCE_PLUGIN_KEY"
                and item["data_type"] == "RAW"
                and item["data_length"] == 32
                and item["virtual_column"] == "YES"
            )
            and not (
                item["table_name"] == "NOTIFICATION_ATTENTION"
                and item["column_name"] in {"INBOX_STATE", "UNREAD_STATE"}
                and item["data_type"] == "NUMBER"
                and item["virtual_column"] == "YES"
            )
        )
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
    routines = rows(
        connection,
        "SELECT name,type,line,text FROM user_source "
        "WHERE type IN ('FUNCTION','PROCEDURE','PACKAGE','PACKAGE BODY','TYPE','TYPE BODY') "
        "ORDER BY name,type,line",
    )
    expected_routines = fact_routine_inventory(tables, columns)
    if {(item["name"], item["type"]) for item in routines} != expected_routines:
        raise CoreStorageUnavailable("Oracle recovery routine inventory differs.")
    if any(
        (
            item["object_type"] not in {"TABLE", "INDEX", "SEQUENCE", "TRIGGER", "LOB", "VIEW"}
            and (item["object_name"], item["object_type"]) not in expected_routines
        )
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
    if routines:
        native["routines"] = routines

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
    "MESSAGE_EMBEDDING_INDEXES",
    "RELEVANCE_VECTOR_INDEX_METADATA",
    "MEMORY_VECTOR_INDEX_METADATA",
    "PLUGIN_RECORD_OBJECT_METADATA",
    "RELEVANCE_VECTOR_MEMBERS",
    "RELEVANCE_MESSAGE_VECTORS",
    "RELEVANCE_RECORD_VECTORS",
    "RELEVANCE_MESSAGE_LEXICAL_TERMS",
    "RELEVANCE_RECORD_LEXICAL_TERMS",
}


def _require_native(condition):
    if not condition:
        raise CoreStorageUnavailable("Oracle native vector recovery facts are inconsistent.")


def validate_native_manifest(
    objects, *, table_names=None, runtime_user=None, record_fields=None, fixed_tables=None
):
    """Closed inert facts; neither archive nor plugin supplies SQL identifiers."""
    _require_native(type(objects) is list)
    names, slots = set(), set()
    for obj in objects:
        _require_native(type(obj) is dict)
        _require_native(
            type(obj.get("family")) is str
            and (obj["family"] in _NATIVE_FAMILIES or obj["family"] == "message-space")
        )
        fields = _NATIVE_FIELDS | (
            {"scope_digest", "slot"} if obj["family"] == "message" else set()
        )
        _require_native(set(obj) == fields)
        identity = obj["identity"]
        _require_native(type(identity) is str and re.fullmatch(r"[A-Za-z0-9_.:-]{1,256}", identity))
        try:
            space = ModelEmbeddingVectorSpace.from_payload(obj["vector_space"])
        except ValueError, TypeError, KeyError:
            raise CoreStorageUnavailable("Oracle recovery vector space is invalid.") from None
        if obj["family"] == "message-space":
            from branespace.data_layer.oracle.models.embedding_spaces import table_name

            _require_native(identity == space.digest)
            table = table_name(space)
        else:
            table = (
                _NATIVE_FAMILIES[obj["family"]][1]
                + sha256(identity.encode("ascii")).hexdigest()[:24].upper()
            )
        _require_native(obj["table"] == table and table not in names)
        names.add(table)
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
            if obj["indexed"] and obj["family"].startswith("memory-")
            else obj["partitions"] is None
        )
        if obj["family"] == "message":
            _require_native(
                re.fullmatch(r"[0-9a-f-]{36}", identity)
                and obj["scope_key"] is None
                and obj["generation_pin"] is None
                and type(obj["scope_digest"]) is str
                and re.fullmatch(r"sha256:[0-9a-f]{64}", obj["scope_digest"])
                and type(obj["slot"]) is int
                and obj["slot"] in (0, 1)
            )
            coordinate = (obj["scope_digest"], obj["slot"])
            _require_native(coordinate not in slots)
            slots.add(coordinate)
        elif obj["family"] == "message-space":
            _require_native(
                obj["scope_key"] is None
                and obj["generation_pin"] is None
                and obj["request_digest"] == identity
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
    if obj["family"] == "message-space":
        from branespace.data_layer.oracle.models.embedding_spaces import definition

        return definition(space)
    if obj["family"] != "message":
        return generation_definition(
            table,
            obj["scope_key"],
            SimpleNamespace(vector_space=space, generation_pin=obj["generation_pin"]),
        )
    return dict(
        table=table,
        columns=(
            ("SCOPE_DIGEST", "VARCHAR2", 71),
            ("MESSAGE_ID", "VARCHAR2", 36),
            ("ARTIFACT_DIGEST", "VARCHAR2", 71),
            ("VECTOR_DATA", "VECTOR", space.dimensions),
        ),
        checks={
            "S": "SCOPE_DIGEST IS NOT NULL",
            "M": "MESSAGE_ID IS NOT NULL",
            "A": "ARTIFACT_DIGEST IS NOT NULL",
            "V": "VECTOR_DATA IS NOT NULL",
            "C": "SCOPE_DIGEST='" + obj["scope_digest"] + "'",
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
    )


def _native_one(
    connection, transactions, family, identity, journal_type, captured_grants=None, origins=None
):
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
        _require_native(origins[identity] == (facts.get("scope_digest"), facts.get("slot")))
    else:
        _require_native(
            facts.get("corpus") == "memory"
            and facts.get("index_kind_id") == IVF_INDEX_KIND
            and facts.get("index_kind_digest") == IVF_INDEX_DIGEST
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
    if family == "message":
        obj.update(scope_digest=facts.get("scope_digest"), slot=facts.get("slot"))
        request.vector_space = ModelEmbeddingVectorSpace.from_payload(facts["vector_space"])
    validate_native_manifest([obj])
    table = obj["table"]

    # A valid empty-built IVF can later hold rows. Preserve the observed target
    # partition count, rather than infer its build-time size from today's rows.
    def inspect_native_index():
        if family == "message":
            return inspect_index(connection, request)
        return inspect_ivf_index(
            connection,
            table=table,
            index=table + "_A",
            recipe=IVF_INDEX_RECIPE,
            empty_at_build=True,
        )

    obj["present"] = inspect_definition(
        connection,
        **native_definition(obj),
        vector_index_name=table + "_A" if steps["index"] else None,
        inspect_vector_index=inspect_native_index,
    )
    obj["granted"] = obj["present"] and inspect_table_grants(connection, table, obj["runtime_user"])
    if captured_grants is not None:
        _require_native(not obj["granted"])
        obj["granted"] = captured_grants.get(table, False)
    obj["indexed"] = obj["present"] and inspect_native_index()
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
            _require_native(record["completion_event_id"] is None or native[step])
        previous = step
    return obj


def _message_origins(connection, *, upgraded=frozenset()):
    """Reconcile shared physical origins once, independently of historical Jobs."""
    origins, coordinates = {}, {}
    for item in rows(
        connection, "SELECT scope_digest,slot,origin_job_id FROM relevance_native_vector_slots"
    ):
        coordinate = (item["scope_digest"], item["slot"])
        _require_native(
            type(coordinate[0]) is str
            and re.fullmatch(r"sha256:[0-9a-f]{64}", coordinate[0])
            and type(coordinate[1]) is int
            and coordinate[1] in (0, 1)
            and item["origin_job_id"] not in origins
            and coordinate not in coordinates
        )
        origins[item["origin_job_id"]] = coordinate
        coordinates[coordinate] = item["origin_job_id"]
    states = {
        (item["scope_digest"], item["slot"]): item
        for item in rows(connection, "SELECT * FROM relevance_native_vector_slot_state")
    }
    _require_native(set(states) == set(coordinates))
    bindings, revisions = {}, set()
    for item in rows(
        connection,
        "SELECT b.*,g.scope_digest AS generation_scope,g.lineage_id,g.base_epoch,g.published_epoch "
        "FROM relevance_native_vector_bindings b LEFT JOIN relevance_artifact_generations g "
        "ON g.job_id=b.job_id",
    ):
        coordinate = (item["scope_digest"], item["slot"])
        state = states.get(coordinate)
        revision = (*coordinate, item["serving_revision"])
        _require_native(
            state is not None
            and item["generation_scope"] == coordinate[0]
            and type(item["serving_revision"]) is int
            and 0 < item["serving_revision"] <= state["serving_revision"]
            and item["job_id"] not in bindings
            and revision not in revisions
        )
        bindings[item["job_id"]] = item
        revisions.add(revision)
    for coordinate, state in states.items():
        current = bindings.get(state["current_job_id"])
        _require_native(
            current is not None
            and (current["scope_digest"], current["slot"]) == coordinate
            and current["serving_revision"] == state["serving_revision"]
            and type(state["ready"]) is int
            and state["ready"] in (0, 1)
            and type(state["applied_epoch"]) is int
            and state["applied_epoch"] >= 0
        )
        if state["ready"] and coordinates[coordinate] not in upgraded:
            expected = current["published_epoch"]
            expected = (current["base_epoch"] or 0) if expected is None else expected
            _require_native(
                state["lineage_id"] == current["lineage_id"] and state["applied_epoch"] == expected
            )
    for item in rows(
        connection,
        "SELECT r.job_id,r.request_digest,e.event_type,e.source,e.actor_id,e.payload_json,"
        "e.sequence,a.event_id AS abandonment_event_id,a.request_digest AS abandonment_digest,"
        "aevent.sequence AS abandonment_sequence FROM relevance_native_binding_retirements r "
        "LEFT JOIN events e ON e.id=r.completion_event_id "
        "LEFT JOIN relevance_host_projection_abandonments a ON a.job_id=r.job_id "
        "LEFT JOIN events aevent ON aevent.id=a.event_id",
    ):
        selected = bindings.get(item["job_id"])
        _require_native(
            selected is not None
            and item["request_digest"] == item["abandonment_digest"]
            and item["event_type"] == "kernel.storage.native_vector_binding.retired.v1"
            and item["source"] == "kernel.storage.native_vector_layout"
            and item["actor_id"] == "local.node.operator"
            and item["sequence"] > item["abandonment_sequence"]
        )
        payload = decode(item["payload_json"])
        expected = dict(
            job_id=item["job_id"],
            retirement_request_digest=item["request_digest"],
            abandonment_event_id=item["abandonment_event_id"],
            scope_digest=selected["scope_digest"],
            slot=selected["slot"],
            serving_revision=selected["serving_revision"],
            origin_job_id=coordinates[(selected["scope_digest"], selected["slot"])],
        )
        _require_native(set(payload) == {*expected, "history"})
        _require_native(
            {key: value for key, value in payload.items() if key != "history"} == expected
        )
        history = dict(payload["history"])
        history["identity"] = CoreStoreIdentity(**history["identity"])
        CoreHistoryAdmission(**history)  # Historical custody is never compared to today's history.
    return origins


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
        upgraded = set()
        if row(connection, "SELECT 1 FROM user_tables WHERE table_name='MESSAGE_EMBEDDING_SPACES'"):
            from branespace.data_layer.oracle.models.embedding_space_setup import (
                check_event,
                inspect_space,
                setup_facts,
            )
            from branespace.data_layer.relevance.vectors.records import space_from_row

            events = OracleEventStore(connection, transactions)
            for saved in rows(
                connection,
                "SELECT v.*,s.table_name,s.runtime_user,s.setup_event_id,s.ready_event_id "
                "FROM message_embedding_spaces s JOIN relevance_vector_spaces v ON v.space_digest=s.space_digest",
            ):
                space = space_from_row(saved)
                facts = setup_facts(space, saved["runtime_user"])
                _require_native(saved["table_name"] == facts["table_name"])
                check_event(events, saved["setup_event_id"], "requested", facts)
                table = facts["table_name"]
                present, granted, indexed = inspect_space(
                    connection,
                    space,
                    saved["runtime_user"],
                    captured_grant=None if grants is None else grants.get(table, False),
                )
                if saved["ready_event_id"]:
                    check_event(events, saved["ready_event_id"], "ready", facts)
                    _require_native(present and granted and indexed)
                obj = dict(
                    family="message-space",
                    identity=space.digest,
                    table=table,
                    vector_space=dict(space.payload),
                    runtime_user=saved["runtime_user"],
                    request_digest=space.digest,
                    scope_key=None,
                    generation_pin=None,
                    present=present,
                    granted=granted,
                    indexed=indexed,
                    partitions=None,
                )
                if indexed:
                    auxiliaries.update(hnsw_auxiliaries(connection, obj))
                result.append(obj)
            for item in rows(
                connection,
                "SELECT u.origin_job_id,u.space_digest,s.ready_event_id,t.intent_event_id "
                "FROM message_embedding_slot_upgrades u "
                "JOIN message_embedding_spaces s ON s.space_digest=u.space_digest "
                "LEFT JOIN relevance_native_vector_steps t ON t.job_id=u.origin_job_id AND t.step='table'",
            ):
                _require_native(item["ready_event_id"] is not None)
                intent = (
                    events.get_event(item["intent_event_id"]) if item["intent_event_id"] else None
                )
                _require_native(
                    intent is not None and intent.payload.get("job_id") == item["origin_job_id"]
                )
                original_space = ModelEmbeddingVectorSpace.from_payload(
                    to_json_compatible(intent.payload["vector_space"])
                )
                _require_native(original_space.digest == item["space_digest"])
                from branespace.data_layer.oracle.models.native_vector_layout import layout_name

                if (
                    row(
                        connection,
                        "SELECT 1 FROM user_tables WHERE table_name=:1",
                        (layout_name(item["origin_job_id"]),),
                    )
                    is None
                ):
                    upgraded.add(item["origin_job_id"])
        origins = _message_origins(connection, upgraded=upgraded)
        for family, (journal, _prefix) in _NATIVE_FAMILIES.items():
            identities = rows(
                connection,
                f"SELECT {journal.identity_column} AS identity FROM {journal.layouts_table}",
            )
            if family == "message":
                _require_native({item["identity"] for item in identities} == set(origins))
            for item in identities:
                if family == "message" and item["identity"] in upgraded:
                    continue
                obj = _native_one(
                    connection, transactions, family, item["identity"], journal, grants, origins
                )
                if obj["indexed"]:
                    _require_native(admitted_index_version(connection.version))
                    inspector = hnsw_auxiliaries if family == "message" else ivf_auxiliaries
                    auxiliaries.update(inspector(connection, obj))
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
