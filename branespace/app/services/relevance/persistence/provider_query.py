"""Revocable read-only projection views over the selected database."""

from contextlib import suppress
from threading import Lock, get_ident
from time import time

from branespace.kernel.domain.extensions.relevance_declarations import (
    SemanticFacetDeclaration,
    semantic_facet_declaration_digest,
)
from branespace.kernel.domain.models.model_embedding import ModelEmbeddingVectorSpace
from branespace.kernel.domain.models.model_embedding_multimodal import (
    ModelMultimodalEmbeddingVectorSpace,
)
from branespace.kernel.domain.substrate.storage import CoreHistoryAdmission, storage_payload_digest
from branespace.kernel.ports.relevance.message_vectors import (
    MessageLexicalDocument,
    MessageVector,
    MessageVectorCandidate,
    MessageVectorSearch,
)
from branespace.kernel.ports.relevance.projection_generations import ProjectionPublicationState
from branespace.kernel.ports.relevance.record_vectors import RecordVector
from branespace.kernel.ports.relevance.relevance_projections import (
    RelevanceHostProjectionCoordinationRecord,
)
from branespace.plugin_api.contracts.relevance.projection_storage_v1 import (
    ProjectionQueryGeneration,
    ProjectionStorageUnavailable,
)

from .vector_sources import projection_source_kind


class SelectedProjectionQueryController:
    """Host composition supplies exact history, promotion and live authority.

    A worker-owned logical scope opens a fresh selected session per callback,
    retaining neither authorization answers nor a lease between callbacks. The
    selected resource owner reuses native connections. Model effects cannot occur
    inside these snapshots. Revocation fences result release; it makes no claim
    to interrupt a native driver call already in progress.
    """

    def __init__(
        self,
        *,
        operation,
        record,
        vector_space,
        history,
        open_snapshot,
        require_authority,
        require_selected_authority,
        semantic_facets=(),
        require_entry_authority=None,
    ):
        if (
            type(record) is not RelevanceHostProjectionCoordinationRecord
            or type(history) is not CoreHistoryAdmission
            or type(vector_space)
            not in (ModelEmbeddingVectorSpace, ModelMultimodalEmbeddingVectorSpace)
            or record.ranking_descriptor.vector_space_digest != vector_space.digest
            or not all(
                callable(value)
                for value in (
                    open_snapshot,
                    require_authority,
                    require_selected_authority,
                    require_authority
                    if require_entry_authority is None
                    else require_entry_authority,
                )
            )
        ):
            raise ProjectionStorageUnavailable("Projection query storage binding is unavailable.")
        self._source_kind = projection_source_kind(record.authorization.payload)
        if type(semantic_facets) is not tuple or any(
            type(facet) is not SemanticFacetDeclaration for facet in semantic_facets
        ):
            raise ProjectionStorageUnavailable("Projection facet declarations are unavailable.")
        if self._source_kind == "record" and (
            len(semantic_facets) != len(record.facet_set.declarations)
            or {
                (
                    facet.facet_id,
                    semantic_facet_declaration_digest(record.facet_set.source_plugin_id, facet),
                )
                for facet in semantic_facets
            }
            != {
                (facet.facet_id, facet.facet_declaration_digest)
                for facet in record.facet_set.declarations
            }
        ):
            raise ProjectionStorageUnavailable("Exact record facet declarations differ.")
        self._semantic_facets = semantic_facets
        self._promoted = record.as_promoted_base_generation()
        self._operation, self._record, self._space = operation, record, vector_space
        self._history, self._open_snapshot = history, open_snapshot
        self._require_authority = require_authority
        self._require_entry_authority = (
            require_authority if require_entry_authority is None else require_entry_authority
        )
        self._require_selected_authority = require_selected_authority
        self._thread, self._lock = get_ident(), Lock()
        self._active, self._busy, self._used = True, False, False
        self._observer = None

    def matches(self, operation, space):
        self._require_live()
        return operation == self._operation and space == self._space

    def _require_live(self):
        with self._lock:
            if (
                not self._active
                or self._thread != get_ident()
                or time() * 1000 >= self._operation.deadline_unix_ms
            ):
                raise ProjectionStorageUnavailable("Projection query view is unavailable.")

    def require_outside_transaction(self):
        self._require_live()
        with self._lock:
            if self._busy:
                raise ProjectionStorageUnavailable("Projection query snapshot is still open.")

    def revoke(self):
        with self._lock:
            self._active = False

    def _set_transaction_observer(self, observer):
        self._require_live()
        if self._used or not callable(observer):
            return False
        self._observer = observer
        return True

    def _current(self, storage):
        self._require_live()
        session = storage.source.session
        session.require_coherent_read()
        session.history.require_current(self._history)
        current = session.relevance_projections.get_promoted_for_route(
            self._record.maintenance_route_digest
        )
        publication = session.relevance_generations.get(job_id=self._record.job_id)
        if (
            current != self._record
            or publication is None
            or publication.state is not ProjectionPublicationState.READY
            or publication.indexed_through_revision != self._promoted.indexed_through_revision
            or (publication.base_job_id is not None and not publication.base_inheritance_complete)
        ):
            raise ProjectionStorageUnavailable("Exact published projection generation changed.")
        if self._require_selected_authority(storage) is not None:
            raise ProjectionStorageUnavailable("Projection query authority is unavailable.")
        payload = current.authorization.payload
        return ProjectionQueryGeneration(
            self._promoted,
            current.ranking_descriptor,
            current.facet_set,
            current.base_generation,
            publication,
            payload["source_authority_id"],
            self._operation.authority_id,
            self._operation.authority_binding_digest,
            payload["source_plugin_id"],
            payload["source_corpus_id"],
            payload["provider_id"],
            payload["provider_runtime_artifact_digest"],
            payload["privacy_scope_digest"],
            payload["tenant_scope_digest"],
            self._semantic_facets,
        )

    def with_snapshot(self, work):
        self.require_outside_transaction()
        if not callable(work):
            raise ProjectionStorageUnavailable("Projection query callback is unavailable.")
        self._require_entry_authority()
        self._busy, self._used = True, True
        view, finish = None, None
        try:
            with suppress(BaseException):
                if self._observer is not None:
                    finish = self._observer()
            with self._open_snapshot() as storage:
                generation = self._current(storage)
                view = (
                    _RecordQuerySnapshot(self, storage.source, generation)
                    if self._source_kind == "record"
                    else _MessageQuerySnapshot(self, storage.source, generation)
                )
                try:
                    result = work(view)
                    view._require_clean()
                    # The generation is immutable within this read snapshot.
                    # Native scope/mutation guards and cleanup remain with its
                    # owner; authority is freshly checked after the callback.
                finally:
                    view._revoke()
            self._require_authority()
            self._require_live()
            return result
        except Exception:
            raise ProjectionStorageUnavailable("Projection query read is unavailable.") from None
        finally:
            self._busy = False
            with suppress(BaseException):
                if finish is not None:
                    finish()


