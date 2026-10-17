"""Operation-bound selected-storage facade; no provider SQL or ranking behavior."""

from collections.abc import Callable
from threading import Lock, get_ident
from typing import Literal

from branespace.kernel.domain.models.model_embedding import ModelEmbeddingVectorSpace
from branespace.kernel.domain.relevance.host_projection_jobs import (
    RelevanceHostProjectionOperationKind,
)
from branespace.kernel.domain.substrate.storage import CoreHistoryAdmission
from branespace.kernel.ports.agents.conversation_storage import (
    ConversationStorageProvider,
    ConversationStorageSession,
)
from branespace.kernel.ports.relevance.message_vectors import MessageVector, MessageVectorCandidate
from branespace.kernel.ports.relevance.projection_generations import (
    ProjectionGenerationRecord,
    ProjectionPublicationState,
    ProjectionRetirementRecord,
)
from branespace.kernel.ports.relevance.projection_journal import (
    ProjectionOperationRecord,
    ProjectionOperationState,
)
from branespace.kernel.ports.relevance.record_vectors import RecordVector, RecordVectorReference
from branespace.kernel.ports.relevance.relevance_projections import (
    RelevanceHostProjectionCoordinationRecord,
)
from branespace.kernel.ports.substrate.transactions import TransactionOutcomeUnknownError
from branespace.plugin_api.contracts.relevance.projection_storage_v1 import (
    ProjectionSeedPage,
    ProjectionStorageBinding,
    ProjectionStorageUnavailable,
)

from .vector_sources import projection_source_kind


class SelectedProjectionStateController:
    """Host-only construction from captured storage, operation and current authority.

    The mandatory authority callback runs inside the same selected snapshot or
    writer as the provider's work. It must validate the current owning workflow;
    this facade does not replace permission, source or provider-plan admission.
    Construction opens no database, resolves no model and grants no DDL access.
    """

    def __init__(
        self,
        *,
        provider: ConversationStorageProvider,
        history: CoreHistoryAdmission,
        record: RelevanceHostProjectionCoordinationRecord,
        request_digest: str,
        phase: Literal["execute", "recover_receipt", "abandon_generation"],
        require_current: Callable[[ConversationStorageSession], None],
        retirement_lookup: bool = False,
        vector_space: ModelEmbeddingVectorSpace | None = None,
        allowed_vectors: tuple[MessageVectorCandidate, ...] = (),
        allowed_records: tuple[RecordVectorReference, ...] = (),
    ):
        if (
            provider is None
            or type(history) is not CoreHistoryAdmission
            or type(record) is not RelevanceHostProjectionCoordinationRecord
            or record.inflight_operation is None
            or type(phase) is not str
            or phase not in {"execute", "recover_receipt", "abandon_generation"}
            or type(retirement_lookup) is not bool
            or (retirement_lookup and phase != "abandon_generation")
            or not callable(require_current)
            or type(request_digest) is not str
            or len(request_digest) != 71
            or not request_digest.startswith("sha256:")
            or any(c not in "0123456789abcdef" for c in request_digest[7:])
            or (vector_space is not None and type(vector_space) is not ModelEmbeddingVectorSpace)
            or type(allowed_vectors) is not tuple
            or len(allowed_vectors) > 64
            or any(type(item) is not MessageVectorCandidate for item in allowed_vectors)
            or len({item.message_id for item in allowed_vectors}) != len(allowed_vectors)
            or (allowed_vectors and (vector_space is None or phase != "execute"))
            or (phase != "execute" and vector_space is not None)
            or type(allowed_records) is not tuple
            or len(allowed_records) > 64
            or any(type(item) is not RecordVectorReference for item in allowed_records)
            or len({item.key for item in allowed_records}) != len(allowed_records)
            or (allowed_records and (vector_space is None or phase != "execute"))
        ):
            raise ProjectionStorageUnavailable("Projection storage binding is invalid.")
        self._source_kind = projection_source_kind(record.authorization.payload)
        if (self._source_kind == "record" and allowed_vectors) or (
            self._source_kind == "message" and allowed_records
        ):
            raise ProjectionStorageUnavailable("Projection source batch differs from its Job.")
        self._provider, self._history, self._record = provider, history, record
        self._request_digest, self._phase = request_digest, phase
        self._require_current = require_current
        self._retirement_lookup = retirement_lookup
        self._vector_space = vector_space
        self._allowed = {item.message_id: item.content_object_id for item in allowed_vectors}
        self._allowed_records = {item.key: item for item in allowed_records}
        self._binding = ProjectionStorageBinding(
            record.job_id,
            record.inflight_operation,
            request_digest,
            phase,
            allowed_vectors,
            allowed_records,
            self._source_kind,
        )
        self._thread = get_ident()
        self._lock = Lock()
        self._active, self._busy = True, False
        self._unknown: TransactionOutcomeUnknownError | None = None

    @property
    def binding(self):
        self._require_live()
        return self._binding

    def with_snapshot(self, work):
        return self._run(work, writing=False)

    def with_transaction(self, work):
        return self._run(work, writing=True)

    def require_outside_transaction(self):
        """Host model/provisioning entry checks this before any external effect."""
        self._require_live()
        with self._lock:
            if self._busy:
                raise ProjectionStorageUnavailable("Projection transaction is still open.")

    def revoke(self):
        """Fence later calls; this does not claim to cancel a native database call."""
        with self._lock:
            self._active = False

    @property
    def outcome_unknown(self):
        with self._lock:
            return self._unknown is not None

    def _record_outcome_unknown(self, error):
        with self._lock:
            if self._unknown is None:
                self._unknown = error

    def _require_live(self):
        with self._lock:
            if not self._active or self._unknown is not None or get_ident() != self._thread:
                raise ProjectionStorageUnavailable("Projection storage context is unavailable.")

    def _check_current(self, session, scope):
        self._require_live()
        session.history.require_current(self._history, scope=scope)
        if session.relevance_projections.get(self._record.job_id) != self._record:
            raise ProjectionStorageUnavailable("Projection operation changed.")
        if self._require_current(session) is not None:
            raise ProjectionStorageUnavailable("Projection authority is unavailable.")

    def _run(self, work, *, writing):
        self._require_live()
        if writing and self._retirement_lookup:
            raise ProjectionStorageUnavailable("Retirement receipt lookup is read-only.")
        with self._lock:
            if self._busy or not callable(work):
                raise ProjectionStorageUnavailable("Projection callback is unavailable.")
            self._busy = True
        facade = None
        try:
            with self._provider.session(readonly=not writing) as session:
                transaction = session.transaction() if writing else session.read_snapshot()
                with transaction as scope:
                    self._check_current(session, scope if writing else None)
                    facade = _ProjectionStateTransaction(self, session, scope if writing else None)
                    try:
                        result = work(facade)
                        facade._require_clean()
                        self._check_current(session, scope if writing else None)
                    finally:
                        facade._revoke()
            self._require_live()
            return result
        except TransactionOutcomeUnknownError as error:
            self._record_outcome_unknown(error)
            raise
        except Exception:
            # A provider may have caught a participant's uncertain outcome and
            # returned normally or raised another error. Neither resolves it.
            with self._lock:
                uncertain = self._unknown
            if uncertain is not None:
                raise uncertain from None
            raise ProjectionStorageUnavailable(
                "Projection storage operation is unavailable."
            ) from None
        finally:
            with self._lock:
                self._busy = False


