"""Operator-only record DDL under retained personal or managed maintenance custody."""

from pyodbc import Error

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
from branespace.data_layer.sqlserver.database.catalog import read_catalog
from branespace.data_layer.sqlserver.database.connection import (
    SQLServerDestination,
    open_connection,
)
from branespace.data_layer.sqlserver.database.schema import _initialization_lock
from branespace.data_layer.sqlserver.database.statements import execute, row
from branespace.data_layer.sqlserver.runtime.personal import _require_personal_namespace
from branespace.data_layer.sqlserver.runtime.privileges import _require_operator
from branespace.data_layer.sqlserver.runtime.provider_selection import require_session_admission
from branespace.data_layer.sqlserver.substrate.branes import SQLServerBraneStore
from branespace.data_layer.sqlserver.substrate.relations import SQLServerRelationStore
from branespace.data_layer.sqlserver.transactions.unit_of_work import SQLServerUnitOfWork
from branespace.kernel.domain.domain_records.storage import RecordSchemaUnavailable
from branespace.kernel.domain.substrate.storage import CoreStorageRevision
from branespace.kernel.services.branes.service import BraneRegistryService

from .record_recovery import (
    SchemaCatalog,
    admitted_catalog,
    record_catalog,
    require,
    require_grants,
    type_key,
)
from .record_schema import identifier, qualified


def _insert(connection, table, values):
    execute(
        connection,
        f"INSERT INTO {qualified(table)}({','.join(map(identifier, values))}) "
        f"VALUES ({','.join(f'%({index})s' for index in range(1, len(values) + 1))})",
        tuple(values.values()),
    )


