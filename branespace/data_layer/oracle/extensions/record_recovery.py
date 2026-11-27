"""Exact native Oracle record definitions; no DDL or plugin-code loading."""

import re

from branespace.data_layer.common.domain_record_fields.layout import COMPILER_ID
from branespace.data_layer.common.domain_record_fields.preparation import (
    EVENT_SOURCE,
    LAYOUT_BRANE_TYPE,
    PREPARATION_BRANE_TYPE,
    layout_facts,
    layout_step_evidence,
    object_facts,
    retained_native_states,
)
from branespace.data_layer.oracle.database.statements import execute, row, rows
from branespace.data_layer.oracle.substrate.branes import OracleBraneStore
from branespace.data_layer.oracle.substrate.events import OracleEventStore
from branespace.data_layer.oracle.transactions.unit_of_work import OracleUnitOfWork
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.domain_records.storage import (
    RecordSchemaReceipt,
    RecordSchemaUnavailable,
)
from branespace.kernel.services.branes.identity_facts import require_brane_fact

from .record_schema import identifier, plan_from_facts, preparation_facts, schema_plan


def require(value):
    if not value:
        raise RecordSchemaUnavailable("Native Oracle record facts are inconsistent.")


def _sql(value):
    # Generated constraints contain identifiers and numbers; trigger literals
    # retain their exact bytes while insignificant SQL whitespace is ignored.
    return "'".join(
        re.sub(r'\s|"', "", part).upper() if index % 2 == 0 else part
        for index, part in enumerate(value.split("'"))
    )


def _native_rows(connection, statement, parameters=None):
    # A runtime role can inspect the definitions of its granted tables through
    # ALL_* views; USER_* would incorrectly inspect the role's empty schema.
    for name, owner in (
        ("tab_privs_made", "table_schema"),
        ("col_privs_made", "table_schema"),
        ("ind_columns", "index_owner"),
        ("objects", "owner"),
        ("triggers", "owner"),
        ("errors", "owner"),
        ("tables", "owner"),
        ("tab_cols", "owner"),
        ("constraints", "owner"),
        ("cons_columns", "owner"),
        ("lobs", "owner"),
        ("indexes", "owner"),
    ):
        view = name.removesuffix("_made")
        statement = statement.replace(
            "user_" + name,
            "(SELECT * FROM all_"
            + view
            + " WHERE "
            + owner
            + "=SYS_CONTEXT('USERENV','CURRENT_SCHEMA'))",
        )
    return rows(connection, statement, parameters)


