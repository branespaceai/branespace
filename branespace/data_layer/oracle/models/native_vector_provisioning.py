"""Bounded online Oracle DDL under separate operator and exact-object custody."""

from contextlib import contextmanager
from types import SimpleNamespace

from branespace.data_layer.oracle.database.connection import OracleDestination, open_connection
from branespace.data_layer.oracle.database.locks import session_lock
from branespace.data_layer.oracle.database.statements import execute
from branespace.data_layer.oracle.database.statements import row as read_row
from branespace.data_layer.oracle.database.statements import rows as read_rows
from branespace.data_layer.oracle.models.native_vector_catalog import inspect_grants, inspect_layout
from branespace.data_layer.oracle.models.native_vector_indexes import (
    create_index_sql,
    inspect_index,
    require_hnsw_resource_configuration,
)
from branespace.data_layer.oracle.models.native_vector_journal import LayoutJournal
from branespace.data_layer.oracle.models.native_vector_layout import (
    INDEX_KIND,
    INDEX_RECIPE,
    IVF_INDEX_KIND,
    admitted_index_version,
    create_layout_sql,
    layout_name,
    request_facts,
    require_job,
)
from branespace.data_layer.oracle.models.native_vector_publication import binding
from branespace.data_layer.oracle.models.projection_generations import OracleVectorArtifacts
from branespace.data_layer.oracle.relevance.projections import (
    OracleRelevanceHostProjectionCoordinationStore,
)
from branespace.data_layer.oracle.runtime.personal import _require_personal_namespace
from branespace.data_layer.oracle.runtime.privileges import require_runtime_privileges
from branespace.data_layer.oracle.runtime.provider_selection import require_session_admission
from branespace.data_layer.oracle.substrate.events import OracleEventStore
from branespace.data_layer.oracle.transactions.unit_of_work import OracleUnitOfWork
from branespace.data_layer.relevance.vectors.artifact_operations import require_published_base
from branespace.data_layer.relevance.vectors.artifact_values import digest
from branespace.data_layer.relevance.vectors.generation_records import (
    record_from_row as publication_from_row,
)
from branespace.kernel.domain.substrate.storage import CoreStorageRevision
from branespace.kernel.ports.relevance.native_vector_layouts import (
    NativeVectorIndexReceipt,
    NativeVectorLayoutOutcomeUnknown,
    NativeVectorLayoutReceipt,
    NativeVectorLayoutRequest,
    NativeVectorLayoutUnavailable,
    NativeVectorRetirementInspection,
    NativeVectorRetirementReceipt,
)
from branespace.kernel.ports.relevance.projection_generations import (
    ProjectionGenerationError,
    ProjectionRetirementRecord,
)


def require_separate_targets(operator, runtime, revision):
    if (
        type(operator) is not OracleDestination
        or type(runtime) is not OracleDestination
        or type(revision) is not CoreStorageRevision
        or (operator.user != operator.namespace)
        or (runtime.user == operator.user)
        or any(
            getattr(operator, name) != getattr(runtime, name)
            for name in (
                "host",
                "port",
                "service_name",
                "sid",
                "namespace",
                "tls_ca_certificate",
                "local_tcp",
                "tls_root_certificate",
                "tls_root_sha256",
            )
        )
    ):
        raise NativeVectorLayoutUnavailable("Native vector preparation target is invalid.")


