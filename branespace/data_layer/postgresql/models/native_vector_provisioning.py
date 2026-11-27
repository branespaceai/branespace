"""Bounded online PostgreSQL DDL under separate operator and exact-object custody."""

from contextlib import contextmanager
from types import SimpleNamespace

from psycopg import sql
from psycopg.pq import TransactionStatus

from branespace.data_layer.common.relevance.vectors.artifact_operations import (
    require_published_base,
)
from branespace.data_layer.common.relevance.vectors.artifact_values import digest
from branespace.data_layer.common.relevance.vectors.generation_records import (
    record_from_row as publication_from_row,
)
from branespace.data_layer.postgresql.database.connection import (
    PostgreSQLDestination,
    open_connection,
)
from branespace.data_layer.postgresql.database.schema import _custody_lock, _initialization_lock
from branespace.data_layer.postgresql.models.artifacts import PostgreSQLVectorArtifacts
from branespace.data_layer.postgresql.models.native_vector_catalog import (
    extension_profile,
    inspect_grants,
    inspect_index,
    inspect_layout,
)
from branespace.data_layer.postgresql.models.native_vector_journal import LayoutJournal
from branespace.data_layer.postgresql.models.native_vector_layout import (
    INDEX_KIND,
    INDEX_RECIPE,
    create_index_sql,
    create_layout_sql,
    layout_name,
    object_lock_key,
    request_facts,
    require_job,
)
from branespace.data_layer.postgresql.models.native_vector_publication import binding
from branespace.data_layer.postgresql.relevance.projections import (
    PostgreSQLRelevanceHostProjectionCoordinationStore,
)
from branespace.data_layer.postgresql.runtime.personal import _require_personal_namespace
from branespace.data_layer.postgresql.runtime.privileges import require_runtime_privileges
from branespace.data_layer.postgresql.runtime.provider_selection import require_session_admission
from branespace.data_layer.postgresql.substrate.events import PostgreSQLEventStore
from branespace.data_layer.postgresql.transactions.unit_of_work import (
    PostgreSQLUnitOfWork,
    postgresql_read_snapshot,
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
        type(operator) is not PostgreSQLDestination
        or type(runtime) is not PostgreSQLDestination
        or type(revision) is not CoreStorageRevision
        or runtime.user == operator.user
        or any(
            getattr(operator, name) != getattr(runtime, name)
            for name in (
                "host",
                "port",
                "database",
                "namespace",
                "tls_ca_certificate",
                "local_tcp",
                "tls_root_certificate",
                "tls_root_sha256",
            )
        )
    ):
        raise NativeVectorLayoutUnavailable("Native vector preparation target is invalid.")