class _NativeDefinitions:
    """One inspection's dictionary rows, grouped in bounded native reads.

    This owner never escapes native_states or a single-object inspection. The
    caller's coherent read owns its lifetime; subsequent inspections read anew.
    """

    def __init__(self, connection, objects):
        self.connection = connection
        self.objects = tuple(objects)
        self._rows = {}

    def read(self, view, name):
        if view not in self._rows:
            self._load(view)
        require(name in self._rows[view])
        return self._rows[view][name]

    def one(self, view, name):
        values = self.read(view, name)
        require(len(values) <= 1)
        return values[0] if values else None

    def _load(self, view):
        key, columns, order, kind = {
            "objects": ("object_name", "object_type,status", "", None),
            "tables": (
                "table_name",
                "temporary,partitioned,iot_type,nested,secondary",
                "",
                "table",
            ),
            "tab_cols": (
                "table_name",
                "column_name,data_type,char_length,char_used,nullable,hidden_column,"
                "virtual_column,default_length,data_precision,data_scale,identity_column",
                "column_id",
                "table",
            ),
            "triggers": (
                "trigger_name",
                "table_name,trigger_type,triggering_event,when_clause,status,trigger_body",
                "",
                "trigger",
            ),
            "table_triggers": ("table_name", "trigger_name", "", "table"),
            "errors": ("name", "line,position", "", "trigger"),
            "lobs": ("table_name", "column_name,index_name,segment_name", "", "table"),
            "indexes": (
                "table_name",
                "index_name,index_type,uniqueness,status,partitioned,visibility,funcidx_status",
                "",
                "table",
            ),
            "ind_columns": ("index_name", "column_name,descend", "column_position", "index"),
            "constraints": (
                "table_name",
                "constraint_name,constraint_type,status,validated,deferrable,deferred,"
                "rely,delete_rule,search_condition,r_owner,r_constraint_name,"
                "SYS_CONTEXT('USERENV','CURRENT_SCHEMA') AS current_owner",
                "",
                "table",
            ),
            "cons_columns": (
                "constraint_name",
                "constraint_name,table_name,column_name",
                "position,column_name",
                "constraint",
            ),
            "tab_privs_made": ("table_name", "grantee,privilege,grantable", "", "table"),
            "col_privs_made": ("table_name", "column_name", "", "table"),
            "metadata": (
                "object_name",
                "definition,SYS_CONTEXT('USERENV','CURRENT_SCHEMA') AS current_owner",
                "",
                "trigger",
            ),
        }[view]
        names = {obj.name for obj in self.objects if kind is None or obj.kind == kind}
        if kind in {"index", "constraint"}:
            parent = "indexes" if kind == "index" else "constraints"
            if parent not in self._rows:
                self._load(parent)
            definitions = [item for group in self._rows[parent].values() for item in group]
            names = {
                item["index_name" if kind == "index" else "constraint_name"] for item in definitions
            }
            if kind == "constraint":
                names.update(
                    item["r_constraint_name"]
                    for item in definitions
                    if item["r_constraint_name"] is not None
                )
        result = {name: [] for name in names}
        keep_key = key in columns.split(",")
        projection = columns if keep_key else f"{key},{columns}"
        native_view = "user_triggers" if view == "table_triggers" else f"user_{view}"
        if view == "metadata":
            native_view = "plugin_record_object_metadata"
        ordered = sorted(names)
        for start in range(0, len(ordered), 256):
            selected = tuple(ordered[start : start + 256])
            binds = ",".join(f":{index}" for index in range(1, len(selected) + 1))
            suffix = f" ORDER BY {key},{order}" if order else ""
            for item in _native_rows(
                self.connection,
                f"SELECT {projection} FROM {native_view} WHERE {key} IN ({binds}){suffix}",
                selected,
            ):
                name = item[key]
                require(name in selected)
                result[name].append(
                    item if keep_key else {k: v for k, v in item.items() if k != key}
                )
        self._rows[view] = {name: tuple(values) for name, values in result.items()}


