"""Closed PostgreSQL 17 catalog contract for native Core backup and restore."""

import json
import re

from branespace.data_layer.common.native_files import resources
from branespace.data_layer.postgresql.database.migrations import (
    manifest_digest,
    require_migration_history,
)
from branespace.data_layer.postgresql.database.native_catalog import (
    fixed_catalog,
    read_native_objects,
)
from branespace.data_layer.postgresql.extensions.record_recovery import (
    fixed_catalog as fixed_record_catalog,
)
from branespace.data_layer.postgresql.extensions.record_recovery import (
    read_record_objects,
)
from branespace.data_layer.postgresql.runtime.history import history_snapshot
from branespace.kernel.domain.substrate.storage import (
    CoreStorageUnavailable,
    storage_payload_digest,
)

_SUPPORTED_TYPES = {
    "text",
    "bytea",
    "bigint",
    "integer",
    "smallint",
    "boolean",
    "double precision",
    "numeric",
}

VECTOR_READ_VIEWS = (
    "relevance_vector_members",
    "relevance_message_vectors",
    "relevance_record_vectors",
    "relevance_message_lexical_terms",
    "relevance_record_lexical_terms",
)


def supported_value_type(name):
    # Length-constrained text remains a string value. Its exact typmod is still
    # retained and compared in the admitted native catalog fingerprint.
    return (
        name in _SUPPORTED_TYPES
        or re.fullmatch(r"character varying\([1-9][0-9]*\)", name) is not None
    )


def read_catalog(connection, *, verify_record_fields=True):
    """Inspect normalized native definitions within one coherent observation."""
    with history_snapshot(connection):
        return _read_catalog(connection, verify_record_fields=verify_record_fields)


