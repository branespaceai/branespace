"""Exact SQL Server schema catalog, separate from mutable identity counters."""

import json
import re

from branespace.data_layer.common.native_files import resources
from branespace.data_layer.sqlserver.database.connection import _SUBSTRATE_TABLES, _SUBSTRATE_VIEWS
from branespace.data_layer.sqlserver.database.migrations import (
    manifest_digest,
    require_migration_history,
)
from branespace.data_layer.sqlserver.database.statements import identifier, rows
from branespace.kernel.domain.substrate.storage import (
    CoreStorageUnavailable,
    storage_payload_digest,
)

_CURRENT_FUNCTIONS = frozenset(
    {
        "core_json_number",
        "core_json_equal",
        "core_json_type",
        "core_json_scalar",
        "core_json_fragment",
        "core_scoped_grant_coordinate",
        "core_context_operation_coordinate",
        "core_event_selector_prefix",
    }
)


def migration_functions(migrations):
    """Names from an already trusted native prefix, never from observed objects.

    Every declared function body is still included in the exact catalog hash.
    The current closed migration format creates or replaces, never drops functions.
    """
    if migrations is None:
        return _CURRENT_FUNCTIONS
    names = set()
    for item in migrations:
        if re.search(r"^DROP FUNCTION", item.source, re.MULTILINE):
            raise CoreStorageUnavailable("Historical function migration format is unsupported.")
        names.update(
            re.findall(
                r"^CREATE (?:OR ALTER )?FUNCTION \[__core__\]\.([a-z][a-z0-9_]*)\(",
                item.source,
                re.MULTILINE,
            )
        )
    if not names or not names <= _CURRENT_FUNCTIONS:
        raise CoreStorageUnavailable("Historical function inventory is unavailable.")
    return frozenset(names)


def sequence_states(connection):
    return rows(
        connection,
        "SELECT t.name AS table_name,c.name AS column_name,"
        "COALESCE(CONVERT(bigint,c.last_value)+CONVERT(bigint,c.increment_value),CO"
        "NVERT(bigint,c.seed_value)) AS last_number "
        "FROM sys.identity_columns c JOIN sys.tables t ON t.object_id=c.object_id "
        "WHERE t.schema_id=SCHEMA_ID() ORDER BY t.name,c.name",
    )


def _normalize_definition(text, namespace):
    if text is None:
        return None
    parts = re.split(r"('(?:[^']|'')*')", text)
    for index in range(0, len(parts), 2):
        parts[index] = parts[index].replace(identifier(namespace) + ".", "[__core__].")
    return "".join(parts)


def _normalize_index_names(indexes):
    """Keep explicit names; identify generated unique keys by complete structure."""
    generated = {}
    for item in indexes:
        system_named = item.pop("is_system_named")
        if item["is_primary_key"]:
            item["index_name"] = "<primary:" + item["table_name"] + ">"
        elif item["is_unique_constraint"] and system_named:
            generated.setdefault((item["table_name"], item["index_name"]), []).append(item)
    for group in generated.values():
        semantic = [{k: v for k, v in item.items() if k != "index_name"} for item in group]
        semantic.sort(key=lambda item: item["index_column_id"])
        name = "<unique:" + storage_payload_digest(semantic) + ">"
        for item in group:
            item["index_name"] = name


