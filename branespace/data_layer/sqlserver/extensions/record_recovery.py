"""Canonical native-record receipts and closed SQLServer recovery inspection."""

import re

from branespace.data_layer.domain_record_fields.preparation import (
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

from .record_schema import identifier, qualified, schema_plan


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
        plan = schema_plan(request)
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


def read_record_objects(connection, catalog):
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
        require(digest(observed) == row["catalog_digest"])
        tables = sorted(item["name"] for item in facts["objects"] if item["kind"] == "table")
        require_grants(connection, tables, row["runtime_user"])
        manifest.append(
            {
                "layout_digest": row["layout_digest"],
                "catalog_digest": row["catalog_digest"],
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


def admitted_catalog(connection):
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
        connection, record_tables=tuple(item["object_name"] for item in candidates)
    )
    catalog["record_fields"] = read_record_objects(connection, catalog)
    return catalog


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


def archive_record_catalog(catalog, current):
    """Admit an exact historical subset of currently authenticated native layouts.

    Tables survive plugin uninstall. Ordinary later preparation therefore adds
    immutable layouts without changing the shapes retained by an earlier backup.
    This route does not reconstruct missing tables or execute archived SQL.
    """
    require(type(catalog) is dict and set(catalog) == set(current))
    records = validate_manifest(catalog["record_fields"])
    admitted = {item["layout_digest"]: item for item in validate_manifest(current["record_fields"])}
    require(all(item == admitted.get(item["layout_digest"]) for item in records))
    retained = {item["layout_digest"] for item in records}
    removed = [item for key, item in admitted.items() if key not in retained]
    tables = {name for item in removed for name in item["tables"]}
    triggers = {pair[1] for item in removed for pair in item["triggers"]}
    expected = {**current, "record_fields": records}
    for key in ("tables", "columns", "defaults", "checks", "foreign", "indexes", "identities"):
        expected[key] = [row for row in current[key] if row["table_name"] not in tables]
    expected["programs"] = [row for row in current["programs"] if row["name"] not in triggers]
    require(canonical_json_bytes(catalog) == canonical_json_bytes(expected))
    return catalog


def drop_later_record_tables(connection, current, restored, *, require_current):
    """Remove only authenticated later objects inside the replacement transaction."""
    require(in_transaction(connection))
    archive_record_catalog(restored, current)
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
