"""Canonical native-record receipts and closed SQLServer recovery inspection."""

import re
from dataclasses import replace
from hashlib import sha256

from branespace.data_layer.common.domain_record_fields.preparation import (
    EVENT_SOURCE,
    LAYOUT_BRANE_TYPE,
    PREPARATION_BRANE_TYPE,
    digest,
    layout_facts,
)
from branespace.data_layer.sqlserver.database.statements import execute
from branespace.data_layer.sqlserver.database.statements import row as native_row
from branespace.data_layer.sqlserver.database.statements import rows as native_rows
from branespace.data_layer.sqlserver.substrate.events import SQLServerEventStore
from branespace.data_layer.sqlserver.transactions.unit_of_work import (
    SQLServerUnitOfWork,
    in_transaction,
)
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.domain_records.storage import (
    RecordSchemaReceipt,
    RecordSchemaUnavailable,
)

from .record_schema import (
    GUARD_REVISION,
    GUARD_REVISION_FUNCTIONS,
    GUARD_REVISION_TABLES,
    historical_guard_definition,
    historical_guard_objects,
    identifier,
    qualified,
    schema_plan,
)


def type_key(plugin_id, record_type_id, compiler_id):
    return bytes.fromhex(digest([plugin_id, record_type_id, compiler_id])[7:])


def require(value):
    if not value:
        raise RecordSchemaUnavailable("Native record preparation facts are inconsistent.")