class _MessageQuerySnapshot:
    __slots__ = (
        "__owner",
        "__session",
        "__source",
        "__generation",
        "__active",
        "__failed",
        "__rows",
        "__count",
    )

    def __init__(self, owner, source, generation):
        self.__owner, self.__source, self.__generation = owner, source, generation
        self.__session = source.session
        self.__active, self.__failed, self.__rows = True, False, 0
        self.__count = None

    def _require_clean(self):
        self.__owner._require_live()
        if not self.__active or self.__failed:
            raise ProjectionStorageUnavailable("Message query snapshot is unavailable.")

    def _revoke(self):
        self.__active, self.__session, self.__source = False, None, None

    def __invoke(self, read):
        try:
            self._require_clean()
            result = read()
            self._require_clean()
            return result
        except BaseException:
            self.__failed = True
            raise

    def generation(self):
        return self.__invoke(lambda: self.__generation)

    def vector_count(self):
        def count():
            if self.__count is None:
                self.__count = self.__session.message_vectors.count(
                    job_id=self.__generation.promoted.job_id,
                )
                if type(self.__count) is not int or not 0 <= self.__count < 2**63:
                    raise ProjectionStorageUnavailable("Message vector count is invalid.")
            return self.__count

        return self.__invoke(count)

    def lexical_revision(self):
        def read():
            revision = self.__session.relevance_messages.current_revision()
            if (
                type(revision) is not tuple
                or len(revision) != 2
                or any(type(value) is not int or value < 0 for value in revision)
            ):
                raise ProjectionStorageUnavailable("Message source revision is invalid.")
            indexed = self.__generation.promoted.indexed_through_revision
            if revision[0] < indexed:
                raise ProjectionStorageUnavailable("Message source precedes its generation.")
            preserved = revision[0] == indexed
            if not preserved:
                preserved = self.__session.relevance_messages.growth_preserves_messages(
                    after_revision=indexed,
                    minimum_revision=revision[0],
                )
                if type(preserved) is not bool:
                    raise ProjectionStorageUnavailable("Message growth proof is invalid.")
            # New immutable messages outside this sealed generation do not change
            # its lexical membership. Non-append changes retain the full revision
            # fence, including archive/restore change-back and unproven growth.
            source_revision = {"indexed_through_revision": indexed} if preserved else revision
            return storage_payload_digest(
                {
                    "protocol": "relevance.lexical_snapshot.v1",
                    "history": self.__owner._history.to_payload(),
                    "generation": dict(self.__generation.promoted.payload),
                    "source_revision": source_revision,
                    "eligible_count": self.vector_count(),
                }
            )

        return self.__invoke(read)

    def lexical_documents(self, *, after_message_id=None):
        def read():
            if self.vector_count() > 4096 or self.__rows >= 4096:
                raise ProjectionStorageUnavailable("Message lexical-read bound exceeded.")
            rows = self.__session.message_vectors.read_lexical_page(
                job_id=self.__generation.promoted.job_id,
                after_message_id=after_message_id,
            )
            if (
                type(rows) is not tuple
                or len(rows) > 32
                or len(rows) > self.vector_count()
                or self.__rows + len(rows) > 4096
                or any(type(item) is not MessageLexicalDocument for item in rows)
            ):
                raise ProjectionStorageUnavailable("Message lexical values are invalid.")
            identifiers = tuple(item.message_id for item in rows)
            if identifiers != tuple(sorted(set(identifiers))) or (
                after_message_id is not None
                and any(value <= after_message_id for value in identifiers)
            ):
                raise ProjectionStorageUnavailable("Message lexical page order is invalid.")
            self.__rows += len(rows)
            return rows

        return self.__invoke(read)

    def native_candidates(self, *, query_f32le, limit=64):
        def read():
            request = MessageVectorSearch(
                self.__generation.promoted,
                self.__owner._record.authorization_digest,
                self.__owner._space,
                query_f32le,
                limit,
            )
            candidates = self.__session.message_vectors.search_native(request)
            if (
                type(candidates) is not tuple
                or len(candidates) > limit
                or any(type(item) is not MessageVectorCandidate for item in candidates)
                or len({item.message_id for item in candidates}) != len(candidates)
            ):
                raise ProjectionStorageUnavailable("Native message nomination is invalid.")
            return candidates

        return self.__invoke(read)

    def candidate_vectors(self, candidates):
        def read():
            if (
                type(candidates) is not tuple
                or len(candidates) > 32
                or any(type(item) is not MessageVectorCandidate for item in candidates)
                or len({item.message_id for item in candidates}) != len(candidates)
            ):
                raise ProjectionStorageUnavailable("Message candidate batch is invalid.")
            values = self.__session.message_vectors.read_candidates(
                job_id=self.__generation.promoted.job_id,
                vector_space=self.__owner._space,
                candidates=candidates,
            )
            if type(values) is not tuple or any(type(item) is not MessageVector for item in values):
                raise ProjectionStorageUnavailable("Message candidate values are invalid.")
            expected = {item.message_id: item.content_object_id for item in candidates}
            positions = {item.message_id: index for index, item in enumerate(candidates)}
            identifiers = tuple(item.message_id for item in values)
            if (
                any(expected.get(item.message_id) != item.content_object_id for item in values)
                or len(set(identifiers)) != len(identifiers)
                or any(
                    len(item.vector_f32le) != self.__owner._space.dimensions * 4 for item in values
                )
                or identifiers != tuple(sorted(identifiers, key=positions.__getitem__))
            ):
                raise ProjectionStorageUnavailable("Message candidate identity differs.")
            return values

        return self.__invoke(read)

    def vectors(self, *, after_message_id=None):
        def read():
            if self.vector_count() > 4096 or self.__rows >= 4096:
                raise ProjectionStorageUnavailable("Message exact-read bound exceeded.")
            rows = self.__session.message_vectors.read_page(
                job_id=self.__generation.promoted.job_id,
                after_message_id=after_message_id,
            )
            self.__rows += len(rows)
            return rows

        return self.__invoke(read)

    def vector_facets(self, *, after=None):
        from ..sources.message_images import require_message_image_evidence

        def read():
            if self.vector_count() > 4096 or self.__rows >= 4096:
                raise ProjectionStorageUnavailable("Message exact-read bound exceeded.")
            rows = self.__session.message_vectors.read_facet_page(
                job_id=self.__generation.promoted.job_id,
                after=after,
            )
            if (
                type(rows) is not tuple
                or len(rows) > 32
                or self.__rows + len(rows) > self.vector_count()
                or any(type(item) is not MessageVector for item in rows)
            ):
                raise ProjectionStorageUnavailable("Message facet values are invalid.")
            keys = tuple(row.key for row in rows)
            if keys != tuple(sorted(set(keys))) or (
                after is not None and any(key <= after for key in keys)
            ):
                raise ProjectionStorageUnavailable("Message facet order is invalid.")
            for row in rows:
                image = row.image_facet
                if image is None:
                    continue
                require_message_image_evidence(
                    self.__source,
                    source=self.__source.messages.get(row.message_id),
                    facet={
                        "source_plugin_id": self.__generation.source_plugin_id,
                        "facet_id": image.facet_id,
                        "facet_declaration_digest": image.facet_declaration_digest,
                    },
                    evidence={
                        "evidence_type_id": "relevance.material.raster_image.v1",
                        "evidence_digest": image.material_evidence_digest,
                    },
                    source_plugin_id=self.__generation.source_plugin_id,
                    semantic_facets=self.__owner._semantic_facets,
                )
            self.__rows += len(rows)
            return rows

        return self.__invoke(read)


