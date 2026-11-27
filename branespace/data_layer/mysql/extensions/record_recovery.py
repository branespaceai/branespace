"""Exact MySQL native record definitions and canonical preparation facts."""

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
from branespace.data_layer.mysql.database.connection import open_connection
from branespace.data_layer.mysql.database.statements import execute, row, rows
from branespace.data_layer.mysql.substrate.branes import MySQLBraneStore
from branespace.data_layer.mysql.substrate.events import MySQLEventStore
from branespace.data_layer.mysql.transactions.unit_of_work import MySQLUnitOfWork
from branespace.kernel.domain.capabilities.contract_encoding import canonical_json_bytes
from branespace.kernel.domain.domain_records.storage import (
    RecordSchemaReceipt,
    RecordSchemaUnavailable,
)
from branespace.kernel.services.branes.identity_facts import require_brane_fact

from .record_schema import identifier, plan_from_facts, preparation_facts, schema_plan


def require(value):
    if not value:
        raise RecordSchemaUnavailable("Native MySQL record facts are inconsistent.")


def account(principal):
    require(
        type(principal) is str
        and re.fullmatch(r"[a-z][a-z0-9_]{0,31}@[A-Za-z0-9_.:%/-]{1,255}", principal)
    )
    user, host = principal.split("@")
    require(user != "root")
    return "'" + user + "'@'" + host + "'"


def inspect_grants(connection, table, runtime_account):
    # MySQL hides other accounts' grants from the database-scoped operator.
    # Preparation supplies a separate, exact-target runtime observer connection.
    require(row(connection, "SELECT CURRENT_USER() AS principal")["principal"] == runtime_account)
    expected = {(account(runtime_account), kind, "NO") for kind in ("SELECT", "INSERT")}
    grants = {
        tuple(value[key] for key in ("grantee", "privilege", "grantable"))
        for value in rows(
            connection,
            "SELECT GRANTEE AS grantee,PRIVILEGE_TYPE AS privilege,IS_GRANTABLE AS grantable FROM "
            "information_schema.TABLE_PRIVILEGES WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME=%s",
            (table,),
        )
    }
    require(not grants or grants == expected)
    require(
        not rows(
            connection,
            "SELECT 1 FROM information_schema.COLUMN_PRIVILEGES WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME=%s",
            (table,),
        )
    )
    return grants == expected