class SchemaCatalog:
    def __init__(self, connection, transactions=None):
        self._connection = connection
        self.transactions = transactions or SQLServerUnitOfWork(connection)
        self.events = SQLServerEventStore(connection, self.transactions)
        self.event_ids = set()

    def require_transaction(self):
        require(in_transaction(self._connection))

    def plan(self, request):
        """Keep each layout's original canonical compiler facts after revision 1."""
        self.require_transaction()
        plan, selected = schema_plan(request), []
        legacy = False
        for layout, objects in zip(plan.layouts, plan.objects, strict=True):
            retained = native_row(
                self._connection,
                "SELECT * FROM plugin_record_field_layouts WHERE layout_digest=%(1)s",
                (layout.layout_digest,),
            )
            if retained is not None:
                facts = self.retained_layout(retained)
                if facts != layout_facts(layout, objects):
                    objects = historical_guard_objects(objects)
                    require(facts == layout_facts(layout, objects))
                    require(retained["completion_event_id"] is not None)
                    legacy = True
            selected.append(objects)
        if legacy:
            require_guard_revision(self._connection)
        return replace(plan, objects=tuple(selected))

    def _events(self, row, phase, facts, *, settled_facts=None):
        self.require_transaction()
        brane_id = row[phase + "_brane_id"]
        brane_type = LAYOUT_BRANE_TYPE if phase == "layout" else PREPARATION_BRANE_TYPE
        require(
            native_row(
                self._connection,
                "SELECT id,brane_type FROM branes WHERE id=%(1)s",
                (brane_id,),
            )
            == {"id": brane_id, "brane_type": brane_type}
        )
        entered = None
        for name, key, value in (
            ("entered", "intent_event_id", facts),
            ("settled", "completion_event_id", settled_facts or facts),
        ):
            if name == "settled" and row[key] is None:
                continue
            event = self.events.get_event(row[key])
            require(
                event is not None
                and event.id == row[key]
                and event.source == EVENT_SOURCE
                and (event.actor_id == "local.node.operator")
                and (event.event_type == f"{EVENT_SOURCE}.{phase}_{name}.v1")
                and (
                    canonical_json_bytes(event.payload)
                    == canonical_json_bytes({"brane_id": brane_id, **value})
                )
            )
            require(entered is None or event.sequence > entered.sequence)
            entered = event
            self.event_ids.add(event.id)

    def retained_layout(self, row):
        self.require_transaction()
        require(
            row["type_key"]
            == type_key(row["declaring_plugin_id"], row["record_type_id"], row["compiler_id"])
        )
        objects = native_rows(
            self._connection,
            "SELECT ordinal,object_name,object_kind,definition_digest FROM plugin_record_field_objects "
            "WHERE layout_digest=%(1)s ORDER BY ordinal",
            (row["layout_digest"],),
        )
        require(objects and [item["ordinal"] for item in objects] == list(range(len(objects))))
        facts = {
            "plugin_id": row["declaring_plugin_id"],
            "record_type_id": row["record_type_id"],
            "declaration_digest": row["declaration_digest"],
            "compiler_id": row["compiler_id"],
            "layout_digest": row["layout_digest"],
            "root_table": row["root_table"],
            "objects": [
                {
                    "name": item["object_name"],
                    "kind": item["object_kind"],
                    "definition_digest": item["definition_digest"],
                }
                for item in objects
            ],
        }
        require(
            row["layout_digest"]
            == digest(
                {"compiler": row["compiler_id"], "declaration_digest": row["declaration_digest"]}
            )
        )
        entered = {**facts, "runtime_user": row["runtime_user"]}
        require((row["catalog_digest"] is None) == (row["completion_event_id"] is None))
        self._events(
            row,
            "layout",
            entered,
            settled_facts={**entered, "catalog_digest": row["catalog_digest"]},
        )
        return facts

    def layout(self, layout, objects):
        self.require_transaction()
        row = native_row(
            self._connection,
            "SELECT * FROM plugin_record_field_layouts WHERE layout_digest=%(1)s",
            (layout.layout_digest,),
        )
        if row is not None:
            require(self.retained_layout(row) == layout_facts(layout, objects))
        return row

    def retained_preparation(self, row, layouts):
        self.require_transaction()
        links = native_rows(
            self._connection,
            "SELECT layout_digest,ordinal FROM plugin_record_preparation_layouts "
            "WHERE request_digest=%(1)s ORDER BY ordinal",
            (row["request_digest"],),
        )
        require(
            links
            and [item["ordinal"] for item in links] == list(range(len(links)))
            and all(item["layout_digest"] in layouts for item in links)
        )
        retained = [layouts[item["layout_digest"]] for item in links]
        first = retained[0][0]
        require(
            all(
                item[0]["declaring_plugin_id"] == row["declaring_plugin_id"]
                and item[0]["compiler_id"] == first["compiler_id"]
                and (item[0]["runtime_user"] == row["runtime_user"])
                for item in retained
            )
        )
        require(
            row["completion_event_id"] is None
            or all(item[0]["completion_event_id"] is not None for item in retained)
        )
        facts = {
            "plugin_id": row["declaring_plugin_id"],
            "plugin_version": row["plugin_version"],
            "manifest_digest": row["manifest_digest"],
            "runtime_artifact_revision": row["runtime_artifact_revision"],
            "declarations": [
                {
                    "record_type_id": item[0]["record_type_id"],
                    "declaration_digest": item[0]["declaration_digest"],
                }
                for item in retained
            ],
            "compiler_id": first["compiler_id"],
            "layouts": [
                {"layout_digest": item[0]["layout_digest"], "definition_digest": digest(item[1])}
                for item in retained
            ],
        }
        require(digest(facts) == row["request_digest"])
        self._events(row, "preparation", {**facts, "runtime_user": row["runtime_user"]})
        return (facts, {item["layout_digest"] for item in links})

    def preparation(self, plan):
        self.require_transaction()
        row = native_row(
            self._connection,
            "SELECT * FROM plugin_record_schema_preparations WHERE request_digest=%(1)s",
            (plan.digest,),
        )
        if row is not None:
            request = plan.request
            require(
                tuple(
                    row[key]
                    for key in (
                        "declaring_plugin_id",
                        "plugin_version",
                        "manifest_digest",
                        "runtime_artifact_revision",
                    )
                )
                == (
                    request.plugin_id,
                    request.plugin_version,
                    request.manifest_digest,
                    request.runtime_artifact_revision,
                )
            )
            links = native_rows(
                self._connection,
                "SELECT layout_digest,ordinal FROM plugin_record_preparation_layouts "
                "WHERE request_digest=%(1)s ORDER BY ordinal",
                (plan.digest,),
            )
            require(
                [(item["layout_digest"], item["ordinal"]) for item in links]
                == [(layout.layout_digest, index) for index, layout in enumerate(plan.layouts)]
            )
            self._events(row, "preparation", {**plan.facts, "runtime_user": row["runtime_user"]})
        return row

    def require_prepared(self, request):
        plan = self.plan(request)
        current = self.preparation(plan)
        require(current is not None and current["completion_event_id"] is not None)
        admitted_catalog(self._connection)
        return RecordSchemaReceipt(request.digest, current["completion_event_id"])