def inspect_object(connection, obj, *, definitions=None):
    """False means absent; every present but different definition refuses."""
    definitions = definitions or _NativeDefinitions(connection, (obj,))
    present = definitions.read("objects", obj.name)
    if not present and obj.kind == "trigger" and definitions.one("triggers", obj.name) is not None:
        definition = definitions.one("metadata", obj.name)
        if definition is not None:
            # Parse only bounded XML generated by Oracle for the recorded name.
            present = _trigger_object(definition["definition"], obj, definition["current_owner"])
    if not present:
        return False
    require(present == ({"object_type": obj.kind.upper(), "status": "VALID"},))
    if obj.kind == "trigger":
        trigger = definitions.one("triggers", obj.name)
        require(
            trigger is not None
            and trigger["table_name"] == obj.table
            and trigger["trigger_type"] == "BEFORE EACH ROW"
            and set(trigger["triggering_event"].split(" OR ")) == {"INSERT", "UPDATE", "DELETE"}
            and trigger["when_clause"] is None
            and trigger["status"] == "ENABLED"
            and _sql(trigger["trigger_body"]) == _sql(obj.body)
        )
        require(not definitions.read("errors", obj.name))
        return True
    require(obj.kind == "table")
    require(
        definitions.one("tables", obj.name)
        == dict(temporary="N", partitioned="NO", iot_type=None, nested="NO", secondary="N")
    )
    columns = definitions.read("tab_cols", obj.name)
    require(len(columns) == len(obj.columns))
    for actual, (name, kind, nullable) in zip(columns, obj.columns, strict=True):
        require(
            actual["column_name"] == name
            and actual["nullable"] == nullable
            and actual["hidden_column"] == "NO"
            and actual["virtual_column"] == "NO"
            and actual["identity_column"] == "NO"
            and actual["default_length"] is None
        )
        if kind.startswith("VARCHAR2"):
            size, unit = re.fullmatch(r"VARCHAR2\(([0-9]+) (CHAR|BYTE)\)", kind).groups()
            require(
                actual["data_type"] == "VARCHAR2"
                and actual["char_length"] == int(size)
                and actual["char_used"] == unit[0]
                and actual["data_precision"] is None
                and actual["data_scale"] is None
            )
        elif kind.startswith("NUMBER"):
            require(
                actual["data_type"] == "NUMBER"
                and actual["data_precision"] == int(kind[7:-1])
                and actual["data_scale"] == 0
            )
        else:
            require(kind == actual["data_type"] == "CLOB")
    _inspect_constraints(connection, obj, definitions=definitions)
    lob_columns = {name for name, kind, _ in obj.columns if kind == "CLOB"}
    lobs = definitions.read("lobs", obj.name)
    require(
        len(lobs) == len(lob_columns) and {value["column_name"] for value in lobs} == lob_columns
    )
    indexes = definitions.read("indexes", obj.name)
    expected_indexes = {
        name: cols for name, kind, cols, *_ in obj.constraints if kind in {"P", "U"}
    }
    # ALL_INDEXES omits Oracle-owned LOB indexes; ALL_LOBS binds each one
    # to its exact text column. User-created indexes still match this roster.
    require({value["index_name"] for value in indexes} == set(expected_indexes))
    for index in indexes:
        require(
            index["index_type"] == "NORMAL"
            and index["uniqueness"] == "UNIQUE"
            and index["status"] == "VALID"
            and index["partitioned"] == "NO"
            and index["visibility"] == "VISIBLE"
            and index["funcidx_status"] is None
        )
        if index["index_name"] in expected_indexes:
            keys = definitions.read("ind_columns", index["index_name"])
            require(
                tuple(value["column_name"] for value in keys)
                == expected_indexes[index["index_name"]]
                and all(value["descend"] == "ASC" for value in keys)
            )
    # The compiler owns one enforcement trigger. It may be absent before its
    # separate DDL step, but no other trigger may act on the field rows.
    require(
        all(
            value["trigger_name"] == obj.name + "_G"
            for value in definitions.read("table_triggers", obj.name)
        )
    )
    return True


def _inspect_constraints(connection, obj, *, definitions=None):
    # Read one table's definitions and exact ordered key columns as sets. A
    # dictionary self-join and a round trip per constraint made ordinary runtime
    # admission grow with every field in every installed record plugin. These
    # facts belong only to this inspection; no native validation is cached.
    definitions = definitions or _NativeDefinitions(connection, (obj,))
    constraints = definitions.read("constraints", obj.name)
    by_name = {value["constraint_name"]: value for value in constraints}
    require(
        len(constraints) == len(by_name) == len(obj.constraints)
        and set(by_name) == {value[0] for value in obj.constraints}
    )
    names = set(by_name)
    for item in constraints:
        if item["constraint_type"] == "R":
            require(item["r_owner"] == item["current_owner"] and item["r_constraint_name"])
            names.add(item["r_constraint_name"])
    columns = {
        name: [
            (item["table_name"], item["column_name"])
            for item in definitions.read("cons_columns", name)
        ]
        for name in names
    }
    for name, kind, cols, condition, target, target_columns in obj.constraints:
        item = by_name[name]
        require(
            item["constraint_type"] == kind
            and item["status"] == "ENABLED"
            and item["validated"] == "VALIDATED"
            and item["deferrable"] == "NOT DEFERRABLE"
            and item["deferred"] == "IMMEDIATE"
            and item["rely"] is None
            and all(table == obj.name for table, _ in columns[name])
        )
        actual_columns = tuple(column for _, column in columns[name])
        require((set(actual_columns) == set(cols)) if kind == "C" else actual_columns == cols)
        if kind == "C":
            require(_sql(item["search_condition"]) == _sql(condition))
        if kind == "R":
            require(
                item["delete_rule"] == "NO ACTION"
                and tuple(columns[item["r_constraint_name"]])
                == tuple((target, column) for column in target_columns)
            )