def _read_catalog(connection, *, verify_record_fields):
    namespace = connection.execute("SELECT current_schema() AS name").fetchone()["name"]
    version = connection.execute("SHOW server_version_num").fetchone()["server_version_num"]
    if int(version) // 10000 != 17:
        raise CoreStorageUnavailable("Native restore requires the admitted PostgreSQL 17 profile.")
    native = read_native_objects(connection)
    native_tables = {obj["table"] for obj in native if obj["present"]}
    relations = connection.execute(
        "SELECT c.relname AS name, c.relkind AS kind, c.relpersistence AS persistence, "
        "c.relrowsecurity AS row_security, c.relforcerowsecurity AS force_security, "
        "c.relreplident AS replica_identity, c.relispartition AS partition, "
        "c.reloptions AS options, c.reltablespace AS tablespace, am.amname AS access_method "
        "FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace "
        'LEFT JOIN pg_am am ON am.oid=c.relam WHERE n.nspname=%s ORDER BY c.relname COLLATE "C"',
        (namespace,),
    ).fetchall()
    if not relations or any(
        row["kind"] not in {"r", "i", "S"}
        and not (row["kind"] == "v" and row["name"] in VECTOR_READ_VIEWS)
        for row in relations
    ):
        raise CoreStorageUnavailable("Core schema contains an unsupported native object.")
    columns = connection.execute(
        "SELECT c.relname AS table_name, a.attnum AS position, a.attname AS name, "
        "format_type(a.atttypid,a.atttypmod) AS type, a.attnotnull AS required, "
        "a.attidentity AS identity, a.attgenerated AS generated, a.attstorage AS storage, "
        "a.attcompression AS compression, col.collname AS collation, "
        "pg_get_expr(d.adbin,d.adrelid) AS default_value "
        "FROM pg_attribute a JOIN pg_class c ON c.oid=a.attrelid "
        "JOIN pg_namespace n ON n.oid=c.relnamespace "
        "LEFT JOIN pg_collation col ON col.oid=a.attcollation "
        "LEFT JOIN pg_attrdef d ON d.adrelid=a.attrelid AND d.adnum=a.attnum "
        "WHERE n.nspname=%s AND c.relkind IN ('r','v') AND a.attnum>0 AND NOT a.attisdropped "
        'ORDER BY c.relname COLLATE "C", a.attnum',
        (namespace,),
    ).fetchall()
    if any(
        not supported_value_type(row["type"])
        and not (row["table_name"] in native_tables and row["name"] == "vector_data")
        for row in columns
    ):
        raise CoreStorageUnavailable("Core schema contains an unsupported native value type.")
    constraints = connection.execute(
        "SELECT c.relname AS table_name, k.conname AS name, k.contype AS kind, "
        "k.condeferrable AS deferrable, k.condeferred AS deferred, k.convalidated AS validated, "
        "pg_get_constraintdef(k.oid,true) AS definition "
        "FROM pg_constraint k JOIN pg_class c ON c.oid=k.conrelid "
        "JOIN pg_namespace n ON n.oid=c.relnamespace WHERE n.nspname=%s "
        'ORDER BY c.relname COLLATE "C", k.conname COLLATE "C"',
        (namespace,),
    ).fetchall()
    indexes = connection.execute(
        "SELECT c.relname AS name, t.relname AS table_name, i.indisvalid AS valid, i.indisready AS ready, "
        "i.indisunique AS unique_index, i.indisprimary AS primary_index, "
        "pg_get_indexdef(c.oid,0,false) AS definition "
        "FROM pg_index i JOIN pg_class c ON c.oid=i.indexrelid JOIN pg_class t ON t.oid=i.indrelid "
        "JOIN pg_namespace n ON n.oid=c.relnamespace WHERE n.nspname=%s "
        'ORDER BY c.relname COLLATE "C"',
        (namespace,),
    ).fetchall()
    triggers = connection.execute(
        "SELECT c.relname AS table_name, t.tgname AS name, t.tgenabled AS enabled, "
        "pg_get_triggerdef(t.oid,false) AS definition FROM pg_trigger t "
        "JOIN pg_class c ON c.oid=t.tgrelid JOIN pg_namespace n ON n.oid=c.relnamespace "
        "WHERE n.nspname=%s AND NOT t.tgisinternal "
        'ORDER BY c.relname COLLATE "C",t.tgname COLLATE "C"',
        (namespace,),
    ).fetchall()
    functions = connection.execute(
        "SELECT p.proname AS name, pg_get_function_identity_arguments(p.oid) AS arguments, "
        "p.prokind AS kind, p.prosecdef AS security_definer, p.proconfig AS configuration, "
        "pg_get_functiondef(p.oid) AS definition FROM pg_proc p "
        "JOIN pg_namespace n ON n.oid=p.pronamespace WHERE n.nspname=%s "
        'ORDER BY p.proname COLLATE "C", pg_get_function_identity_arguments(p.oid) COLLATE "C"',
        (namespace,),
    ).fetchall()
    sequences = connection.execute(
        "SELECT c.relname AS name, format_type(s.seqtypid,NULL) AS type, s.seqstart AS start, "
        "s.seqincrement AS increment, s.seqmax AS maximum, s.seqmin AS minimum, "
        "s.seqcache AS cache, s.seqcycle AS cycle FROM pg_sequence s "
        "JOIN pg_class c ON c.oid=s.seqrelid JOIN pg_namespace n ON n.oid=c.relnamespace "
        'WHERE n.nspname=%s ORDER BY c.relname COLLATE "C"',
        (namespace,),
    ).fetchall()
    views = connection.execute(
        "SELECT c.relname AS name,pg_get_viewdef(c.oid,false) AS definition "
        "FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace "
        "WHERE n.nspname=%s AND c.relkind='v' ORDER BY c.relname COLLATE \"C\"",
        (namespace,),
    ).fetchall()
    # Reject object classes outside this schema's closed SQL profile, including
    # custom types, rules, policies, inherited tables and extension-owned code.
    unsupported = connection.execute(
        "SELECT EXISTS(SELECT 1 FROM pg_type t JOIN pg_namespace n ON n.oid=t.typnamespace "
        "WHERE n.nspname=%s AND NOT (t.typtype='c' AND t.typrelid<>0) AND t.typelem=0) "
        "OR EXISTS(SELECT 1 FROM pg_policy p JOIN pg_class c ON c.oid=p.polrelid "
        "JOIN pg_namespace n ON n.oid=c.relnamespace WHERE n.nspname=%s) "
        "OR EXISTS(SELECT 1 FROM pg_rewrite r JOIN pg_class c ON c.oid=r.ev_class "
        "JOIN pg_namespace n ON n.oid=c.relnamespace WHERE n.nspname=%s "
        "AND NOT (c.relkind='v' AND c.relname=ANY(%s) AND r.rulename='_RETURN' "
        "AND r.ev_type='1' AND r.is_instead)) "
        "OR EXISTS(SELECT 1 FROM pg_inherits h JOIN pg_class c ON c.oid=h.inhrelid "
        "JOIN pg_namespace n ON n.oid=c.relnamespace WHERE n.nspname=%s) "
        "OR EXISTS(SELECT 1 FROM pg_extension e JOIN pg_namespace n ON n.oid=e.extnamespace "
        "WHERE n.nspname=%s) "
        "OR EXISTS(SELECT 1 FROM pg_collation x JOIN pg_namespace n ON n.oid=x.collnamespace "
        "WHERE n.nspname=%s) "
        "OR EXISTS(SELECT 1 FROM pg_operator x JOIN pg_namespace n ON n.oid=x.oprnamespace "
        "WHERE n.nspname=%s) "
        "OR EXISTS(SELECT 1 FROM pg_conversion x JOIN pg_namespace n ON n.oid=x.connamespace "
        "WHERE n.nspname=%s) "
        "OR EXISTS(SELECT 1 FROM pg_opclass x JOIN pg_namespace n ON n.oid=x.opcnamespace "
        "WHERE n.nspname=%s) "
        "OR EXISTS(SELECT 1 FROM pg_opfamily x JOIN pg_namespace n ON n.oid=x.opfnamespace "
        "WHERE n.nspname=%s) "
        "OR EXISTS(SELECT 1 FROM pg_ts_config x JOIN pg_namespace n ON n.oid=x.cfgnamespace "
        "WHERE n.nspname=%s) "
        "OR EXISTS(SELECT 1 FROM pg_ts_dict x JOIN pg_namespace n ON n.oid=x.dictnamespace "
        "WHERE n.nspname=%s) "
        "OR EXISTS(SELECT 1 FROM pg_ts_parser x JOIN pg_namespace n ON n.oid=x.prsnamespace "
        "WHERE n.nspname=%s) "
        "OR EXISTS(SELECT 1 FROM pg_ts_template x JOIN pg_namespace n ON n.oid=x.tmplnamespace "
        "WHERE n.nspname=%s) "
        "OR EXISTS(SELECT 1 FROM pg_statistic_ext x JOIN pg_namespace n ON n.oid=x.stxnamespace "
        "WHERE n.nspname=%s) AS present",
        (namespace, namespace, namespace, list(VECTOR_READ_VIEWS), *((namespace,) * 12)),
    ).fetchone()["present"]
    if unsupported:
        raise CoreStorageUnavailable("Core schema contains an unsupported native object.")
    result = {
        "postgres_major": 17,
        "relations": relations,
        "columns": columns,
        "constraints": constraints,
        "indexes": indexes,
        "triggers": triggers,
        "functions": functions,
        "sequences": sequences,
        "views": views,
    }
    # The namespace is an exact validated lowercase identifier. Normalize only
    # its SQL qualification, never ownership, data, role or credential strings.
    raw = json.dumps(result, sort_keys=True, separators=(",", ":"), allow_nan=False)
    result = json.loads(raw.replace(namespace + ".", "<core>."))
    if native:
        result["native_vectors"] = native
    if verify_record_fields:
        records = read_record_objects(connection, result)
        if records:
            result["record_fields"] = records
    return result


