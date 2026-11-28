"""Scoped selected-store view for one reacquired Memory rebuild Job."""

from dataclasses import dataclass

from branespace.app.services.agents.tools.preparation.storage import runtime_storage_provider
from branespace.kernel.domain.memory.revectorization_jobs import (
    MemoryRevectorizeJobAuthorizationState as State,
)
from branespace.kernel.domain.models.model_embedding import ModelEmbeddingVectorSpace
from branespace.kernel.ports.memory.corpus import MemoryCorpusGeneration, MemoryCorpusOwner
from branespace.kernel.ports.memory.rebuild import MemoryRebuildCandidate, MemoryRebuildRecord

from .corpus_controller import _SelectedMemoryTransactionController
from .corpus_view import unavailable
from .dtos import MemoryProviderDatabaseSessionMode as Mode


class _RebuildView:
    __slots__ = ("__dispatch",)

    def __init__(self, dispatch):
        self.__dispatch = dispatch

    def snapshot(self):
        return self.__dispatch("snapshot")

    def begin(self, *, target_generation_pin):
        return self.__dispatch("begin", target_generation_pin=target_generation_pin)

    def read_page(self, *, expected, limit=8):
        return self.__dispatch("read_page", expected=expected, limit=limit)

    def commit_page(self, *, expected, page, vectors):
        return self.__dispatch("commit_page", expected=expected, page=page, vectors=vectors)

    def ready(self, *, expected):
        return self.__dispatch("ready", expected=expected)

    def promote(self):
        return self.__dispatch("promote")

    def confirm_promoted(self):
        return self.__dispatch("confirm_promoted")

    def abandon(self):
        return self.__dispatch("abandon")

    def __repr__(self):
        return "<scoped Memory rebuild transaction>"