def record_catalog(catalog, objects):
    """Capture every native fact for the finite compiler-owned tables and guards."""
    require(type(objects) is list and objects)
    names = set()
    for item in objects:
        require(type(item) is dict and set(item) == {"name", "kind", "definition_digest"})
        require(item["kind"] in {"table", "trigger"})
        require(_name(item["name"]) and item["name"] not in names)
        require(_digest(item["definition_digest"]))
        names.add(item["name"])
    tables = {item["name"] for item in objects if item["kind"] == "table"}
    triggers = {item["name"] for item in objects if item["kind"] == "trigger"}
    require(tables and triggers == {name + "_g" for name in tables})
    return _record_catalog(catalog, tables, triggers)


def _record_catalog(catalog, tables, triggers):
    names = tables | triggers
    result = {
        key: [row for row in catalog[key] if row["table_name"] in tables]
        for key in ("tables", "columns", "defaults", "checks", "foreign", "indexes", "identities")
    }
    # Include unexpected programs attached to these tables so none can hide
    # outside the retained hash or be mistaken for an unrelated Core program.
    result["programs"] = [
        row for row in catalog["programs"] if row["name"] in names or row["table_name"] in tables
    ]
    require({row["table_name"] for row in result["tables"]} == tables)
    require(len(result["tables"]) == len(tables))
    require({row["name"] for row in result["programs"]} == triggers)
    require(len(result["programs"]) == len(triggers))
    require(
        all(
            row["type"] == "TR" and row["name"] == row["table_name"] + "_g"
            for row in result["programs"]
        )
    )
    require({row["table_name"] for row in result["columns"]} == tables)
    return result


def require_grants(connection, tables, runtime_user):
    principal = native_row(connection, "SELECT DATABASE_PRINCIPAL_ID(%(1)s) AS id", (runtime_user,))
    require(principal is not None and type(principal["id"]) is int and principal["id"] > 0)
    expected = {(principal["id"], privilege, "G", 0) for privilege in ("SELECT", "INSERT")}
    for table in tables:
        grants = native_rows(
            connection,
            "SELECT p.grantee_principal_id,p.permission_name,p.state,p.minor_id "
            "FROM sys.database_permissions p JOIN sys.tables t ON t.object_id=p.major_id "
            "WHERE p.class=1 AND t.schema_id=SCHEMA_ID() AND t.name=%(1)s",
            (table,),
        )
        require(
            {
                (
                    item["grantee_principal_id"],
                    item["permission_name"],
                    item["state"],
                    item["minor_id"],
                )
                for item in grants
            }
            == expected
        )


