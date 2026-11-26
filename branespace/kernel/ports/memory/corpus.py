"""Typed custody of a plugin's Memory corpus in the selected instance database.

These values carry persistence facts, never SQL, model choice, ranking policy or
permission. Application composition must bind the owner and current authority
before exposing a scoped facade to a plugin.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal, Protocol

from branespace.kernel.domain.models.model_embedding import ModelEmbeddingVectorSpace
from branespace.kernel.ports.substrate.transactions import TransactionScope

if TYPE_CHECKING:
    from .rebuild import MemoryRebuildCandidate, MemoryRebuildRecord


class MemoryCorpusStorageError(RuntimeError):
    """Sanitized conflict or malformed corpus fact."""


def require_identifier(value: str, *, limit: int = 255) -> None:
    if (
        type(value) is not str
        or not 1 <= len(value.encode("utf-8")) <= limit
        or any(ord(c) < 32 for c in value)
    ):
        raise MemoryCorpusStorageError("Memory corpus identity is invalid.")


@dataclass(frozen=True, slots=True, repr=False)
class MemoryCorpusOwner:
    plugin_id: str
    memory_scope_id: str

    def __post_init__(self):
        require_identifier(self.plugin_id, limit=512)
        require_identifier(self.memory_scope_id)


@dataclass(frozen=True, slots=True, repr=False)
class MemoryObservationIdentity:
    observation_id: str
    operation_binding_digest: str
    causal_exclusion_id: str

    def __post_init__(self):
        require_identifier(self.observation_id)
        require_identifier(self.causal_exclusion_id)
        digest = self.operation_binding_digest
        if (
            type(digest) is not str
            or len(digest) != 71
            or not digest.startswith("sha256:")
            or any(c not in "0123456789abcdef" for c in digest[7:])
        ):
            raise MemoryCorpusStorageError("Memory observation binding is invalid.")


@dataclass(frozen=True, slots=True, repr=False)
class MemoryCorpusGeneration:
    generation_pin: str
    vector_space: ModelEmbeddingVectorSpace
    desired_settings_revision: str

    def __post_init__(self):
        require_identifier(self.generation_pin)
        require_identifier(self.desired_settings_revision)
        if type(self.vector_space) is not ModelEmbeddingVectorSpace:
            raise MemoryCorpusStorageError("Memory vector space is invalid.")


@dataclass(frozen=True, slots=True, repr=False)
class MemoryRetainedItem:
    memory_id: str
    revision: int
    proposition: str
    vector_f32le: bytes

    def __post_init__(self):
        require_identifier(self.memory_id)
        if type(self.revision) is not int or not 1 <= self.revision <= 9_007_199_254_740_991:
            raise MemoryCorpusStorageError("Memory revision is invalid.")
        if type(self.proposition) is not str or not 1 <= len(self.proposition) <= 8192:
            raise MemoryCorpusStorageError("Memory proposition is invalid.")
        if type(self.vector_f32le) is not bytes or not 4 <= len(self.vector_f32le) <= 32768:
            raise MemoryCorpusStorageError("Memory vector bytes are invalid.")


@dataclass(frozen=True, slots=True, repr=False)
class MemoryObservationReceipt:
    identity: MemoryObservationIdentity
    disposition: Literal["reserved", "retained", "declined"]
    generation_pin: str | None
    items: tuple[MemoryRetainedItem, ...]


@dataclass(frozen=True, slots=True, repr=False)
class MemoryCorpusSnapshot:
    generation: MemoryCorpusGeneration | None
    high_water_sequence: int


@dataclass(frozen=True, slots=True, repr=False)
class MemoryRecallCandidate:
    mutation_sequence: int
    causal_exclusion_id: str
    item: MemoryRetainedItem

    @property
    def cursor(self) -> tuple[int, str]:
        return self.mutation_sequence, self.item.memory_id


@dataclass(frozen=True, slots=True)
class MemoryNativeSearchProfile:
    """Inert identity of the promoted native index; no schema or SQL authority."""

    index_kind_id: str
    index_kind_digest: str
    algorithm: str
    representation: str
    metric: str

    def __post_init__(self):
        import re

        if (
            any(
                type(v) is not str
                for v in (
                    self.index_kind_id,
                    self.index_kind_digest,
                    self.algorithm,
                    self.representation,
                    self.metric,
                )
            )
            or re.fullmatch(r"[a-z][a-z0-9._-]{0,127}", self.index_kind_id) is None
            or re.fullmatch(r"sha256:[0-9a-f]{64}", self.index_kind_digest) is None
            or re.fullmatch(r"[a-z][a-z0-9._-]{0,127}", self.algorithm) is None
            or self.representation != "float32"
            or self.metric != "cosine"
        ):
            raise MemoryCorpusStorageError("Memory native search profile is invalid.")


@dataclass(frozen=True, slots=True, repr=False)
class MemoryManagedItem:
    memory_id: str
    memory_scope_id: str
    revision: int
    retained_sequence: int
    proposition: str


@dataclass(frozen=True, slots=True, repr=False)
class MemoryForgetAction:
    action_id: str
    memory_id: str
    expected_revision: int

    def __post_init__(self):
        from uuid import UUID

        require_identifier(self.action_id)
        require_identifier(self.memory_id)
        if str(UUID(self.action_id)) != self.action_id or (
            type(self.expected_revision) is not int
            or not 1 <= self.expected_revision <= 9_007_199_254_740_991
        ):
            raise MemoryCorpusStorageError("Memory forget coordinates are invalid.")


@dataclass(frozen=True, slots=True, repr=False)
class MemoryForgetState:
    replayed_outcome: str | None
    current_revision: int | None
    forgotten_revision: int | None
    rebuild_phase: str | None


class MemoryCorpusStore(Protocol):
    def snapshot(self, *, owner: MemoryCorpusOwner) -> MemoryCorpusSnapshot: ...

    def read_receipt(
        self, *, owner: MemoryCorpusOwner, observation_id: str
    ) -> MemoryObservationReceipt | None: ...

    def reserve(
        self,
        *,
        owner: MemoryCorpusOwner,
        observation: MemoryObservationIdentity,
        expected_generation_pin: str | None,
        scope: TransactionScope,
    ) -> MemoryObservationReceipt: ...

    def decline(
        self,
        *,
        owner: MemoryCorpusOwner,
        observation: MemoryObservationIdentity,
        expected_generation_pin: str | None,
        scope: TransactionScope,
    ) -> MemoryObservationReceipt: ...

    def retain(
        self,
        *,
        owner: MemoryCorpusOwner,
        observation: MemoryObservationIdentity,
        expected_generation_pin: str | None,
        generation: MemoryCorpusGeneration,
        items: tuple[MemoryRetainedItem, ...],
        scope: TransactionScope,
    ) -> MemoryObservationReceipt: ...

    def retain_new(
        self,
        *,
        owner: MemoryCorpusOwner,
        observation: MemoryObservationIdentity,
        expected_generation_pin: str | None,
        generation: MemoryCorpusGeneration,
        items: tuple[MemoryRetainedItem, ...],
        equivalent_wordings: tuple[tuple[str, ...], ...],
        scope: TransactionScope,
    ) -> MemoryObservationReceipt: ...

    def read_page(
        self,
        *,
        owner: MemoryCorpusOwner,
        generation_pin: str,
        high_water_sequence: int,
        exclude_causal_id: str,
        after: tuple[int, str] | None = None,
        limit: int = 8,
    ) -> tuple[MemoryRecallCandidate, ...]: ...

    def native_search_profile(
        self, *, owner: MemoryCorpusOwner, generation_pin: str
    ) -> MemoryNativeSearchProfile | None:
        """None only for a generation with no native preparation intent."""
        ...

    def search_native(
        self,
        *,
        owner: MemoryCorpusOwner,
        generation_pin: str,
        high_water_sequence: int,
        exclude_causal_id: str,
        profile: MemoryNativeSearchProfile,
        query_f32le: bytes,
        limit: int = 32,
    ) -> tuple[MemoryRecallCandidate, ...]:
        """Nominate bounded eligible candidates; the plugin owns exact ranking.

        Owner, active generation, high water, current revision, tombstone and
        causal exclusion constrain native nomination before its candidate limit.
        An unavailable or changed index raises; no implicit exact-scan fallback.
        """
        ...

    def query_items(
        self, *, plugin_id: str, before: tuple[int, str] | None = None, limit: int = 51
    ) -> tuple[MemoryManagedItem, ...]: ...

    def forget_state(
        self, *, owner: MemoryCorpusOwner, action: MemoryForgetAction, scope: TransactionScope
    ) -> MemoryForgetState: ...

    def record_forget(
        self,
        *,
        owner: MemoryCorpusOwner,
        action: MemoryForgetAction,
        outcome: str,
        scope: TransactionScope,
    ) -> str: ...

    def set_write_fence(
        self, *, owner: MemoryCorpusOwner, job_id: str, phase: str, scope: TransactionScope
    ) -> None: ...

    def clear_write_fence(
        self, *, owner: MemoryCorpusOwner, job_id: str, scope: TransactionScope
    ) -> None: ...

    def read_rebuild(
        self, *, owner: MemoryCorpusOwner, job_id: str
    ) -> MemoryRebuildRecord | None: ...

    def begin_rebuild(
        self,
        *,
        owner: MemoryCorpusOwner,
        job_id: str,
        source_generation_pin: str,
        target: MemoryCorpusGeneration,
        scope: TransactionScope,
    ) -> MemoryRebuildRecord: ...

    def read_rebuild_page(
        self,
        *,
        owner: MemoryCorpusOwner,
        expected: MemoryRebuildRecord,
        limit: int = 8,
        scope: TransactionScope,
    ) -> tuple[MemoryRebuildCandidate, ...]: ...

    def commit_rebuild_page(
        self,
        *,
        owner: MemoryCorpusOwner,
        expected: MemoryRebuildRecord,
        page: tuple[MemoryRebuildCandidate, ...],
        vectors: tuple[bytes, ...],
        scope: TransactionScope,
    ) -> MemoryRebuildRecord: ...

    def ready_rebuild(
        self,
        *,
        owner: MemoryCorpusOwner,
        expected: MemoryRebuildRecord,
        scope: TransactionScope,
    ) -> MemoryRebuildRecord: ...

    def promote_rebuild(
        self,
        *,
        owner: MemoryCorpusOwner,
        job_id: str,
        scope: TransactionScope,
    ) -> MemoryRebuildRecord: ...

    def verify_rebuild_promoted(
        self,
        *,
        owner: MemoryCorpusOwner,
        job_id: str,
    ) -> MemoryRebuildRecord: ...

    def abandon_rebuild(
        self,
        *,
        owner: MemoryCorpusOwner,
        job_id: str,
        source_generation_pin: str,
        scope: TransactionScope,
    ) -> MemoryRebuildRecord | None: ...
