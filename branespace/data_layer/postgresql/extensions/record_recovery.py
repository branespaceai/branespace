"""Canonical native-record receipts and closed PostgreSQL recovery inspection."""

import re

from psycopg.pq import TransactionStatus

from branespace.data_layer.common.domain_record_fields.preparation import (
    EVENT_SOURCE,
    LAYOUT_BRANE_TYPE,
    PREPARATION_BRANE_TYPE,
    digest,
    layout_facts,
)
from branespace.data_layer.postgresql.substrate.events import PostgreSQLEventStore
from branespace.data_layer.postgresql.transactions.unit_of_work import PostgreSQLUnitOfWork
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.domain_records.storage import (
    RecordSchemaReceipt,
    RecordSchemaUnavailable,
)

from .record_schema import schema_plan


def require(value):
    if not value:
        raise RecordSchemaUnavailable("Native record preparation facts are inconsistent.")


class SchemaCatalog:
    def __init__(self, connection, transactions=None):
        self._connection = connection
        self.transactions = transactions or PostgreSQLUnitOfWork(connection)
        self.events = PostgreSQLEventStore(connection, self.transactions)
        self.event_ids = set()

    def require_transaction(self):
        require(self._connection.info.transaction_status == TransactionStatus.INTRANS)

    def _events(self, row, phase, facts, *, settled_facts=None):
        self.require_transaction()
        brane_id = row[phase + "_brane_id"]
        brane_type = LAYOUT_BRANE_TYPE if phase == "layout" else PREPARATION_BRANE_TYPE
        require(
            self._connection.execute(
                "SELECT 1 FROM branes WHERE id=%s AND brane_type=%s", (brane_id, brane_type)
            ).fetchone()
            is not None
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
                and event.source == EVENT_SOURCE
                and event.actor_id == "local.node.operator"
                and event.event_type == f"{EVENT_SOURCE}.{phase}_{name}.v1"
                and canonical_json_bytes(event.payload)
                == canonical_json_bytes({"brane_id": brane_id, **value})
            )
            require(entered is None or event.sequence > entered.sequence)
            entered = event
            self.event_ids.add(event.id)

    def retained_layout(self, row):
        objects = self._connection.execute(
            "SELECT ordinal,object_name,object_kind,definition_digest FROM plugin_record_field_objects "
            "WHERE layout_digest=%s ORDER BY ordinal",
            (row["layout_digest"],),
        ).fetchall()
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
        row = self._connection.execute(
            "SELECT * FROM plugin_record_field_layouts WHERE layout_digest=%s",
            (layout.layout_digest,),
        ).fetchone()
        if row is not None:
            require(self.retained_layout(row) == layout_facts(layout, objects))
        return row

    def retained_preparation(self, row, layouts):
        links = self._connection.execute(
            "SELECT layout_digest,ordinal FROM plugin_record_preparation_layouts "
            "WHERE request_digest=%s ORDER BY ordinal",
            (row["request_digest"],),
        ).fetchall()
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
                and item[0]["runtime_user"] == row["runtime_user"]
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
        return facts, {item["layout_digest"] for item in links}

    def preparation(self, plan):
        self.require_transaction()
        row = self._connection.execute(
            "SELECT * FROM plugin_record_schema_preparations WHERE request_digest=%s",
            (plan.digest,),
        ).fetchone()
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
            links = self._connection.execute(
                "SELECT layout_digest,ordinal FROM plugin_record_preparation_layouts "
                "WHERE request_digest=%s ORDER BY ordinal",
                (plan.digest,),
            ).fetchall()
            require(
                [(item["layout_digest"], item["ordinal"]) for item in links]
                == [(layout.layout_digest, index) for index, layout in enumerate(plan.layouts)]
            )
            self._events(row, "preparation", {**plan.facts, "runtime_user": row["runtime_user"]})
        return row

    def require_prepared(self, request):
        from branespace.data_layer.postgresql.database.catalog import read_catalog

        plan = schema_plan(request)
        current = self.preparation(plan)
        require(current is not None and current["completion_event_id"] is not None)
        # Startup and activation inspect native definitions and grants. Hot DML
        # reads only current receipts in its already admitted coherent session.
        read_catalog(self._connection)
        return RecordSchemaReceipt(request.digest, current["completion_event_id"])


