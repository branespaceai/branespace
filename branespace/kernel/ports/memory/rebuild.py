"""Persistence facts for the existing plugin-owned Memory rebuild lifecycle."""

from dataclasses import dataclass
from typing import Literal

from .corpus import MemoryCorpusGeneration


@dataclass(frozen=True, slots=True, repr=False)
class MemoryRebuildRecord:
    job_id: str
    source: MemoryCorpusGeneration
    target: MemoryCorpusGeneration
    state: Literal["building", "ready", "promoted", "abandoned"]
    source_high_water: int
    checkpoint_sequence: int
    last_memory_id: str | None
    promotion_high_water: int | None

    @property
    def cursor(self) -> tuple[int, str]:
        return self.checkpoint_sequence, self.last_memory_id or ""


@dataclass(frozen=True, slots=True, repr=False)
class MemoryRebuildCandidate:
    mutation_sequence: int
    memory_id: str
    revision: int
    proposition: str

    @property
    def cursor(self) -> tuple[int, str]:
        return self.mutation_sequence, self.memory_id
