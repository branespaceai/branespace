"""Separate operator custody for initial and acquired rebuild Memory layouts."""

from contextlib import contextmanager

from psycopg import sql

from branespace.data_layer.postgresql.agents.memory.native_indexes import (
    bound_build,
    create_index_sql,
    inspect_index,
)
from branespace.data_layer.postgresql.agents.memory.native_journal import MemoryLayoutJournal
from branespace.data_layer.postgresql.agents.memory.native_layout import (
    create_generation_sql,
    inspect_layout,
    layout_facts,
    layout_name,
    object_lock_key,
    require_space,
    require_target,
)
from branespace.data_layer.postgresql.database.connection import open_connection
from branespace.data_layer.postgresql.database.schema import _custody_lock, _initialization_lock
from branespace.data_layer.postgresql.models.native_vector_catalog import (
    extension_profile,
    inspect_table_grants,
)
from branespace.data_layer.postgresql.models.native_vector_provisioning import (
    _step,
    require_separate_targets,
)
from branespace.data_layer.postgresql.runtime.personal import _require_personal_namespace
from branespace.data_layer.postgresql.runtime.privileges import require_runtime_privileges
from branespace.data_layer.postgresql.runtime.provider_selection import require_session_admission
from branespace.data_layer.postgresql.substrate.memory_jobs import (
    PostgreSQLMemoryRevectorizeJobAuthorizationStore,
)
from branespace.data_layer.postgresql.transactions.unit_of_work import (
    PostgreSQLUnitOfWork,
    postgresql_read_snapshot,
)
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable
from branespace.kernel.ports.memory.native_vector_layouts import (
    MemoryNativeVectorIndexReceipt,
    MemoryNativeVectorLayoutReceipt,
    MemoryNativeVectorLayoutRequest,
)


