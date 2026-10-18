"""Operator-only SQLite record preparation under exclusive native custody."""

import sqlite3
from contextlib import closing

from branespace.data_layer.domain_record_fields.layout import COMPILER_ID
from branespace.data_layer.sqlite.database.manager import connect_existing_database
from branespace.data_layer.sqlite.runtime.provider_selection import (
    _require_personal_namespace,
    _require_target_file,
    migration_manifest_digest,
    require_selected_revision,
)
from branespace.data_layer.sqlite.substrate.branes.store import SQLiteBraneStore
from branespace.data_layer.sqlite.substrate.relations.store import SQLiteRelationStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.domain_records.storage import RecordSchemaUnavailable
from branespace.kernel.services.branes.service import BraneRegistryService

from .catalog import (
    EVENT_SOURCE,
    LAYOUT_BRANE_TYPE,
    PREPARATION_BRANE_TYPE,
    SchemaCatalog,
    inspect_objects,
    layout_facts,
    object_facts,
    schema_plan,
)


class SchemaJournal(SchemaCatalog):
    def __init__(self, connection, transactions):
        super().__init__(connection)
        self.registry = BraneRegistryService(
            branes=SQLiteBraneStore(connection),
            relations=SQLiteRelationStore(connection),
            events=self.events,
            transactions=transactions,
        )

    def _append(self, phase, brane_id, facts):
        return self.events.append(
            event_type=EVENT_SOURCE + "." + phase + ".v1",
            source=EVENT_SOURCE,
            actor_id="local.node.operator",
            payload={"brane_id": brane_id, **facts},
        )

    def enter(self, plan, scope):
        if self.preparation(plan) is not None:
            return
        # Inspect every collision before retaining a new plan. Existing exact
        # layouts can be reused only with their own canonical preparation intent.
        for layout, objects in zip(plan.layouts, plan.objects, strict=True):
            state = self.layout(layout, objects)
            if state is not None:
                inspect_objects(self._connection, objects, allow_missing=state[1] is None)
                continue
            drift = self._connection.execute(
                "SELECT 1 FROM plugin_record_field_layouts WHERE declaring_plugin_id=? AND record_type_id=? "
                "AND declaration_digest<>? LIMIT 1",
                (layout.plugin_id, layout.declaration.record_type_id, layout.declaration_digest),
            ).fetchone()
            if drift is not None or inspect_objects(self._connection, objects, allow_missing=True):
                raise RecordSchemaUnavailable(
                    "Native record declaration or unowned object conflicts."
                )
        for layout, objects in zip(plan.layouts, plan.objects, strict=True):
            if self.layout(layout, objects) is not None:
                continue
            brane = self.registry.create_brane_in_current_transaction(
                scope=scope,
                brane_type=LAYOUT_BRANE_TYPE,
                actor_id="local.node.operator",
            )
            event = self._append("layout_entered", brane.id, layout_facts(layout, objects))
            self._connection.execute(
                "INSERT INTO plugin_record_field_layouts(layout_digest,declaring_plugin_id,record_type_id,"
                "declaration_digest,compiler_id,root_table,layout_brane_id,intent_event_id) VALUES (?,?,?,?,?,?,?,?)",
                (
                    layout.layout_digest,
                    layout.plugin_id,
                    layout.declaration.record_type_id,
                    layout.declaration_digest,
                    COMPILER_ID,
                    layout.root.name,
                    brane.id,
                    event.id,
                ),
            )
            self._connection.executemany(
                "INSERT INTO plugin_record_field_objects("
                "layout_digest,ordinal,object_name,object_kind,definition_digest) "
                "VALUES (?,?,?,?,?)",
                tuple(
                    (
                        layout.layout_digest,
                        index,
                        item["name"],
                        item["kind"],
                        item["definition_digest"],
                    )
                    for index, item in enumerate(object_facts(objects))
                ),
            )
        brane = self.registry.create_brane_in_current_transaction(
            scope=scope,
            brane_type=PREPARATION_BRANE_TYPE,
            actor_id="local.node.operator",
        )
        event = self._append("preparation_entered", brane.id, plan.facts)
        request = plan.request
        self._connection.execute(
            "INSERT INTO plugin_record_schema_preparations(request_digest,declaring_plugin_id,plugin_version,"
            "manifest_digest,runtime_artifact_revision,preparation_brane_id,intent_event_id) VALUES (?,?,?,?,?,?,?)",
            (
                plan.digest,
                request.plugin_id,
                request.plugin_version,
                request.manifest_digest,
                request.runtime_artifact_revision,
                brane.id,
                event.id,
            ),
        )
        self._connection.executemany(
            "INSERT INTO plugin_record_preparation_layouts(request_digest,layout_digest,ordinal) VALUES (?,?,?)",
            tuple(
                (plan.digest, layout.layout_digest, index)
                for index, layout in enumerate(plan.layouts)
            ),
        )

    def settle(self, plan):
        current = self.preparation(plan)
        if current is None:
            raise RecordSchemaUnavailable("Native record preparation intent is missing.")
        for layout, objects in zip(plan.layouts, plan.objects, strict=True):
            state = self.layout(layout, objects)
            if state is None:
                raise RecordSchemaUnavailable("Native field intent is missing.")
            inspect_objects(self._connection, objects)
            if state[1] is None:
                event = self._append("layout_settled", state[0], layout_facts(layout, objects))
                self._connection.execute(
                    "UPDATE plugin_record_field_layouts SET completion_event_id=? "
                    "WHERE layout_digest=? AND completion_event_id IS NULL",
                    (event.id, layout.layout_digest),
                )
        if current[1] is None:
            event = self._append("preparation_settled", current[0], plan.facts)
            self._connection.execute(
                "UPDATE plugin_record_schema_preparations SET completion_event_id=? "
                "WHERE request_digest=? AND completion_event_id IS NULL",
                (event.id, plan.digest),
            )
        return self.require_prepared(plan.request)