class PostgreSQLNativeVectorLayoutProvisioner:
    """Two exact physical origins per scope; all later generation work is DML."""

    def __init__(self, operator, runtime, revision, *, expected_history=None):
        require_separate_targets(operator, runtime, revision)
        self._operator, self._runtime, self._revision = operator, runtime, revision
        self._history = expected_history

    def prepare_message_layout(self, request):
        with self._custody(request) as owner:
            connection, transactions, journal = owner.connection, owner.transactions, owner.journal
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
                create_layout_sql(
                    origin,
                    journal.facts["extension_schema"],
                    scope_digest=owner.selected["scope_digest"],
                ),
                entered_here=owner.new_table,
            )
            completion = _step(
                connection,
                transactions,
                journal,
                "grant",
                owner.require_current,
                lambda: inspect_grants(connection, origin, self._runtime.user),
                sql.SQL("GRANT SELECT, INSERT, DELETE ON {} TO {}").format(
                    sql.Identifier(layout_name(origin.job_id)), sql.Identifier(self._runtime.user)
                ),
            )
            with transactions.transaction():
                parent, _ = owner.require_current()
                self._catch_up(connection, transactions, parent, owner.selected)
            return NativeVectorLayoutReceipt(
                request.job_id, self._receipt_digest(owner), completion
            )

    def build_message_index(self, request):
        with self._custody(request, building_index=True) as owner:
            connection, transactions, journal = owner.connection, owner.transactions, owner.journal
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
            connection.execute("SET statement_timeout=60000")
            connection.execute("SET maintenance_work_mem='64MB'")
            connection.execute("SET max_parallel_maintenance_workers=0")
            completion = _step(
                connection,
                transactions,
                journal,
                "index",
                owner.require_current,
                lambda: inspect_index(connection, origin),
                create_index_sql(origin, journal.facts["extension_schema"]),
            )
            with transactions.transaction():
                owner.require_current()
                selected = binding(connection, request.job_id)
                if selected != owner.selected:
                    raise NativeVectorLayoutUnavailable("Native serving binding changed.")
                connection.execute(
                    "UPDATE relevance_native_vector_slot_state SET ready=TRUE "
                    "WHERE scope_digest=%s AND slot=%s AND current_job_id=%s AND serving_revision=%s",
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
                existing["scope_digest"]
                != PostgreSQLVectorArtifacts(connection).coordinates(parent)[0]
                or existing["current_job_id"] != parent.job_id
                or existing["current_revision"] != existing["serving_revision"]
            ):
                raise NativeVectorLayoutUnavailable("Native serving binding is no longer owned.")
            return existing["slot"]
        rows = connection.execute(
            "SELECT o.slot,s.current_job_id,c.lifecycle_state,r.completion_event_id,"
            "c.inflight_operation_id,c.terminal_provider_outcome,c.terminal_provider_outcome_digest,"
            "(SELECT COUNT(*) FROM relevance_native_vector_steps d WHERE d.job_id=o.origin_job_id "
            "AND d.step IN ('table','grant') AND d.completion_event_id IS NOT NULL) AS prepared_steps,"
            "(SELECT COUNT(*) FROM relevance_native_vector_steps d WHERE d.job_id=o.origin_job_id "
            "AND d.completion_event_id IS NULL) AS unfinished_steps "
            "FROM relevance_native_vector_slots o "
            "JOIN relevance_native_vector_slot_state s USING(scope_digest,slot) "
            "JOIN relevance_host_projection_coordination c ON c.job_id=s.current_job_id "
            "LEFT JOIN relevance_native_binding_retirements r ON r.job_id=s.current_job_id "
            "WHERE o.scope_digest=%s ORDER BY o.slot",
            (PostgreSQLVectorArtifacts(connection).coordinates(parent)[0],),
        ).fetchall()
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
            ) or row["completion_event_id"] is not None:
                return row["slot"]
        raise NativeVectorLayoutUnavailable(
            "Both native serving slots retain current or unfinished work."
        )

    def _assign(self, connection, transactions, request, parent, history, extension, slot):
        artifacts = PostgreSQLVectorArtifacts(connection)
        generation = artifacts.ensure(parent)
        artifacts.retain_generation(request.job_id, request.vector_space)
        current = binding(connection, request.job_id)
        if current is not None:
            return (
                current,
                self._origin_journal(connection, transactions, request, current, extension),
                False,
            )
        old = connection.execute(
            "SELECT o.origin_job_id,s.*,g.job_id AS artifact_job_id,g.published_epoch "
            "FROM relevance_native_vector_slots o "
            "JOIN relevance_native_vector_slot_state s USING(scope_digest,slot) "
            "LEFT JOIN relevance_artifact_generations g ON g.job_id=s.current_job_id "
            "WHERE o.scope_digest=%s AND o.slot=%s",
            (generation["scope_digest"], slot),
        ).fetchone()
        if old is not None and old["artifact_job_id"] is None:
            raise NativeVectorLayoutUnavailable("Native prior membership custody is unavailable.")
        new_table = old is None
        if new_table:
            facts = {
                **request_facts(request, self._revision, history, self._runtime.user),
                "extension_schema": extension["schema"],
                "extension_version": extension["extversion"],
                "scope_digest": generation["scope_digest"],
                "slot": slot,
            }
            journal = LayoutJournal(connection, transactions, request, facts)
            # Origin, exact table intent, slot reservation and binding commit
            # together. Only this call may enter the ensuing DDL once.
            journal.enter("table")
            connection.execute(
                "INSERT INTO relevance_native_vector_slots VALUES (%s,%s,%s)",
                (generation["scope_digest"], slot, request.job_id),
            )
            connection.execute(
                "INSERT INTO relevance_native_vector_slot_state "
                "(scope_digest,slot,current_job_id,serving_revision,lineage_id,applied_epoch) "
                "VALUES (%s,%s,%s,1,%s,0)",
                (generation["scope_digest"], slot, request.job_id, request.job_id),
            )
            revision = 1
        else:
            previous = binding(connection, old["current_job_id"])
            journal = self._origin_journal(connection, transactions, request, previous, extension)
            # Verify canonical preparation receipts before private delta repair.
            for step in ("table", "grant", "index", "retire"):
                retained = journal.read(step)
                if (
                    step == "index"
                    and retained is not None
                    and retained["completion_event_id"] is None
                    and inspect_index(connection, journal.request)
                ):
                    # An explicitly retired binding may retain a lost DDL
                    # acknowledgement. Reconcile its exact positive catalog
                    # before reuse, without repeating DDL or resolving model effects.
                    journal.settle(step)
                    continue
                if (retained is None and step in ("table", "grant")) or (
                    retained is not None and retained["completion_event_id"] is None
                ):
                    raise NativeVectorLayoutUnavailable(
                        "Reusable native preparation is unfinished."
                    )
            if not inspect_layout(
                connection, journal.request, allow_index=journal.read("index") is not None
            ) or not inspect_grants(connection, journal.request, self._runtime.user):
                raise NativeVectorLayoutUnavailable("Native reusable slot custody differs.")
            # Reused slots need no DDL. Repair their bounded delta before the
            # new binding commits, so a crash cannot lose the previous owner.
            self._catch_up(
                connection,
                transactions,
                parent,
                previous,
                state=old,
                previous_job_id=old["current_job_id"] if old["published_epoch"] is None else None,
            )
            revision = old["serving_revision"] + 1
            connection.execute(
                "UPDATE relevance_native_vector_slot_state SET current_job_id=%s,serving_revision=%s,ready=FALSE "
                "WHERE scope_digest=%s AND slot=%s",
                (request.job_id, revision, generation["scope_digest"], slot),
            )
        connection.execute(
            "INSERT INTO relevance_native_vector_bindings VALUES (%s,%s,%s,%s)",
            (request.job_id, generation["scope_digest"], slot, revision),
        )
        selected = binding(connection, request.job_id)
        if not new_table:
            journal = self._origin_journal(connection, transactions, request, selected, extension)
        return selected, journal, new_table

    def _origin_journal(self, connection, transactions, request, selected, extension):
        row = connection.execute(
            "SELECT intent_event_id FROM relevance_native_vector_steps WHERE job_id=%s AND step='table'",
            (selected["origin_job_id"],),
        ).fetchone()
        event = (
            None
            if row is None
            else PostgreSQLEventStore(connection, transactions).get_event(row["intent_event_id"])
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
            or facts.get("extension_schema") != extension["schema"]
            or facts.get("extension_version") != extension["extversion"]
            or facts.get("index_recipe") != INDEX_RECIPE
            or facts.get("runtime_user") != self._runtime.user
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
        base_parent = PostgreSQLRelevanceHostProjectionCoordinationStore(
            connection, transactions=transactions
        ).get(base_id)
        with connection.execute(
            "SELECT * FROM relevance_projection_generations WHERE job_id=%s", (base_id,)
        ) as cursor:
            publication = publication_from_row(cursor.fetchone())
        try:
            require_published_base(
                base=parent.base_generation, base_parent=base_parent, base_publication=publication
            )
        except ProjectionGenerationError as exc:
            raise NativeVectorLayoutUnavailable("Native inherited base is unavailable.") from exc
        if (
            base_parent.ranking_descriptor.index_kind_id == INDEX_KIND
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
        with connection.execute(
            "SELECT 1 AS present WHERE "
            "EXISTS (SELECT 1 FROM relevance_vector_members WHERE job_id=%s) OR "
            "EXISTS (SELECT 1 FROM relevance_native_vector_layouts WHERE job_id=%s) OR "
            "EXISTS (SELECT 1 FROM relevance_native_vector_steps WHERE job_id=%s) OR "
            "EXISTS (SELECT 1 FROM relevance_native_vector_bindings WHERE job_id=%s) OR "
            "EXISTS (SELECT 1 FROM relevance_native_vector_slots WHERE origin_job_id=%s) OR "
            "EXISTS (SELECT 1 FROM relevance_native_vector_slot_state WHERE current_job_id=%s) OR "
            "EXISTS (SELECT 1 FROM relevance_native_binding_retirements WHERE job_id=%s) OR "
            "EXISTS (SELECT 1 FROM relevance_projection_retirements WHERE job_id=%s)",
            (base_id,) * 8,
        ) as cursor:
            if cursor.fetchone() is not None:
                raise NativeVectorLayoutUnavailable("Native inherited base is unavailable.")

    def _catch_up(
        self, connection, transactions, parent, selected, *, state=None, previous_job_id=None
    ):
        target = PostgreSQLVectorArtifacts(connection).generation(parent.job_id, lock=True)
        if state is None:
            state = binding(connection, parent.job_id)
        table = sql.Identifier(layout_name(selected["origin_job_id"]))
        base_epoch = 0
        if parent.base_generation is not None:
            base = PostgreSQLVectorArtifacts(connection).generation(parent.base_generation.job_id)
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
            source = (
                None if active is None else sql.Identifier(layout_name(active["origin_job_id"]))
            )
            if state["lineage_id"] != target["lineage_id"]:
                connection.execute(sql.SQL("DELETE FROM {}").format(table))
                if source is not None:
                    connection.execute(
                        sql.SQL("INSERT INTO {} SELECT * FROM {}").format(table, source)
                    )
            elif state["applied_epoch"] <= base_epoch and (
                state["applied_epoch"] < base_epoch or previous_job_id is not None
            ):
                keys = sql.SQL(
                    "SELECT d.source_id FROM relevance_vector_changes d "
                    "JOIN relevance_artifact_generations g ON g.job_id=d.job_id "
                    "WHERE g.lineage_id=%s AND g.epoch>%s AND g.epoch<=%s "
                    "AND g.published_epoch IS NOT NULL "
                    "UNION SELECT source_id FROM relevance_vector_changes WHERE job_id=%s"
                )
                args = (target["lineage_id"], state["applied_epoch"], base_epoch, previous_job_id)
                if source is None:
                    connection.execute(sql.SQL("DELETE FROM {}").format(table))
                else:
                    connection.execute(
                        sql.SQL("DELETE FROM {} WHERE message_id IN ({})").format(table, keys), args
                    )
                    connection.execute(
                        sql.SQL("INSERT INTO {} SELECT * FROM {} WHERE message_id IN ({})").format(
                            table, source, keys
                        ),
                        args,
                    )
            elif state["applied_epoch"] != base_epoch:
                raise NativeVectorLayoutUnavailable("Native inherited frontier moved backwards.")
        elif state["lineage_id"] != target["lineage_id"]:
            connection.execute(sql.SQL("DELETE FROM {}").format(table))
        connection.execute(
            "UPDATE relevance_native_vector_slot_state SET lineage_id=%s,applied_epoch=%s "
            "WHERE scope_digest=%s AND slot=%s",
            (target["lineage_id"], base_epoch, selected["scope_digest"], selected["slot"]),
        )

    @contextmanager
    def _custody(self, request, *, building_index=False):
        from branespace.data_layer.common.transactions.connections import (
            fence_local_storage_mutation,
        )

        with fence_local_storage_mutation(self._revision.identity, scoped_vector_layout=True):
            if type(request) is not NativeVectorLayoutRequest:
                raise NativeVectorLayoutUnavailable("Native vector preparation request is invalid.")
            with open_connection(self._runtime) as runtime, postgresql_read_snapshot(runtime):
                require_runtime_privileges(runtime, self._runtime)
                extension_profile(runtime)
            with (
                open_connection(self._operator) as connection,
                _initialization_lock(connection, self._operator.namespace, shared=True),
            ):
                extension = extension_profile(connection)
                if not connection.execute(
                    "SELECT nspowner=current_user::regrole::oid AS owned FROM pg_namespace WHERE nspname=%s",
                    (self._operator.namespace,),
                ).fetchone()["owned"]:
                    raise NativeVectorLayoutUnavailable(
                        "Native operator does not own the selected schema."
                    )
                transactions = PostgreSQLUnitOfWork(connection)
                coordination = PostgreSQLRelevanceHostProjectionCoordinationStore(
                    connection, transactions=transactions
                )

                def require_current():
                    _require_personal_namespace(connection)
                    history = require_session_admission(
                        connection,
                        expected_store_id=self._revision.identity.store_id,
                        expected_revision=self._revision,
                        expected_history=self._history,
                    )
                    parent = coordination.get(request.job_id)
                    require_job(request, parent, allow_finalize=building_index)
                    job = connection.execute(
                        "SELECT state FROM jobs WHERE id=%s", (request.job_id,)
                    ).fetchone()
                    if job is None or job["state"] not in ("queued", "running"):
                        raise NativeVectorLayoutUnavailable("Native preparation Job has ended.")
                    return parent, history

                with transactions.transaction():
                    parent, _ = require_current()
                    scope = PostgreSQLVectorArtifacts(connection).coordinates(parent)[0]
                with _custody_lock(
                    connection, object_lock_key(self._operator.namespace, scope + ":allocation")
                ):
                    with transactions.transaction():
                        parent, _ = require_current()
                        slot = self._choose(connection, parent)
                    with _custody_lock(
                        connection,
                        object_lock_key(self._operator.namespace, scope + ":" + str(slot)),
                    ):
                        with transactions.transaction():
                            parent, history = require_current()
                            if building_index and binding(connection, request.job_id) is None:
                                raise NativeVectorLayoutUnavailable(
                                    "Native vector layout is not prepared."
                                )
                            selected, journal, new_table = self._assign(
                                connection, transactions, request, parent, history, extension, slot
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
        from branespace.data_layer.common.transactions.connections import (
            fence_local_storage_mutation,
        )

        with fence_local_storage_mutation(self._revision.identity, scoped_vector_layout=True):
            if type(request) is not ProjectionRetirementRecord:
                raise NativeVectorLayoutUnavailable("Native binding retirement request is invalid.")
            with (
                open_connection(self._operator) as connection,
                _initialization_lock(connection, self._operator.namespace, shared=True),
            ):
                transactions = PostgreSQLUnitOfWork(connection)
                with transactions.transaction():
                    selected = binding(connection, request.job_id)
                if selected is None:
                    yield None
                    return
                key = object_lock_key(
                    self._operator.namespace, selected["scope_digest"] + ":" + str(selected["slot"])
                )
                with _custody_lock(connection, key):
                    yield connection, transactions, selected

    def _retirement_facts(self, connection, transactions, request, selected):
        history = require_session_admission(
            connection,
            expected_store_id=self._revision.identity.store_id,
            expected_revision=self._revision,
            expected_history=self._history,
        )
        coordination = PostgreSQLRelevanceHostProjectionCoordinationStore(
            connection, transactions=transactions
        )
        parent = coordination.get(request.job_id)
        retained = connection.execute(
            "SELECT request_digest FROM relevance_projection_retirements WHERE job_id=%s",
            (request.job_id,),
        ).fetchone()
        abandoned = None if parent is None else coordination.read_abandonment(parent)
        if (
            parent is None
            or parent.lifecycle_state.value != "outcome_unknown"
            or retained is None
            or retained["request_digest"] != request.request_digest
            or abandoned is None
            or abandoned.payload["request_digest"] != request.request_digest
        ):
            raise NativeVectorLayoutUnavailable(
                "Native binding retirement authority is unavailable."
            )
        return dict(
            job_id=request.job_id,
            retirement_request_digest=request.request_digest,
            abandonment_event_id=abandoned.id,
            scope_digest=selected["scope_digest"],
            slot=selected["slot"],
            serving_revision=selected["serving_revision"],
            origin_job_id=selected["origin_job_id"],
            history=history.to_payload(),
        )

    def _retirement(self, connection, transactions, request, facts):
        row = connection.execute(
            "SELECT request_digest,completion_event_id FROM relevance_native_binding_retirements WHERE job_id=%s",
            (request.job_id,),
        ).fetchone()
        if row is None:
            return None
        event = PostgreSQLEventStore(connection, transactions).get_event(row["completion_event_id"])
        if (
            row["request_digest"] != request.request_digest
            or event is None
            or event.event_type != "kernel.storage.native_vector_binding.retired.v1"
            or event.source != "kernel.storage.native_vector_layout"
            or event.actor_id != "local.node.operator"
            or event.payload != facts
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
                    connection.execute(
                        sql.SQL(
                            "DELETE FROM {} WHERE message_id IN (SELECT source_id "
                            "FROM relevance_vector_changes WHERE job_id=%s)"
                        ).format(sql.Identifier(layout_name(selected["origin_job_id"]))),
                        (request.job_id,),
                    )
                    connection.execute(
                        "UPDATE relevance_native_vector_slot_state SET ready=FALSE "
                        "WHERE scope_digest=%s AND slot=%s",
                        (selected["scope_digest"], selected["slot"]),
                    )
                event = PostgreSQLEventStore(connection, transactions).append(
                    event_type="kernel.storage.native_vector_binding.retired.v1",
                    source="kernel.storage.native_vector_layout",
                    actor_id="local.node.operator",
                    payload=facts,
                )
                connection.execute(
                    "INSERT INTO relevance_native_binding_retirements VALUES (%s,%s,%s)",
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
                    and current["current_revision"] == selected["serving_revision"]
                )
                event = None if receipt is None else receipt.completion_event_id
                return NativeVectorRetirementInspection(
                    request.job_id, request.request_digest, present, event, event
                )

    def list_pending_message_retirements(self, *, after_job_id="", limit=100):
        if type(after_job_id) is not str or type(limit) is not int or not 1 <= limit <= 100:
            raise NativeVectorLayoutUnavailable("Native cleanup page is invalid.")
        with open_connection(self._operator) as connection, postgresql_read_snapshot(connection):
            require_session_admission(
                connection,
                expected_store_id=self._revision.identity.store_id,
                expected_revision=self._revision,
                expected_history=self._history,
            )
            rows = connection.execute(
                "SELECT r.job_id,r.request_digest FROM relevance_projection_retirements r "
                "JOIN relevance_native_vector_bindings b ON b.job_id=r.job_id "
                "JOIN relevance_host_projection_abandonments a ON a.job_id=r.job_id "
                "LEFT JOIN relevance_native_binding_retirements n ON n.job_id=r.job_id "
                "WHERE r.job_id>%s AND n.job_id IS NULL ORDER BY r.job_id LIMIT %s",
                (after_job_id, limit),
            ).fetchall()
            return tuple(
                ProjectionRetirementRecord(row["job_id"], row["request_digest"]) for row in rows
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
            journal.enter(step)
            entered_here = True
        elif retained["completion_event_id"] is not None:
            if not present:
                raise NativeVectorLayoutUnavailable("Prepared native vector object is missing.")
            return retained["completion_event_id"]
        elif not present and not entered_here:
            raise NativeVectorLayoutOutcomeUnknown(
                "Native vector DDL outcome is unresolved; absence does not authorize replay."
            )
    try:
        if entered_here:
            if connection.info.transaction_status != TransactionStatus.IDLE:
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
    connection.execute(statement)
