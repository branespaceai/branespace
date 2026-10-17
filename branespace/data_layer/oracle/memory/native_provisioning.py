"""Prepare only an existing acquired Memory rebuild's native shadow table."""

from branespace.data_layer.oracle.database.connection import open_connection
from branespace.data_layer.oracle.database.locks import session_lock
from branespace.data_layer.oracle.database.statements import row
from branespace.data_layer.oracle.memory.native_journal import MemoryLayoutJournal
from branespace.data_layer.oracle.memory.native_layout import (
    create_layout_sql,
    inspect_layout,
    layout_facts,
    layout_name,
    require_target,
)
from branespace.data_layer.oracle.models.native_vector_catalog import inspect_table_grants
from branespace.data_layer.oracle.models.native_vector_layout import admitted_index_version
from branespace.data_layer.oracle.models.native_vector_provisioning import (
    _step,
    require_separate_targets,
)
from branespace.data_layer.oracle.runtime.personal import _require_personal_namespace
from branespace.data_layer.oracle.runtime.privileges import require_runtime_privileges
from branespace.data_layer.oracle.runtime.provider_selection import require_session_admission
from branespace.data_layer.oracle.substrate.memory_jobs import (
    OracleMemoryRevectorizeJobAuthorizationStore,
)
from branespace.data_layer.oracle.transactions.unit_of_work import OracleUnitOfWork
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.ports.memory.native_vector_layouts import (
    MemoryNativeVectorLayoutReceipt,
    MemoryNativeVectorLayoutRequest,
)


class OracleMemoryNativeVectorLayoutProvisioner:
    def __init__(self, operator, runtime, revision):
        require_separate_targets(operator, runtime, revision)
        self._operator, self._runtime, self._revision = operator, runtime, revision

    def prepare_rebuild_layout(self, request):
        if type(request) is not MemoryNativeVectorLayoutRequest:
            raise CoreStorageUnavailable("Memory native layout request is invalid.")
        request.__post_init__()
        with (
            open_connection(self._runtime) as runtime_connection,
            OracleUnitOfWork(runtime_connection, readonly=True).read_snapshot(),
        ):
            require_runtime_privileges(runtime_connection, self._runtime)
        namespace = self._operator.namespace
        with (
            open_connection(self._operator) as connection,
            session_lock(connection, namespace, "initialization", shared=True) as maintenance,
            session_lock(connection, namespace, "memory-vector:" + request.job_id) as owner,
        ):
            if not admitted_index_version(connection.version):
                raise CoreStorageUnavailable(
                    "Memory native layout requires its admitted Oracle profile."
                )
            transactions = OracleUnitOfWork(connection)
            authorizations = OracleMemoryRevectorizeJobAuthorizationStore(connection, transactions)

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
                key, corpus_owner, rebuild = require_target(
                    connection, transactions, request, authorizations
                )
                populated = row(
                    connection,
                    "SELECT 1 FROM memory_corpus_vectors "
                    "WHERE scope_key=:key AND generation_pin=:pin FETCH FIRST 1 ROW ONLY",
                    {"key": key, "pin": rebuild.target.generation_pin},
                )
                prepared = row(
                    connection,
                    "SELECT 1 FROM memory_native_vector_steps "
                    "WHERE job_id=:job AND step='grant' AND completion_event_id IS NOT NULL",
                    {"job": request.job_id},
                )
                if populated is not None and prepared is None:
                    raise CoreStorageUnavailable(
                        "Memory native layout must precede shadow publication."
                    )
                return history, key, corpus_owner, rebuild

            with transactions.transaction():
                history, key, corpus_owner, rebuild = require_current()
                journal = MemoryLayoutJournal(
                    connection,
                    transactions,
                    request,
                    layout_facts(
                        request,
                        self._revision,
                        history,
                        self._runtime.user,
                        key,
                        corpus_owner,
                        rebuild,
                    ),
                )
            _step(
                connection,
                transactions,
                journal,
                "table",
                require_current,
                lambda: inspect_layout(connection, request, key, rebuild),
                create_layout_sql(request, key, rebuild),
            )
            completion = _step(
                connection,
                transactions,
                journal,
                "grant",
                require_current,
                lambda: inspect_table_grants(
                    connection, layout_name(request.job_id), self._runtime.user
                ),
                f'GRANT SELECT, INSERT, DELETE ON "{layout_name(request.job_id)}" TO "{self._runtime.user}"',
            )
            return MemoryNativeVectorLayoutReceipt(request.job_id, journal.digest, completion)
