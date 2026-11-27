"""Operator-only record DDL, excluded by personal or managed maintenance custody."""

from psycopg import Error, sql

from branespace.data_layer.common.domain_record_fields.layout import COMPILER_ID
from branespace.data_layer.common.domain_record_fields.preparation import (
    EVENT_SOURCE,
    LAYOUT_BRANE_TYPE,
    PREPARATION_BRANE_TYPE,
    PreparationSteps,
    digest,
    layout_facts,
    materialization_layouts,
    object_facts,
)
from branespace.data_layer.common.transactions.schema_current.maintenance import (
    begin_profile_change,
    complete_profile_change,
)
from branespace.data_layer.postgresql.database.catalog import read_catalog
from branespace.data_layer.postgresql.database.connection import (
    PostgreSQLDestination,
    open_connection,
)
from branespace.data_layer.postgresql.database.schema import _initialization_lock
from branespace.data_layer.postgresql.runtime.personal import _require_personal_namespace
from branespace.data_layer.postgresql.runtime.provider_selection import require_session_admission
from branespace.data_layer.postgresql.substrate.graph import (
    PostgreSQLBraneStore,
    PostgreSQLRelationStore,
)
from branespace.data_layer.postgresql.transactions.unit_of_work import (
    PostgreSQLUnitOfWork,
    postgresql_read_snapshot,
)
from branespace.kernel.domain.domain_records.storage import RecordSchemaUnavailable
from branespace.kernel.domain.substrate.storage import CoreStorageRevision
from branespace.kernel.services.branes.service import BraneRegistryService

from .record_recovery import SchemaCatalog, record_catalog, require, require_grants
from .record_schema import schema_plan