def inspect_object(connection, obj, *, triggers=None):
    """Absent is false; a present definition must match every admitted fact."""
    if triggers is None:
        triggers = rows(connection, "CALL core_trigger_inventory()")
    if obj.kind == "trigger":
        matches = tuple(value for value in triggers if value["trigger_name"] == obj.name)
        if not matches:
            return False
        require(
            matches
            == (
                dict(
                    trigger_name=obj.name,
                    table_name=obj.table,
                    operation=obj.operation,
                    timing="BEFORE",
                    orientation="ROW",
                    body=obj.body,
                ),
            )
        )
        return True
    require(obj.kind == "table")
    table = row(
        connection,
        "SELECT TABLE_TYPE AS kind,ENGINE AS engine,TABLE_COLLATION AS collation,CREATE_OPTIONS AS "
        "options FROM information_schema.TABLES WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME=%s",
        (obj.name,),
    )
    if table is None:
        return False
    require(
        table == dict(kind="BASE TABLE", engine="InnoDB", collation="utf8mb4_0900_bin", options="")
    )
    require(
        not rows(
            connection,
            "SELECT 1 FROM information_schema.PARTITIONS WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME=%s "
            "AND PARTITION_NAME IS NOT NULL",
            (obj.name,),
        )
    )
    require(
        all(
            value["trigger_name"] in {obj.name + suffix for suffix in ("_ins", "_upd", "_del")}
            for value in triggers
            if value["table_name"] == obj.name
        )
    )
    columns = rows(
        connection,
        "SELECT COLUMN_NAME AS name,COLUMN_TYPE AS native,IS_NULLABLE AS nullable,COLUMN_DEFAULT AS "
        "default_value,COLLATION_NAME AS collation,EXTRA AS extra,GENERATION_EXPRESSION AS expression "
        "FROM information_schema.COLUMNS WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME=%s ORDER BY "
        "ORDINAL_POSITION",
        (obj.name,),
    )
    require(len(columns) == len(obj.columns))
    for actual, (name, native, nullable) in zip(columns, obj.columns, strict=True):
        require(
            actual
            == dict(
                name=name,
                native=native.lower(),
                nullable=nullable,
                default_value=None,
                collation="utf8mb4_0900_bin"
                if native.startswith(("VARCHAR", "LONGTEXT"))
                else None,
                extra="",
                expression="",
            )
        )
    constraints = rows(
        connection,
        "SELECT CONSTRAINT_NAME AS name,CONSTRAINT_TYPE AS kind,ENFORCED AS enforced FROM "
        "information_schema.TABLE_CONSTRAINTS WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME=%s",
        (obj.name,),
    )
    require(
        {item["name"] for item in constraints} == {item[0] for item in obj.constraints}
        and len(constraints) == len(obj.constraints)
    )
    native_constraints = {item["name"]: item for item in constraints}
    for name, kind, columns, target, target_columns in obj.constraints:
        require(
            native_constraints[name]
            == dict(
                name=name,
                kind={"P": "PRIMARY KEY", "U": "UNIQUE", "R": "FOREIGN KEY"}[kind],
                enforced="YES",
            )
        )
        keys = rows(
            connection,
            "SELECT COLUMN_NAME AS name,REFERENCED_TABLE_SCHEMA AS parent_schema,REFERENCED_TABLE_NAME AS "
            "parent,REFERENCED_COLUMN_NAME AS parent_column FROM information_schema.KEY_COLUMN_USAGE WHERE "
            "TABLE_SCHEMA=DATABASE() AND TABLE_NAME=%s AND CONSTRAINT_NAME=%s ORDER BY ORDINAL_POSITION",
            (obj.name, name),
        )
        require(tuple(item["name"] for item in keys) == columns)
        if kind == "R":
            database = row(connection, "SELECT DATABASE() AS db")["db"]
            require(
                all(item["parent_schema"] == database and item["parent"] == target for item in keys)
                and tuple(item["parent_column"] for item in keys) == target_columns
            )
            rules = row(
                connection,
                "SELECT MATCH_OPTION AS matching,UPDATE_RULE AS updating,DELETE_RULE AS deleting FROM "
                "information_schema.REFERENTIAL_CONSTRAINTS WHERE CONSTRAINT_SCHEMA=DATABASE() AND "
                "TABLE_NAME=%s AND CONSTRAINT_NAME=%s",
                (obj.name, name),
            )
            require(
                rules
                and rules["matching"] == "NONE"
                and rules["updating"] in ("RESTRICT", "NO ACTION")
                and rules["deleting"] in ("RESTRICT", "NO ACTION")
            )
        else:
            require(
                all(
                    item["parent"] is None
                    and item["parent_schema"] is None
                    and item["parent_column"] is None
                    for item in keys
                )
            )
    indexes = rows(
        connection,
        "SELECT INDEX_NAME AS name,NON_UNIQUE AS non_unique,SEQ_IN_INDEX AS position,COLUMN_NAME AS "
        "column_name,COLLATION AS ordering,SUB_PART AS prefix_length,INDEX_TYPE AS kind,IS_VISIBLE AS "
        "visible,EXPRESSION AS expression,INDEX_COMMENT AS comment FROM information_schema.STATISTICS "
        "WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME=%s ORDER BY INDEX_NAME,SEQ_IN_INDEX",
        (obj.name,),
    )
    require({item["name"] for item in indexes} == {item[0] for item in obj.indexes})
    for name, columns, non_unique in obj.indexes:
        require(
            tuple(item for item in indexes if item["name"] == name)
            == tuple(
                dict(
                    name=name,
                    non_unique=non_unique,
                    position=i,
                    column_name=column,
                    ordering="A",
                    prefix_length=None,
                    kind="BTREE",
                    visible="YES",
                    expression=None,
                    comment="",
                )
                for i, column in enumerate(columns, 1)
            )
        )
    return True


def type_key(layout):
    from branespace.data_layer.common.domain_record_fields.preparation import digest

    return bytes.fromhex(
        digest([layout.plugin_id, layout.declaration.record_type_id, COMPILER_ID])[7:]
    )


