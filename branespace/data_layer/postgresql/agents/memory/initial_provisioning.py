"""An exact empty native index before initial retention; no model/publication effects."""

from psycopg import sql

from branespace.data_layer.postgresql.agents.memory.initial_layout import (
    InitialMemoryLayoutJournal,
    initial_create_sql,
    initial_facts,
    initial_layout_name,
    inspect_initial_layout,
    require_initial_target,
)
from branespace.data_layer.postgresql.agents.memory.native_indexes import (
    bound_build,
    create_index_sql,
    inspect_index,
)
from branespace.data_layer.postgresql.agents.memory.native_layout import require_space
from branespace.data_layer.postgresql.models.native_vector_catalog import inspect_table_grants
from branespace.data_layer.postgresql.models.native_vector_provisioning import _step
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.ports.memory.native_initial_layouts import (
    MemoryInitialVectorLayoutReceipt,
    MemoryInitialVectorLayoutRequest,
)


def prepare_initial_layout(adapter, request):
    if type(request) is not MemoryInitialVectorLayoutRequest:
        raise CoreStorageUnavailable("Initial Memory layout request is invalid.")
    request.__post_init__()
    require_space(request.generation.vector_space)
    with adapter._connection(request.operation_id) as (connection, transactions, extension):

        def current():
            history = adapter._admit(connection)
            store, key = require_initial_target(connection, transactions, request)
            return history, store, key

        with transactions.transaction():
            history, store, _key = current()
            store._retain_space(request.generation.vector_space)
            journal = InitialMemoryLayoutJournal(
                connection,
                transactions,
                request,
                {
                    **initial_facts(request, adapter._revision, history, adapter._runtime.user),
                    "extension_schema": extension["schema"],
                    "extension_version": extension["extversion"],
                },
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
            initial_create_sql(request, extension["schema"]),
        )
        _step(
            connection,
            transactions,
            journal,
            "grant",
            current,
            lambda: inspect_table_grants(connection, table, adapter._runtime.user),
            adapter._grant(table),
        )
        with transactions.transaction():
            current()
            if (
                connection.execute(
                    sql.SQL("SELECT 1 FROM {} LIMIT 1").format(sql.Identifier(table))
                ).fetchone()
                is not None
            ):
                raise CoreStorageUnavailable("Initial Memory layout is unexpectedly populated.")
        bound_build(connection)
        completion = _step(
            connection,
            transactions,
            journal,
            "index",
            current,
            lambda: inspect_index(connection, table),
            create_index_sql(table, extension["schema"]),
        )
        return MemoryInitialVectorLayoutReceipt(request.operation_id, journal.digest, completion)