def read_catalog(connection, *, record_tables=(), tables=None, functions=None):
    # An exact trusted plan bounds inspection; this does not admit these objects.
    # Production admission separately checks canonical receipts, hashes and grants.
    if (
        type(record_tables) is not tuple
        or any(
            type(name) is not str or re.fullmatch(r"dr_[a-z2-7]{52}(?:_id)?", name) is None
            for name in record_tables
        )
        or len(record_tables) != len(set(record_tables))
    ):
        raise CoreStorageUnavailable("SQL Server record-table inspection plan is invalid.")
    fixed_tables = _SUBSTRATE_TABLES if tables is None else set(tables)
    tables = rows(
        connection,
        "SELECT name AS table_name,is_memory_optimized,temporal_type,is_filetable,"
        "is_node,is_edge FROM sys.tables WHERE schema_id=SCHEMA_ID() ORDER BY name",
    )
    if {t["table_name"] for t in tables} != fixed_tables | set(record_tables) or any(
        any(
            t[k]
            for k in ("is_memory_optimized", "temporal_type", "is_filetable", "is_node", "is_edge")
        )
        for t in tables
    ):
        raise CoreStorageUnavailable("SQL Server recovery table inventory differs.")
    columns = rows(
        connection,
        "SELECT t.name AS table_name,c.column_id,c.name AS column_name,ty.name AS data_type,"
        "c.max_length,c.precision,c.scale,c.is_nullable,c.collation_name,c.is_identity,c.is_computed,"
        "c.is_rowguidcol,c.is_filestream,c.is_sparse,c.is_column_set,c.generated_always_type,"
        "c.encryption_type,cc.definition AS expression,cc.is_persisted FROM sys.columns c "
        "JOIN sys.tables t ON t.object_id=c.object_id JOIN sys.types ty ON ty.user_type_id=c.user_type_id "
        "LEFT JOIN sys.computed_columns cc ON cc.object_id=c.object_id AND cc.column_id=c.column_id "
        "WHERE t.schema_id=SCHEMA_ID() ORDER BY t.name,c.column_id",
    )
    if any(
        c["data_type"]
        not in {
            "varchar",
            "nvarchar",
            "nchar",
            "bigint",
            "tinyint",
            "int",
            "decimal",
            "float",
            "binary",
            "varbinary",
        }
        or c["encryption_type"] is not None
        or any(
            c[k]
            for k in (
                "is_rowguidcol",
                "is_filestream",
                "is_sparse",
                "is_column_set",
                "generated_always_type",
            )
        )
        or (
            c["data_type"] in {"varchar", "nvarchar", "nchar"}
            and c["collation_name"] != "Latin1_General_100_BIN2_UTF8"
        )
        for c in columns
    ):
        raise CoreStorageUnavailable("SQL Server native column profile differs.")
    defaults = rows(
        connection,
        "SELECT t.name AS table_name,c.name AS column_name,d.definition FROM sys.default_constraints d "
        "JOIN sys.tables t ON t.object_id=d.parent_object_id JOIN sys.columns c ON "
        "c.object_id=t.object_id AND c.column_id=d.parent_column_id "
        "WHERE t.schema_id=SCHEMA_ID() ORDER BY t.name,c.name",
    )
    checks = rows(
        connection,
        "SELECT t.name AS table_name,c.definition,c.is_disabled,c.is_not_trusted,c.is_not_for_replication "
        "FROM sys.check_constraints c JOIN sys.tables t ON t.object_id=c.parent_obj"
        "ect_id WHERE t.schema_id=SCHEMA_ID() ORDER BY t.name,c.definition",
    )
    foreign = rows(
        connection,
        "SELECT t.name AS table_name,rt.name AS parent_table,SCHEMA_NAME(rt.schema_id) AS parent_schema,"
        "c.name AS column_name,rc.name AS parent_column,fc.constraint_column_id AS position,"
        "fk.name AS constraint_name,fk.delete_referential_action,fk.update_referential_action,"
        "fk.is_disabled,fk.is_not_trusted,fk.is_not_for_replication FROM sys.foreign_keys fk "
        "JOIN sys.foreign_key_columns fc ON fc.constraint_object_id=fk.object_id "
        "JOIN sys.tables t ON t.object_id=fk.parent_object_id JOIN sys.tables rt ON"
        " rt.object_id=fk.referenced_object_id "
        "JOIN sys.columns c ON c.object_id=t.object_id AND c.column_id=fc.parent_column_id "
        "JOIN sys.columns rc ON rc.object_id=rt.object_id AND rc.column_id=fc.referenced_column_id "
        "WHERE t.schema_id=SCHEMA_ID() ORDER BY t.name,fk.name,fc.constraint_column_id",
    )
    namespace = connection.destination.namespace
    if any(
        c["is_disabled"] or c["is_not_trusted"] or c["is_not_for_replication"]
        for c in checks + foreign
    ) or any(c["parent_schema"] != namespace for c in foreign):
        raise CoreStorageUnavailable(
            "SQL Server constraints are untrusted or outside Core custody."
        )
    # System-generated constraint names differ on each new schema. Their complete
    # referenced keys and native actions, rather than those names, define identity.
    groups = {}
    for item in foreign:
        groups.setdefault((item["table_name"], item["constraint_name"]), []).append(item)
    for group in groups.values():
        semantic = [
            {k: v for k, v in item.items() if k not in {"constraint_name", "parent_schema"}}
            for item in group
        ]
        name = "<foreign:" + storage_payload_digest(semantic) + ">"
        for item in group:
            item["constraint_name"] = name
            item["parent_schema"] = "<core>"
    indexes = rows(
        connection,
        "SELECT t.name AS table_name,i.name AS index_name,i.type,i.is_unique,i.is_primary_key,i.is_unique_constraint,"
        "i.is_disabled,i.is_hypothetical,i.has_filter,i.filter_definition,c.name AS column_name,"
        "ic.key_ordinal,ic.is_descending_key,ic.is_included_column,ic.index_column_id,kc.is_system_named "
        "FROM sys.indexes i JOIN sys.tables t ON t.object_id=i.object_id "
        "JOIN sys.index_columns ic ON ic.object_id=i.object_id AND ic.index_id=i.index_id "
        "JOIN sys.columns c ON c.object_id=ic.object_id AND c.column_id=ic.column_id "
        "LEFT JOIN sys.key_constraints kc ON kc.parent_object_id=i.object_id AND kc.unique_index_id=i.index_id "
        "WHERE t.schema_id=SCHEMA_ID() AND i.type<>0 ORDER BY t.name,i.index_id,ic.index_column_id",
    )
    if any(i["type"] not in {1, 2} or i["is_disabled"] or i["is_hypothetical"] for i in indexes):
        raise CoreStorageUnavailable("SQL Server recovery index profile is unsupported.")
    _normalize_index_names(indexes)
    programs = rows(
        connection,
        "SELECT o.name,RTRIM(o.type) AS type,m.definition,m.uses_ansi_nulls,m.uses_quoted_identifier,"
        "m.is_schema_bound,m.execute_as_principal_id,tr.is_disabled,tr.is_instead_of_trigger,"
        "OBJECT_NAME(tr.parent_id) AS table_name FROM sys.objects o JOIN sys.sql_modules m ON m.object_id=o.object_id "
        "LEFT JOIN sys.triggers tr ON tr.object_id=o.object_id WHERE o.schema_id=SCHEMA_ID() ORDER BY o.type,o.name",
    )
    if any(
        p["type"] not in {"TR", "FN", "V"} or p["definition"] is None or p["is_disabled"]
        for p in programs
    ):
        raise CoreStorageUnavailable("SQL Server recovery program inventory is unsupported.")
    expected_views = (
        _SUBSTRATE_VIEWS if "relevance_artifact_generations" in fixed_tables else frozenset()
    )
    if {p["name"] for p in programs if p["type"] == "V"} != expected_views:
        raise CoreStorageUnavailable("SQL Server recovery view inventory differs.")
    expected_functions = _CURRENT_FUNCTIONS if functions is None else frozenset(functions)
    if {p["name"] for p in programs if p["type"] == "FN"} != expected_functions:
        raise CoreStorageUnavailable("SQL Server recovery function inventory differs.")
    identities = [
        {"table_name": c["table_name"], "column_name": c["column_name"]}
        for c in columns
        if c["is_identity"]
    ]
    catalog = {
        "sqlserver_major": 17,
        "tables": tables,
        "columns": columns,
        "defaults": defaults,
        "checks": checks,
        "foreign": foreign,
        "indexes": indexes,
        "programs": programs,
        "identities": identities,
    }
    for section, values in catalog.items():
        if isinstance(values, (list, tuple)):
            for item in values:
                for key in ("definition", "expression", "filter_definition"):
                    if key in item:
                        item[key] = _normalize_definition(item[key], namespace)
            catalog[section] = sorted(values, key=lambda item: json.dumps(item, sort_keys=True))
    return catalog