def read_record_objects(
    connection, catalog, *, before_guard_revision=False, _guard_revision_verified=False
):
    """Validate retained native objects against canonical preparation history."""
    journal = SchemaCatalog(connection)
    journal.require_transaction()
    layouts, manifest = {}, []
    for row in native_rows(
        connection, "SELECT * FROM plugin_record_field_layouts ORDER BY layout_digest"
    ):
        facts = journal.retained_layout(row)
        require(row["layout_digest"] not in layouts)
        layouts[row["layout_digest"]] = row, facts
        if row["completion_event_id"] is None:
            names = {item["name"] for item in facts["objects"]}
            require(
                not names.intersection(
                    {item["table_name"] for item in catalog["tables"]}
                    | {item["name"] for item in catalog["programs"]}
                )
            )
            continue
        observed = record_catalog(catalog, facts["objects"])
        historical, changed = guard_receipt_catalog(
            observed, facts["objects"], before_revision=before_guard_revision
        )
        if changed and not _guard_revision_verified:
            require_guard_revision(connection)
            _guard_revision_verified = True
        require(digest(historical) == row["catalog_digest"])
        tables = sorted(item["name"] for item in facts["objects"] if item["kind"] == "table")
        require_grants(connection, tables, row["runtime_user"])
        manifest.append(
            {
                "layout_digest": row["layout_digest"],
                # Archives describe the actual current native catalog. The
                # original preparation receipt above remains historical truth.
                "catalog_digest": digest(observed),
                "runtime_user": row["runtime_user"],
                "tables": tables,
                "triggers": sorted(
                    [item["table_name"], item["name"]] for item in observed["programs"]
                ),
            }
        )
    referenced = set()
    for row in native_rows(
        connection, "SELECT * FROM plugin_record_schema_preparations ORDER BY request_digest"
    ):
        _, links = journal.retained_preparation(row, layouts)
        referenced.update(links)
    require(referenced == set(layouts))
    require(
        journal.event_ids
        == {
            row["id"]
            for row in native_rows(
                connection, "SELECT id FROM events WHERE source=%(1)s", (EVENT_SOURCE,)
            )
        }
    )
    return validate_manifest(manifest)


def require_guard_revision(connection):
    """Historical receipt interpretation requires the exact admitted migration."""
    from branespace.data_layer.sqlserver.database.migrations import (
        load_migrations,
        require_migration_history,
    )

    migrations = load_migrations()
    require(sum(item.name == GUARD_REVISION for item in migrations) == 1)
    require_migration_history(connection, complete=True, migrations=migrations)


def guard_receipt_catalog(observed, objects, *, before_revision=False):
    """Prove exact predecessor/successor bytes; no general catalog normalization."""
    expected = {item["name"]: item["definition_digest"] for item in objects}
    historical, changed = [], False
    for program in observed["programs"]:
        current = program["definition"]
        if before_revision:
            successor = current.replace(
                " AS BEGIN SET XACT_ABORT OFF; SET NOCOUNT ON; ",
                " AS BEGIN SET XACT_ABORT ON; SET NOCOUNT ON; ",
                1,
            )
            require(historical_guard_definition({**program, "definition": successor}) == current)
            require("sha256:" + sha256(current.encode()).hexdigest() == expected[program["name"]])
            historical.append(program)
            continue
        predecessor = historical_guard_definition(program)
        actual = "sha256:" + sha256(current.encode()).hexdigest()
        if actual == expected[program["name"]]:
            historical.append(program)
        else:
            require(
                "sha256:" + sha256(predecessor.encode()).hexdigest() == expected[program["name"]]
            )
            historical.append({**program, "definition": predecessor})
            changed = True
    return {**observed, "programs": historical}, changed


def preflight_guard_revision(connection):
    """Operator migration only: unresolved old intent requires reconciliation."""
    from branespace.data_layer.sqlserver.database.catalog import read_catalog

    with SQLServerUnitOfWork(connection, readonly=True).read_snapshot():
        require(
            native_row(
                connection,
                "SELECT 1 AS pending WHERE EXISTS(SELECT 1 FROM plugin_record_field_layouts "
                "WHERE completion_event_id IS NULL) OR EXISTS(SELECT 1 FROM "
                "plugin_record_schema_preparations WHERE completion_event_id IS NULL)",
            )
            is None
        )
        candidates = native_rows(
            connection,
            "SELECT object_name FROM plugin_record_field_objects WHERE object_kind='table'",
        )
        catalog = read_catalog(
            connection,
            record_tables=tuple(item["object_name"] for item in candidates),
            tables=GUARD_REVISION_TABLES,
            functions=GUARD_REVISION_FUNCTIONS,
        )
        admitted = read_record_objects(connection, catalog, before_guard_revision=True)
        guards = {pair[1] for item in admitted for pair in item["triggers"]}
        require(
            all(
                program["uses_ansi_nulls"]
                and program["uses_quoted_identifier"]
                and not program["is_schema_bound"]
                and program["execute_as_principal_id"] is None
                for program in catalog["programs"]
                if program["name"] in guards
            )
        )