def catalog_profile(catalog, *, migrations=None):
    """Used only by the explicit disposable regeneration test/tooling."""
    catalog = fixed_record_catalog(fixed_catalog(catalog))
    return {
        "schema_version": 1,
        "postgres_major": 17,
        "migration_digest": manifest_digest(migrations),
        "catalog_digest": storage_payload_digest(catalog),
        "tables": sorted(row["name"] for row in catalog["relations"] if row["kind"] == "r"),
        "sequences": sorted(row["name"] for row in catalog["sequences"]),
    }


def require_catalog(connection, *, profile="managed", migrations=None, expected_profile=None):
    if profile not in {"managed", "personal"}:
        raise CoreStorageUnavailable("Native snapshot ownership profile is invalid.")
    require_migration_history(connection, complete=True, migrations=migrations)
    catalog = read_catalog(connection)
    try:
        expected = json.loads(
            resources.files("branespace.data_layer.postgresql.database")
            .joinpath("fingerprint_profile.json")
            .read_text(encoding="utf-8")
        )
    except OSError, ValueError:
        raise CoreStorageUnavailable("Native snapshot profile is unavailable.") from None
    if profile == "personal":
        expected = expected.get("personal")
    else:
        expected.pop("personal", None)
    if expected_profile is not None:
        expected = expected_profile
    if catalog_profile(catalog, migrations=migrations) != expected:
        raise CoreStorageUnavailable("Native schema differs from the admitted snapshot profile.")
    return catalog