def record_catalog(catalog, objects):
    """Finite native dependencies, including server-normalized checks and bodies."""
    tables = {obj["name"] for obj in objects if obj["kind"] == "table"}
    functions = {obj["name"] for obj in objects if obj["kind"] == "function"}
    triggers = {obj["name"] for obj in objects if obj["kind"] == "trigger"}
    indexes = [row for row in catalog["indexes"] if row["table_name"] in tables]
    names = tables | {row["name"] for row in indexes}
    result = {
        "relations": [row for row in catalog["relations"] if row["name"] in names],
        "indexes": indexes,
        "functions": [row for row in catalog["functions"] if row["name"] in functions],
        **{
            key: [row for row in catalog[key] if row["table_name"] in tables]
            for key in ("columns", "constraints", "triggers")
        },
    }
    require({row["name"] for row in result["relations"] if row["kind"] == "r"} == tables)
    require(
        {row["name"] for row in result["functions"]} == functions
        and len(result["functions"]) == len(functions)
    )
    require(
        {row["name"] for row in result["triggers"]} == triggers
        and len(result["triggers"]) == len(triggers)
    )
    return result


def require_grants(connection, tables, runtime_user):
    role = connection.execute(
        "SELECT oid FROM pg_roles WHERE rolname=%s", (runtime_user,)
    ).fetchone()
    require(role is not None)
    expected = {(role["oid"], privilege, False) for privilege in ("SELECT", "INSERT")}
    for table in tables:
        rows = connection.execute(
            "SELECT a.grantee,a.privilege_type,a.is_grantable FROM pg_class c "
            "JOIN pg_namespace n ON n.oid=c.relnamespace "
            "CROSS JOIN LATERAL aclexplode(COALESCE(c.relacl,acldefault('r',c.relowner))) a "
            "WHERE n.nspname=current_schema() AND c.relname=%s AND a.grantee<>c.relowner",
            (table,),
        ).fetchall()
        require({(r["grantee"], r["privilege_type"], r["is_grantable"]) for r in rows} == expected)


def read_record_objects(connection, catalog):
    """Read retained schemas without plugin files or executing retained definitions."""
    journal = SchemaCatalog(connection)
    journal.require_transaction()
    layouts, manifest = {}, []
    for row in connection.execute(
        "SELECT * FROM plugin_record_field_layouts ORDER BY layout_digest"
    ).fetchall():
        facts = journal.retained_layout(row)
        layouts[row["layout_digest"]] = row, facts
        if row["completion_event_id"] is None:
            names = {obj["name"] for obj in facts["objects"]}
            require(
                not any(
                    item["name"] in names
                    for key in ("relations", "functions", "triggers")
                    for item in catalog[key]
                )
            )
            continue
        observed = record_catalog(catalog, facts["objects"])
        require(digest(observed) == row["catalog_digest"])
        tables = sorted(obj["name"] for obj in facts["objects"] if obj["kind"] == "table")
        require_grants(connection, tables, row["runtime_user"])
        manifest.append(
            {
                "layout_digest": row["layout_digest"],
                "catalog_digest": row["catalog_digest"],
                "runtime_user": row["runtime_user"],
                "tables": tables,
                "functions": sorted(item["name"] for item in observed["functions"]),
                "triggers": sorted(
                    [item["table_name"], item["name"]] for item in observed["triggers"]
                ),
                "constraints": sorted(
                    [item["kind"], item["table_name"], item["name"]]
                    for item in observed["constraints"]
                ),
                "indexes": sorted(item["name"] for item in observed["indexes"]),
            }
        )
    referenced = set()
    for row in connection.execute(
        "SELECT * FROM plugin_record_schema_preparations ORDER BY request_digest"
    ).fetchall():
        _, links = journal.retained_preparation(row, layouts)
        referenced.update(links)
    require(referenced == set(layouts))
    require(
        journal.event_ids
        == {
            row["id"]
            for row in connection.execute(
                "SELECT id FROM events WHERE source=%s", (EVENT_SOURCE,)
            ).fetchall()
        }
    )
    return validate_manifest(manifest)