def verify_guard_revision_repair(connection):
    """Explicit readback for the exact started revision, never ordinary admission."""
    from branespace.data_layer.sqlserver.database.catalog import read_catalog
    from branespace.data_layer.sqlserver.database.migrations import load_migrations

    migrations = load_migrations()
    positions = [index for index, item in enumerate(migrations) if item.name == GUARD_REVISION]
    require(len(positions) == 1)
    selected = migrations[: positions[0] + 1]
    with SQLServerUnitOfWork(connection, readonly=True).read_snapshot():
        records = native_rows(
            connection,
            "SELECT version,name,checksum,outcome FROM core_schema_migrations ORDER BY version",
        )
        require(
            list(records)
            == [
                {
                    "version": item.version,
                    "name": item.name,
                    "checksum": item.checksum,
                    "outcome": "started" if index == len(selected) - 1 else "applied",
                }
                for index, item in enumerate(selected)
            ]
        )
        candidates = native_rows(
            connection,
            "SELECT object_name FROM plugin_record_field_objects WHERE object_kind='table'",
        )
        catalog = read_catalog(
            connection,
            record_tables=tuple(item["object_name"] for item in candidates),
            tables=GUARD_REVISION_TABLES,
            functions=GUARD_REVISION_FUNCTIONS,
        )
        read_record_objects(connection, catalog, _guard_revision_verified=True)
    return True


def admitted_record_tables(connection):
    """Avoid a whole-schema inventory when canonical preparation is empty.

    All four projections and their canonical event source must be empty in the
    caller's snapshot. A missing projection alone is not an empty history.
    Nonempty or inconsistent preparation retains the complete existing audit.
    """
    require(in_transaction(connection))
    occupied = native_row(
        connection,
        "SELECT 1 AS present WHERE "
        "EXISTS(SELECT 1 FROM plugin_record_field_layouts) OR "
        "EXISTS(SELECT 1 FROM plugin_record_field_objects) OR "
        "EXISTS(SELECT 1 FROM plugin_record_schema_preparations) OR "
        "EXISTS(SELECT 1 FROM plugin_record_preparation_layouts) OR "
        "EXISTS(SELECT 1 FROM events WHERE source=%(1)s)",
        (EVENT_SOURCE,),
    )
    if occupied is None:
        return set()
    catalog = admitted_catalog(connection)
    return {name for item in catalog["record_fields"] for name in item["tables"]}


def admitted_catalog(connection, *, tables=None, functions=None, _before_guard_revision=False):
    from branespace.data_layer.sqlserver.database.catalog import read_catalog

    require(in_transaction(connection))
    # This list only bounds inspection. Canonical events, native digests and
    # exact grants below must all agree before it becomes an admitted manifest.
    candidates = native_rows(
        connection,
        "SELECT o.object_name FROM plugin_record_field_objects o "
        "JOIN plugin_record_field_layouts l ON l.layout_digest=o.layout_digest "
        "WHERE o.object_kind='table' AND l.completion_event_id IS NOT NULL",
    )
    catalog = read_catalog(
        connection,
        record_tables=tuple(item["object_name"] for item in candidates),
        tables=tables,
        functions=functions,
    )
    catalog["record_fields"] = read_record_objects(
        connection, catalog, before_guard_revision=_before_guard_revision
    )
    return catalog


def historical_guard_admission(migrations, expected_profile):
    """Old modules are inspectable only under an exact declared recovery route."""
    from branespace.data_layer.sqlserver.database.migrations import (
        forward_recovery_catalog,
        manifest_digest,
    )

    if migrations is None or any(item.name == GUARD_REVISION for item in migrations):
        return False
    require(expected_profile is not None)
    route = forward_recovery_catalog(manifest_digest(migrations))
    require(tuple(migrations) == route.source)
    require(expected_profile == route.declaration.catalog_profile)
    require(any(item.name == GUARD_REVISION for item in route.target))
    return True