class OracleNativeVectorLayoutProvisioner:
    """Two exact physical origins per scope; all later generation work is DML."""

    def __init__(self, operator, runtime, revision, *, expected_history=None):
        require_separate_targets(operator, runtime, revision)
        self._operator, self._runtime, self._revision = (operator, runtime, revision)
        self._history = expected_history
        from branespace.data_layer.transactions.connections import local_storage_changes

        self._local_changes = local_storage_changes(revision.identity)

    def prepare_message_layout(self, request):
        with self._custody(request) as owner:
            connection, transactions, journal = (
                owner.connection,
                owner.transactions,
                owner.journal,
            )
            origin = journal.request
            _step(
                connection,
                transactions,
                journal,
                "table",
                owner.require_current,
                lambda: inspect_layout(
                    connection, origin, allow_index=journal.read("index") is not None
                ),
                create_layout_sql(origin, scope_digest=owner.selected["scope_digest"]),
                entered_here=owner.new_table,
            )
            completion = _step(
                connection,
                transactions,
                journal,
                "grant",
                owner.require_current,
                lambda: inspect_grants(connection, origin, self._runtime.user),
                f'GRANT SELECT, INSERT, DELETE ON "{layout_name(origin.job_id)}" TO "{self._runtime.user}"',
            )
            with transactions.transaction():
                parent, _ = owner.require_current()
                self._catch_up(connection, transactions, parent, owner.selected)
            return NativeVectorLayoutReceipt(
                request.job_id, self._receipt_digest(owner), completion
            )

    def build_message_index(self, request):
        with self._custody(request, building_index=True) as owner:
            connection, transactions, journal = (
                owner.connection,
                owner.transactions,
                owner.journal,
            )
            origin = journal.request
            with transactions.transaction():
                owner.require_current()
                for step in ("table", "grant"):
                    retained = journal.read(step)
                    if retained is None or retained["completion_event_id"] is None:
                        raise NativeVectorLayoutUnavailable("Native vector layout is not prepared.")
                if not inspect_layout(
                    connection, origin, allow_index=journal.read("index") is not None
                ):
                    raise NativeVectorLayoutUnavailable("Native vector layout is missing.")
                if not inspect_grants(connection, origin, self._runtime.user):
                    raise NativeVectorLayoutUnavailable("Native vector layout grants differ.")
            connection.call_timeout = 60000
            completion = _step(
                connection,
                transactions,
                journal,
                "index",
                owner.require_current,
                lambda: inspect_index(connection, origin),
                create_index_sql(origin),
            )
            with transactions.transaction():
                owner.require_current()
                selected = binding(connection, request.job_id)
                if selected != owner.selected:
                    raise NativeVectorLayoutUnavailable("Native serving binding changed.")
                execute(
                    connection,
                    "UPDATE relevance_native_vector_slot_state SET ready=1 WHERE scope_digest=:1 AND "
                    "slot=:2 AND current_job_id=:3 AND serving_revision=:4",
                    (
                        selected["scope_digest"],
                        selected["slot"],
                        request.job_id,
                        selected["serving_revision"],
                    ),
                )
            return NativeVectorIndexReceipt(request.job_id, self._receipt_digest(owner), completion)

    def _receipt_digest(self, owner):
        selected = owner.selected
        return digest(
            [
                "native.serving.preparation.v1",
                owner.target.job_id,
                owner.target.authorization_digest,
                owner.target.vector_space.digest,
                selected["scope_digest"],
                selected["slot"],
                selected["serving_revision"],
                owner.journal.digest,
            ]
        )

    def _choose(self, connection, parent):
        existing = binding(connection, parent.job_id)
        if existing is not None:
            if (
                existing["scope_digest"] != OracleVectorArtifacts(connection).coordinates(parent)[0]
                or existing["current_job_id"] != parent.job_id
                or existing["current_revision"] != existing["serving_revision"]
            ):
                raise NativeVectorLayoutUnavailable("Native serving binding is no longer owned.")
            return existing["slot"]
        rows = read_rows(
            connection,
            "SELECT o.slot,s.current_job_id,c.lifecycle_state,r.completion_event_id,"
            "c.inflight_operation_id,c.terminal_provider_outcome,c.terminal_provider_outcome_digest,"
            "(SELECT COUNT(*) FROM relevance_native_vector_steps d WHERE d.job_id=o.origin_job_id "
            "AND d.step IN ('table','grant') AND d.completion_event_id IS NOT NULL) AS prepared_steps,"
            "(SELECT COUNT(*) FROM relevance_native_vector_steps d WHERE d.job_id=o.origin_job_id "
            "AND d.completion_event_id IS NULL) AS unfinished_steps "
            "FROM relevance_native_vector_slots o JOIN relevance_native_vector_slot_state s ON "
            "s.scope_digest=o.scope_digest AND s.slot=o.slot JOIN relevance_host_projection_coordination "
            "c ON c.job_id=s.current_job_id LEFT JOIN relevance_native_binding_retirements r ON "
            "r.job_id=s.current_job_id WHERE o.scope_digest=:1 ORDER BY o.slot",
            (OracleVectorArtifacts(connection).coordinates(parent)[0],),
        )
        occupied = {row["slot"] for row in rows}
        for slot in (0, 1):
            if slot not in occupied:
                return slot
        for row in rows:
            # Source growth can invalidate a settled private generation before
            # publication. Its immutable history does not own the serving slot.
            settled = (
                row["inflight_operation_id"] is None
                and row["terminal_provider_outcome"] is None
                and row["terminal_provider_outcome_digest"] is None
            ) or (
                row["inflight_operation_id"] is not None
                and row["terminal_provider_outcome"] == "not_committed"
                and row["terminal_provider_outcome_digest"] is not None
            )
            if (
                row["lifecycle_state"] == "invalidated"
                and settled
                and row["prepared_steps"] == 2
                and row["unfinished_steps"] == 0
                or row["completion_event_id"] is not None
            ):
                return row["slot"]
        raise NativeVectorLayoutUnavailable(
            "Both native serving slots retain current or unfinished work."
        )

    def _assign(self, connection, transactions, request, parent, history, slot):
        artifacts = OracleVectorArtifacts(connection)
        generation = artifacts.ensure(parent)
        artifacts.retain_generation(request.job_id, request.vector_space)
        current = binding(connection, request.job_id)
        if current is not None:
            return (
                current,
                self._origin_journal(connection, transactions, request, current),
                False,
            )
        old = read_row(
            connection,
            "SELECT o.scope_digest,o.slot,o.origin_job_id,s.current_job_id,s.serving_revision,"
            "s.lineage_id,s.applied_epoch,s.ready,g.published_epoch,g.job_id AS generation_job "
            "FROM relevance_native_vector_slots o JOIN relevance_native_vector_slot_state s "
            "ON s.scope_digest=o.scope_digest AND s.slot=o.slot "
            "LEFT JOIN relevance_artifact_generations g ON g.job_id=s.current_job_id "
            "WHERE o.scope_digest=:1 AND o.slot=:2",
            (generation["scope_digest"], slot),
        )
        new_table = old is None
        if new_table:
            require_hnsw_resource_configuration(connection)
            facts = {
                **request_facts(
                    request,
                    self._revision,
                    history,
                    self._runtime.user,
                    scope_digest=generation["scope_digest"],
                    slot=slot,
                ),
                "scope_digest": generation["scope_digest"],
                "slot": slot,
            }
            journal = LayoutJournal(connection, transactions, request, facts)
            journal.enter("table")
            execute(
                connection,
                "INSERT INTO relevance_native_vector_slots VALUES (:1,:2,:3)",
                (generation["scope_digest"], slot, request.job_id),
            )
            execute(
                connection,
                "INSERT INTO relevance_native_vector_slot_state "
                "(scope_digest,slot,current_job_id,serving_revision,lineage_id,applied_epoch) VALUES "
                "(:1,:2,:3,1,:4,0)",
                (generation["scope_digest"], slot, request.job_id, request.job_id),
            )
            revision = 1
        else:
            # Repair an abandoned private delta before committing the new
            # binding. A crash cannot lose the prior Job's repair worklist.
            if old["generation_job"] is None:
                raise NativeVectorLayoutUnavailable("Reusable slot membership is unavailable.")
            original = self._origin_journal(connection, transactions, request, old)
            # Verify canonical preparation receipts before private delta repair.
            for step in ("table", "grant", "index", "retire"):
                retained = original.read(step)
                if (
                    step == "index"
                    and retained is not None
                    and retained["completion_event_id"] is None
                    and inspect_index(connection, original.request)
                ):
                    # An explicitly retired binding may retain a lost DDL
                    # acknowledgement. Reconcile its exact positive catalog
                    # before reuse, without repeating DDL or resolving model effects.
                    original.settle(step)
                    continue
                if (retained is None and step in ("table", "grant")) or (
                    retained is not None and retained["completion_event_id"] is None
                ):
                    raise NativeVectorLayoutUnavailable(
                        "Reusable native preparation is unfinished."
                    )
            if not inspect_layout(
                connection, original.request, allow_index=original.read("index") is not None
            ):
                raise NativeVectorLayoutUnavailable("Reusable native slot is missing.")
            if not inspect_grants(connection, original.request, self._runtime.user):
                raise NativeVectorLayoutUnavailable("Reusable native slot grants differ.")
            self._catch_up(
                connection,
                transactions,
                parent,
                old,
                state=old,
                previous_job_id=old["current_job_id"] if old["published_epoch"] is None else None,
            )
            revision = old["serving_revision"] + 1
            execute(
                connection,
                "UPDATE relevance_native_vector_slot_state SET "
                "current_job_id=:1,serving_revision=:2,ready=0 WHERE scope_digest=:3 AND slot=:4",
                (request.job_id, revision, generation["scope_digest"], slot),
            )
        execute(
            connection,
            "INSERT INTO relevance_native_vector_bindings VALUES (:1,:2,:3,:4)",
            (request.job_id, generation["scope_digest"], slot, revision),
        )
        selected = binding(connection, request.job_id)
        if not new_table:
            journal = self._origin_journal(connection, transactions, request, selected)
        return (selected, journal, new_table)

    def _origin_journal(self, connection, transactions, request, selected):
        row = read_row(
            connection,
            "SELECT intent_event_id FROM relevance_native_vector_steps WHERE job_id=:1 AND step='table'",
            (selected["origin_job_id"],),
        )
        event = (
            None
            if row is None
            else OracleEventStore(connection, transactions).get_event(row["intent_event_id"])
        )
        if event is None:
            raise NativeVectorLayoutUnavailable("Native origin intent is unavailable.")
        facts = {
            key: value
            for key, value in event.payload.items()
            if key not in {"request_digest", "step"}
        }
        if (
            facts.get("scope_digest") != selected["scope_digest"]
            or facts.get("slot") != selected["slot"]
            or facts.get("vector_space") != request.vector_space.payload
            or (facts.get("index_recipe") != INDEX_RECIPE)
            or (facts.get("runtime_user") != self._runtime.user)
        ):
            raise NativeVectorLayoutUnavailable(
                "Native origin differs from its exact serving scope."
            )
        origin = NativeVectorLayoutRequest(
            selected["origin_job_id"],
            facts["authorization_digest"],
            request.acquisition_generation,
            request.vector_space,
        )
        return LayoutJournal(connection, transactions, origin, facts)

    def _require_empty_base(self, connection, transactions, parent, target, base, selected):
        # The admitted writer excludes canonical changes through commit. This
        # proves private initialization only; SEED still validates its own base.
        base_id = parent.base_generation.job_id
        base_parent = OracleRelevanceHostProjectionCoordinationStore(
            connection, transactions=transactions
        ).get(base_id)
        publication = publication_from_row(
            read_row(
                connection,
                "SELECT * FROM relevance_projection_generations WHERE job_id=:job",
                {"job": base_id},
            )
        )
        try:
            require_published_base(
                base=parent.base_generation, base_parent=base_parent, base_publication=publication
            )
        except ProjectionGenerationError as exc:
            raise NativeVectorLayoutUnavailable("Native inherited base is unavailable.") from exc
        if (
            base_parent.ranking_descriptor.index_kind_id in {INDEX_KIND, IVF_INDEX_KIND}
            or base is None
            or target is None
            or base["retired"]
            or base["published_epoch"] != base["epoch"]
            or base["epoch"] != parent.base_generation.generation
            or base["member_count"] != 0
            or base["scope_digest"] != selected["scope_digest"]
            or target["scope_digest"] != base["scope_digest"]
            or target["lineage_id"] != base["lineage_id"]
            or target["base_job_id"] != base_id
            or target["epoch"] != parent.authorization.target_generation.generation
            or target["epoch"] <= base["epoch"]
        ):
            raise NativeVectorLayoutUnavailable("Native inherited base is unavailable.")
        retained = read_row(
            connection,
            "SELECT 1 AS present FROM dual WHERE "
            "EXISTS (SELECT 1 FROM relevance_vector_members WHERE job_id=:job) OR "
            "EXISTS (SELECT 1 FROM relevance_native_vector_layouts WHERE job_id=:job) OR "
            "EXISTS (SELECT 1 FROM relevance_native_vector_steps WHERE job_id=:job) OR "
            "EXISTS (SELECT 1 FROM relevance_native_vector_bindings WHERE job_id=:job) OR "
            "EXISTS (SELECT 1 FROM relevance_native_vector_slots WHERE origin_job_id=:job) OR "
            "EXISTS (SELECT 1 FROM relevance_native_vector_slot_state WHERE current_job_id=:job) OR "
            "EXISTS (SELECT 1 FROM relevance_native_binding_retirements WHERE job_id=:job) OR "
            "EXISTS (SELECT 1 FROM relevance_projection_retirements WHERE job_id=:job)",
            {"job": base_id},
        )
        if retained is not None:
            raise NativeVectorLayoutUnavailable("Native inherited base is unavailable.")

    def _catch_up(
        self, connection, transactions, parent, selected, *, state=None, previous_job_id=None
    ):
        target = OracleVectorArtifacts(connection).generation(parent.job_id, lock=True)
        state = binding(connection, parent.job_id) if state is None else state
        table = layout_name(selected["origin_job_id"])
        base_epoch = 0
        if parent.base_generation is not None:
            base = OracleVectorArtifacts(connection).generation(parent.base_generation.job_id)
            active = binding(connection, parent.base_generation.job_id)
            if active is None:
                self._require_empty_base(connection, transactions, parent, target, base, selected)
            if (
                base is None
                or base["published_epoch"] is None
                or (
                    active is not None
                    and (
                        not active["ready"]
                        or active["current_job_id"] != parent.base_generation.job_id
                        or active["current_revision"] != active["serving_revision"]
                        or active["scope_digest"] != selected["scope_digest"]
                        or active["slot"] == selected["slot"]
                    )
                )
            ):
                raise NativeVectorLayoutUnavailable("Native inherited base is unavailable.")
            base_epoch = base["published_epoch"]
            source = None if active is None else layout_name(active["origin_job_id"])
            if state["lineage_id"] != target["lineage_id"]:
                execute(connection, f'DELETE FROM "{table}"')
                if source is not None:
                    execute(connection, f'INSERT INTO "{table}" SELECT * FROM "{source}"')
            elif state["applied_epoch"] <= base_epoch and (
                state["applied_epoch"] < base_epoch or previous_job_id is not None
            ):
                keys = (
                    "SELECT d.source_id FROM relevance_vector_changes d "
                    "JOIN relevance_artifact_generations g ON g.job_id=d.job_id "
                    "WHERE g.lineage_id=:lineage AND g.epoch>:after_epoch AND g.epoch<=:base_epoch "
                    "AND g.published_epoch IS NOT NULL"
                )
                args = {
                    "lineage": target["lineage_id"],
                    "after_epoch": state["applied_epoch"],
                    "base_epoch": base_epoch,
                }
                if previous_job_id is not None:
                    keys += " UNION SELECT source_id FROM relevance_vector_changes WHERE job_id=:previous_job"
                    args["previous_job"] = previous_job_id
                if source is None:
                    execute(connection, f'DELETE FROM "{table}"')
                else:
                    execute(connection, f'DELETE FROM "{table}" WHERE message_id IN ({keys})', args)
                    execute(
                        connection,
                        f'INSERT INTO "{table}" SELECT * FROM "{source}" WHERE message_id IN ({keys})',
                        args,
                    )
            elif state["applied_epoch"] != base_epoch:
                raise NativeVectorLayoutUnavailable("Native inherited frontier moved backwards.")
        elif state["lineage_id"] != target["lineage_id"]:
            execute(connection, f'DELETE FROM "{table}"')
        execute(
            connection,
            "UPDATE relevance_native_vector_slot_state SET lineage_id=:1,applied_epoch=:2 WHERE "
            "scope_digest=:3 AND slot=:4",
            (target["lineage_id"], base_epoch, selected["scope_digest"], selected["slot"]),
        )

    @contextmanager
    def _custody(self, request, *, building_index=False):
        from branespace.data_layer.transactions.connections import fence_local_storage_mutation

        with fence_local_storage_mutation(self._revision.identity, scoped_vector_layout=True):
            if type(request) is not NativeVectorLayoutRequest:
                raise NativeVectorLayoutUnavailable("Native vector preparation request is invalid.")
            with (
                open_connection(self._runtime) as runtime,
                OracleUnitOfWork(runtime, readonly=True).read_snapshot(),
            ):
                require_runtime_privileges(runtime, self._runtime)
            namespace = self._operator.namespace
            with (
                open_connection(self._operator) as connection,
                session_lock(connection, namespace, "initialization", shared=True) as maintenance,
            ):
                if not admitted_index_version(connection.version):
                    raise NativeVectorLayoutUnavailable("Native vector profile is unavailable.")
                transactions = OracleUnitOfWork(connection, local_changes=self._local_changes)
                coordination = OracleRelevanceHostProjectionCoordinationStore(
                    connection, transactions=transactions
                )
                locks = [maintenance]

                def require_current():
                    for lock in locks:
                        lock.require_held()
                    _require_personal_namespace(connection)
                    history = require_session_admission(
                        connection,
                        expected_store_id=self._revision.identity.store_id,
                        expected_revision=self._revision,
                        expected_history=self._history,
                        transactions=transactions,
                    )
                    parent = coordination.get(request.job_id)
                    require_job(request, parent, allow_finalize=building_index)
                    job = read_row(connection, "SELECT state FROM jobs WHERE id=:1", (request.job_id,))
                    if job is None or job["state"] not in ("queued", "running"):
                        raise NativeVectorLayoutUnavailable("Native preparation Job has ended.")
                    return parent, history

                with transactions.transaction():
                    parent, _ = require_current()
                    scope = OracleVectorArtifacts(connection).coordinates(parent)[0]
                with session_lock(connection, namespace, "vector-allocation:" + scope) as allocation:
                    locks.append(allocation)
                    with transactions.transaction():
                        parent, _ = require_current()
                        slot = self._choose(connection, parent)
                    with session_lock(
                        connection, namespace, "vector-slot:" + scope + ":" + str(slot)
                    ) as custody:
                        locks.append(custody)
                        with transactions.transaction():
                            parent, history = require_current()
                            if building_index and binding(connection, request.job_id) is None:
                                raise NativeVectorLayoutUnavailable(
                                    "Native vector layout is not prepared."
                                )
                            selected, journal, new_table = self._assign(
                                connection, transactions, request, parent, history, slot
                            )
                        yield SimpleNamespace(
                            connection=connection,
                            transactions=transactions,
                            journal=journal,
                            selected=selected,
                            new_table=new_table,
                            target=request,
                            require_current=require_current,
                        )

    @contextmanager
    def _retirement_custody(self, request):
        from branespace.data_layer.transactions.connections import fence_local_storage_mutation

        with fence_local_storage_mutation(self._revision.identity, scoped_vector_layout=True):
            if type(request) is not ProjectionRetirementRecord:
                raise NativeVectorLayoutUnavailable("Native binding retirement request is invalid.")
            namespace = self._operator.namespace
            with (
                open_connection(self._operator) as connection,
                session_lock(connection, namespace, "initialization", shared=True) as maintenance,
            ):
                transactions = OracleUnitOfWork(connection, local_changes=self._local_changes)
                with transactions.transaction():
                    _require_personal_namespace(connection)
                    require_session_admission(
                        connection,
                        expected_store_id=self._revision.identity.store_id,
                        expected_revision=self._revision,
                        expected_history=self._history,
                        transactions=transactions,
                    )
                    selected = binding(connection, request.job_id)
                if selected is None:
                    yield None
                    return
                purpose = "vector-slot:" + selected["scope_digest"] + ":" + str(selected["slot"])
                with session_lock(connection, namespace, purpose) as custody:
                    maintenance.require_held()
                    custody.require_held()
                    if binding(connection, request.job_id) != selected:
                        raise NativeVectorLayoutUnavailable("Native binding changed before cleanup.")
                    yield connection, transactions, selected

    def _retirement_facts(self, connection, transactions, request, selected):
        history = require_session_admission(
            connection,
            expected_store_id=self._revision.identity.store_id,
            expected_revision=self._revision,
            expected_history=self._history,
            transactions=transactions,
        )
        _require_personal_namespace(connection)
        retirement = LayoutJournal(
            connection, transactions, SimpleNamespace(job_id=request.job_id), {}
        ).retirement_facts()
        if retirement["retirement_request_digest"] != request.request_digest:
            raise NativeVectorLayoutUnavailable("Native binding retirement authority differs.")
        return dict(
            job_id=request.job_id,
            retirement_request_digest=request.request_digest,
            abandonment_event_id=retirement["abandonment_event_id"],
            scope_digest=selected["scope_digest"],
            slot=selected["slot"],
            serving_revision=selected["serving_revision"],
            origin_job_id=selected["origin_job_id"],
            history=history.to_payload(),
        )

    def _retirement(self, connection, transactions, request, facts):
        row = read_row(
            connection,
            "SELECT request_digest,completion_event_id FROM relevance_native_binding_retirements WHERE job_id=:1",
            (request.job_id,),
        )
        if row is None:
            return None
        event = OracleEventStore(connection, transactions).get_event(row["completion_event_id"])
        if (
            row["request_digest"] != request.request_digest
            or event is None
            or event.event_type != "kernel.storage.native_vector_binding.retired.v1"
            or (event.source != "kernel.storage.native_vector_layout")
            or (event.actor_id != "local.node.operator")
            or (event.payload != facts)
        ):
            raise NativeVectorLayoutUnavailable("Native binding retirement receipt differs.")
        return NativeVectorRetirementReceipt(request.job_id, request.request_digest, event.id)

    def retire_message_binding(self, request, *, reconcile_only=False):
        if type(reconcile_only) is not bool:
            raise NativeVectorLayoutUnavailable("Native reconciliation mode is invalid.")
        with self._retirement_custody(request) as owner:
            if owner is None:
                return None
            connection, transactions, selected = owner
            with transactions.transaction():
                facts = self._retirement_facts(connection, transactions, request, selected)
                retained = self._retirement(connection, transactions, request, facts)
                if retained is not None:
                    return retained
                if reconcile_only:
                    raise NativeVectorLayoutUnavailable("Native binding cleanup has not settled.")
                current = binding(connection, request.job_id)
                if (
                    current["current_job_id"] == request.job_id
                    and current["current_revision"] == selected["serving_revision"]
                ):
                    execute(
                        connection,
                        f'DELETE FROM "{layout_name(selected["origin_job_id"])}" WHERE message_id IN '
                        "(SELECT source_id FROM relevance_vector_changes WHERE job_id=:1)",
                        (request.job_id,),
                    )
                    execute(
                        connection,
                        "UPDATE relevance_native_vector_slot_state SET ready=0 "
                        "WHERE scope_digest=:1 AND slot=:2",
                        (selected["scope_digest"], selected["slot"]),
                    )
                event = OracleEventStore(connection, transactions).append(
                    event_type="kernel.storage.native_vector_binding.retired.v1",
                    source="kernel.storage.native_vector_layout",
                    actor_id="local.node.operator",
                    payload=facts,
                )
                execute(
                    connection,
                    "INSERT INTO relevance_native_binding_retirements VALUES (:1,:2,:3)",
                    (request.job_id, request.request_digest, event.id),
                )
                return NativeVectorRetirementReceipt(
                    request.job_id, request.request_digest, event.id
                )

    def inspect_message_retirement(self, request):
        with self._retirement_custody(request) as owner:
            if owner is None:
                return None
            connection, transactions, selected = owner
            with transactions.transaction():
                facts = self._retirement_facts(connection, transactions, request, selected)
                receipt = self._retirement(connection, transactions, request, facts)
                current = binding(connection, request.job_id)
                present = (
                    receipt is None
                    and current["current_job_id"] == request.job_id
                    and (current["current_revision"] == selected["serving_revision"])
                )
                event = None if receipt is None else receipt.completion_event_id
                return NativeVectorRetirementInspection(
                    request.job_id, request.request_digest, present, event, event
                )

    def list_pending_message_retirements(self, *, after_job_id="", limit=100):
        if type(after_job_id) is not str or type(limit) is not int or not 1 <= limit <= 100:
            raise NativeVectorLayoutUnavailable("Native cleanup page is invalid.")
        with open_connection(self._operator) as connection:
            transactions = OracleUnitOfWork(connection, readonly=True)
            with transactions.read_snapshot():
                _require_personal_namespace(connection)
                require_session_admission(
                    connection,
                    expected_store_id=self._revision.identity.store_id,
                    expected_revision=self._revision,
                    expected_history=self._history,
                    transactions=transactions,
                )
                retained = read_rows(
                    connection,
                    "SELECT r.job_id,r.request_digest FROM relevance_projection_retirements r "
                    "JOIN relevance_native_vector_bindings b ON b.job_id=r.job_id "
                    "JOIN relevance_host_projection_abandonments a ON a.job_id=r.job_id "
                    "LEFT JOIN relevance_native_binding_retirements n ON n.job_id=r.job_id "
                    "WHERE r.job_id>:1 AND n.job_id IS NULL ORDER BY r.job_id FETCH FIRST :2 ROWS ONLY",
                    (after_job_id or " ", limit),
                )
                return tuple(
                    ProjectionRetirementRecord(item["job_id"], item["request_digest"])
                    for item in retained
                )


