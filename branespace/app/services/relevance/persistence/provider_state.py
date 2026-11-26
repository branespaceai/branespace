"""Operation-bound selected-storage facade; no provider SQL or ranking behavior."""

from collections.abc import Callable
from contextlib import contextmanager
from threading import Lock, get_ident
from typing import Literal

from branespace.kernel.domain.models.model_embedding import ModelEmbeddingVectorSpace
from branespace.kernel.domain.models.model_embedding_multimodal import (
    ModelMultimodalEmbeddingVectorSpace,
)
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
    ProjectionBaseInheritance,
    ProjectionGenerationRecord,
    ProjectionPublicationState,
    ProjectionRetirementRecord,
    ProjectionSourceTombstone,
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
    ProjectionStorageBinding,
    ProjectionStorageUnavailable,
)

from .vector_sources import projection_source_kind


class SelectedProjectionStateController:
    """Host-only construction from captured storage, operation and current authority.

    The mandatory authority callback runs inside the same selected snapshot or
    writer as the provider's work. It validates the current owning workflow and
    returns its freshly acquired coordination record for the exact facade fence;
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
        observe_current: Callable[
            [ConversationStorageSession], RelevanceHostProjectionCoordinationRecord
        ],
        retirement_lookup: bool = False,
        vector_space: ModelEmbeddingVectorSpace | ModelMultimodalEmbeddingVectorSpace | None = None,
        allowed_vectors: tuple[MessageVectorCandidate, ...] = (),
        allowed_records: tuple[RecordVectorReference, ...] = (),
        tombstones: tuple[ProjectionSourceTombstone, ...] = (),
        current_request=None,
        no_entry_proof=None,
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
            or not callable(observe_current)
            or type(request_digest) is not str
            or len(request_digest) != 71
            or not request_digest.startswith("sha256:")
            or any(c not in "0123456789abcdef" for c in request_digest[7:])
            or (
                vector_space is not None
                and type(vector_space)
                not in (ModelEmbeddingVectorSpace, ModelMultimodalEmbeddingVectorSpace)
            )
            or type(allowed_vectors) is not tuple
            or len(allowed_vectors) > 64
            or any(type(item) is not MessageVectorCandidate for item in allowed_vectors)
            or len({item.key for item in allowed_vectors}) != len(allowed_vectors)
            or (allowed_vectors and (vector_space is None or phase != "execute"))
            or (phase != "execute" and vector_space is not None)
            or type(allowed_records) is not tuple
            or len(allowed_records) > 64
            or any(type(item) is not RecordVectorReference for item in allowed_records)
            or len({item.key for item in allowed_records}) != len(allowed_records)
            or (allowed_records and (vector_space is None or phase != "execute"))
            or type(tombstones) is not tuple
            or len(tombstones) > 256
            or any(type(item) is not ProjectionSourceTombstone for item in tombstones)
            or len({item.key for item in tombstones}) != len(tombstones)
            or (tombstones and (vector_space is None or phase != "execute"))
        ):
            raise ProjectionStorageUnavailable("Projection storage binding is invalid.")
        from .current_operation import _ProjectionNoEntryProof

        self._no_entry_confirmed = False
        if no_entry_proof is not None:
            if phase != "recover_receipt" or type(no_entry_proof) is not _ProjectionNoEntryProof:
                raise ProjectionStorageUnavailable("Projection non-entry proof differs.")
            self._no_entry_confirmed = no_entry_proof.take(record, history)
        self._source_kind = projection_source_kind(record.authorization.payload)
        if (self._source_kind == "record" and allowed_vectors) or (
            self._source_kind == "message" and allowed_records
        ):
            raise ProjectionStorageUnavailable("Projection source batch differs from its Job.")
        self._provider, self._history, self._record = provider, history, record
        self._request_digest, self._phase = request_digest, phase
        self._observe_current = observe_current
        self._current_request = current_request
        self._retirement_lookup = retirement_lookup
        self._vector_space = vector_space
        self._allowed = {item.key: item for item in allowed_vectors}
        self._allowed_records = {item.key: item for item in allowed_records}
        self._tombstones = tombstones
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

    def _check_current(self, session, scope, current_operation=None):
        self._require_live()
        session.require_observed_history(self._history)
        if scope is not None:
            session.require_participants(scope)
        current = (
            self._observe_current(session)
            if current_operation is None
            else self._observe_current(session, current_operation)
        )
        if (
            type(current) is not RelevanceHostProjectionCoordinationRecord
            or current != self._record
        ):
            raise ProjectionStorageUnavailable("Projection operation changed.")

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
            with self._current_phase(writing=writing) as (session, scope, current):
                self._check_current(session, scope, current)
                facade = _ProjectionStateTransaction(self, session, scope)
                try:
                    result = work(facade)
                    facade._require_clean()
                    if current is not None:
                        current.refresh()
                    self._check_current(session, scope, current)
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

    @contextmanager
    def _current_phase(self, *, writing):
        if self._current_request is not None:
            with self._provider.projection_operation_session(
                self._current_request,
                readonly=not writing,
                expected_history=self._history,
            ) as result:
                yield result
            return
        with self._provider.phase_session(
            readonly=not writing,
            expected_history=self._history,
        ) as owner:
            boundary = owner.admitted_transaction() if writing else owner.admitted_read()
            with boundary as result:
                yield result[0], result[1] if writing else None, None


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

    def inherit_base(self):
        def inherit(session, scope):
            owner = self.__owner
            base = owner._record.base_generation
            operation = owner._record.inflight_operation
            if (
                owner._phase != "execute"
                or owner._vector_space is None
                or base is None
                or operation.operation_kind is not RelevanceHostProjectionOperationKind.SEED
                or operation.base_generation_digest != base.digest
            ):
                raise ProjectionStorageUnavailable("Exact inheritance operation is unavailable.")
            receipt = session.relevance_generations.inherit_base(
                job_id=owner._record.job_id,
                base=base,
                operation=operation,
                vector_space=owner._vector_space,
                scope=scope,
            )
            if type(receipt) is not ProjectionBaseInheritance:
                raise ProjectionStorageUnavailable("Projection inheritance receipt is invalid.")
            receipt.__post_init__()
            if (
                receipt.target_job_id != owner._record.job_id
                or receipt.operation_id != operation.operation_id
                or receipt.operation_digest != operation.digest
                or receipt.base_generation_digest != base.digest
            ):
                raise ProjectionStorageUnavailable("Projection inheritance receipt differs.")
            return receipt

        return self.__invoke(inherit, writing=True)

    def no_entry_confirmed(self):
        return self.__invoke(
            lambda _session, _scope: self.__owner._no_entry_confirmed, writing=False
        )

    def save_operation(self, record, *, previous):
        def save(session, scope):
            owner = self.__owner
            recovery = owner._phase == "recover_receipt"
            if (
                owner._phase == "abandon_generation"
                or type(record) is not ProjectionOperationRecord
                or record.job_id != owner._record.job_id
                or (
                    record.state is ProjectionOperationState.ABORTED
                    and record.embedding_was_dispatched
                    and (
                        not owner._no_entry_confirmed
                        or previous is None
                        or previous.state is not ProjectionOperationState.EMBEDDING_DISPATCHED
                    )
                )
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
            if (
                previous is not None
                and owner._phase == "execute"
                and owner._record.inflight_operation.operation_kind
                is RelevanceHostProjectionOperationKind.APPLY
                and record.state is ProjectionPublicationState.BUILDING
            ):
                session.relevance_generations.complete_batch(
                    job_id=owner._record.job_id,
                    operation=owner._record.inflight_operation,
                    message_sources=owner._binding.message_sources,
                    record_sources=owner._binding.record_sources,
                    tombstones=owner._tombstones,
                    scope=scope,
                )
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
                        or owner._allowed.get(item.key)
                        != MessageVectorCandidate(
                            item.message_id,
                            item.content_object_id,
                            item.image_facet,
                        )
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
