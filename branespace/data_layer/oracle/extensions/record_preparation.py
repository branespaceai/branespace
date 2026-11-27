"""Operator-only, explicitly journaled Oracle record schema preparation."""

from branespace.data_layer.common.domain_record_fields.layout import COMPILER_ID
from branespace.data_layer.common.domain_record_fields.preparation import (
    EVENT_SOURCE,
    LAYOUT_BRANE_TYPE,
    PREPARATION_BRANE_TYPE,
    PreparationSteps,
    layout_facts,
    materialization_layouts,
    missing_step_for_resume,
    object_facts,
)
from branespace.data_layer.oracle.database.connection import open_connection
from branespace.data_layer.oracle.database.schema import _initialization_lock
from branespace.data_layer.oracle.database.statements import execute, row, rows
from branespace.data_layer.oracle.models.native_vector_provisioning import require_separate_targets
from branespace.data_layer.oracle.runtime.personal import _require_personal_namespace
from branespace.data_layer.oracle.runtime.provider_selection import require_session_admission
from branespace.data_layer.oracle.substrate.branes import OracleBraneStore
from branespace.data_layer.oracle.substrate.relations import OracleRelationStore
from branespace.data_layer.oracle.transactions.unit_of_work import OracleUnitOfWork
from branespace.kernel.domain.domain_records.storage import RecordSchemaUnavailable
from branespace.kernel.services.branes.service import BraneRegistryService

from .record_recovery import (
    SchemaCatalog,
    inspect_grants,
    inspect_object,
    read_record_objects,
    require,
    type_key,
)
from .record_schema import identifier, preparation_facts, schema_plan


def _insert(connection, table, values, *, clobs=()):
    execute(
        connection,
        f"INSERT INTO {identifier(table)}({','.join(map(identifier, values))}) "
        f"VALUES ({','.join(':' + k for k in values)})",
        values,
        clob_parameters=clobs,
    )