def _name(value):
    return type(value) is str and re.fullmatch(r"[a-z][a-z0-9_]{0,127}", value) is not None


def _digest(value):
    return type(value) is str and re.fullmatch(r"sha256:[0-9a-f]{64}", value) is not None


def validate_manifest(records, *, table_names=None, runtime_user=None):
    require(type(records) is list and len(records) <= 1024)
    names, layouts = set(), set()
    for item in records:
        require(
            type(item) is dict
            and set(item)
            == {
                "layout_digest",
                "catalog_digest",
                "runtime_user",
                "tables",
                "triggers",
            }
        )
        require(_digest(item["layout_digest"]) and _digest(item["catalog_digest"]))
        require(item["layout_digest"] not in layouts)
        layouts.add(item["layout_digest"])
        require(_name(item["runtime_user"]))
        require(runtime_user is None or item["runtime_user"] == runtime_user)
        tables = item["tables"]
        require(type(tables) is list and tables and all(map(_name, tables)))
        require(tables == sorted(set(tables)) and not names.intersection(tables))
        require(all(re.fullmatch(r"dr_[a-z2-7]{52}(?:_id)?", name) for name in tables))
        names.update(tables)
        require(item["triggers"] == [[name, name + "_g"] for name in tables])
        if table_names is not None:
            require(set(tables) <= set(table_names))
    require(records == sorted(records, key=lambda item: item["layout_digest"]))
    return records


def fixed_catalog(catalog):
    records = validate_manifest(catalog.get("record_fields", []))
    tables = {name for item in records for name in item["tables"]}
    triggers = {pair[1] for item in records for pair in item["triggers"]}
    result = {key: value for key, value in catalog.items() if key != "record_fields"}
    for key in ("tables", "columns", "defaults", "checks", "foreign", "indexes", "identities"):
        result[key] = [row for row in catalog[key] if row["table_name"] not in tables]
    result["programs"] = [row for row in catalog["programs"] if row["name"] not in triggers]
    return result


def archive_record_catalog(catalog, current, *, runtime_user):
    """Validate an authenticated backup's fixed schema and exact native layouts.

    Archive and fingerprint authentication precede this inspection. Only the
    selected adapter can publish these native definitions during capture; plugin
    declarations or source files never become recovery SQL authority.
    """
    require(type(catalog) is dict and set(catalog) == set(current))
    records = validate_manifest(catalog["record_fields"], runtime_user=runtime_user)
    admitted = {
        item["layout_digest"]: item
        for item in validate_manifest(current["record_fields"], runtime_user=runtime_user)
    }
    require(
        canonical_json_bytes(fixed_catalog(catalog)) == canonical_json_bytes(fixed_catalog(current))
    )
    owners = {name: key for key, item in admitted.items() for name in item["tables"]}
    tables = set()
    for item in records:
        key = item["layout_digest"]
        require(key not in admitted or item == admitted[key])
        require(all(owners.get(name, key) == key for name in item["tables"]))
        observed = _record_catalog(
            catalog, set(item["tables"]), {pair[1] for pair in item["triggers"]}
        )
        require(digest(observed) == item["catalog_digest"])
        tables.update(item["tables"])
    # Compile the finite native recipe now, before any replacement is entered.
    _record_statements(catalog, tables)
    return catalog


def drop_later_record_tables(connection, current, restored, *, runtime_user, require_current):
    """Remove only authenticated later objects inside the replacement transaction."""
    require(in_transaction(connection))
    archive_record_catalog(restored, current, runtime_user=runtime_user)
    retained = {item["layout_digest"] for item in restored["record_fields"]}
    tables = {
        name
        for item in current["record_fields"]
        if item["layout_digest"] not in retained
        for name in item["tables"]
    }
    if not tables:
        return
    # Disabled foreign keys still prevent DROP TABLE. Remove only constraints
    # attached to the exact tables being removed; other owners stay untouched.
    foreign = native_rows(
        connection,
        "SELECT t.name AS table_name,f.name AS constraint_name "
        "FROM sys.foreign_keys f JOIN sys.tables t ON t.object_id=f.parent_object_id "
        "WHERE t.schema_id=SCHEMA_ID() ORDER BY t.name,f.name",
    )
    for item in foreign:
        if item["table_name"] in tables:
            require_current()
            execute(
                connection,
                "ALTER TABLE "
                + qualified(item["table_name"])
                + " DROP CONSTRAINT "
                + identifier(item["constraint_name"]),
            )
    for table in sorted(tables):
        require_current()
        # SQL Server drops the table's triggers, indexes and object grants too.
        execute(connection, "DROP TABLE " + qualified(table))