def catalog_profile(catalog, *, migrations=None):
    from branespace.data_layer.sqlserver.extensions.record_recovery import fixed_catalog

    catalog = fixed_catalog(catalog)
    return {
        "schema_version": 1,
        "sqlserver_major": 17,
        "migration_digest": manifest_digest(migrations),
        "catalog_digest": storage_payload_digest(catalog),
        "tables": sorted(item["table_name"] for item in catalog["tables"]),
    }


def require_catalog(connection, *, migrations=None, expected_profile=None):
    from contextlib import nullcontext

    from branespace.data_layer.sqlserver.extensions.record_recovery import (
        admitted_catalog,
        historical_guard_admission,
    )
    from branespace.data_layer.sqlserver.transactions.unit_of_work import (
        SQLServerUnitOfWork,
        in_transaction,
    )

    scope = (
        nullcontext()
        if in_transaction(connection)
        else SQLServerUnitOfWork(connection, readonly=True).read_snapshot()
    )
    with scope:
        require_migration_history(connection, complete=True, migrations=migrations)
        catalog = admitted_catalog(
            connection,
            tables=None if expected_profile is None else expected_profile["tables"],
            _before_guard_revision=historical_guard_admission(migrations, expected_profile),
            functions=migration_functions(migrations),
        )
    try:
        expected = (
            expected_profile
            if expected_profile is not None
            else json.loads(
                resources.files(__package__).joinpath("fingerprint_profile.json").read_text()
            )
        )
    except OSError, ValueError:
        raise CoreStorageUnavailable("SQL Server recovery profile is unavailable.") from None
    if catalog_profile(catalog, migrations=migrations) != expected:
        raise CoreStorageUnavailable(
            "SQL Server schema differs from its admitted recovery profile."
        )
    return catalog
