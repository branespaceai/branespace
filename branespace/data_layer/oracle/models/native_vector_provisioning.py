"""Bounded online Oracle DDL under separate operator and exact-object custody."""

from branespace.data_layer.oracle.database.connection import OracleDestination, open_connection
from branespace.data_layer.oracle.database.locks import session_lock
from branespace.data_layer.oracle.database.statements import execute, row
from branespace.data_layer.oracle.models.native_vector_catalog import inspect_grants, inspect_layout
from branespace.data_layer.oracle.models.native_vector_journal import LayoutJournal
from branespace.data_layer.oracle.models.native_vector_layout import (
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
from branespace.kernel.domain.substrate.storage import CoreStorageRevision
from branespace.kernel.ports.relevance.native_vector_layouts import (
    NativeVectorLayoutReceipt,
    NativeVectorLayoutRequest,
    NativeVectorLayoutUnavailable,
)


class OracleNativeVectorLayoutProvisioner:
    """Inert constructor; opening this port requires an explicit acquired Job.

    This first slice admits personal namespaces only. Managed namespace barrier
    integration is required before exposing the port to a managed host.
    """

    def __init__(self, operator, runtime, revision):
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
        self._operator, self._runtime, self._revision = operator, runtime, revision

    def prepare_message_layout(self, request):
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
            if connection.version.split(".", 1)[0] != "23":
                raise NativeVectorLayoutUnavailable(
                    "Native vector preparation requires its admitted Oracle 23ai/26ai profile."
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
                    transactions=transactions,
                )
                require_job(request, coordination.get(request.job_id))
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
            # These DDL statements run on this dedicated operator connection,
            # after intent commit and without holding the application writer.
            _step(
                connection,
                transactions,
                journal,
                "table",
                require_current,
                lambda: inspect_layout(connection, request),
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
