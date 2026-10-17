"""Job-bound Memory rebuild access. No owner, SQL, path or DDL arguments."""

from typing import Protocol

from branespace.kernel.ports.memory.rebuild import MemoryRebuildCandidate, MemoryRebuildRecord

from .corpus_v1 import MemoryCorpusSnapshot

__all__ = ("MemoryRebuildCandidate", "MemoryRebuildRecord", "MemoryRebuildTransaction")


class MemoryRebuildTransaction(Protocol):
    def snapshot(self) -> MemoryCorpusSnapshot: ...
    def begin(self, *, target_generation_pin: str) -> MemoryRebuildRecord: ...
    def read_page(
        self, *, expected: MemoryRebuildRecord, limit: int = 8
    ) -> tuple[MemoryRebuildCandidate, ...]: ...
    def commit_page(
        self,
        *,
        expected: MemoryRebuildRecord,
        page: tuple[MemoryRebuildCandidate, ...],
        vectors: tuple[bytes, ...],
    ) -> MemoryRebuildRecord: ...
    def ready(self, *, expected: MemoryRebuildRecord) -> MemoryRebuildRecord: ...
    def promote(self) -> MemoryRebuildRecord: ...
    def confirm_promoted(self) -> MemoryRebuildRecord: ...
    def abandon(self) -> MemoryRebuildRecord | None: ...