def _step(
    connection,
    transactions,
    journal,
    step,
    require_current,
    inspect,
    statement,
    *,
    entered_here=False,
):
    with transactions.transaction():
        require_current()
        retained = journal.read(step)
        try:
            present = inspect()
        except Exception as error:
            if retained is not None and retained["completion_event_id"] is None:
                raise NativeVectorLayoutOutcomeUnknown(
                    "Native vector DDL intent could not be reconciled with its catalog."
                ) from error
            raise
        if retained is None:
            if present:
                raise NativeVectorLayoutUnavailable("Native vector object has no retained intent.")
            if step == "index":
                require_hnsw_resource_configuration(connection)
            journal.enter(step)
            entered_here = True
        elif retained["completion_event_id"] is not None:
            if not present:
                raise NativeVectorLayoutUnavailable("Prepared native vector object is missing.")
            return retained["completion_event_id"]
        elif not present and (not entered_here):
            raise NativeVectorLayoutOutcomeUnknown(
                "Native vector DDL outcome is unresolved; absence does not authorize replay."
            )
    try:
        if entered_here:
            if connection.transaction_in_progress:
                raise NativeVectorLayoutUnavailable(
                    "Native vector DDL cannot commit a content writer."
                )
            execute_ddl(connection, statement)
        with transactions.transaction():
            require_current()
            if not inspect():
                raise NativeVectorLayoutUnavailable("Native vector DDL has not been confirmed.")
            return journal.settle(step)
    except Exception as error:
        # Intent is durable before dispatch. Only the exact catalog and a
        # committed completion receipt can settle it, never a driver's error.
        raise NativeVectorLayoutOutcomeUnknown(
            "Native vector DDL outcome requires exact catalog reconciliation."
        ) from error


def execute_ddl(connection, statement):
    """One autocommit statement. A lost acknowledgement is reconciled, never retried."""
    execute(connection, statement)
