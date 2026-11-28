"""Bounded online Oracle DDL under separate operator and exact-object custody."""

from contextlib import contextmanager
from types import SimpleNamespace

from branespace.data_layer.common.relevance.vectors.artifact_values import digest
from branespace.data_layer.oracle.database.connection import OracleDestination, open_connection
from branespace.data_layer.oracle.database.locks import session_lock
from branespace.data_layer.oracle.database.statements import execute
from branespace.data_layer.oracle.database.statements import row as read_row
from branespace.data_layer.oracle.database.statements import rows as read_rows
from branespace.data_layer.oracle.models.native_vector_indexes import (
    require_hnsw_resource_configuration,
)
from branespace.data_layer.oracle.models.native_vector_journal import LayoutJournal
from branespace.data_layer.oracle.models.native_vector_layout import (
    layout_name,
    require_job,
)
from branespace.data_layer.oracle.models.native_vector_publication import binding
from branespace.data_layer.oracle.relevance.projections import (
    OracleRelevanceHostProjectionCoordinationStore,
)
from branespace.data_layer.oracle.runtime.personal import _require_personal_namespace
from branespace.data_layer.oracle.runtime.provider_selection import require_session_admission
from branespace.data_layer.oracle.substrate.events import OracleEventStore
from branespace.data_layer.oracle.transactions.unit_of_work import OracleUnitOfWork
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
    ProjectionRetirementRecord,
)