class SchemaJournal(SchemaCatalog):
    def __init__(self, connection, transactions, runtime):
        super().__init__(connection, transactions)
        self.runtime = runtime
        self.missing_step = None
        self.registry = BraneRegistryService(
            branes=OracleBraneStore(connection, transactions),
            relations=OracleRelationStore(connection, transactions),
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

    def enter(self, plan, scope, *, explicit_resume=False):
        current = self.preparation(plan)
        if current is None or explicit_resume:
            # Check for unowned objects and inconsistent history before issuing DDL.
            verified = read_record_objects(self.connection, transactions=self.transactions)
            if explicit_resume:
                self.missing_step = missing_step_for_resume(plan, preparation_facts(plan), verified)
        if current is not None:
            require(current["runtime_user"] == self.runtime.user)
            return
        names = {
            value["object_name"]
            for value in rows(self.connection, "SELECT object_name FROM user_objects")
        }
        new_layouts = []
        for layout, objects in zip(plan.layouts, plan.objects, strict=True):
            retained = self.layout(layout, objects)
            if retained is not None:
                require(retained["runtime_user"] == self.runtime.user)
                continue
            require(not names.intersection(obj.name for obj in objects))
            require(
                row(
                    self.connection,
                    "SELECT 1 FROM plugin_record_field_layouts WHERE type_key=:1",
                    (type_key(layout),),
                )
                is None
            )
            new_layouts.append((layout, objects))
        for layout, objects in new_layouts:
            brane = self.registry.create_brane_in_current_transaction(
                scope=scope, brane_type=LAYOUT_BRANE_TYPE, actor_id="local.node.operator"
            )
            event = self.append(
                "layout_entered",
                brane.id,
                {**layout_facts(layout, objects), "runtime_user": self.runtime.user},
            )
            _insert(
                self.connection,
                "plugin_record_field_layouts",
                dict(
                    layout_digest=layout.layout_digest,
                    type_key=type_key(layout),
                    declaring_plugin_id=layout.plugin_id,
                    record_type_id=layout.declaration.record_type_id,
                    declaration_digest=layout.declaration_digest,
                    compiler_id=COMPILER_ID,
                    root_table=layout.root.name,
                    runtime_user=self.runtime.user,
                    layout_brane_id=brane.id,
                    intent_event_id=event.id,
                ),
                clobs=("declaring_plugin_id", "record_type_id"),
            )
            for ordinal, obj in enumerate(object_facts(objects)):
                _insert(
                    self.connection,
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
            scope=scope, brane_type=PREPARATION_BRANE_TYPE, actor_id="local.node.operator"
        )
        event = self.append(
            "preparation_entered",
            brane.id,
            {**preparation_facts(plan), "runtime_user": self.runtime.user},
        )
        request = plan.request
        _insert(
            self.connection,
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
            clobs=("declaring_plugin_id", "plugin_version"),
        )
        for ordinal, layout in enumerate(plan.layouts):
            _insert(
                self.connection,
                "plugin_record_preparation_layouts",
                dict(
                    request_digest=plan.digest, layout_digest=layout.layout_digest, ordinal=ordinal
                ),
            )

    def perform_step(self, layout, objects, ordinal, step, require_current):
        obj = objects[ordinal]
        inspect = (
            (lambda: inspect_object(self.connection, obj))
            if step == "object"
            else (lambda: inspect_grants(self.connection, obj.name, self.runtime.user))
        )
        dispatch = False
        with self.transactions.transaction():
            require_current()
            current = self.layout(layout, objects)
            require(current is not None and current["runtime_user"] == self.runtime.user)
            retained = self.step(layout, objects, ordinal, step, current)
            present = inspect()
            facts = self.step_facts(layout, objects, ordinal, step, self.runtime.user)
            if retained is None:
                require(not present)
                event = self.append(step + "_entered", current["layout_brane_id"], facts)
                _insert(
                    self.connection,
                    "plugin_record_field_steps",
                    dict(
                        layout_digest=layout.layout_digest,
                        ordinal=ordinal,
                        step=step,
                        intent_event_id=event.id,
                    ),
                )
                dispatch = True
            elif retained["completion_event_id"] is not None:
                require(present)
                return
            elif not present:
                if self.missing_step != (obj.name, step):
                    raise RecordSchemaUnavailable(
                        "Native record DDL outcome is unresolved; absence does not authorize replay."
                    )
                self.missing_step = None
                dispatch = True
        if dispatch:
            require(not self.connection.transaction_in_progress)
            statement = (
                obj.sql
                if step == "object"
                else f"GRANT SELECT,INSERT ON {identifier(obj.name)} TO {identifier(self.runtime.user)}"
            )
            execute(self.connection, statement)
        with self.transactions.transaction():
            require_current()
            require(inspect())
            event = self.append(step + "_settled", current["layout_brane_id"], facts)
            execute(
                self.connection,
                "UPDATE plugin_record_field_steps SET completion_event_id=:1 "
                "WHERE layout_digest=:2 AND ordinal=:3 AND step=:4 AND completion_event_id IS NULL",
                (event.id, layout.layout_digest, ordinal, step),
            )

    def materialize(self, plan, require_current, *, progress=None):
        # Completed layouts need a fresh catalog check, but have no DDL or grants
        # to dispatch. The final receipt verifies every layout, including these.
        work = []
        with self.transactions.transaction():
            require_current()
            for layout, objects in zip(plan.layouts, plan.objects, strict=True):
                current = self.layout(layout, objects)
                require(current is not None and current["runtime_user"] == self.runtime.user)
                if current["completion_event_id"] is None:
                    work.extend((layout, objects, i) for i in range(len(objects)))
        ranks = {
            layout.layout_digest: i
            for i, layout in enumerate(materialization_layouts(plan.layouts))
        }
        work.sort(key=lambda item: ranks[item[0].layout_digest])
        identities = {(layout.root.name + "_id").upper() for layout in plan.layouts}
        roots = {layout.root.name.upper() for layout in plan.layouts}
        ordered = [item for item in work if item[1][item[2]].name in identities]
        ordered.extend(item for item in work if item[1][item[2]].name in roots)
        ordered.extend(item for item in work if item[1][item[2]].name not in identities | roots)
        grants = [item for item in ordered if item[1][item[2]].kind == "table"]
        steps = PreparationSteps(len(ordered) + len(grants) + sum(map(len, plan.objects)), progress)
        for layout, objects, ordinal in ordered:
            self.perform_step(layout, objects, ordinal, "object", require_current)
            # The journal and implicit DDL settle together before honoring a stop.
            steps.advance()
        for layout, objects, ordinal in grants:
            self.perform_step(layout, objects, ordinal, "grant", require_current)
            steps.advance()
        with self.transactions.transaction():
            require_current()
            for layout, objects in zip(plan.layouts, plan.objects, strict=True):
                current = self.layout(layout, objects)
                if current["completion_event_id"] is None:
                    event = self.append(
                        "layout_settled",
                        current["layout_brane_id"],
                        {**layout_facts(layout, objects), "runtime_user": self.runtime.user},
                    )
                    execute(
                        self.connection,
                        "UPDATE plugin_record_field_layouts SET completion_event_id=:1 WHERE layout_digest=:2",
                        (event.id, layout.layout_digest),
                    )
            current = self.preparation(plan)
            if current["completion_event_id"] is None:
                event = self.append(
                    "preparation_settled",
                    current["preparation_brane_id"],
                    {**preparation_facts(plan), "runtime_user": self.runtime.user},
                )
                execute(
                    self.connection,
                    "UPDATE plugin_record_schema_preparations SET completion_event_id=:1 WHERE request_digest=:2",
                    (event.id, plan.digest),
                )
            # Revalidate physical objects, grants and both journal events in the
            # same transaction that writes completion. A mismatch rolls it back.
            receipt = self._verified_receipt(
                plan, checkpoints=steps if progress is not None else None
            )
        return receipt


def prepare_under_custody(
    connection,
    runtime,
    request,
    require_current,
    *,
    transactions=None,
    progress=None,
    explicit_resume=False,
):
    from branespace.data_layer.common.transactions.schema_current.maintenance import (
        begin_profile_change,
        complete_profile_change,
    )
    from branespace.data_layer.oracle.runtime.privileges import require_runtime_privileges

    plan = schema_plan(request)
    transactions = transactions or OracleUnitOfWork(connection)
    journal = SchemaJournal(connection, transactions, runtime)
    with transactions.transaction() as scope:
        require_current(transactions)
        journal.enter(plan, scope, explicit_resume=explicit_resume)
    change = begin_profile_change(connection, "oracle")
    receipt = journal.materialize(plan, lambda: require_current(transactions), progress=progress)
    with open_connection(runtime, migration_statements=True) as check:
        require_runtime_privileges(check, runtime)
    with transactions.transaction() as scope:
        require_current(transactions)
        complete_profile_change(
            connection, "oracle", change, transactions=transactions, scope=scope
        )
    return receipt


class OracleRecordSchemaMaintenance:
    def __init__(self, operator, runtime, revision, *, expected_history=None):
        require_separate_targets(operator, runtime, revision)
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
        from branespace.data_layer.oracle.agents.composition.session import (
            OracleConversationSession,
        )
        from branespace.kernel.domain.extensions.plugins import validate_lifecycle_identifier

        validate_lifecycle_identifier("plugin_id", plugin_id)
        with (
            open_connection(self.operator, migration_statements=True) as connection,
            _initialization_lock(connection, self.operator.namespace) as lease,
        ):
            session = OracleConversationSession(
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
        return self._prepare(request, expected_inputs, progress, explicit_resume=False)

    def resume(self, request, *, expected_inputs, progress=None):
        require(expected_inputs is not None)
        return self._prepare(request, expected_inputs, progress, explicit_resume=True)

    def _prepare(self, request, expected_inputs, progress, *, explicit_resume):
        from branespace.data_layer.common.transactions.connections import (
            fence_local_storage_mutation,
        )

        with fence_local_storage_mutation(self.revision.identity):
            from branespace.data_layer.oracle.agents.composition.session import (
                OracleConversationSession,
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
                session = OracleConversationSession(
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
                    explicit_resume=explicit_resume,
                )
