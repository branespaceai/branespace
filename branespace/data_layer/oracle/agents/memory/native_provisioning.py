"""Prepare only an existing acquired Memory rebuild's native shadow table."""

from contextlib import contextmanager

from branespace.data_layer.oracle.agents.memory.native_indexes import (
    create_index_sql,
    inspect_index,
    require_readable_index,
)
from branespace.data_layer.oracle.agents.memory.native_journal import MemoryLayoutJournal
from branespace.data_layer.oracle.agents.memory.native_layout import (
    create_layout_sql,
    inspect_layout,
    layout_facts,
    layout_name,
    require_target,
)
from branespace.data_layer.oracle.database.connection import open_connection
from branespace.data_layer.oracle.database.locks import session_lock
from branespace.data_layer.oracle.database.statements import row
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
    MEMORY_NATIVE_VECTOR_STEPS,
    MemoryNativeVectorIndexReceipt,
    MemoryNativeVectorJournalStep,
    MemoryNativeVectorLayoutReceipt,
    MemoryNativeVectorLayoutRequest,
    MemoryNativeVectorOutcomeUnknown,
    MemoryNativeVectorPreconditionUnavailable,
    MemoryNativeVectorReadinessUnavailable,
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
            MemoryNativeVectorReadinessUnavailable,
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


class OracleMemoryNativeVectorLayoutProvisioner:
    def __init__(self, operator, runtime, revision, *, expected_history=None):
        require_separate_targets(operator, runtime, revision)
        self._operator, self._runtime, self._revision = operator, runtime, revision
        self._history = expected_history
        from branespace.data_layer.common.transactions.connections import local_storage_changes

        self._local_changes = local_storage_changes(revision.identity)

    def prepare_initial_layout(self, request):
        from branespace.data_layer.oracle.agents.memory.initial_provisioning import (
            prepare_initial_layout,
        )

        return prepare_initial_layout(self, request)

    def prepare_rebuild_layout(self, request):
        with self._custody(request) as (connection, transactions, journal, current, key, rebuild):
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
                    create_layout_sql(request, key, rebuild),
                )
                completion = _step(
                    connection,
                    transactions,
                    journal,
                    "grant",
                    current,
                    lambda: inspect_table_grants(
                        connection, layout_name(request.job_id), self._runtime.user
                    ),
                    f'GRANT SELECT, INSERT, DELETE ON "{layout_name(request.job_id)}" TO "{self._runtime.user}"',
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
            missing = row(
                connection,
                "SELECT 1 FROM memory_corpus_vectors v WHERE v.scope_key=:key "
                "AND v.generation_pin=:pin AND NOT EXISTS("
                f'SELECT 1 FROM "{table}" n WHERE n.scope_key=v.scope_key '
                "AND n.generation_pin=v.generation_pin AND n.memory_id=v.memory_id "
                "AND n.revision=v.revision) FETCH FIRST 1 ROW ONLY",
                {"key": key, "pin": request.target_generation_pin},
            )
            populated = row(connection, f'SELECT 1 FROM "{table}" FETCH FIRST 1 ROW ONLY')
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
            connection.call_timeout = 60_000
            readiness_checked = False

            def verify_ready():
                nonlocal readiness_checked
                require_readable_index(connection, table, rebuild.target.vector_space.dimensions)
                readiness_checked = True

            try:
                completion = _step(
                    connection,
                    transactions,
                    journal,
                    "index",
                    current,
                    lambda: inspect_index(
                        connection, table, empty_at_build=rebuild.checkpoint_sequence == 0
                    ),
                    create_index_sql(table),
                    verify_ready=verify_ready,
                )
            except Exception as error:
                translated = _translate_step_error(error)
                if translated is error:
                    raise
                raise translated from error
            if not readiness_checked:
                # Older completion receipts settled before readability ran must
                # still prove present readability on an idle connection under custody.
                verify_ready()
            with transactions.transaction():
                current()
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
                    return inspect_index(
                        connection, table, empty_at_build=rebuild.checkpoint_sequence == 0
                    )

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
                if step == "index":
                    # Probe readability on an idle connection while retaining custody.
                    require_readable_index(
                        connection, table, rebuild.target.vector_space.dimensions
                    )
                with transactions.transaction():
                    current()
                    try:
                        if not inspect_step():
                            raise MemoryNativeVectorOutcomeUnknown(
                                "Native vector DDL outcome is unresolved; absence does not authorize replay.",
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
                            "Native vector DDL intent could not be reconciled with its catalog.",
                            reason="catalog_read_error",
                        ) from error
                    if retained["completion_event_id"] is not None:
                        completion = retained["completion_event_id"]
                    else:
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
            MemoryNativeVectorReadinessUnavailable,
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

    @contextmanager
    def _custody(self, request, *, building_index=False):
        from contextlib import ExitStack

        from branespace.data_layer.common.transactions.connections import (
            fence_local_storage_mutation,
        )

        with ExitStack() as stack:
            try:
                stack.enter_context(
                    fence_local_storage_mutation(self._revision.identity, scoped_vector_layout=True)
                )
                if type(request) is not MemoryNativeVectorLayoutRequest:
                    raise MemoryNativeVectorPreconditionUnavailable(
                        "Memory native layout request is invalid."
                    )
                request.__post_init__()
                with (
                    open_connection(self._runtime) as runtime_connection,
                    OracleUnitOfWork(runtime_connection, readonly=True).read_snapshot(),
                ):
                    require_runtime_privileges(runtime_connection, self._runtime)
                namespace = self._operator.namespace
                connection = stack.enter_context(open_connection(self._operator))
                maintenance = stack.enter_context(
                    session_lock(connection, namespace, "initialization", shared=True)
                )
                owner = stack.enter_context(
                    session_lock(connection, namespace, "memory-vector:" + request.job_id)
                )
                if not admitted_index_version(connection.version):
                    raise MemoryNativeVectorPreconditionUnavailable(
                        "Memory native layout requires its admitted Oracle profile."
                    )
                transactions = OracleUnitOfWork(connection, local_changes=self._local_changes)
                authorizations = OracleMemoryRevectorizeJobAuthorizationStore(
                    connection, transactions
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
                    key, corpus_owner, rebuild = require_target(
                        connection,
                        transactions,
                        request,
                        authorizations,
                        building_index=building_index,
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
                        raise MemoryNativeVectorPreconditionUnavailable(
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
            except (
                MemoryNativeVectorPreconditionUnavailable,
                MemoryNativeVectorOutcomeUnknown,
                MemoryNativeVectorReadinessUnavailable,
            ):
                raise
            except CoreStorageUnavailable as error:
                raise MemoryNativeVectorPreconditionUnavailable(str(error)) from error
            yield connection, transactions, journal, require_current, key, rebuild