class SchemaCatalog:
    def __init__(self, connection, transactions, grant_connection=None, captured_grants=None):
        self.grant_connection = grant_connection or connection
        self.captured_grants = captured_grants
        self.connection, self.transactions = connection, transactions
        self.events = MySQLEventStore(connection, transactions)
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
        brane = MySQLBraneStore(self.connection, self.transactions).get_brane(identity)
        require(brane is not None)
        require_brane_fact(brane, self.events.get_event(brane.source_event_id), brane_type=kind)

    def layout(self, layout, objects):
        self.transactions.require_readable(self.connection)
        current = row(
            self.connection,
            "SELECT * FROM plugin_record_field_layouts WHERE layout_digest=%(1)s",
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
            "WHERE layout_digest=%(1)s ORDER BY ordinal",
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
            {**layout_facts(layout, objects), "runtime_account": current["runtime_account"]},
        )
        return current

    def preparation(self, plan):
        self.transactions.require_readable(self.connection)
        current = row(
            self.connection,
            "SELECT * FROM plugin_record_schema_preparations WHERE request_digest=%(1)s",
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
            "WHERE request_digest=%(1)s ORDER BY ordinal",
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
            {**preparation_facts(plan), "runtime_account": current["runtime_account"]},
        )
        return current

    def step_facts(self, layout, objects, ordinal, step, runtime_account):
        require(step in ("object", "grant") and 0 <= ordinal < len(objects))
        obj = objects[ordinal]
        require(step == "object" or obj.kind == "table")
        return {
            "layout_digest": layout.layout_digest,
            "ordinal": ordinal,
            "step": step,
            **object_facts((obj,))[0],
            "runtime_account": runtime_account,
        }

    def step(self, layout, objects, ordinal, step, current):
        self.transactions.require_readable(self.connection)
        value = row(
            self.connection,
            "SELECT * FROM plugin_record_field_steps WHERE layout_digest=%(1)s AND ordinal=%(2)s AND step=%(3)s",
            (layout.layout_digest, ordinal, step),
        )
        if value is not None:
            self._events(
                value,
                step,
                current["layout_brane_id"],
                self.step_facts(layout, objects, ordinal, step, current["runtime_account"]),
            )
        return value

    def _layout_steps(self, layout, objects, current):
        retained = rows(
            self.connection,
            "SELECT ordinal,step,intent_event_id,completion_event_id "
            "FROM plugin_record_field_steps WHERE layout_digest=%(1)s LIMIT %(2)s",
            (layout.layout_digest, 2 * len(objects) + 1),
        )
        steps, events = layout_step_evidence(retained, objects, self.events)
        for (ordinal, step), item in steps.items():
            facts = self.step_facts(layout, objects, ordinal, step, current["runtime_account"])
            self._events(item, step, current["layout_brane_id"], facts, observed_events=events)
        return steps

    def native_states(self, plan, runtime_account, *, require_settled=False, checkpoints=None):
        triggers = rows(self.connection, "CALL core_trigger_inventory()")
        states = []
        for layout, objects in zip(plan.layouts, plan.objects, strict=True):
            current = self.layout(layout, objects)
            require(current is not None and current["runtime_account"] == runtime_account)
            if require_settled:
                require(current["completion_event_id"] is not None)
            steps = self._layout_steps(layout, objects, current)
            complete = True
            for ordinal, obj in enumerate(objects):
                present = inspect_object(self.connection, obj, triggers=triggers)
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
                    granted = (
                        inspect_grants(self.grant_connection, obj.name, runtime_account)
                        if self.captured_grants is None
                        else self.captured_grants.get((runtime_account, obj.name), False)
                    )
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
                plan, current["runtime_account"], require_settled=True, checkpoints=checkpoints
            )
            require(
                all(
                    value[1] == "complete" and (value[3] == "complete" or value[3] == "absent")
                    for value in states
                )
            )
            return RecordSchemaReceipt(plan.request.digest, current["completion_event_id"])


def read_record_objects(
    connection, *, transactions=None, runtime=None, grant_connection=None, captured_grants=None
):
    """Authenticate current/partial native state without installed plugin files."""
    if runtime is not None and captured_grants is None:
        with open_connection(runtime) as observer:
            require(
                row(connection, "SELECT DATABASE() AS db")
                == row(observer, "SELECT DATABASE() AS db")
            )
            return read_record_objects(
                connection, transactions=transactions, grant_connection=observer
            )
    if transactions is None:
        transactions = MySQLUnitOfWork(connection, readonly=True)
        with transactions.read_snapshot():
            return read_record_objects(
                connection,
                transactions=transactions,
                grant_connection=grant_connection,
                captured_grants=captured_grants,
            )
    # Only native recovery workspace passes these independently authenticated
    # historical facts. Do not grant the runtime access to the scratch database.
    # Object definitions, canonical preparation events and the complete result
    # still have to match; ordinary reads always inspect actual account grants.
    grants = (
        None
        if captured_grants is None
        else {
            (principal, obj.name): granted
            for obj, principal, granted in manifest_objects(captured_grants)
            if obj.kind == "table"
        }
    )
    journal = SchemaCatalog(connection, transactions, grant_connection, grants)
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
        runtime_account = current["runtime_account"]
        complete = current["completion_event_id"] is not None
        states = retained_native_states(
            plan,
            facts,
            runtime_account,
            complete,
            inspect=journal.native_states,
            verified=verified_states,
        )
        layouts.update(layout.layout_digest for layout in plan.layouts)
        result.append(
            {
                "request": facts,
                "runtime_account": runtime_account,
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
            for value in rows(
                connection, "SELECT id FROM events WHERE source=%(1)s", (EVENT_SOURCE,)
            )
        }
    )
    result = validate_manifest(result)
    if captured_grants is not None:
        require(result == captured_grants)
    return result


