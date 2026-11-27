"""Prepare an empty native layout before first retention; no model or content I/O."""

from branespace.data_layer.oracle.agents.memory.initial_layout import (
    InitialMemoryLayoutJournal,
    initial_create_sql,
    initial_facts,
    initial_layout_name,
    inspect_initial_layout,
    require_initial_target,
)
from branespace.data_layer.oracle.agents.memory.native_indexes import (
    create_index_sql,
    inspect_index,
    require_readable_index,
)
from branespace.data_layer.oracle.database.connection import open_connection
from branespace.data_layer.oracle.database.locks import session_lock
from branespace.data_layer.oracle.database.statements import row
from branespace.data_layer.oracle.models.native_vector_catalog import inspect_table_grants
from branespace.data_layer.oracle.models.native_vector_layout import admitted_index_version
from branespace.data_layer.oracle.models.native_vector_provisioning import _step
from branespace.data_layer.oracle.runtime.personal import _require_personal_namespace
from branespace.data_layer.oracle.runtime.privileges import require_runtime_privileges
from branespace.data_layer.oracle.runtime.provider_selection import require_session_admission
from branespace.data_layer.oracle.transactions.unit_of_work import OracleUnitOfWork
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.ports.memory.native_initial_layouts import (
    MemoryInitialVectorLayoutReceipt,
    MemoryInitialVectorLayoutRequest,
)


def prepare_initial_layout(adapter, request):
    from branespace.data_layer.common.transactions.connections import fence_local_storage_mutation

    with fence_local_storage_mutation(adapter._revision.identity, scoped_vector_layout=True):
        if type(request) is not MemoryInitialVectorLayoutRequest:
            raise CoreStorageUnavailable("Initial Memory layout request is invalid.")
        request.__post_init__()
        space = request.generation.vector_space
        if not 1 <= space.dimensions <= 8192 or space.payload["distance_metric"] != "cosine":
            raise CoreStorageUnavailable("Initial Memory vector space is unsupported.")
        with (
            open_connection(adapter._runtime) as runtime_connection,
            OracleUnitOfWork(runtime_connection, readonly=True).read_snapshot(),
        ):
            require_runtime_privileges(runtime_connection, adapter._runtime)
        namespace = adapter._operator.namespace
        with (
            open_connection(adapter._operator) as connection,
            session_lock(connection, namespace, "initialization", shared=True) as maintenance,
            session_lock(connection, namespace, "memory-vector:" + request.operation_id) as owner,
        ):
            if not admitted_index_version(connection.version):
                raise CoreStorageUnavailable("Initial Memory index profile is unavailable.")
            transactions = OracleUnitOfWork(connection, local_changes=adapter._local_changes)

            def current():
                maintenance.require_held()
                owner.require_held()
                _require_personal_namespace(connection)
                history = require_session_admission(
                    connection,
                    expected_store_id=adapter._revision.identity.store_id,
                    expected_revision=adapter._revision,
                    expected_history=adapter._history,
                    transactions=transactions,
                )
                store, key = require_initial_target(connection, transactions, request)
                return history, store, key

            with transactions.transaction():
                history, store, _key = current()
                store._retain_space(space)
                journal = InitialMemoryLayoutJournal(
                    connection,
                    transactions,
                    request,
                    initial_facts(request, adapter._revision, history, adapter._runtime.user),
                )
            table = initial_layout_name(request.operation_id)
            _step(
                connection,
                transactions,
                journal,
                "table",
                current,
                lambda: inspect_initial_layout(
                    connection, request, allow_index=journal.read("index") is not None
                ),
                initial_create_sql(request),
            )
            _step(
                connection,
                transactions,
                journal,
                "grant",
                current,
                lambda: inspect_table_grants(connection, table, adapter._runtime.user),
                f'GRANT SELECT, INSERT, DELETE ON "{table}" TO "{adapter._runtime.user}"',
            )
            with transactions.transaction():
                current()
                if row(connection, f'SELECT 1 FROM "{table}" FETCH FIRST 1 ROW ONLY') is not None:
                    raise CoreStorageUnavailable("Initial Memory layout is unexpectedly populated.")
            connection.call_timeout = 60_000
            completion = _step(
                connection,
                transactions,
                journal,
                "index",
                current,
                lambda: inspect_index(connection, table, empty_at_build=True),
                create_index_sql(table),
            )
            require_readable_index(connection, table, space.dimensions)
            with transactions.transaction():
                current()
            return MemoryInitialVectorLayoutReceipt(
                request.operation_id, journal.digest, completion
            )
