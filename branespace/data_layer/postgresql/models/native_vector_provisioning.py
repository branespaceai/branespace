"""Bounded online PostgreSQL DDL under separate operator and exact-object custody."""

from contextlib import contextmanager
from types import SimpleNamespace

from psycopg import sql
from psycopg.pq import TransactionStatus

from branespace.data_layer.postgresql.database.connection import (
    PostgreSQLDestination,
    open_connection,
)
from branespace.data_layer.postgresql.database.schema import _custody_lock, _initialization_lock
from branespace.data_layer.postgresql.models.native_vector_catalog import (
    extension_profile,
    inspect_grants,
    inspect_index,
    inspect_layout,
)
from branespace.data_layer.postgresql.models.native_vector_journal import LayoutJournal
from branespace.data_layer.postgresql.models.native_vector_layout import (
    create_index_sql,
    create_layout_sql,
    layout_name,
    object_lock_key,
    request_facts,
    require_job,
)
from branespace.data_layer.postgresql.relevance.projections import (
    PostgreSQLRelevanceHostProjectionCoordinationStore,
)
from branespace.data_layer.postgresql.runtime.personal import _require_personal_namespace
from branespace.data_layer.postgresql.runtime.privileges import require_runtime_privileges
from branespace.data_layer.postgresql.runtime.provider_selection import require_session_admission
from branespace.data_layer.postgresql.transactions.unit_of_work import (
    PostgreSQLUnitOfWork,
    postgresql_read_snapshot,
)
from branespace.kernel.domain.models.model_embedding import ModelEmbeddingVectorSpace
from branespace.kernel.domain.substrate.storage import CoreStorageRevision
from branespace.kernel.ports.relevance.native_vector_layouts import (
    NativeVectorIndexReceipt,
    NativeVectorLayoutReceipt,
    NativeVectorLayoutRequest,
    NativeVectorLayoutUnavailable,
    NativeVectorRetirementInspection,
    NativeVectorRetirementReceipt,
)
from branespace.kernel.ports.relevance.projection_generations import ProjectionRetirementRecord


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
    """Inert constructor; opening this port requires an explicit acquired Job.

    This first slice admits personal namespaces only. Managed namespace barrier
    integration is required before exposing the port to a managed host.
    """

    def __init__(self, operator, runtime, revision, *, expected_history=None):
        require_separate_targets(operator, runtime, revision)
        self._operator, self._runtime, self._revision = operator, runtime, revision
        self._history = expected_history

    def prepare_message_layout(self, request):
        with self._custody(request) as (connection, transactions, journal, require_current):
            # The operator connection owns no content writer during DDL.
            _step(
                connection,
                transactions,
                journal,
                "table",
                require_current,
                lambda: inspect_layout(
                    connection, request, allow_index=journal.read("index") is not None
                ),
                create_layout_sql(request, extension_profile(connection)["schema"]),
            )
            completion = _step(
                connection,
                transactions,
                journal,
                "grant",
                require_current,
                lambda: inspect_grants(connection, request, self._runtime.user),
                sql.SQL("GRANT SELECT, INSERT, DELETE ON {} TO {}").format(
                    sql.Identifier(layout_name(request.job_id)), sql.Identifier(self._runtime.user)
                ),
            )
            return NativeVectorLayoutReceipt(request.job_id, journal.digest, completion)

    def build_message_index(self, request):
        with self._custody(request, building_index=True) as (
            connection,
            transactions,
            journal,
            require_current,
        ):
            with transactions.transaction():
                require_current()
                for step in ("table", "grant"):
                    retained = journal.read(step)
                    if retained is None or retained["completion_event_id"] is None:
                        raise NativeVectorLayoutUnavailable(
                            "Native vector layout must be prepared before index construction."
                        )
                if not inspect_layout(
                    connection, request, allow_index=journal.read("index") is not None
                ):
                    raise NativeVectorLayoutUnavailable("Native vector layout is missing.")
                if not inspect_grants(connection, request, self._runtime.user):
                    raise NativeVectorLayoutUnavailable("Native vector layout grants are missing.")
            # A bounded operator call may outlive an HTTP request. Losing its
            # acknowledgement never triggers an automatic rebuild or drop.
            connection.execute("SET statement_timeout=60000")
            connection.execute("SET maintenance_work_mem='64MB'")
            connection.execute("SET max_parallel_maintenance_workers=0")
            completion = _step(
                connection,
                transactions,
                journal,
                "index",
                require_current,
                lambda: inspect_index(connection, request),
                create_index_sql(request, extension_profile(connection)["schema"]),
            )
            return NativeVectorIndexReceipt(request.job_id, journal.digest, completion)

    def retire_message_layout(self, request, *, reconcile_only=False):
        """Explicit cleanup; reconciliation cannot enter a new DDL step."""
        if type(reconcile_only) is not bool:
            raise NativeVectorLayoutUnavailable("Native reconciliation mode is invalid.")
        with self._retirement_custody(request) as custody:
            if custody is None:
                return None
            connection, transactions, journal, layout, require_current = custody
            with transactions.transaction():
                require_current()
                retained = journal.read("retire")
                present = inspect_layout(
                    connection, layout, allow_index=journal.read("index") is not None
                )
                if retained is not None:
                    if present:
                        raise NativeVectorLayoutUnavailable(
                            "Native retirement outcome is unresolved; DDL is not replayed."
                        )
                    completion = journal.settle("retire")
                    return NativeVectorRetirementReceipt(
                        request.job_id, request.request_digest, completion
                    )
                if not present:
                    raise NativeVectorLayoutUnavailable(
                        "Native object disappeared without retirement intent."
                    )
                if reconcile_only:
                    raise NativeVectorLayoutUnavailable("Native cleanup has not entered DDL.")
                granted = inspect_grants(connection, layout, self._runtime.user)
                indexed = inspect_index(connection, layout)
                if granted != (journal.read("grant") is not None) or indexed != (
                    journal.read("index") is not None
                ):
                    raise NativeVectorLayoutUnavailable(
                        "Native retirement catalog differs from its intent."
                    )
                if (
                    connection.execute(
                        "SELECT 1 FROM pg_depend d JOIN pg_class c ON c.oid=d.refobjid "
                        "JOIN pg_namespace n ON n.oid=c.relnamespace WHERE n.nspname=current_schema() "
                        "AND c.relname=%s AND d.classid='pg_rewrite'::regclass UNION ALL "
                        "SELECT 1 FROM pg_constraint WHERE confrelid=to_regclass(%s)",
                        (layout_name(layout.job_id), layout_name(layout.job_id)),
                    ).fetchone()
                    is not None
                ):
                    raise NativeVectorLayoutUnavailable(
                        "Native retirement has external dependents."
                    )
                journal.enter("retire")
            # Exact-object custody excludes native readers; logical retirement
            # fences writes. No CASCADE removes an unrelated relation.
            if connection.info.transaction_status != TransactionStatus.IDLE:
                raise NativeVectorLayoutUnavailable(
                    "Native vector DDL cannot commit a content writer."
                )
            connection.execute("SET lock_timeout=2000")
            connection.execute("SET statement_timeout=30000")
            execute_ddl(
                connection,
                sql.SQL("DROP TABLE {} RESTRICT").format(
                    sql.Identifier(layout_name(layout.job_id))
                ),
            )
            with transactions.transaction():
                require_current()
                if inspect_layout(connection, layout, allow_index=True):
                    raise NativeVectorLayoutUnavailable("Native retirement has not been confirmed.")
                completion = journal.settle("retire")
            return NativeVectorRetirementReceipt(request.job_id, request.request_digest, completion)

    def inspect_message_retirement(self, request):
        with self._retirement_custody(request) as custody:
            if custody is None:
                return None
            connection, transactions, journal, layout, require_current = custody
            with transactions.transaction():
                require_current()
                retained = journal.read("retire")
                present = inspect_layout(
                    connection, layout, allow_index=journal.read("index") is not None
                )
                if (retained is None and not present) or (
                    retained is not None and retained["completion_event_id"] is not None and present
                ):
                    raise NativeVectorLayoutUnavailable(
                        "Native cleanup catalog contradicts its intent."
                    )
                if present and (
                    inspect_grants(connection, layout, self._runtime.user)
                    != (journal.read("grant") is not None)
                    or inspect_index(connection, layout) != (journal.read("index") is not None)
                ):
                    raise NativeVectorLayoutUnavailable("Native cleanup catalog changed.")
                return NativeVectorRetirementInspection(
                    request.job_id,
                    request.request_digest,
                    present,
                    None if retained is None else retained["intent_event_id"],
                    None if retained is None else retained["completion_event_id"],
                )

    def list_pending_message_retirements(self, *, after_job_id="", limit=100):
        if type(after_job_id) is not str or type(limit) is not int or not 1 <= limit <= 100:
            raise NativeVectorLayoutUnavailable("Native cleanup page is invalid.")
        with open_connection(self._operator) as connection, postgresql_read_snapshot(connection):
            _require_personal_namespace(connection)
            require_session_admission(
                connection,
                expected_store_id=self._revision.identity.store_id,
                expected_revision=self._revision,
                expected_history=self._history,
            )
            retained = connection.execute(
                "SELECT r.job_id,r.request_digest FROM relevance_projection_retirements r "
                "JOIN relevance_native_vector_layouts n ON n.job_id=r.job_id "
                "JOIN relevance_host_projection_abandonments a ON a.job_id=r.job_id "
                "LEFT JOIN relevance_native_vector_steps s ON s.job_id=r.job_id AND s.step='retire' "
                "WHERE r.job_id>%s AND s.completion_event_id IS NULL ORDER BY r.job_id LIMIT %s",
                (after_job_id, limit),
            ).fetchall()
            return tuple(
                ProjectionRetirementRecord(item["job_id"], item["request_digest"])
                for item in retained
            )

    @contextmanager
    def _retirement_custody(self, request):
        if type(request) is not ProjectionRetirementRecord:
            raise NativeVectorLayoutUnavailable("Native retirement request is invalid.")
        with open_connection(self._runtime) as runtime, postgresql_read_snapshot(runtime):
            require_runtime_privileges(runtime, self._runtime)
        with (
            open_connection(self._operator) as connection,
            _initialization_lock(connection, self._operator.namespace, shared=True),
            _custody_lock(connection, object_lock_key(self._operator.namespace, request.job_id)),
        ):
            extension = extension_profile(connection)
            if not connection.execute(
                "SELECT nspowner=current_user::regrole::oid AS owned FROM pg_namespace WHERE nspname=%s",
                (self._operator.namespace,),
            ).fetchone()["owned"]:
                raise NativeVectorLayoutUnavailable(
                    "Native vector operator does not own the selected schema."
                )
            transactions = PostgreSQLUnitOfWork(connection)
            coordination = PostgreSQLRelevanceHostProjectionCoordinationStore(
                connection, transactions=transactions
            )
            journal = LayoutJournal(
                connection, transactions, SimpleNamespace(job_id=request.job_id), {}
            )

            def require_current():
                _require_personal_namespace(connection)
                history = require_session_admission(
                    connection,
                    expected_store_id=self._revision.identity.store_id,
                    expected_revision=self._revision,
                    expected_history=self._history,
                )
                if (
                    journal.retirement_facts()["retirement_request_digest"]
                    != request.request_digest
                ):
                    raise NativeVectorLayoutUnavailable(
                        "Native retirement request differs from canonical abandonment."
                    )
                return history

            with transactions.transaction():
                history = require_current()
                retained = connection.execute(
                    "SELECT intent_event_id FROM relevance_native_vector_steps WHERE job_id=%s AND step='table'",
                    (request.job_id,),
                ).fetchone()
                if retained is None:
                    if (
                        connection.execute(
                            "SELECT to_regclass(%s) AS object", (layout_name(request.job_id),)
                        ).fetchone()["object"]
                        is not None
                        or connection.execute(
                            "SELECT 1 FROM relevance_native_vector_layouts WHERE job_id=%s",
                            (request.job_id,),
                        ).fetchone()
                        is not None
                    ):
                        raise NativeVectorLayoutUnavailable(
                            "Native object has no retained preparation intent."
                        )
                    yield None
                    return
                event = journal.events.get_event(retained["intent_event_id"])
                if event is None:
                    raise NativeVectorLayoutUnavailable("Native preparation event is missing.")
                record = coordination.get(request.job_id)
                layout = NativeVectorLayoutRequest(
                    request.job_id,
                    record.authorization_digest,
                    record.acquisition_generation,
                    ModelEmbeddingVectorSpace.from_payload(event.payload["vector_space"]),
                )
                if layout.vector_space.digest != record.ranking_descriptor.vector_space_digest:
                    raise NativeVectorLayoutUnavailable(
                        "Native retirement space differs from its Job."
                    )
                facts = request_facts(layout, self._revision, history, self._runtime.user)
                facts.update(
                    extension_schema=extension["schema"], extension_version=extension["extversion"]
                )
                journal = LayoutJournal(connection, transactions, layout, facts)
                previous = None
                for step in ("table", "grant", "index"):
                    retained = journal.read(step)
                    if (step == "table" and retained is None) or (
                        retained is not None
                        and (
                            retained["completion_event_id"] is None
                            or (step != "table" and previous is None)
                        )
                    ):
                        raise NativeVectorLayoutUnavailable(
                            "Uncertain native preparation cannot be retired automatically."
                        )
                    previous = retained
            yield connection, transactions, journal, layout, require_current

    @contextmanager
    def _custody(self, request, *, building_index=False):
        if type(request) is not NativeVectorLayoutRequest:
            raise NativeVectorLayoutUnavailable("Native vector preparation request is invalid.")
        namespace = self._operator.namespace
        with (
            open_connection(self._runtime) as runtime_connection,
            postgresql_read_snapshot(runtime_connection),
        ):
            require_runtime_privileges(runtime_connection, self._runtime)
            extension_profile(runtime_connection)
        with (
            open_connection(self._operator) as connection,
            _initialization_lock(connection, namespace, shared=True),
            _custody_lock(connection, object_lock_key(namespace, request.job_id)),
        ):
            extension = extension_profile(connection)
            if not connection.execute(
                "SELECT nspowner=current_user::regrole::oid AS owned FROM pg_namespace WHERE nspname=%s",
                (namespace,),
            ).fetchone()["owned"]:
                raise NativeVectorLayoutUnavailable(
                    "Native vector operator does not own the selected schema."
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
                require_job(
                    request, coordination.get(request.job_id), allow_finalize=building_index
                )
                job = connection.execute(
                    "SELECT state FROM jobs WHERE id=%s", (request.job_id,)
                ).fetchone()
                if job is None or job["state"] not in ("queued", "running"):
                    raise NativeVectorLayoutUnavailable("Native vector preparation Job has ended.")
                return history

            with transactions.transaction():
                history = require_current()
                if (
                    connection.execute(
                        "SELECT 1 FROM relevance_message_vectors WHERE job_id=%s LIMIT 1",
                        (request.job_id,),
                    ).fetchone()
                    is not None
                ):
                    # Initial preparation precedes publication. Reinspection of a
                    # completed layout after publication is permitted below.
                    ready = connection.execute(
                        "SELECT completion_event_id FROM relevance_native_vector_steps "
                        "WHERE job_id=%s AND step='grant' AND completion_event_id IS NOT NULL",
                        (request.job_id,),
                    ).fetchone()
                    if ready is None:
                        raise NativeVectorLayoutUnavailable(
                            "Native vector generation already has data."
                        )
                journal = LayoutJournal(
                    connection,
                    transactions,
                    request,
                    {
                        **request_facts(request, self._revision, history, self._runtime.user),
                        "extension_schema": extension["schema"],
                        "extension_version": extension["extversion"],
                    },
                )
            yield connection, transactions, journal, require_current


def _step(connection, transactions, journal, step, require_current, inspect, statement):
    entered_here = False
    with transactions.transaction():
        require_current()
        retained = journal.read(step)
        present = inspect()
        if retained is None:
            if present:
                raise NativeVectorLayoutUnavailable("Native vector object has no retained intent.")
            journal.enter(step)
            entered_here = True
        elif retained["completion_event_id"] is not None:
            if not present:
                raise NativeVectorLayoutUnavailable("Prepared native vector object is missing.")
            return retained["completion_event_id"]
        elif not present:
            raise NativeVectorLayoutUnavailable(
                "Native vector DDL outcome is unresolved; absence does not authorize replay."
            )
    if entered_here:
        # Do not inspect absence and blindly repeat a previously entered step.
        # A driver timeout or lost acknowledgement keeps its durable intent.
        if connection.info.transaction_status != TransactionStatus.IDLE:
            raise NativeVectorLayoutUnavailable("Native vector DDL cannot commit a content writer.")
        execute_ddl(connection, statement)
    with transactions.transaction():
        require_current()
        if not inspect():
            raise NativeVectorLayoutUnavailable("Native vector DDL has not been confirmed.")
        return journal.settle(step)


def execute_ddl(connection, statement):
    """One autocommit statement. A lost acknowledgement is reconciled, never retried."""
    connection.execute(statement)