class SelectedMemoryRebuildController(_SelectedMemoryTransactionController):
    _view_type = _RebuildView

    def __init__(
        self, *, binding, storage_provider, require_authority, require_session_authority=None
    ):
        if type(binding) is not MemoryRebuildOperationBinding:
            raise unavailable()
        self._binding = binding
        acquired = binding.attempt.acquisition.authorization_record
        self._owner = MemoryCorpusOwner(acquired.provider_plugin_id, acquired.memory_scope_id)
        self._job_id = acquired.job_id
        self._target = ModelEmbeddingVectorSpace.from_payload(
            binding.attempt.target_vector_space.payload
        )
        self._read_batch = None
        self._on_read_page = binding.on_read_page
        self._on_stage_commit_page = binding.on_stage_commit_page
        self._on_commit_page = binding.on_commit_page
        super().__init__(
            storage_provider=storage_provider,
            mode=Mode.WRITE,
            require_authority=require_authority,
            require_session_authority=require_session_authority,
        )

    def _admit(self, session, action):
        # Import lazily: the context retains the exact database-operation type.
        from ..revectorizations.provider.checkpoints import _require_exact_current_job_authorization

        attempt = self._binding.attempt
        record = session.memory_authorizations.get(self._job_id)
        _require_exact_current_job_authorization(
            attempt=attempt,
            job=session.runtime.get_job(self._job_id),
            record=record,
        )
        permitted = {
            "begin": ({"build"}, State.ACTIVE),
            "read_page": ({"build"}, State.ACTIVE),
            "commit_page": ({"build"}, State.ACTIVE),
            "ready": ({"build"}, State.ACTIVE),
            "promote": ({"build", "cutover_reconciliation"}, State.CUTOVER_RESERVED),
            "confirm_promoted": ({"promotion_reconciliation"}, State.CUTOVER_RESERVED),
            "abandon": ({"cancel_reconciliation"}, State.CANCEL_REQUESTED),
        }
        if action != "snapshot":
            phases, state = permitted[action]
            if attempt.phase.value not in phases or record.state is not state:
                raise unavailable()

    def _generation(self, store):
        snapshot = store.snapshot(owner=self._owner)
        generation = snapshot.generation
        attempt = self._binding.attempt
        identity = (
            attempt.target_vector_space
            if attempt.active_generation_role.value == "target_active"
            else attempt.source_vector_space
        )
        if generation is None or (
            generation.vector_space.payload["provider_id"],
            generation.vector_space.model_id,
            generation.vector_space.payload["schema_id"],
            generation.vector_space.digest,
        ) != (identity.provider_id, identity.model_id, identity.schema_id, identity.digest):
            raise unavailable()
        return snapshot

    def _dispatch(self, session, scope, action, **kwargs):
        self._admit(session, action)
        store, attempt = session.memory_corpus, self._binding.attempt
        snapshot = self._generation(store)
        if action == "snapshot":
            return snapshot
        expected = kwargs.get("expected")
        if expected is not None and (
            type(expected) is not MemoryRebuildRecord
            or expected.job_id != self._job_id
            or expected.target.vector_space != self._target
            or expected.target.desired_settings_revision
            != attempt.desired_embedding_settings_revision
            or expected.source != snapshot.generation
        ):
            raise unavailable()
        arguments = dict(owner=self._owner, scope=scope)
        if action == "begin":
            return store.begin_rebuild(
                **arguments,
                job_id=self._job_id,
                source_generation_pin=snapshot.generation.generation_pin,
                target=MemoryCorpusGeneration(
                    kwargs["target_generation_pin"],
                    self._target,
                    attempt.desired_embedding_settings_revision,
                ),
            )
        if action == "read_page":
            page = store.read_rebuild_page(**arguments, **kwargs)
            self._read_batch = (expected, page)
            if self._on_read_page is not None:
                self._on_read_page(page, expected_cursor=expected.cursor)
            return page
        if action == "commit_page":
            if self._read_batch != (expected, kwargs["page"]):
                raise unavailable()
            result = store.commit_rebuild_page(**arguments, **kwargs)
            if self._on_commit_page is not None:
                page = kwargs["page"]
                committed_items = (
                    tuple((item.memory_id, item.revision) for item in page)
                    if type(page) is tuple
                    and all(type(item) is MemoryRebuildCandidate for item in page)
                    else None
                )
                if self._on_stage_commit_page is not None:
                    self._on_stage_commit_page(committed_items, expected_cursor=expected.cursor)
                try:
                    self._on_commit_page(session, scope)
                finally:
                    if self._on_stage_commit_page is not None:
                        self._on_stage_commit_page(None, expected_cursor=None)
            self._read_batch = None
            return result
        if action == "ready":
            return store.ready_rebuild(**arguments, **kwargs)
        if action == "promote":
            return store.promote_rebuild(**arguments, job_id=self._job_id)
        if action == "confirm_promoted":
            return store.verify_rebuild_promoted(owner=self._owner, job_id=self._job_id)
        if action == "abandon":
            return store.abandon_rebuild(
                **arguments,
                job_id=self._job_id,
                source_generation_pin=snapshot.generation.generation_pin,
            )
        raise unavailable()


@dataclass(frozen=True, slots=True, repr=False)
class MemoryRebuildOperationBinding:
    attempt: object
    on_commit_page: object = None
    on_read_page: object = None
    on_stage_commit_page: object = None

    def open(self, prepared, *, require_authority, require_session_authority=None):
        from ..revectorizations.execution.reacquisition import (
            _MemoryRevectorizationReacquiredProviderAttempt,
        )

        if (
            type(self.attempt) is not _MemoryRevectorizationReacquiredProviderAttempt
            or prepared is not self.attempt.prepared_database
        ):
            raise unavailable()
        return SelectedMemoryRebuildController(
            binding=self,
            storage_provider=runtime_storage_provider(
                prepared._app_home, prepared._mounted_runtime.loading_result
            ),
            require_authority=require_authority,
            require_session_authority=require_session_authority,
        ).__enter__()