class SchemaJournal(SchemaCatalog):
    def __init__(self, connection, transactions, runtime):
        super().__init__(connection, transactions)
        self.runtime = runtime
        self.registry = BraneRegistryService(
            branes=PostgreSQLBraneStore(connection, transactions),
            relations=PostgreSQLRelationStore(connection, transactions),
            events=self.events,
            transactions=transactions,
        )

    def append(self, phase, brane_id, facts):
        return self.events.append(
            event_type=f"{EVENT_SOURCE}.{phase}.v1",
            source=EVENT_SOURCE,
            actor_id="local.node.operator",
            payload={"brane_id": brane_id, **facts},
        )

    def enter(self, plan, scope):
        current = self.preparation(plan)
        if current is not None:
            require(current["runtime_user"] == self.runtime.user)
            return
        catalog = read_catalog(self._connection)
        names = {
            row["name"] for key in ("relations", "functions", "triggers") for row in catalog[key]
        }
        for layout, objects in zip(plan.layouts, plan.objects, strict=True):
            state = self.layout(layout, objects)
            if state is not None:
                require(state["runtime_user"] == self.runtime.user)
                continue
            require(not names.intersection(obj.name for obj in objects))
            require(
                self._connection.execute(
                    "SELECT 1 FROM plugin_record_field_layouts WHERE declaring_plugin_id=%s "
                    "AND record_type_id=%s",
                    (layout.plugin_id, layout.declaration.record_type_id),
                ).fetchone()
                is None
            )
        for layout, objects in zip(plan.layouts, plan.objects, strict=True):
            if self.layout(layout, objects) is not None:
                continue
            brane = self.registry.create_brane_in_current_transaction(
                scope=scope, brane_type=LAYOUT_BRANE_TYPE, actor_id="local.node.operator"
            )
            facts = {**layout_facts(layout, objects), "runtime_user": self.runtime.user}
            event = self.append("layout_entered", brane.id, facts)
            self._connection.execute(
                "INSERT INTO plugin_record_field_layouts(layout_digest,declaring_plugin_id,record_type_id,"
                "declaration_digest,compiler_id,root_table,runtime_user,layout_brane_id,intent_event_id) "
                "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                (
                    layout.layout_digest,
                    layout.plugin_id,
                    layout.declaration.record_type_id,
                    layout.declaration_digest,
                    COMPILER_ID,
                    layout.root.name,
                    self.runtime.user,
                    brane.id,
                    event.id,
                ),
            )
            with self._connection.cursor() as cursor:
                cursor.executemany(
                    "INSERT INTO plugin_record_field_objects(layout_digest,ordinal,object_name,object_kind,"
                    "definition_digest) VALUES (%s,%s,%s,%s,%s)",
                    [
                        (
                            layout.layout_digest,
                            index,
                            obj["name"],
                            obj["kind"],
                            obj["definition_digest"],
                        )
                        for index, obj in enumerate(object_facts(objects))
                    ],
                )
        brane = self.registry.create_brane_in_current_transaction(
            scope=scope, brane_type=PREPARATION_BRANE_TYPE, actor_id="local.node.operator"
        )
        event = self.append(
            "preparation_entered", brane.id, {**plan.facts, "runtime_user": self.runtime.user}
        )
        request = plan.request
        self._connection.execute(
            "INSERT INTO plugin_record_schema_preparations(request_digest,declaring_plugin_id,plugin_version,"
            "manifest_digest,runtime_artifact_revision,runtime_user,preparation_brane_id,intent_event_id) "
            "VALUES (%s,%s,%s,%s,%s,%s,%s,%s)",
            (
                plan.digest,
                request.plugin_id,
                request.plugin_version,
                request.manifest_digest,
                request.runtime_artifact_revision,
                self.runtime.user,
                brane.id,
                event.id,
            ),
        )
        with self._connection.cursor() as cursor:
            cursor.executemany(
                "INSERT INTO plugin_record_preparation_layouts(request_digest,layout_digest,ordinal) "
                "VALUES (%s,%s,%s)",
                [
                    (plan.digest, layout.layout_digest, index)
                    for index, layout in enumerate(plan.layouts)
                ],
            )

    def materialize(self, plan, *, progress=None):
        # PostgreSQL DDL is transactional. A pending intent must have no objects:
        # present objects without completion cannot be adopted or retried blindly.
        pending = []
        for layout, objects in zip(plan.layouts, plan.objects, strict=True):
            row = self.layout(layout, objects)
            require(row is not None and row["runtime_user"] == self.runtime.user)
            if row["completion_event_id"] is None:
                pending.append((layout, objects, row))
        if not pending:
            steps = PreparationSteps(1, progress)
            receipt = self.settle_preparation(plan)
            steps.advance()
            return receipt
        read_catalog(self._connection)
        ranks = {
            layout.layout_digest: i
            for i, layout in enumerate(materialization_layouts(plan.layouts))
        }
        pending.sort(key=lambda item: ranks[item[0].layout_digest])
        identities = {layout.root.name + "_id" for layout, _, _ in pending}
        objects = [obj for _, objects, _ in pending for obj in objects]
        roots = {layout.root.name for layout, _, _ in pending}
        ordered = [obj for obj in objects if obj.name in identities]
        ordered += [obj for obj in objects if obj.name in roots]
        ordered += [obj for obj in objects if obj.name not in identities | roots]
        # Grants are issued together for each pending layout. The last unit
        # verifies the resulting native catalog and receipt before commit.
        steps = PreparationSteps(len(ordered) + len(pending) + 1, progress)
        for obj in ordered:
            self._connection.execute(obj.sql)
            steps.advance()
        for _, objects, _ in pending:
            tables = [obj.name for obj in objects if obj.kind == "table"]
            self._connection.execute(
                sql.SQL("GRANT SELECT,INSERT ON {} TO {}").format(
                    sql.SQL(",").join(map(sql.Identifier, tables)),
                    sql.Identifier(self.runtime.user),
                )
            )
            steps.advance()
        catalog = read_catalog(self._connection, verify_record_fields=False)
        for layout, objects, row in pending:
            observed = record_catalog(catalog, object_facts(objects))
            require_grants(
                self._connection,
                [obj.name for obj in objects if obj.kind == "table"],
                self.runtime.user,
            )
            catalog_digest = digest(observed)
            event = self.append(
                "layout_settled",
                row["layout_brane_id"],
                {
                    **layout_facts(layout, objects),
                    "runtime_user": self.runtime.user,
                    "catalog_digest": catalog_digest,
                },
            )
            self._connection.execute(
                "UPDATE plugin_record_field_layouts SET catalog_digest=%s,completion_event_id=%s "
                "WHERE layout_digest=%s AND completion_event_id IS NULL",
                (catalog_digest, event.id, layout.layout_digest),
            )
        receipt = self.settle_preparation(plan)
        steps.advance()
        return receipt

    def settle_preparation(self, plan):
        current = self.preparation(plan)
        require(current is not None)
        if current["completion_event_id"] is None:
            event = self.append(
                "preparation_settled",
                current["preparation_brane_id"],
                {**plan.facts, "runtime_user": self.runtime.user},
            )
            self._connection.execute(
                "UPDATE plugin_record_schema_preparations SET completion_event_id=%s "
                "WHERE request_digest=%s AND completion_event_id IS NULL",
                (event.id, plan.digest),
            )
        return self.require_prepared(plan.request)