def require_separate_targets(operator, runtime, revision):
    if (
        type(operator) is not OracleDestination
        or type(runtime) is not OracleDestination
        or type(revision) is not CoreStorageRevision
        or (operator.user != operator.namespace)
        or (runtime.user == operator.user)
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
    """Explicit space setup and runtime-only readiness checks."""

    def __init__(self, operator, runtime, revision, *, expected_history=None):
        require_separate_targets(operator, runtime, revision)
        self._operator, self._runtime, self._revision = (operator, runtime, revision)
        self._history = expected_history
        from branespace.data_layer.common.transactions.connections import local_storage_changes

        self._local_changes = local_storage_changes(revision.identity)

    def configure_message_space(self, space):
        from branespace.data_layer.common.transactions.connections import (
            fence_local_storage_mutation,
        )
        from branespace.data_layer.oracle.models.embedding_space_setup import configure_space
        from branespace.data_layer.oracle.models.embedding_spaces import table_name

        namespace = self._operator.namespace
        # Validate the exact semantic identity before opening the privileged connection.
        name = table_name(space)
        with (
            fence_local_storage_mutation(self._revision.identity, scoped_vector_layout=True),
            open_connection(self._operator) as connection,
            session_lock(connection, namespace, "initialization", shared=True) as maintenance,
            session_lock(connection, namespace, "embedding-space:" + name) as space_lock,
        ):

            def require_custody():
                maintenance.require_held()
                space_lock.require_held()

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
            configure_space(connection, space, self._runtime.user, require_custody)

    def _ready_receipt(self, request, *, build):
        from branespace.data_layer.oracle.models.embedding_spaces import require_ready

        if type(request) is not NativeVectorLayoutRequest:
            raise NativeVectorLayoutUnavailable("Native vector preparation request is invalid.")
        with open_connection(self._runtime) as connection:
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
                parent = OracleRelevanceHostProjectionCoordinationStore(
                    connection, transactions=transactions
                ).get(request.job_id)
                require_job(request, parent, allow_finalize=build)
                job = read_row(connection, "SELECT state FROM jobs WHERE id=:1", (request.job_id,))
                if job is None or job["state"] not in ("queued", "running"):
                    raise NativeVectorLayoutUnavailable("Native preparation Job has ended.")
                event = require_ready(connection, request.vector_space)
                receipt = NativeVectorIndexReceipt if build else NativeVectorLayoutReceipt
                return receipt(
                    request.job_id,
                    digest(
                        [
                            request.job_id,
                            request.authorization_digest,
                            request.acquisition_generation,
                            request.vector_space.digest,
                            event,
                        ]
                    ),
                    event,
                )

    def prepare_message_layout(self, request):
        return self._ready_receipt(request, build=False)

    def build_message_index(self, request):
        return self._ready_receipt(request, build=True)

    @contextmanager
    def _retirement_custody(self, request):
        from branespace.data_layer.common.transactions.connections import (
            fence_local_storage_mutation,
        )

        with fence_local_storage_mutation(self._revision.identity, scoped_vector_layout=True):
            if type(request) is not ProjectionRetirementRecord:
                raise NativeVectorLayoutUnavailable("Native binding retirement request is invalid.")
            namespace = self._operator.namespace
            with (
                open_connection(self._operator) as connection,
                session_lock(connection, namespace, "initialization", shared=True) as maintenance,
            ):
                transactions = OracleUnitOfWork(connection, local_changes=self._local_changes)
                with transactions.transaction():
                    _require_personal_namespace(connection)
                    require_session_admission(
                        connection,
                        expected_store_id=self._revision.identity.store_id,
                        expected_revision=self._revision,
                        expected_history=self._history,
                        transactions=transactions,
                    )
                    selected = binding(connection, request.job_id)
                    if selected and read_row(
                        connection,
                        "SELECT 1 FROM message_embedding_slot_upgrades WHERE origin_job_id=:1",
                        (selected["origin_job_id"],),
                    ):
                        selected = None
                if selected is None:
                    yield None
                    return
                purpose = "vector-slot:" + selected["scope_digest"] + ":" + str(selected["slot"])
                with session_lock(connection, namespace, purpose) as custody:
                    maintenance.require_held()
                    custody.require_held()
                    if binding(connection, request.job_id) != selected:
                        raise NativeVectorLayoutUnavailable(
                            "Native binding changed before cleanup."
                        )
                    yield connection, transactions, selected

    def _retirement_facts(self, connection, transactions, request, selected):
        history = require_session_admission(
            connection,
            expected_store_id=self._revision.identity.store_id,
            expected_revision=self._revision,
            expected_history=self._history,
            transactions=transactions,
        )
        _require_personal_namespace(connection)
        retirement = LayoutJournal(
            connection, transactions, SimpleNamespace(job_id=request.job_id), {}
        ).retirement_facts()
        if retirement["retirement_request_digest"] != request.request_digest:
            raise NativeVectorLayoutUnavailable("Native binding retirement authority differs.")
        return dict(
            job_id=request.job_id,
            retirement_request_digest=request.request_digest,
            abandonment_event_id=retirement["abandonment_event_id"],
            scope_digest=selected["scope_digest"],
            slot=selected["slot"],
            serving_revision=selected["serving_revision"],
            origin_job_id=selected["origin_job_id"],
            history=history.to_payload(),
        )

    def _retirement(self, connection, transactions, request, facts):
        row = read_row(
            connection,
            "SELECT request_digest,completion_event_id FROM relevance_native_binding_retirements WHERE job_id=:1",
            (request.job_id,),
        )
        if row is None:
            return None
        event = OracleEventStore(connection, transactions).get_event(row["completion_event_id"])
        if (
            row["request_digest"] != request.request_digest
            or event is None
            or event.event_type != "kernel.storage.native_vector_binding.retired.v1"
            or (event.source != "kernel.storage.native_vector_layout")
            or (event.actor_id != "local.node.operator")
            or (event.payload != facts)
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
                    execute(
                        connection,
                        f'DELETE FROM "{layout_name(selected["origin_job_id"])}" WHERE message_id IN '
                        "(SELECT source_id FROM relevance_vector_changes WHERE job_id=:1)",
                        (request.job_id,),
                    )
                    execute(
                        connection,
                        "UPDATE relevance_native_vector_slot_state SET ready=0 "
                        "WHERE scope_digest=:1 AND slot=:2",
                        (selected["scope_digest"], selected["slot"]),
                    )
                event = OracleEventStore(connection, transactions).append(
                    event_type="kernel.storage.native_vector_binding.retired.v1",
                    source="kernel.storage.native_vector_layout",
                    actor_id="local.node.operator",
                    payload=facts,
                )
                execute(
                    connection,
                    "INSERT INTO relevance_native_binding_retirements VALUES (:1,:2,:3)",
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
                    and (current["current_revision"] == selected["serving_revision"])
                )
                event = None if receipt is None else receipt.completion_event_id
                return NativeVectorRetirementInspection(
                    request.job_id, request.request_digest, present, event, event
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
                retained = read_rows(
                    connection,
                    "SELECT r.job_id,r.request_digest FROM relevance_projection_retirements r "
                    "JOIN relevance_native_vector_bindings b ON b.job_id=r.job_id "
                    "JOIN relevance_host_projection_abandonments a ON a.job_id=r.job_id "
                    "LEFT JOIN relevance_native_binding_retirements n ON n.job_id=r.job_id "
                    "JOIN relevance_native_vector_slots s ON s.scope_digest=b.scope_digest AND s.slot=b.slot "
                    "WHERE r.job_id>:1 AND n.job_id IS NULL AND NOT EXISTS (SELECT 1 FROM "
                    "message_embedding_slot_upgrades u WHERE u.origin_job_id=s.origin_job_id) "
                    "ORDER BY r.job_id FETCH FIRST :2 ROWS ONLY",
                    (after_job_id or " ", limit),
                )
                return tuple(
                    ProjectionRetirementRecord(item["job_id"], item["request_digest"])
                    for item in retained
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
    verify_ready=None,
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
            if step == "index":
                require_hnsw_resource_configuration(connection)
            journal.enter(step)
            entered_here = True
        elif retained["completion_event_id"] is not None:
            if not present:
                raise NativeVectorLayoutUnavailable("Prepared native vector object is missing.")
            return retained["completion_event_id"]
        elif not present and (not entered_here):
            raise NativeVectorLayoutOutcomeUnknown(
                "Native vector DDL outcome is unresolved; absence does not authorize replay."
            )
    try:
        if entered_here:
            if connection.transaction_in_progress:
                raise NativeVectorLayoutUnavailable(
                    "Native vector DDL cannot commit a content writer."
                )
            execute_ddl(connection, statement)
        if verify_ready is not None:
            with transactions.transaction():
                require_current()
                if not inspect():
                    raise NativeVectorLayoutUnavailable("Native vector DDL has not been confirmed.")
            verify_ready()
        with transactions.transaction():
            require_current()
            if not inspect():
                raise NativeVectorLayoutUnavailable("Native vector DDL has not been confirmed.")
            return journal.settle(step)
    except Exception as error:
        from branespace.kernel.ports.memory.native_vector_layouts import (
            MemoryNativeVectorReadinessUnavailable,
        )

        if isinstance(error, MemoryNativeVectorReadinessUnavailable):
            raise
        # Intent is durable before dispatch. Only the exact catalog and a
        # committed completion receipt can settle it, never a driver's error.
        raise NativeVectorLayoutOutcomeUnknown(
            "Native vector DDL outcome requires exact catalog reconciliation."
        ) from error


def execute_ddl(connection, statement):
    """One autocommit statement. A lost acknowledgement is reconciled, never retried."""
    execute(connection, statement)