def _record_column(column):
    require(
        not any(
            column[key]
            for key in (
                "is_identity",
                "is_computed",
                "is_rowguidcol",
                "is_filestream",
                "is_sparse",
                "is_column_set",
                "generated_always_type",
            )
        )
        and column["encryption_type"] is None
        and column["expression"] is None
        and column["is_persisted"] is None
        and column["scale"] == 0
    )
    kind, size = column["data_type"], column["max_length"]
    if kind == "nvarchar":
        require(type(size) is int and (size == -1 or 2 <= size <= 8000 and size % 2 == 0))
        require(
            column["collation_name"] == "Latin1_General_100_BIN2_UTF8" and column["precision"] == 0
        )
        native = (
            f"NVARCHAR({'max' if size == -1 else size // 2}) COLLATE Latin1_General_100_BIN2_UTF8"
        )
    else:
        require(kind in {"bigint", "tinyint"} and column["collation_name"] is None)
        require((size, column["precision"]) == ((8, 19) if kind == "bigint" else (1, 3)))
        native = kind.upper()
    return (
        identifier(column["column_name"])
        + " "
        + native
        + (" NULL" if column["is_nullable"] else " NOT NULL")
    )


def _record_keys(catalog, table, columns):
    indexes = {}
    for item in catalog["indexes"]:
        if item["table_name"] == table:
            require(
                item["type"] == 2
                and item["is_unique"]
                and bool(item["is_primary_key"]) != bool(item["is_unique_constraint"])
                and not any(
                    item[key]
                    for key in (
                        "is_disabled",
                        "is_hypothetical",
                        "has_filter",
                        "is_included_column",
                    )
                )
                and item["filter_definition"] is None
                and item["column_name"] in columns
            )
            indexes.setdefault(item["index_name"], []).append(item)
    require(sum(bool(items[0]["is_primary_key"]) for items in indexes.values()) == 1)
    result = []
    for name, items in sorted(indexes.items()):
        items.sort(key=lambda item: item["key_ordinal"])
        require([item["key_ordinal"] for item in items] == list(range(1, len(items) + 1)))
        require([item["index_column_id"] for item in items] == list(range(1, len(items) + 1)))
        primary = items[0]["is_primary_key"]
        require(all(item["is_primary_key"] == primary for item in items))
        if primary:
            require(name == "<primary:" + table + ">")
            name = table + "_rpk"
        else:
            require(re.fullmatch(re.escape(table) + r"_c[0-9]+", name) is not None)
        keys = ",".join(
            identifier(item["column_name"]) + (" DESC" if item["is_descending_key"] else " ASC")
            for item in items
        )
        result.append(
            "CONSTRAINT "
            + identifier(name)
            + " "
            + ("PRIMARY KEY" if primary else "UNIQUE")
            + " NONCLUSTERED ("
            + keys
            + ")"
        )
    return result


