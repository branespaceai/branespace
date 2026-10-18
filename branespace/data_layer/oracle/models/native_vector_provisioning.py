"""Bounded online Oracle DDL under separate operator and exact-object custody."""

from contextlib import contextmanager
from types import SimpleNamespace

from branespace.data_layer.oracle.database.connection import OracleDestination, open_connection
from branespace.data_layer.oracle.database.locks import session_lock
from branespace.data_layer.oracle.database.statements import execute, row, rows
from branespace.data_layer.oracle.models.native_vector_catalog import inspect_grants, inspect_layout
from branespace.data_layer.oracle.models.native_vector_indexes import (
    create_index_sql,
    inspect_index,
)
from branespace.data_layer.oracle.models.native_vector_journal import LayoutJournal
from branespace.data_layer.oracle.models.native_vector_layout import (
    admitted_index_version,
    create_layout_sql,
    layout_name,
    request_facts,
    require_job,
)
from branespace.data_layer.oracle.relevance.projections import (
    OracleRelevanceHostProjectionCoordinationStore,
)
from branespace.data_layer.oracle.runtime.personal import _require_personal_namespace
from branespace.data_layer.oracle.runtime.privileges import require_runtime_privileges
from branespace.data_layer.oracle.runtime.provider_selection import require_session_admission
from branespace.data_layer.oracle.transactions.unit_of_work import OracleUnitOfWork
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
        type(operator) is not OracleDestination
        or type(runtime) is not OracleDestination
        or type(revision) is not CoreStorageRevision
        or operator.user != operator.namespace
        or runtime.user == operator.user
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
                create_layout_sql(request),
            )
            completion = _step(
                connection,
                transactions,
                journal,
                "grant",
                require_current,
                lambda: inspect_grants(connection, request, self._runtime.user),
                f'GRANT SELECT, INSERT, DELETE ON "{layout_name(request.job_id)}" '
                f'TO "{self._runtime.user}"',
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
            connection.call_timeout = 60_000
            completion = _step(
                connection,
                transactions,
                journal,
                "index",
                require_current,
                lambda: inspect_index(connection, request),
                create_index_sql(request),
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
                    row(
                        connection,
                        "SELECT 1 FROM user_dependencies WHERE referenced_owner=USER "
                        "AND referenced_name=:name AND referenced_type='TABLE' FETCH FIRST 1 ROW ONLY",
                        {"name": layout_name(layout.job_id)},
                    )
                    is not None
                ):
                    raise NativeVectorLayoutUnavailable(
                        "Native retirement has external dependents."
                    )
                journal.enter("retire")
            # Exact-object custody excludes native readers; logical retirement
            # fences writes. No CASCADE removes an unrelated relation.
            if connection.transaction_in_progress:
                raise NativeVectorLayoutUnavailable(
                    "Native vector DDL cannot commit a content writer."
                )
            connection.call_timeout = 30_000
            execute(connection, f'DROP TABLE "{layout_name(layout.job_id)}" PURGE')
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
                retained = rows(
                    connection,
                    "SELECT r.job_id,r.request_digest FROM relevance_projection_retirements r "
                    "JOIN relevance_native_vector_layouts n ON n.job_id=r.job_id "
                    "JOIN relevance_host_projection_abandonments a ON a.job_id=r.job_id "
                    "LEFT JOIN relevance_native_vector_steps s ON s.job_id=r.job_id AND s.step='retire' "
                    "WHERE r.job_id>:after_job_id AND s.completion_event_id IS NULL "
                    "ORDER BY r.job_id FETCH FIRST :limit ROWS ONLY",
                    {"after_job_id": after_job_id or " ", "limit": limit},
                )
                return tuple(
                    ProjectionRetirementRecord(item["job_id"], item["request_digest"])
                    for item in retained
                )

    @contextmanager
    def _retirement_custody(self, request):
        if type(request) is not ProjectionRetirementRecord:
            raise NativeVectorLayoutUnavailable("Native retirement request is invalid.")
        with (
            open_connection(self._runtime) as runtime,
            OracleUnitOfWork(runtime, readonly=True).read_snapshot(),
        ):
            require_runtime_privileges(runtime, self._runtime)
        with (
            open_connection(self._operator) as connection,
            session_lock(
                connection, self._operator.namespace, "initialization", shared=True
            ) as maintenance,
            session_lock(connection, self._operator.namespace, "vector:" + request.job_id) as owner,
        ):
            if not admitted_index_version(connection.version):
                raise NativeVectorLayoutUnavailable(
                    "Native vector retirement requires its admitted Oracle profile."
                )
            transactions = OracleUnitOfWork(connection)
            coordination = OracleRelevanceHostProjectionCoordinationStore(
                connection, transactions=transactions
            )
            journal = LayoutJournal(
                connection, transactions, SimpleNamespace(job_id=request.job_id), {}
            )

            def require_current():
                maintenance.require_held()
                owner.require_held()
                _require_personal_namespace(connection)
                history = require_session_admission(
                    connection,
                    expected_store_id=self._revision.identity.store_id,
                    expected_revision=self._revision,
                    expected_history=self._history,
                    transactions=transactions,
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
                retained = row(
                    connection,
                    "SELECT intent_event_id FROM relevance_native_vector_steps WHERE job_id=:id AND step='table'",
                    {"id": request.job_id},
                )
                if retained is None:
                    if (
                        row(
                            connection,
                            "SELECT 1 FROM user_objects WHERE object_name=:name",
                            {"name": layout_name(request.job_id)},
                        )
                        is not None
                        or row(
                            connection,
                            "SELECT 1 FROM relevance_native_vector_layouts WHERE job_id=:id",
                            {"id": request.job_id},
                        )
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
        with open_connection(self._runtime) as runtime_connection:
            transactions = OracleUnitOfWork(runtime_connection, readonly=True)
            with transactions.read_snapshot():
                require_runtime_privileges(runtime_connection, self._runtime)
        with (
            open_connection(self._operator) as connection,
            session_lock(connection, namespace, "initialization", shared=True) as maintenance,
            session_lock(connection, namespace, "vector:" + request.job_id) as owner,
        ):
            if not admitted_index_version(connection.version):
                raise NativeVectorLayoutUnavailable(
                    "Native vector preparation requires its admitted Oracle 23.26.3+ profile."
                )
            transactions = OracleUnitOfWork(connection)
            coordination = OracleRelevanceHostProjectionCoordinationStore(
                connection, transactions=transactions
            )

            def require_current():
                maintenance.require_held()
                owner.require_held()
                _require_personal_namespace(connection)
                history = require_session_admission(
                    connection,
                    expected_store_id=self._revision.identity.store_id,
                    expected_revision=self._revision,
                    expected_history=self._history,
                    transactions=transactions,
                )
                require_job(
                    request, coordination.get(request.job_id), allow_finalize=building_index
                )
                job = row(connection, "SELECT state FROM jobs WHERE id=:id", {"id": request.job_id})
                if job is None or job["state"] not in ("queued", "running"):
                    raise NativeVectorLayoutUnavailable("Native vector preparation Job has ended.")
                return history

            with transactions.transaction():
                history = require_current()
                if (
                    row(
                        connection,
                        "SELECT 1 FROM relevance_message_vectors WHERE job_id=:id FETCH FIRST 1 ROW ONLY",
                        {"id": request.job_id},
                    )
                    is not None
                ):
                    # Initial preparation precedes publication. Reinspection of a
                    # completed layout after publication is permitted below.
                    ready = row(
                        connection,
                        "SELECT completion_event_id FROM relevance_native_vector_steps "
                        "WHERE job_id=:id AND step='grant' AND completion_event_id IS NOT NULL",
                        {"id": request.job_id},
                    )
                    if ready is None:
                        raise NativeVectorLayoutUnavailable(
                            "Native vector generation already has data."
                        )
                journal = LayoutJournal(
                    connection,
                    transactions,
                    request,
                    request_facts(request, self._revision, history, self._runtime.user),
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
        if connection.transaction_in_progress:
            raise NativeVectorLayoutUnavailable("Native vector DDL cannot commit a content writer.")
        execute(connection, statement)
    with transactions.transaction():
        require_current()
        if not inspect():
            raise NativeVectorLayoutUnavailable("Native vector DDL has not been confirmed.")
        return journal.settle(step)