class _RecordQuerySnapshot:
    __slots__ = ("__owner", "__source", "__generation", "__active", "__failed", "__rows", "__count")

    def __init__(self, owner, source, generation):
        self.__owner, self.__source, self.__generation = owner, source, generation
        self.__active, self.__failed, self.__rows = True, False, 0
        self.__count = None

    def _require_clean(self):
        self.__owner._require_live()
        if not self.__active or self.__failed:
            raise ProjectionStorageUnavailable("Record query snapshot is unavailable.")

    def _revoke(self):
        self.__active, self.__source = False, None

    def __invoke(self, read):
        try:
            self._require_clean()
            result = read()
            self._require_clean()
            return result
        except BaseException:
            self.__failed = True
            raise

    def generation(self):
        return self.__invoke(lambda: self.__generation)

    def vector_count(self):
        def count():
            if self.__count is None:
                self.__count = self.__source.session.record_vectors.count(
                    job_id=self.__generation.promoted.job_id,
                )
                if type(self.__count) is not int or not 0 <= self.__count < 2**63:
                    raise ProjectionStorageUnavailable("Record vector count is invalid.")
            return self.__count

        return self.__invoke(count)

    def record_vectors(self, *, after=None):
        def read():
            if self.vector_count() > 4096 or self.__rows >= 4096:
                raise ProjectionStorageUnavailable("Record exact-read bound exceeded.")
            rows = self.__source.session.record_vectors.read_page(
                job_id=self.__generation.promoted.job_id,
                after=after,
            )
            facets = {
                (facet.facet_id, facet.facet_declaration_digest)
                for facet in self.__generation.facets.declarations
            }
            if (
                type(rows) is not tuple
                or len(rows) > 32
                or len(rows) > self.vector_count()
                or self.__rows + len(rows) > 4096
                or any(type(row) is not RecordVector for row in rows)
                or any(
                    (row.source.facet_id, row.source.facet_declaration_digest) not in facets
                    or len(row.vector_f32le) != self.__owner._space.dimensions * 4
                    for row in rows
                )
            ):
                raise ProjectionStorageUnavailable("Record vector page is invalid.")
            keys = tuple(row.source.key for row in rows)
            if keys != tuple(sorted(set(keys))) or (
                after is not None and any(key <= after for key in keys)
            ):
                raise ProjectionStorageUnavailable("Record vector page order is invalid.")
            self.__source.require_owned_records(tuple(row.source.record_id for row in rows))
            self.__rows += len(rows)
            return rows

        return self.__invoke(read)