def _record_statements(catalog, tables):
    """Reconstruct only the native shapes produced by the record compiler."""
    definitions, foreign, programs = [], [], []
    all_columns = {}
    for item in catalog["columns"]:
        all_columns.setdefault(item["table_name"], set()).add(item["column_name"])
    require(
        not any(
            item["table_name"] in tables for item in catalog["defaults"] + catalog["identities"]
        )
    )
    for table in sorted(tables):
        columns = sorted(
            (item for item in catalog["columns"] if item["table_name"] == table),
            key=lambda item: item["column_id"],
        )
        require(
            columns and [item["column_id"] for item in columns] == list(range(1, len(columns) + 1))
        )
        parts = [_record_column(item) for item in columns]
        parts.extend(_record_keys(catalog, table, all_columns[table]))
        checks = [item for item in catalog["checks"] if item["table_name"] == table]
        for index, item in enumerate(checks):
            require(
                not any(
                    item[key] for key in ("is_disabled", "is_not_trusted", "is_not_for_replication")
                )
            )
            require(type(item["definition"]) is str and item["definition"].startswith("("))
            parts.append(
                "CONSTRAINT "
                + identifier(table + "_rc" + str(index))
                + " CHECK "
                + item["definition"]
            )
        definitions.append("CREATE TABLE " + qualified(table) + " (" + ",".join(parts) + ")")
        references = {}
        for item in catalog["foreign"]:
            if item["table_name"] == table:
                require(
                    item["parent_schema"] == "<core>"
                    and item["parent_table"] in all_columns
                    and item["column_name"] in all_columns[table]
                    and item["parent_column"] in all_columns[item["parent_table"]]
                    and not any(
                        item[key]
                        for key in (
                            "delete_referential_action",
                            "update_referential_action",
                            "is_disabled",
                            "is_not_trusted",
                            "is_not_for_replication",
                        )
                    )
                )
                references.setdefault(item["constraint_name"], []).append(item)
        for index, items in enumerate(references.values()):
            items.sort(key=lambda item: item["position"])
            require([item["position"] for item in items] == list(range(1, len(items) + 1)))
            parent = items[0]["parent_table"]
            require(all(item["parent_table"] == parent for item in items))
            foreign.append(
                "ALTER TABLE "
                + qualified(table)
                + " ADD CONSTRAINT "
                + identifier(table + "_rf" + str(index))
                + " FOREIGN KEY ("
                + ",".join(identifier(item["column_name"]) for item in items)
                + ") REFERENCES "
                + qualified(parent)
                + " ("
                + ",".join(identifier(item["parent_column"]) for item in items)
                + ")"
            )
        guards = [item for item in catalog["programs"] if item["table_name"] == table]
        require(len(guards) == 1)
        guard = guards[0]
        require(
            guard["name"] == table + "_g"
            and guard["type"] == "TR"
            and guard["uses_ansi_nulls"]
            and guard["uses_quoted_identifier"]
            and guard["execute_as_principal_id"] is None
            and not any(
                guard[key] for key in ("is_schema_bound", "is_disabled", "is_instead_of_trigger")
            )
            and type(guard["definition"]) is str
            and guard["definition"].startswith(
                "CREATE TRIGGER " + qualified(guard["name"]) + " ON " + qualified(table) + " "
            )
        )
        programs.append(guard["definition"])
    return tuple(definitions + foreign + programs)


def reconstruct_record_tables(connection, current, restored, *, runtime_user, require_current):
    """Rebuild missing authenticated layouts, then inspect native DDL before import."""
    from branespace.data_layer.sqlserver.database.catalog import read_catalog

    require(in_transaction(connection))
    archive_record_catalog(restored, current, runtime_user=runtime_user)
    present = {item["layout_digest"] for item in current["record_fields"]}
    tables = {
        name
        for item in restored["record_fields"]
        if item["layout_digest"] not in present
        for name in item["tables"]
    }
    for statement in _record_statements(restored, tables):
        require_current()
        execute(connection, statement)
    for table in sorted(tables):
        require_current()
        execute(
            connection,
            "GRANT SELECT,INSERT ON OBJECT::"
            + qualified(table)
            + " TO "
            + identifier(runtime_user),
        )
    expected_tables = tuple(
        sorted(name for item in restored["record_fields"] for name in item["tables"])
    )
    require_current()
    actual = {
        **read_catalog(connection, record_tables=expected_tables),
        "record_fields": restored["record_fields"],
    }
    require(canonical_json_bytes(actual) == canonical_json_bytes(restored))
    require_grants(connection, expected_tables, runtime_user)