class SchemaJournal(SchemaCatalog):
    def __init__(self, connection, transactions, runtime):
        super().__init__(connection, transactions)
        self.runtime = runtime
        self.registry = BraneRegistryService(
            branes=SQLServerBraneStore(connection, transactions),
            relations=SQLServerRelationStore(connection, transactions),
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
        self.transactions.require_active_for_connection(scope, connection=self._connection)
        current = self.preparation(plan)
        if current is not None:
            require(current["runtime_user"] == self.runtime.user)
            return
        catalog = admitted_catalog(self._connection)
        names = {item["table_name"] for item in catalog["tables"]} | {
            item["name"] for item in catalog["programs"]
        }
        for layout, objects in zip(plan.layouts, plan.objects, strict=True):
            state = self.layout(layout, objects)
            if state is not None:
                require(state["runtime_user"] == self.runtime.user)
                continue
            require(not names.intersection(obj.name for obj in objects))
            require(
                row(
                    self._connection,
                    "SELECT 1 FROM plugin_record_field_layouts WHERE type_key=%(1)s",
                    (type_key(layout.plugin_id, layout.declaration.record_type_id, COMPILER_ID),),
                )
                is None
            )
        for layout, objects in zip(plan.layouts, plan.objects, strict=True):
            if self.layout(layout, objects) is not None:
                continue
            brane = self.registry.create_brane_in_current_transaction(
                scope=scope,
                brane_type=LAYOUT_BRANE_TYPE,
                actor_id="local.node.operator",
            )
            event = self.append(
                "layout_entered",
                brane.id,
                {
                    **layout_facts(layout, objects),
                    "runtime_user": self.runtime.user,
                },
            )
            _insert(
                self._connection,
                "plugin_record_field_layouts",
                dict(
                    layout_digest=layout.layout_digest,
                    type_key=type_key(
                        layout.plugin_id, layout.declaration.record_type_id, COMPILER_ID
                    ),
                    declaring_plugin_id=layout.plugin_id,
                    record_type_id=layout.declaration.record_type_id,
                    declaration_digest=layout.declaration_digest,
                    compiler_id=COMPILER_ID,
                    root_table=layout.root.name,
                    runtime_user=self.runtime.user,
                    layout_brane_id=brane.id,
                    intent_event_id=event.id,
                ),
            )
            for ordinal, obj in enumerate(object_facts(objects)):
                _insert(
                    self._connection,
                    "plugin_record_field_objects",
                    dict(
                        layout_digest=layout.layout_digest,
                        ordinal=ordinal,
                        object_name=obj["name"],
                        object_kind=obj["kind"],
                        definition_digest=obj["definition_digest"],
                    ),
                )
        brane = self.registry.create_brane_in_current_transaction(
            scope=scope,
            brane_type=PREPARATION_BRANE_TYPE,
            actor_id="local.node.operator",
        )
        event = self.append(
            "preparation_entered",
            brane.id,
            {
                **plan.facts,
                "runtime_user": self.runtime.user,
            },
        )
        request = plan.request
        _insert(
            self._connection,
            "plugin_record_schema_preparations",
            dict(
                request_digest=plan.digest,
                declaring_plugin_id=request.plugin_id,
                plugin_version=request.plugin_version,
                manifest_digest=request.manifest_digest,
                runtime_artifact_revision=request.runtime_artifact_revision,
                runtime_user=self.runtime.user,
                preparation_brane_id=brane.id,
                intent_event_id=event.id,
            ),
        )
        for ordinal, layout in enumerate(plan.layouts):
            _insert(
                self._connection,
                "plugin_record_preparation_layouts",
                dict(
                    request_digest=plan.digest,
                    layout_digest=layout.layout_digest,
                    ordinal=ordinal,
                ),
            )

    def materialize(self, plan, *, progress=None):
        self.transactions.require_writable(self._connection)
        # SQL Server DDL and grants share the receipt transaction. Pending intent
        # must have no physical objects; unexplained objects are never adopted.
        pending = []
        for layout, objects in zip(plan.layouts, plan.objects, strict=True):
            state = self.layout(layout, objects)
            require(state is not None and state["runtime_user"] == self.runtime.user)
            if state["completion_event_id"] is None:
                pending.append((layout, objects, state))
        if not pending:
            steps = PreparationSteps(1, progress)
            receipt = self.settle_preparation(plan)
            steps.advance()
            return receipt
        before = admitted_catalog(self._connection)
        ranks = {
            layout.layout_digest: i
            for i, layout in enumerate(materialization_layouts(plan.layouts))
        }
        pending.sort(key=lambda item: ranks[item[0].layout_digest])
        identities = {layout.root.name + "_id" for layout, _, _ in pending}
        objects = [obj for _, items, _ in pending for obj in items]
        roots = {layout.root.name for layout, _, _ in pending}
        ordered = [obj for obj in objects if obj.name in identities]
        ordered += [obj for obj in objects if obj.name in roots]
        ordered += [obj for obj in objects if obj.name not in identities | roots]
        new_tables = [obj.name for obj in objects if obj.kind == "table"]
        steps = PreparationSteps(len(ordered) + len(new_tables) + 1, progress)
        for obj in ordered:
            execute(self._connection, obj.sql)
            steps.advance()
        for table in new_tables:
            execute(
                self._connection,
                f"GRANT SELECT,INSERT ON OBJECT::{qualified(table)} TO {identifier(self.runtime.user)}",
            )
            steps.advance()
        old_tables = {name for item in before["record_fields"] for name in item["tables"]}
        catalog = read_catalog(
            self._connection, record_tables=tuple(sorted(old_tables | set(new_tables)))
        )
        for layout, objects, state in pending:
            observed = record_catalog(catalog, object_facts(objects))
            require_grants(
                self._connection,
                [obj.name for obj in objects if obj.kind == "table"],
                self.runtime.user,
            )
            native_digest = digest(observed)
            event = self.append(
                "layout_settled",
                state["layout_brane_id"],
                {
                    **layout_facts(layout, objects),
                    "runtime_user": self.runtime.user,
                    "catalog_digest": native_digest,
                },
            )
            require(
                execute(
                    self._connection,
                    "UPDATE plugin_record_field_layouts SET catalog_digest=%(1)s,completion_event_id=%(2)s "
                    "WHERE layout_digest=%(3)s AND completion_event_id IS NULL",
                    (native_digest, event.id, layout.layout_digest),
                )
                == 1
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
                {
                    **plan.facts,
                    "runtime_user": self.runtime.user,
                },
            )
            require(
                execute(
                    self._connection,
                    "UPDATE plugin_record_schema_preparations SET completion_event_id=%(1)s "
                    "WHERE request_digest=%(2)s AND completion_event_id IS NULL",
                    (event.id, plan.digest),
                )
                == 1
            )
        return self.require_prepared(plan.request)


def prepare_under_custody(
    connection, runtime, request, require_current, *, transactions=None, progress=None
):
    """Keep native exclusion through record and structural-profile publication."""
    from branespace.data_layer.common.transactions.schema_current.maintenance import (
        begin_profile_change,
        complete_profile_change,
    )
    from branespace.data_layer.sqlserver.runtime.privileges import require_runtime_privileges

    transactions = transactions or SQLServerUnitOfWork(connection)
    journal = SchemaJournal(connection, transactions, runtime)
    try:
        with transactions.transaction() as scope:
            require_current(transactions)
            plan = journal.plan(request)
            journal.enter(plan, scope)
            require_current(transactions)
        change = begin_profile_change(connection, "sqlserver")
        with transactions.transaction():
            require_current(transactions)
            receipt = journal.materialize(plan, progress=progress)
            require_current(transactions)
        with open_connection(runtime, migration_statements=True) as check:
            require_runtime_privileges(check, runtime)
        with transactions.transaction() as scope:
            require_current(transactions)
            complete_profile_change(
                connection, "sqlserver", change, transactions=transactions, scope=scope
            )
        return receipt
    except Error as exc:
        raise RecordSchemaUnavailable("Native record preparation is unavailable.") from exc


class SQLServerRecordSchemaMaintenance:
    def __init__(self, operator, runtime, revision, *, expected_history=None):
        require(
            type(operator) is SQLServerDestination
            and type(runtime) is SQLServerDestination
            and type(revision) is CoreStorageRevision
            and operator.user != runtime.user
        )
        require(
            all(
                getattr(operator, key) == getattr(runtime, key)
                for key in (
                    "host",
                    "port",
                    "database",
                    "namespace",
                    "tls_trust",
                    "tls_server_name",
                    "local_tcp",
                )
            )
        )
        self.operator, self.runtime, self.revision = operator, runtime, revision
        self.history = expected_history

    def _preparation_inputs(self, session, plugin_id, *, activation_failure_event_id=None):
        from branespace.data_layer.common.domain_record_fields.preparation import preparation_inputs

        history = require_session_admission(
            session._connection,
            expected_store_id=self.revision.identity.store_id,
            expected_revision=self.revision,
            expected_history=self.history,
            transactions=session.transactions,
        )
        return preparation_inputs(
            session,
            plugin_id,
            self.revision,
            history,
            activation_failure_event_id=activation_failure_event_id,
        )

    def inspect_preparation_inputs(self, plugin_id, *, activation_failure_event_id=None):
        from branespace.data_layer.sqlserver.agents.composition.session import (
            SQLServerConversationSession,
        )
        from branespace.kernel.domain.extensions.plugins import validate_lifecycle_identifier

        validate_lifecycle_identifier("plugin_id", plugin_id)
        with (
            open_connection(self.operator, migration_statements=True) as connection,
            _initialization_lock(connection, self.operator.namespace) as lease,
        ):
            _require_operator(connection)
            session = SQLServerConversationSession(
                connection,
                self.revision.identity.store_id,
                expected_revision=self.revision,
                expected_history=self.history,
                readonly=True,
            )
            with session.transactions.read_snapshot():
                lease.require_held()
                _require_personal_namespace(connection)
                return self._preparation_inputs(
                    session, plugin_id, activation_failure_event_id=activation_failure_event_id
                )

    def prepare(self, request, *, expected_inputs=None, progress=None):
        from branespace.data_layer.common.transactions.connections import (
            fence_local_storage_mutation,
        )

        with fence_local_storage_mutation(self.revision.identity):
            from branespace.data_layer.sqlserver.agents.composition.session import (
                SQLServerConversationSession,
            )
            from branespace.kernel.domain.domain_records.storage import (
                RecordSchemaPreparationInputs,
            )

            if expected_inputs is not None:
                require(
                    type(expected_inputs) is RecordSchemaPreparationInputs
                    and expected_inputs.plugin_id == request.plugin_id
                )
            with (
                open_connection(self.operator, migration_statements=True) as connection,
                _initialization_lock(connection, self.operator.namespace) as lease,
            ):
                _require_operator(connection)
                session = SQLServerConversationSession(
                    connection,
                    self.revision.identity.store_id,
                    expected_revision=self.revision,
                    expected_history=self.history,
                )

                def current(transactions):
                    require(transactions is session.transactions)
                    lease.require_held()
                    _require_personal_namespace(connection)
                    if expected_inputs is not None:
                        require(
                            self._preparation_inputs(
                                session,
                                request.plugin_id,
                                activation_failure_event_id=expected_inputs.activation_failure_event_id,
                            )
                            == expected_inputs
                        )
                    else:
                        require_session_admission(
                            connection,
                            expected_store_id=self.revision.identity.store_id,
                            expected_revision=self.revision,
                            expected_history=self.history,
                            transactions=transactions,
                        )

                return prepare_under_custody(
                    connection,
                    self.runtime,
                    request,
                    current,
                    transactions=session.transactions,
                    progress=progress,
                )