def prepare_under_custody(connection, runtime, request, require_current, *, progress=None):
    """Internal adapter entry; its caller retains native maintenance exclusion."""
    plan = schema_plan(request)
    transactions = PostgreSQLUnitOfWork(connection)
    journal = SchemaJournal(connection, transactions, runtime)
    try:
        with transactions.transaction() as scope:
            require_current()
            profile_change = begin_profile_change(connection, "postgresql")
            journal.enter(plan, scope)
        with transactions.transaction():
            require_current()
            receipt = journal.materialize(plan, progress=progress)
        # Retain maintenance exclusion while the actual runtime principal checks
        # its committed view. A failed/unknown DDL or grant outcome stays non-ready.
        with open_connection(
            runtime, readonly=True, migration_statements=True
        ) as runtime_connection:
            runtime_transactions = PostgreSQLUnitOfWork(runtime_connection)
            with postgresql_read_snapshot(runtime_connection):
                runtime_receipt = SchemaCatalog(
                    runtime_connection, runtime_transactions
                ).require_prepared(request)
                require(runtime_receipt == receipt)
        with transactions.transaction() as scope:
            require_current()
            complete_profile_change(
                connection, "postgresql", profile_change, transactions=transactions, scope=scope
            )
        return receipt
    except Error as exc:
        raise RecordSchemaUnavailable("Native record preparation is unavailable.") from exc


class PostgreSQLRecordSchemaMaintenance:
    def __init__(self, operator, runtime, revision, *, expected_history=None):
        require(
            type(operator) is PostgreSQLDestination
            and type(runtime) is PostgreSQLDestination
            and type(revision) is CoreStorageRevision
            and operator.user != runtime.user
        )
        require(
            all(
                getattr(operator, name) == getattr(runtime, name)
                for name in (
                    "host",
                    "port",
                    "database",
                    "namespace",
                    "local_tcp",
                    "tls_ca_certificate",
                    "tls_root_certificate",
                    "tls_root_sha256",
                )
            )
        )
        self.operator, self.runtime, self.revision = operator, runtime, revision
        self.history = expected_history

    def _preparation_inputs(self, connection, plugin_id, *, activation_failure_event_id=None):
        from branespace.data_layer.common.domain_record_fields.preparation import preparation_inputs
        from branespace.data_layer.postgresql.agents.composition.session import (
            PostgreSQLConversationSession,
        )

        history = require_session_admission(
            connection,
            expected_store_id=self.revision.identity.store_id,
            expected_revision=self.revision,
            expected_history=self.history,
        )
        session = PostgreSQLConversationSession(
            connection,
            self.revision.identity.store_id,
            expected_revision=self.revision,
            expected_history=history,
        )
        return preparation_inputs(
            session,
            plugin_id,
            self.revision,
            history,
            activation_failure_event_id=activation_failure_event_id,
        )

    def inspect_preparation_inputs(self, plugin_id, *, activation_failure_event_id=None):
        from branespace.kernel.domain.extensions.plugins import validate_lifecycle_identifier

        validate_lifecycle_identifier("plugin_id", plugin_id)
        with (
            open_connection(self.operator, readonly=True, migration_statements=True) as connection,
            _initialization_lock(connection, self.operator.namespace),
            postgresql_read_snapshot(connection),
        ):
            _require_personal_namespace(connection)
            return self._preparation_inputs(
                connection, plugin_id, activation_failure_event_id=activation_failure_event_id
            )

    def prepare(self, request, *, expected_inputs=None, progress=None):
        from branespace.data_layer.common.transactions.connections import (
            fence_local_storage_mutation,
        )

        with (
            fence_local_storage_mutation(self.revision.identity),
            open_connection(self.operator, migration_statements=True) as connection,
            _initialization_lock(connection, self.operator.namespace),
        ):

            def require_current():
                _require_personal_namespace(connection)
                require_session_admission(
                    connection,
                    expected_store_id=self.revision.identity.store_id,
                    expected_revision=self.revision,
                    expected_history=self.history,
                )
                if expected_inputs is not None:
                    from branespace.kernel.domain.domain_records.storage import (
                        RecordSchemaPreparationInputs,
                    )

                    require(
                        type(expected_inputs) is RecordSchemaPreparationInputs
                        and self._preparation_inputs(
                            connection,
                            request.plugin_id,
                            activation_failure_event_id=expected_inputs.activation_failure_event_id,
                        )
                        == expected_inputs
                    )

            return prepare_under_custody(
                connection, self.runtime, request, require_current, progress=progress
            )