class SQLiteRecordSchemaMaintenance:
    def __init__(self, path, revision, *, expected_history=None):
        self.path, self.revision = path, revision
        self.history = expected_history

    def prepare(self, request):
        try:
            return self._prepare(request)
        except sqlite3.Error as exc:
            # Unknown commit/rollback outcomes have distinct transaction errors
            # and deliberately do not enter this sanitized native-error branch.
            raise RecordSchemaUnavailable("Native record preparation is unavailable.") from exc

    def _prepare(self, request):
        plan = schema_plan(request)
        _require_target_file(self.path)
        with closing(connect_existing_database(self.path)) as connection:
            mode = connection.execute("PRAGMA locking_mode=EXCLUSIVE").fetchone()
            if mode is None or mode[0].lower() != "exclusive":
                raise RecordSchemaUnavailable("Native record maintenance exclusion is unavailable.")
            transactions = SQLiteUnitOfWork(connection)
            journal = SchemaJournal(connection, transactions)
            # Native exclusive ownership is retained across the intent commit and
            # DDL transaction. The host separately excludes personal processes.
            connection.execute("BEGIN EXCLUSIVE")
            try:
                self._require_current(connection)
                connection.execute("COMMIT")
            except BaseException:
                connection.rollback()
                raise
            with transactions.transaction() as scope:
                self._require_current(connection)
                journal.enter(plan, scope)
            with transactions.transaction():
                self._require_current(connection)
                for layout, objects in zip(plan.layouts, plan.objects, strict=True):
                    state = journal.layout(layout, objects)
                    if state is None:
                        raise RecordSchemaUnavailable("Native record layout intent is missing.")
                    present = inspect_objects(connection, objects, allow_missing=state[1] is None)
                    for obj in objects:
                        if obj.name not in present:
                            connection.execute(obj.sql)
                receipt = journal.settle(plan)
            return receipt

    def _require_current(self, connection):
        _require_personal_namespace(connection, expected_history=self.history)
        require_selected_revision(
            connection,
            self.revision,
            migration_digest=migration_manifest_digest(),
            expected_history=self.history,
        )