class PostgreSQLMemoryNativeVectorLayoutProvisioner:
    def __init__(self, operator, runtime, revision, *, expected_history=None):
        require_separate_targets(operator, runtime, revision)
        self._operator, self._runtime, self._revision = operator, runtime, revision
        self._history = expected_history

    def prepare_initial_layout(self, request):
        from branespace.data_layer.postgresql.agents.memory.initial_provisioning import (
            prepare_initial_layout,
        )

        return prepare_initial_layout(self, request)

    def prepare_rebuild_layout(self, request):
        with self._custody(request) as (connection, transactions, journal, current, key, rebuild):
            table = layout_name(request.job_id)
            _step(
                connection,
                transactions,
                journal,
                "table",
                current,
                lambda: inspect_layout(
                    connection, request, key, rebuild, allow_index=journal.read("index") is not None
                ),
                create_generation_sql(
                    table, key, rebuild.target, journal.facts["extension_schema"]
                ),
            )
            completion = _step(
                connection,
                transactions,
                journal,
                "grant",
                current,
                lambda: inspect_table_grants(connection, table, self._runtime.user),
                self._grant(table),
            )
            return MemoryNativeVectorLayoutReceipt(request.job_id, journal.digest, completion)

    def build_rebuild_index(self, request):
        with self._custody(request, building_index=True) as (
            connection,
            transactions,
            journal,
            current,
            key,
            rebuild,
        ):
            table = layout_name(request.job_id)
            with transactions.transaction():
                current()
                for step in ("table", "grant"):
                    retained = journal.read(step)
                    if retained is None or retained["completion_event_id"] is None:
                        raise CoreStorageUnavailable("Memory layout is not prepared for indexing.")
                if not inspect_layout(
                    connection, request, key, rebuild, allow_index=journal.read("index") is not None
                ) or not inspect_table_grants(connection, table, self._runtime.user):
                    raise CoreStorageUnavailable("Memory layout changed before indexing.")
                missing = connection.execute(
                    sql.SQL(
                        "SELECT 1 FROM memory_corpus_vectors v WHERE v.scope_key=%s AND v.generation_pin=%s "
                        "AND NOT EXISTS (SELECT 1 FROM {} n WHERE n.scope_key=v.scope_key AND "
                        "n.generation_pin=v.generation_pin AND n.memory_id=v.memory_id AND "
                        "n.revision=v.revision) LIMIT 1"
                    ).format(sql.Identifier(table)),
                    (key, request.target_generation_pin),
                ).fetchone()
                if missing is not None:
                    raise CoreStorageUnavailable("Memory native vector coverage is incomplete.")
                populated = connection.execute(
                    sql.SQL("SELECT 1 FROM {} LIMIT 1").format(sql.Identifier(table))
                ).fetchone()
                if (populated is not None) != (rebuild.checkpoint_sequence > 0):
                    raise CoreStorageUnavailable(
                        "Memory index coverage differs from its checkpoint."
                    )
            bound_build(connection)
            completion = _step(
                connection,
                transactions,
                journal,
                "index",
                current,
                lambda: inspect_index(connection, table),
                create_index_sql(table, journal.facts["extension_schema"]),
            )
            return MemoryNativeVectorIndexReceipt(request.job_id, journal.digest, completion)

    def _grant(self, table):
        return sql.SQL("GRANT SELECT, INSERT, DELETE ON {} TO {}").format(
            sql.Identifier(table), sql.Identifier(self._runtime.user)
        )

    def _admit(self, connection):
        _require_personal_namespace(connection)
        return require_session_admission(
            connection,
            expected_store_id=self._revision.identity.store_id,
            expected_revision=self._revision,
            expected_history=self._history,
        )

    @contextmanager
    def _connection(self, identity):
        from branespace.data_layer.common.transactions.connections import (
            fence_local_storage_mutation,
        )

        with fence_local_storage_mutation(self._revision.identity, scoped_vector_layout=True):
            with (
                open_connection(self._runtime) as runtime_connection,
                postgresql_read_snapshot(runtime_connection),
            ):
                require_runtime_privileges(runtime_connection, self._runtime)
                extension_profile(runtime_connection)
            namespace = self._operator.namespace
            with (
                open_connection(self._operator) as connection,
                _initialization_lock(connection, namespace, shared=True),
                _custody_lock(connection, object_lock_key(namespace, identity)),
            ):
                extension = extension_profile(connection)
                if not connection.execute(
                    "SELECT nspowner=current_user::regrole::oid AS owned FROM pg_namespace WHERE nspname=%s",
                    (namespace,),
                ).fetchone()["owned"]:
                    raise CoreStorageUnavailable(
                        "Memory vector operator does not own the selected schema."
                    )
                yield connection, PostgreSQLUnitOfWork(connection), extension

    @contextmanager
    def _custody(self, request, *, building_index=False):
        if type(request) is not MemoryNativeVectorLayoutRequest:
            raise CoreStorageUnavailable("Memory native layout request is invalid.")
        request.__post_init__()
        with self._connection(request.job_id) as (connection, transactions, extension):
            authorizations = PostgreSQLMemoryRevectorizeJobAuthorizationStore(
                connection, transactions
            )

            def current():
                history = self._admit(connection)
                key, owner, rebuild = require_target(
                    connection, transactions, request, authorizations, building_index=building_index
                )
                require_space(rebuild.target.vector_space)
                populated = connection.execute(
                    "SELECT 1 FROM memory_corpus_vectors WHERE scope_key=%s AND generation_pin=%s LIMIT 1",
                    (key, rebuild.target.generation_pin),
                ).fetchone()
                prepared = connection.execute(
                    (
                        "SELECT 1 FROM memory_native_vector_steps WHERE job_id=%s AND step='grant' AND "
                        "completion_event_id IS NOT NULL"
                    ),
                    (request.job_id,),
                ).fetchone()
                if populated is not None and prepared is None:
                    raise CoreStorageUnavailable(
                        "Memory native layout must precede shadow publication."
                    )
                return history, key, owner, rebuild

            with transactions.transaction():
                history, key, owner, rebuild = current()
                journal = MemoryLayoutJournal(
                    connection,
                    transactions,
                    request,
                    {
                        **layout_facts(
                            request,
                            self._revision,
                            history,
                            self._runtime.user,
                            key,
                            owner,
                            rebuild,
                        ),
                        "extension_schema": extension["schema"],
                        "extension_version": extension["extversion"],
                    },
                )
            yield connection, transactions, journal, current, key, rebuild