class _ProjectionStateTransaction:
    """Bound methods only; native sessions and writers never leave this facade."""

    __slots__ = ("__owner", "__session", "__scope", "__active", "__failed")

    def __init__(self, owner, session, scope):
        self.__owner, self.__session, self.__scope = owner, session, scope
        self.__active, self.__failed = True, False

    def _require_clean(self):
        self.__owner._require_live()
        if not self.__active or self.__failed:
            raise ProjectionStorageUnavailable("Projection transaction is unavailable.")

    def _revoke(self):
        self.__active = False
        self.__session = self.__scope = None

    def __invoke(self, work, *, writing=False):
        try:
            self._require_clean()
            if writing and self.__scope is None:
                raise ProjectionStorageUnavailable("Projection snapshot is read-only.")
            return work(self.__session, self.__scope)
        except BaseException as error:
            self.__failed = True
            if isinstance(error, TransactionOutcomeUnknownError):
                self.__owner._record_outcome_unknown(error)
            elif isinstance(error, Exception):
                raise ProjectionStorageUnavailable(
                    "Projection storage participant is unavailable."
                ) from None
            raise

    def operation(self):
        record = self.__owner._record
        return self.__invoke(
            lambda session, _: session.relevance_journal.get(
                job_id=record.job_id, operation_id=record.inflight_operation.operation_id
            )
        )

    def operation_page(self, *, after_operation_id=None, limit=64):
        return self.__invoke(
            lambda session, _: session.relevance_journal.list_page(
                job_id=self.__owner._record.job_id,
                after_operation_id=after_operation_id,
                limit=limit,
            )
        )

    def generation(self):
        return self.__invoke(
            lambda session, _: session.relevance_generations.get(job_id=self.__owner._record.job_id)
        )

    def retirement(self):
        def read(session, _):
            if self.__owner._phase != "abandon_generation":
                raise ProjectionStorageUnavailable("Retirement authority is unavailable.")
            return session.relevance_generations.get_retirement(job_id=self.__owner._record.job_id)

        return self.__invoke(read)

    def retire_generation(self):
        def retire(session, scope):
            owner = self.__owner
            if owner._phase != "abandon_generation":
                raise ProjectionStorageUnavailable("Retirement authority is unavailable.")
            return session.relevance_generations.retire(
                record=ProjectionRetirementRecord(owner._record.job_id, owner._request_digest),
                scope=scope,
            )

        return self.__invoke(retire, writing=True)

    def vector_count(self):
        def count(session, _):
            if self.__owner._phase != "execute":
                raise ProjectionStorageUnavailable("Recovery has no vector access.")
            store = (
                session.record_vectors
                if self.__owner._source_kind == "record"
                else session.message_vectors
            )
            return store.count(job_id=self.__owner._record.job_id)

        return self.__invoke(count)

    def seed_vectors(self, *, after_message_id=None, after_record=None):
        def seed(session, scope):
            owner = self.__owner
            base = owner._record.base_generation
            journal = self.operation()
            if (
                owner._phase != "execute"
                or owner._vector_space is None
                or base is None
                or owner._record.inflight_operation.operation_kind
                is not RelevanceHostProjectionOperationKind.SEED
                or journal is None
                or journal.state is not ProjectionOperationState.RESERVED
            ):
                raise ProjectionStorageUnavailable("Exact seed operation is unavailable.")
            parent = session.relevance_projections.get(base.job_id)
            publication = session.relevance_generations.get(job_id=base.job_id)
            if (
                parent is None
                or parent.as_promoted_base_generation() != base
                or publication is None
                or publication.state is not ProjectionPublicationState.READY
                or publication.indexed_through_revision != base.indexed_through_revision
                or (
                    publication.base_job_id is not None
                    and not publication.inherited_state_materialized
                )
                or parent.ranking_descriptor.vector_space_digest != owner._vector_space.digest
            ):
                raise ProjectionStorageUnavailable("Exact published seed base is unavailable.")
            record_source = owner._source_kind == "record"
            if (record_source and after_message_id is not None) or (
                not record_source and after_record is not None
            ):
                raise ProjectionStorageUnavailable(
                    "Projection seed cursor belongs to another source."
                )
            store = session.record_vectors if record_source else session.message_vectors
            cursor = after_record if record_source else after_message_id
            if cursor is None and store.count(job_id=base.job_id) == 0:
                return ProjectionSeedPage(None, 0, True)
            page = (
                {"after": after_record} if record_source else {"after_message_id": after_message_id}
            )
            vectors = store.read_page(job_id=base.job_id, **page)
            if vectors:
                store.publish(
                    job_id=owner._record.job_id,
                    vector_space=owner._vector_space,
                    vectors=vectors,
                    scope=scope,
                )
            if record_source:
                return ProjectionSeedPage(
                    None,
                    len(vectors),
                    len(vectors) < 32,
                    vectors[-1].source.key if vectors else after_record,
                )
            return ProjectionSeedPage(
                vectors[-1].message_id if vectors else after_message_id,
                len(vectors),
                len(vectors) < 32,
            )

        return self.__invoke(seed, writing=True)

    def save_operation(self, record, *, previous):
        def save(session, scope):
            owner = self.__owner
            recovery = owner._phase == "recover_receipt"
            if (
                owner._phase == "abandon_generation"
                or type(record) is not ProjectionOperationRecord
                or record.job_id != owner._record.job_id
                or record.operation != owner._record.inflight_operation
                or (record.recovery_request_digest if recovery else record.execute_request_digest)
                != owner._request_digest
                or recovery
                != (
                    record.state
                    in {
                        ProjectionOperationState.ABORTED,
                        ProjectionOperationState.EFFECT_UNRESOLVED,
                    }
                )
            ):
                raise ProjectionStorageUnavailable("Projection journal scope differs.")
            return session.relevance_journal.save(record=record, previous=previous, scope=scope)

        return self.__invoke(save, writing=True)

    def save_generation(self, record, *, previous):
        def save(session, scope):
            owner = self.__owner
            if (
                owner._phase == "abandon_generation"
                or type(record) is not ProjectionGenerationRecord
                or record.job_id != owner._record.job_id
                or record.last_operation_id != owner._record.inflight_operation.operation_id
            ):
                raise ProjectionStorageUnavailable("Projection generation scope differs.")
            return session.relevance_generations.save(record=record, previous=previous, scope=scope)

        return self.__invoke(save, writing=True)

    def publish_vectors(self, vectors):
        def publish(session, scope):
            owner = self.__owner
            if (
                owner._phase != "execute"
                or owner._vector_space is None
                or type(vectors) is not tuple
                or not 1 <= len(vectors) <= 32
                or (
                    owner._source_kind == "message"
                    and any(
                        type(item) is not MessageVector
                        or owner._allowed.get(item.message_id) != item.content_object_id
                        for item in vectors
                    )
                )
                or (
                    owner._source_kind == "record"
                    and any(
                        type(item) is not RecordVector
                        or owner._allowed_records.get(item.source.key) != item.source
                        for item in vectors
                    )
                )
            ):
                raise ProjectionStorageUnavailable("Projection vector batch is outside its scope.")
            journal = self.operation()
            if (
                journal is None
                or journal.state is not ProjectionOperationState.EMBEDDING_DISPATCHED
            ):
                raise ProjectionStorageUnavailable("Projection embedding dispatch is unavailable.")
            store = (
                session.record_vectors
                if owner._source_kind == "record"
                else session.message_vectors
            )
            store.publish(
                job_id=owner._record.job_id,
                vector_space=owner._vector_space,
                vectors=vectors,
                scope=scope,
            )

        return self.__invoke(publish, writing=True)