_MANIFEST_FIELDS = {
    "layout_digest",
    "catalog_digest",
    "runtime_user",
    "tables",
    "functions",
    "triggers",
    "constraints",
    "indexes",
}


def validate_manifest(records, *, table_names=None, runtime_user=None):
    require(type(records) is list and len(records) <= 1024)
    names, layouts = set(), set()
    for record in records:
        require(type(record) is dict and set(record) == _MANIFEST_FIELDS)
        for key in ("layout_digest", "catalog_digest"):
            require(type(record[key]) is str and re.fullmatch(r"sha256:[0-9a-f]{64}", record[key]))
        require(record["layout_digest"] not in layouts)
        layouts.add(record["layout_digest"])
        require(_name(record["runtime_user"]))
        require(runtime_user is None or record["runtime_user"] == runtime_user)
        for key in ("tables", "functions", "indexes"):
            values = record[key]
            require(
                type(values) is list and all(map(_name, values)) and values == sorted(set(values))
            )
            require(not names.intersection(values))
            names.update(values)
        require(record["tables"])
        require(all(re.fullmatch(r"dr_[a-z2-7]{52}(?:_id)?", name) for name in record["tables"]))
        require(
            all(
                re.fullmatch(r"dr_[a-z2-7]{52}(?:_id)?_[gmr]f", name)
                for name in record["functions"]
            )
        )
        for key, size in (("triggers", 2), ("constraints", 3)):
            values = record[key]
            require(type(values) is list and values == sorted(values))
            require(
                all(
                    type(item) is list
                    and len(item) == size
                    and all(map(_name, item))
                    and item[-2] in record["tables"]
                    for item in values
                )
            )
            require(len({tuple(item) for item in values}) == len(values))
        require(all(item[0] in {"p", "u", "c", "f"} for item in record["constraints"]))
        if table_names is not None:
            require(set(record["tables"]) <= set(table_names))
    require(records == sorted(records, key=lambda item: item["layout_digest"]))
    return records


def _name(value):
    return type(value) is str and re.fullmatch(r"[a-z][a-z0-9_]{0,62}", value) is not None


def fixed_catalog(catalog):
    records = catalog.get("record_fields", ())
    tables = {name for item in records for name in item["tables"]}
    indexes = {name for item in records for name in item["indexes"]}
    functions = {name for item in records for name in item["functions"]}
    result = {key: value for key, value in catalog.items() if key != "record_fields"}
    for key in ("columns", "constraints", "triggers"):
        result[key] = [row for row in catalog[key] if row["table_name"] not in tables]
    result["relations"] = [
        row for row in catalog["relations"] if row["name"] not in tables | indexes
    ]
    result["indexes"] = [row for row in catalog["indexes"] if row["name"] not in indexes]
    result["functions"] = [row for row in catalog["functions"] if row["name"] not in functions]
    return result


def archive_entries(records):
    result = []
    for item in records:
        for table in item["tables"]:
            result.extend([["TABLE", "<core>", table], ["TABLE DATA", "<core>", table]])
        result.extend(["FUNCTION", "<core>", name + "()"] for name in item["functions"])
        result.extend(["TRIGGER", "<core>", *pair] for pair in item["triggers"])
        result.extend(
            ["FK CONSTRAINT" if kind == "f" else "CONSTRAINT", "<core>", table, name]
            for kind, table, name in item["constraints"]
            if kind != "c"
        )
    return sorted(result)
