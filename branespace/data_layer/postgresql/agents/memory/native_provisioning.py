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
    MEMORY_NATIVE_VECTOR_STEPS,
    MemoryNativeVectorIndexReceipt,
    MemoryNativeVectorJournalStep,
    MemoryNativeVectorLayoutReceipt,
    MemoryNativeVectorLayoutRequest,
    MemoryNativeVectorOutcomeUnknown,
    MemoryNativeVectorPreconditionUnavailable,
    MemoryNativeVectorStepReceipt,
)
from branespace.kernel.ports.relevance.native_vector_layouts import (
    NativeVectorLayoutOutcomeUnknown,
    NativeVectorLayoutUnavailable,
)
from branespace.kernel.ports.substrate.transactions import TransactionOutcomeUnknownError


def _translate_step_error(error: Exception) -> Exception:
    if isinstance(
        error,
        (
            MemoryNativeVectorOutcomeUnknown,
            MemoryNativeVectorPreconditionUnavailable,
            TransactionOutcomeUnknownError,
        ),
    ):
        return error
    if isinstance(error, NativeVectorLayoutOutcomeUnknown):
        cause = error.__cause__
        if isinstance(cause, NativeVectorLayoutUnavailable):
            reason = "mismatched"
        elif "reconciled with its catalog" in str(error):
            reason = "catalog_read_error"
        else:
            reason = "unconfirmed"
        return MemoryNativeVectorOutcomeUnknown(str(error), reason=reason)
    if isinstance(error, NativeVectorLayoutUnavailable):
        return MemoryNativeVectorPreconditionUnavailable(str(error))
    return error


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
            try:
                _step(
                    connection,
                    transactions,
                    journal,
                    "table",
                    current,
                    lambda: inspect_layout(
                        connection,
                        request,
                        key,
                        rebuild,
                        allow_index=journal.read("index") is not None,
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
            except Exception as error:
                translated = _translate_step_error(error)
                if translated is error:
                    raise
                raise translated from error
            return MemoryNativeVectorLayoutReceipt(request.job_id, journal.digest, completion)

    def _validate_index_prerequisites(
        self,
        connection,
        request,
        key,
        rebuild,
        journal,
        table,
        *,
        require_intent: bool = False,
    ):
        retained_index = journal.read("index")
        unsettled_index = (
            retained_index is not None and retained_index["completion_event_id"] is None
        )
        if require_intent and retained_index is None:
            raise MemoryNativeVectorPreconditionUnavailable(
                "Memory native index intent is missing."
            )

        def fail_prereq(
            message: str, *, reason: str = "unconfirmed", cause: Exception | None = None
        ):
            if unsettled_index:
                raise MemoryNativeVectorOutcomeUnknown(message, reason=reason) from cause
            raise MemoryNativeVectorPreconditionUnavailable(message) from cause

        for step in ("table", "grant"):
            retained = journal.read(step)
            if retained is None or retained["completion_event_id"] is None:
                fail_prereq("Memory layout is not prepared for indexing.")
        try:
            layout_ok = inspect_layout(
                connection, request, key, rebuild, allow_index=retained_index is not None
            )
            grants_ok = inspect_table_grants(connection, table, self._runtime.user)
        except NativeVectorLayoutUnavailable as error:
            fail_prereq(str(error), reason="mismatched", cause=error)
        except Exception as error:
            if unsettled_index:
                raise MemoryNativeVectorOutcomeUnknown(
                    "Memory native layout could not be inspected before indexing.",
                    reason="catalog_read_error",
                ) from error
            raise
        if not layout_ok or not grants_ok:
            fail_prereq("Memory layout changed before indexing.", reason="mismatched")
        try:
            missing = connection.execute(
                sql.SQL(
                    "SELECT 1 FROM memory_corpus_vectors v WHERE v.scope_key=%s AND v.generation_pin=%s "
                    "AND NOT EXISTS (SELECT 1 FROM {} n WHERE n.scope_key=v.scope_key AND "
                    "n.generation_pin=v.generation_pin AND n.memory_id=v.memory_id AND "
                    "n.revision=v.revision) LIMIT 1"
                ).format(sql.Identifier(table)),
                (key, request.target_generation_pin),
            ).fetchone()
            populated = connection.execute(
                sql.SQL("SELECT 1 FROM {} LIMIT 1").format(sql.Identifier(table))
            ).fetchone()
        except Exception as error:
            if unsettled_index:
                raise MemoryNativeVectorOutcomeUnknown(
                    "Memory native coverage could not be verified.",
                    reason="catalog_read_error",
                ) from error
            raise
        if missing is not None:
            fail_prereq("Memory native vector coverage is incomplete.", reason="mismatched")
        if (populated is not None) != (rebuild.checkpoint_sequence > 0):
            fail_prereq("Memory index coverage differs from its checkpoint.", reason="mismatched")
        return retained_index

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
                self._validate_index_prerequisites(
                    connection, request, key, rebuild, journal, table
                )
            bound_build(connection)
            try:
                completion = _step(
                    connection,
                    transactions,
                    journal,
                    "index",
                    current,
                    lambda: inspect_index(connection, table),
                    create_index_sql(table, journal.facts["extension_schema"]),
                )
            except Exception as error:
                translated = _translate_step_error(error)
                if translated is error:
                    raise
                raise translated from error
            return MemoryNativeVectorIndexReceipt(request.job_id, journal.digest, completion)

    def inspect_rebuild_journal(self, request):
        try:
            with self._custody(request, building_index=None) as (
                _connection,
                transactions,
                journal,
                current,
                _key,
                _rebuild,
            ):
                steps = []
                with transactions.transaction():
                    current()
                    for step in MEMORY_NATIVE_VECTOR_STEPS:
                        retained = journal.read(step)
                        if retained is not None:
                            steps.append(
                                MemoryNativeVectorJournalStep(
                                    job_id=request.job_id,
                                    step=step,
                                    request_digest=journal.digest,
                                    intent_event_id=retained["intent_event_id"],
                                    completion_event_id=retained["completion_event_id"],
                                )
                            )
                return tuple(steps)
        except Exception as error:
            translated = _translate_step_error(error)
            if translated is error:
                raise
            raise translated from error

    def reconcile_rebuild_step(self, request, *, step):
        if step not in MEMORY_NATIVE_VECTOR_STEPS:
            raise MemoryNativeVectorPreconditionUnavailable("Memory native step is invalid.")
        try:
            with self._custody(request, building_index=(step == "index")) as (
                connection,
                transactions,
                journal,
                current,
                key,
                rebuild,
            ):
                table = layout_name(request.job_id)

                def inspect_step():
                    if step == "table":
                        return inspect_layout(
                            connection,
                            request,
                            key,
                            rebuild,
                            allow_index=journal.read("index") is not None,
                        )
                    if step == "grant":
                        return inspect_table_grants(connection, table, self._runtime.user)
                    return inspect_index(connection, table)

                with transactions.transaction():
                    current()
                    retained = journal.read(step)
                    if retained is None:
                        raise MemoryNativeVectorPreconditionUnavailable(
                            "Memory native vector intent is missing."
                        )
                    if step == "grant":
                        table_step = journal.read("table")
                        if table_step is None or table_step["completion_event_id"] is None:
                            raise MemoryNativeVectorOutcomeUnknown(
                                "Memory layout table step is not settled.",
                                reason="unconfirmed",
                            )
                        try:
                            if not inspect_layout(
                                connection,
                                request,
                                key,
                                rebuild,
                                allow_index=journal.read("index") is not None,
                            ):
                                raise MemoryNativeVectorOutcomeUnknown(
                                    "Memory layout table is absent.",
                                    reason="unconfirmed",
                                )
                        except NativeVectorLayoutUnavailable as error:
                            raise MemoryNativeVectorOutcomeUnknown(
                                str(error), reason="mismatched"
                            ) from error
                        except MemoryNativeVectorOutcomeUnknown:
                            raise
                        except Exception as error:
                            raise MemoryNativeVectorOutcomeUnknown(
                                "Memory native layout could not be inspected.",
                                reason="catalog_read_error",
                            ) from error
                    elif step == "index":
                        self._validate_index_prerequisites(
                            connection,
                            request,
                            key,
                            rebuild,
                            journal,
                            table,
                            require_intent=True,
                        )
                    try:
                        present = inspect_step()
                    except NativeVectorLayoutUnavailable as error:
                        raise MemoryNativeVectorOutcomeUnknown(
                            str(error), reason="mismatched"
                        ) from error
                    except Exception as error:
                        raise MemoryNativeVectorOutcomeUnknown(
                            "Native vector DDL intent could not be reconciled with its catalog.",
                            reason="catalog_read_error",
                        ) from error
                    if not present:
                        raise MemoryNativeVectorOutcomeUnknown(
                            "Native vector DDL outcome is unresolved; absence does not authorize replay.",
                            reason="unconfirmed",
                        )
                    if retained["completion_event_id"] is not None:
                        return MemoryNativeVectorStepReceipt(
                            job_id=request.job_id,
                            step=step,
                            request_digest=journal.digest,
                            intent_event_id=retained["intent_event_id"],
                            completion_event_id=retained["completion_event_id"],
                        )
                    completion = journal.settle(step)
                return MemoryNativeVectorStepReceipt(
                    job_id=request.job_id,
                    step=step,
                    request_digest=journal.digest,
                    intent_event_id=retained["intent_event_id"],
                    completion_event_id=completion,
                )
        except (
            MemoryNativeVectorPreconditionUnavailable,
            MemoryNativeVectorOutcomeUnknown,
            TransactionOutcomeUnknownError,
        ):
            raise
        except NativeVectorLayoutUnavailable as error:
            raise MemoryNativeVectorPreconditionUnavailable(str(error)) from error
        except Exception as error:
            raise MemoryNativeVectorOutcomeUnknown(
                "Memory native reconciliation could not read the database catalog.",
                reason="catalog_read_error",
            ) from error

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
                try:
                    extension_profile(runtime_connection)
                except NativeVectorLayoutUnavailable as error:
                    raise MemoryNativeVectorPreconditionUnavailable(str(error)) from error
            namespace = self._operator.namespace
            with (
                open_connection(self._operator) as connection,
                _initialization_lock(connection, namespace, shared=True),
                _custody_lock(connection, object_lock_key(namespace, identity)),
            ):
                try:
                    extension = extension_profile(connection)
                except NativeVectorLayoutUnavailable as error:
                    raise MemoryNativeVectorPreconditionUnavailable(str(error)) from error
                if not connection.execute(
                    "SELECT nspowner=current_user::regrole::oid AS owned FROM pg_namespace WHERE nspname=%s",
                    (namespace,),
                ).fetchone()["owned"]:
                    raise MemoryNativeVectorPreconditionUnavailable(
                        "Memory vector operator does not own the selected schema."
                    )
                yield connection, PostgreSQLUnitOfWork(connection), extension

    @contextmanager
    def _custody(self, request, *, building_index=False):
        if type(request) is not MemoryNativeVectorLayoutRequest:
            raise MemoryNativeVectorPreconditionUnavailable(
                "Memory native layout request is invalid."
            )
        try:
            request.__post_init__()
        except CoreStorageUnavailable as error:
            raise MemoryNativeVectorPreconditionUnavailable(str(error)) from error
        try:
            connection_context = self._connection(request.job_id)
            connection, transactions, extension = connection_context.__enter__()
        except (
            MemoryNativeVectorPreconditionUnavailable,
            MemoryNativeVectorOutcomeUnknown,
        ):
            raise
        except CoreStorageUnavailable as error:
            raise MemoryNativeVectorPreconditionUnavailable(str(error)) from error
        try:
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
                    raise MemoryNativeVectorPreconditionUnavailable(
                        "Memory native layout must precede shadow publication."
                    )
                return history, key, owner, rebuild

            try:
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
            except (
                MemoryNativeVectorPreconditionUnavailable,
                MemoryNativeVectorOutcomeUnknown,
            ):
                raise
            except CoreStorageUnavailable as error:
                raise MemoryNativeVectorPreconditionUnavailable(str(error)) from error
            yield connection, transactions, journal, current, key, rebuild
        except BaseException as exc:
            if not connection_context.__exit__(type(exc), exc, exc.__traceback__):
                raise
        else:
            connection_context.__exit__(None, None, None)