def validate_manifest(values, *, runtime_account=None):
    require(type(values) is list and len(values) <= 1024)
    requests = []
    seen = {}
    for value in values:
        require(
            type(value) is dict
            and set(value) == {"request", "runtime_account", "states", "complete"}
            and type(value["complete"]) is bool
            and type(value["runtime_account"]) is str
            and account(value["runtime_account"])
        )
        require(runtime_account is None or value["runtime_account"] == runtime_account)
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
            fact = (object_facts((objects[name],))[0], value["runtime_account"], state)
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
                objects[name] = (compiled[name], value["runtime_account"], granted)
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
                0 if name.endswith("_id") else 1 if objects[name][0].kind == "table" else 2,
                ordered.index(name),
            ),
        )
    )


def fixed_record_catalog(catalog):
    """Strip only objects named by validated inert record declarations."""
    tables = {
        obj.name
        for obj, _, _ in manifest_objects(catalog.get("record_fields", []))
        if obj.kind == "table"
    }
    return {
        key: [item for item in value if item.get("table_name") not in tables]
        if isinstance(value, (list, tuple))
        else value
        for key, value in catalog.items()
        if key != "record_fields"
    }


def validate_record_catalog(catalog, fixed_tables, *, runtime_account):
    values = validate_manifest(catalog.get("record_fields", []), runtime_account=runtime_account)
    objects = manifest_objects(values)
    tables = {obj.name: obj for obj, _, _ in objects if obj.kind == "table"}
    actual_tables = [item["table_name"] for item in catalog["tables"]]
    require(
        len(actual_tables) == len(set(actual_tables))
        and set(actual_tables) == set(fixed_tables) | set(tables)
    )
    require(
        all(
            item["table_name"] in actual_tables
            for key in ("columns", "foreign", "triggers", "identities")
            for item in catalog[key]
        )
    )
    for name, obj in tables.items():
        columns = sorted(
            (item for item in catalog["columns"] if item["table_name"] == name),
            key=lambda item: item["column_id"],
        )
        expected = [
            dict(
                table_name=name,
                column_id=i,
                column_name=column,
                data_type=native.lower().split("(")[0],
                column_type=native.lower(),
                nullable=nullable,
                default_value=None,
                collation="utf8mb4_0900_bin"
                if native.startswith(("VARCHAR", "LONGTEXT"))
                else None,
                extra="",
                expression="",
            )
            for i, (column, native, nullable) in enumerate(obj.columns, 1)
        ]
        require(columns == expected)
    expected_foreign = []
    for obj in tables.values():
        for name, kind, columns, target, target_columns in obj.constraints:
            if kind == "R":
                expected_foreign.extend(
                    dict(
                        table_name=obj.name,
                        constraint_name=name,
                        column_name=column,
                        position=i,
                        parent_table=target,
                        parent_column=parent,
                    )
                    for i, (column, parent) in enumerate(
                        zip(columns, target_columns, strict=True), 1
                    )
                )
    native_foreign = [item for item in catalog["foreign"] if item["table_name"] in tables]

    def order(item):
        return (item["table_name"], item["constraint_name"], item["position"])

    require(sorted(native_foreign, key=order) == sorted(expected_foreign, key=order))
    triggers = {obj.name: obj for obj, _, _ in objects if obj.kind == "trigger"}
    native_triggers = [item for item in catalog["triggers"] if item["table_name"] in tables]
    require(
        len(native_triggers) == len(triggers)
        and {item["trigger_name"] for item in native_triggers} == set(triggers)
    )
    for item in native_triggers:
        obj = triggers[item["trigger_name"]]
        require(
            item["table_name"] == obj.table
            and item["operation"] == obj.operation
            and item["timing"] == "BEFORE"
            and item["ordering"] == 1
            # SHOW CREATE uses ANSI identifier quotes in its generated header;
            # the stored body remains byte-for-byte as submitted.
            and item["definition"]
            == (
                f'CREATE TRIGGER "{obj.name}" BEFORE {obj.operation} ON "{obj.table}" '
                f"FOR EACH ROW {obj.body}"
            )
        )
    return values


def drop_record_tables(connection, values, *, require_current):
    for obj, runtime, granted in reversed(manifest_objects(values)):
        if obj.kind == "table":
            require_current()
            # MySQL DROP TABLE retains table grants. Remove only these exact,
            # authenticated native grants so a later name cannot inherit them.
            if granted:
                execute(
                    connection,
                    f"REVOKE SELECT,INSERT ON {identifier(obj.name)} FROM {account(runtime)}",
                )
            execute(connection, f"DROP TABLE {identifier(obj.name)}")


def record_grant_statements(values):
    """Exact captured table rights, included in the native SQL replacement itself."""
    for obj, runtime, granted in manifest_objects(values):
        if obj.kind == "table" and granted:
            yield f"GRANT SELECT,INSERT ON {identifier(obj.name)} TO {account(runtime)}"