def inspect_grants(connection, table, runtime_user, *, definitions=None):
    actual = (
        definitions.read("tab_privs_made", table)
        if definitions
        else _native_rows(
            connection,
            "SELECT grantee,privilege,grantable FROM user_tab_privs_made WHERE table_name=:1",
            (table,),
        )
    )
    grants = {(value["grantee"], value["privilege"], value["grantable"]) for value in actual}
    expected = {(runtime_user, kind, "NO") for kind in ("SELECT", "INSERT")}
    require(not grants or grants == expected)
    require(
        not (
            definitions.read("col_privs_made", table)
            if definitions
            else _native_rows(
                connection, "SELECT 1 FROM user_col_privs_made WHERE table_name=:1", (table,)
            )
        )
    )
    return grants == expected


def type_key(layout):
    from branespace.data_layer.common.domain_record_fields.preparation import digest

    return bytes.fromhex(
        digest([layout.plugin_id, layout.declaration.record_type_id, COMPILER_ID])[7:]
    )


class SchemaCatalog:
    def __init__(self, connection, transactions, captured_grants=None):
        self.connection, self.transactions = connection, transactions
        self.captured_grants = captured_grants
        self.events = OracleEventStore(connection, transactions)
        self.event_ids = set()

    def _events(self, current, phase, brane_id, facts, *, observed_events=None):
        self.transactions.require_readable(self.connection)
        previous = None
        for suffix, key in (("entered", "intent_event_id"), ("settled", "completion_event_id")):
            if current[key] is None:
                require(suffix == "settled")
                continue
            event = (
                self.events.get_event(current[key])
                if observed_events is None
                else observed_events.get(current[key])
            )
            require(
                event is not None
                and event.source == EVENT_SOURCE
                and event.actor_id == "local.node.operator"
                and event.event_type == f"{EVENT_SOURCE}.{phase}_{suffix}.v1"
                and canonical_json_bytes(event.payload)
                == canonical_json_bytes({"brane_id": brane_id, **facts})
                and (previous is None or event.sequence > previous.sequence)
            )
            self.event_ids.add(event.id)
            previous = event

    def _brane(self, identity, kind):
        brane = OracleBraneStore(self.connection, self.transactions).get_brane(identity)
        require(brane is not None)
        require_brane_fact(brane, self.events.get_event(brane.source_event_id), brane_type=kind)

    def layout(self, layout, objects):
        self.transactions.require_readable(self.connection)
        current = row(
            self.connection,
            "SELECT * FROM plugin_record_field_layouts WHERE layout_digest=:1",
            (layout.layout_digest,),
        )
        if current is None:
            return None
        require(
            current["type_key"] == type_key(layout)
            and current["declaring_plugin_id"] == layout.plugin_id
            and current["record_type_id"] == layout.declaration.record_type_id
            and current["declaration_digest"] == layout.declaration_digest
            and current["compiler_id"] == COMPILER_ID
            and current["root_table"] == layout.root.name
        )
        actual = rows(
            self.connection,
            "SELECT ordinal,object_name,object_kind,definition_digest FROM plugin_record_field_objects "
            "WHERE layout_digest=:1 ORDER BY ordinal",
            (layout.layout_digest,),
        )
        require(
            [
                dict(
                    ordinal=i,
                    object_name=value["name"],
                    object_kind=value["kind"],
                    definition_digest=value["definition_digest"],
                )
                for i, value in enumerate(object_facts(objects))
            ]
            == list(actual)
        )
        self._brane(current["layout_brane_id"], LAYOUT_BRANE_TYPE)
        self._events(
            current,
            "layout",
            current["layout_brane_id"],
            {**layout_facts(layout, objects), "runtime_user": current["runtime_user"]},
        )
        return current

    def preparation(self, plan):
        self.transactions.require_readable(self.connection)
        current = row(
            self.connection,
            "SELECT * FROM plugin_record_schema_preparations WHERE request_digest=:1",
            (plan.digest,),
        )
        if current is None:
            return None
        request = plan.request
        require(
            tuple(
                current[key]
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
        links = rows(
            self.connection,
            "SELECT layout_digest,ordinal FROM plugin_record_preparation_layouts "
            "WHERE request_digest=:1 ORDER BY ordinal",
            (plan.digest,),
        )
        require(
            [(value["layout_digest"], value["ordinal"]) for value in links]
            == [(layout.layout_digest, i) for i, layout in enumerate(plan.layouts)]
        )
        self._brane(current["preparation_brane_id"], PREPARATION_BRANE_TYPE)
        self._events(
            current,
            "preparation",
            current["preparation_brane_id"],
            {**preparation_facts(plan), "runtime_user": current["runtime_user"]},
        )
        return current

    def step_facts(self, layout, objects, ordinal, step, runtime_user):
        require(step in ("object", "grant") and 0 <= ordinal < len(objects))
        obj = objects[ordinal]
        require(step == "object" or obj.kind == "table")
        return {
            "layout_digest": layout.layout_digest,
            "ordinal": ordinal,
            "step": step,
            **object_facts((obj,))[0],
            "runtime_user": runtime_user,
        }

    def step(self, layout, objects, ordinal, step, current):
        self.transactions.require_readable(self.connection)
        value = row(
            self.connection,
            "SELECT * FROM plugin_record_field_steps WHERE layout_digest=:1 AND ordinal=:2 AND step=:3",
            (layout.layout_digest, ordinal, step),
        )
        if value is not None:
            self._events(
                value,
                step,
                current["layout_brane_id"],
                self.step_facts(layout, objects, ordinal, step, current["runtime_user"]),
            )
        return value

    def _layout_steps(self, layout, objects, current):
        """Read this layout's journal and canonical events in the same caller-owned snapshot."""
        retained = rows(
            self.connection,
            "SELECT ordinal,step,intent_event_id,completion_event_id "
            "FROM plugin_record_field_steps WHERE layout_digest=:1 FETCH FIRST :2 ROWS ONLY",
            (layout.layout_digest, 2 * len(objects) + 1),
        )
        steps, events = layout_step_evidence(retained, objects, self.events)
        for (ordinal, step), item in steps.items():
            facts = self.step_facts(layout, objects, ordinal, step, current["runtime_user"])
            self._events(item, step, current["layout_brane_id"], facts, observed_events=events)
        return steps

    def native_states(self, plan, runtime_user, *, require_settled=False, checkpoints=None):
        states = []
        definitions = _NativeDefinitions(
            self.connection, (obj for group in plan.objects for obj in group)
        )
        for layout, objects in zip(plan.layouts, plan.objects, strict=True):
            current = self.layout(layout, objects)
            require(current is not None and current["runtime_user"] == runtime_user)
            if require_settled:
                require(current["completion_event_id"] is not None)
            steps = self._layout_steps(layout, objects, current)
            complete = True
            for ordinal, obj in enumerate(objects):
                present = inspect_object(self.connection, obj, definitions=definitions)
                entered = steps.get((ordinal, "object"))
                require(
                    (not present)
                    if entered is None
                    else (present or entered["completion_event_id"] is None)
                )
                state = (
                    "absent"
                    if entered is None
                    else ("complete" if entered["completion_event_id"] else "entered")
                )
                granted = False
                grant_state = "absent"
                if obj.kind == "table":
                    grant = steps.get((ordinal, "grant"))
                    granted = inspect_grants(
                        self.connection, obj.name, runtime_user, definitions=definitions
                    )
                    if self.captured_grants is not None:
                        require(not granted)
                        granted = self.captured_grants.get((runtime_user, obj.name), False)
                    require(
                        (not granted)
                        if grant is None
                        else (granted or grant["completion_event_id"] is None)
                    )
                    require(
                        grant is None
                        or (entered is not None and entered["completion_event_id"] is not None)
                    )
                    grant_state = (
                        "absent"
                        if grant is None
                        else ("complete" if grant["completion_event_id"] else "entered")
                    )
                complete &= state == "complete" and (
                    obj.kind != "table" or grant_state == "complete"
                )
                states.append([obj.name, state, present, grant_state, granted])
                if checkpoints is not None:
                    checkpoints.advance()
            require(current["completion_event_id"] is None or complete)
        return sorted(states)

    def require_prepared(self, request):
        return self._verified_receipt(schema_plan(request))

    def _verified_receipt(self, plan, *, checkpoints=None):
        with self.transactions.coherent_read():
            current = self.preparation(plan)
            require(current is not None and current["completion_event_id"] is not None)
            states = self.native_states(
                plan, current["runtime_user"], require_settled=True, checkpoints=checkpoints
            )
            require(
                all(
                    value[1] == "complete" and (value[3] == "complete" or value[3] == "absent")
                    for value in states
                )
            )
            return RecordSchemaReceipt(plan.request.digest, current["completion_event_id"])


def read_record_objects(connection, *, transactions=None, captured_grants=None):
    """Authenticate current/partial native state without installed plugin files."""
    if transactions is None:
        transactions = OracleUnitOfWork(connection, readonly=True)
        with transactions.read_snapshot():
            return read_record_objects(
                connection, transactions=transactions, captured_grants=captured_grants
            )
    grants = (
        None
        if captured_grants is None
        else {
            (principal, obj.name): granted
            for obj, principal, granted in manifest_objects(captured_grants)
        }
    )
    journal = SchemaCatalog(connection, transactions, grants)
    transactions.require_readable(connection)
    preps = rows(
        connection, "SELECT * FROM plugin_record_schema_preparations ORDER BY request_digest"
    )
    require(len(preps) <= 1024)
    layouts = set()
    verified_states = {}
    result = []
    for current in preps:
        event = journal.events.get_event(current["intent_event_id"])
        require(event is not None)
        plan = plan_from_facts(event.payload)
        require(plan.digest == current["request_digest"] and journal.preparation(plan) == current)
        facts = preparation_facts(plan)
        runtime_user = current["runtime_user"]
        complete = current["completion_event_id"] is not None
        states = retained_native_states(
            plan,
            facts,
            runtime_user,
            complete,
            inspect=journal.native_states,
            verified=verified_states,
        )
        layouts.update(layout.layout_digest for layout in plan.layouts)
        result.append(
            {
                "request": facts,
                "runtime_user": runtime_user,
                "states": states,
                "complete": complete,
            }
        )
    require(
        {
            value["layout_digest"]
            for value in rows(connection, "SELECT layout_digest FROM plugin_record_field_layouts")
        }
        == layouts
    )
    require(
        journal.event_ids
        == {
            value["id"]
            for value in rows(connection, "SELECT id FROM events WHERE source=:1", (EVENT_SOURCE,))
        }
    )
    require(captured_grants is None or result == captured_grants)
    return validate_manifest(result)


def validate_manifest(values, *, runtime_user=None):
    require(type(values) is list and len(values) <= 1024)
    requests = []
    seen = {}
    for value in values:
        require(
            type(value) is dict
            and set(value) == {"request", "runtime_user", "states", "complete"}
            and type(value["complete"]) is bool
            and type(value["runtime_user"]) is str
            and re.fullmatch(r"[A-Z][A-Z0-9_]{0,127}", value["runtime_user"])
        )
        require(runtime_user is None or value["runtime_user"] == runtime_user)
        plan = plan_from_facts(value["request"])
        require(
            canonical_json_bytes(preparation_facts(plan)) == canonical_json_bytes(value["request"])
        )
        requests.append(plan.digest)
        objects = {obj.name: obj for group in plan.objects for obj in group}
        states = value["states"]
        require(type(states) is list and len(states) == len(objects))
        names = []
        for state in states:
            require(type(state) is list and len(state) == 5)
            name, status, present, grant, granted = state
            require(
                type(name) is str
                and name in objects
                and status in ("absent", "entered", "complete")
                and grant in ("absent", "entered", "complete")
                and type(present) is bool
                and type(granted) is bool
            )
            require((status != "absent" or not present) and (status != "complete" or present))
            require((grant != "absent" or not granted) and (grant != "complete" or granted))
            require(grant == "absent" or (objects[name].kind == "table" and status == "complete"))
            require(
                not value["complete"]
                or (status == "complete" and (objects[name].kind != "table" or grant == "complete"))
            )
            fact = (object_facts((objects[name],))[0], value["runtime_user"], state)
            require(name not in seen or seen[name] == fact)
            seen[name] = fact
            names.append(name)
        require(names == sorted(objects))
    require(requests == sorted(set(requests)))
    return values


def manifest_objects(values):
    objects = {}
    for value in validate_manifest(values):
        plan = plan_from_facts(value["request"])
        compiled = {obj.name: obj for group in plan.objects for obj in group}
        for name, _status, present, _grant, granted in value["states"]:
            if present:
                objects[name] = (compiled[name], value["runtime_user"], granted)
    # Stable identity tables first, then all tables in parent order from each
    # compiled plan, then triggers. Shared shapes are emitted just once.
    ordered = []
    for value in values:
        plan = plan_from_facts(value["request"])
        for group in plan.objects:
            for obj in group:
                if obj.name in objects and obj.name not in ordered:
                    ordered.append(obj.name)
    return tuple(
        objects[name]
        for name in sorted(
            ordered,
            key=lambda name: (
                0 if name.endswith("_ID") else 1 if objects[name][0].kind == "table" else 2,
                ordered.index(name),
            ),
        )
    )


def fixed_record_catalog(catalog):
    """Remove only the native objects authenticated by retained record facts."""
    objects = manifest_objects(catalog.get("record_fields", []))
    tables = {obj.name for obj, _, _ in objects if obj.kind == "table"}
    names = {obj.name for obj, _, _ in objects}
    names.update(
        value["index_name"] for value in catalog["indexes"] if value["table_name"] in tables
    )
    for value in catalog["lobs"]:
        if value["table_name"] in tables:
            names.update((value["index_name"], value["segment_name"]))
    result = {key: value for key, value in catalog.items() if key != "record_fields"}
    for key, value in result.items():
        if isinstance(value, list):
            result[key] = [
                item
                for item in value
                if item.get("table_name") not in tables
                and not (key == "objects" and item["object_name"] in names)
            ]
    return result


def create_record_objects(connection, values, *, require_current):
    for obj, _runtime, _granted in manifest_objects(values):
        require_current()
        execute(connection, obj.sql)


def drop_record_objects(connection, values, *, require_current):
    # Reverse order removes children and version tables before identity tables;
    # native foreign keys refuse any unknown external dependency. No CASCADE.
    for obj, _, _ in reversed(manifest_objects(values)):
        if obj.kind == "table":
            require_current()
            execute(connection, f"DROP TABLE {identifier(obj.name)} PURGE")


def restore_record_grants(connection, values, *, require_current):
    for obj, runtime, granted in manifest_objects(values):
        if granted:
            require_current()
            execute(
                connection,
                f"GRANT SELECT,INSERT ON {identifier(obj.name)} TO {identifier(runtime)}",
            )


def _trigger_object(definition, obj, owner):
    from xml.etree import ElementTree

    require(
        type(definition) is str
        and len(definition) <= 1024 * 1024
        and "<!DOCTYPE" not in definition.upper()
        and "<!ENTITY" not in definition.upper()
    )
    try:
        root = ElementTree.fromstring(definition)
        nodes = root.findall("./ROW/TRIGGER_T/SCHEMA_OBJ")
        require(len(nodes) == 1)
        node = nodes[0]
        for key, expected in (
            ("NAME", obj.name),
            ("OWNER_NAME", owner),
            ("TYPE_NUM", "12"),
            ("STATUS", "1"),
        ):
            values = node.findall(key)
            require(len(values) == 1 and values[0].text == expected)
    except ElementTree.ParseError:
        raise RecordSchemaUnavailable("Native trigger metadata is invalid.") from None
    return ({"object_type": "TRIGGER", "status": "VALID"},)
