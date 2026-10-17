"""Typed provider-owned Memory management without SQL or owner selection."""

from collections.abc import Callable
from typing import Protocol, TypeVar

from branespace.kernel.ports.memory.corpus import MemoryForgetState, MemoryManagedItem

__all__ = (
    "MemoryForgetState",
    "MemoryManagedItem",
    "MemoryManagerTransaction",
    "MemoryManagerContext",
)
_Result = TypeVar("_Result")


class MemoryManagerTransaction(Protocol):
    def query_items(
        self, *, before: tuple[int, str] | None = None, limit: int = 51
    ) -> tuple[MemoryManagedItem, ...]: ...

    def forget_state(self) -> MemoryForgetState: ...

    def record_forget(self, *, outcome: str) -> str: ...


class MemoryManagerContext(Protocol):
    def with_transaction(self, work: Callable[[MemoryManagerTransaction], _Result]) -> _Result: ...
