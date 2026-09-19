"""Typed private bridge to Memory generation-fence persistence."""

from __future__ import annotations

from contextlib import suppress
from pathlib import Path
from typing import NoReturn

from branespace.data_layer.sqlite.extensions.plugins.active_generation_fences import (
    SQLiteMemoryActiveGenerationFenceCustody,
    acquire_memory_active_generation_exclusive_scope_fence,
)

_FENCE_GUARD = object()
_FENCE_UNAVAILABLE = "Memory active-generation writer fence unavailable."


class _MemoryActiveGenerationScopeWriterFence:
    """Opaque application custody over one exact lower-layer scope fence."""

    __slots__ = ("__custody",)

    def __init__(
        self,
        *,
        _guard: object,
        custody: SQLiteMemoryActiveGenerationFenceCustody,
    ) -> None:
        if (
            _guard is not _FENCE_GUARD
            or type(custody) is not SQLiteMemoryActiveGenerationFenceCustody
        ):
            raise TypeError(_FENCE_UNAVAILABLE)
        custody._require_active()
        self.__custody = custody

    def _require_active(self) -> None:
        self.__custody._require_active()

    def release(self) -> None:
        self.__custody.release()

    def __copy__(self) -> NoReturn:
        raise TypeError(_FENCE_UNAVAILABLE)

    def __deepcopy__(self, _memo: object) -> NoReturn:
        raise TypeError(_FENCE_UNAVAILABLE)

    def __reduce__(self) -> NoReturn:
        raise TypeError(_FENCE_UNAVAILABLE)

    def __reduce_ex__(self, _protocol: int) -> NoReturn:
        raise TypeError(_FENCE_UNAVAILABLE)

    def __repr__(self) -> str:
        return "<Memory active-generation scope writer fence>"


def _acquire_memory_active_generation_scope_writer_fence(
    *,
    app_home: Path,
    provider_plugin_id: str,
    memory_scope_id: str,
) -> _MemoryActiveGenerationScopeWriterFence:
    """Acquire one typed writer fence without leaking SQLite custody upward."""

    custody: SQLiteMemoryActiveGenerationFenceCustody | None = None
    try:
        custody = acquire_memory_active_generation_exclusive_scope_fence(
            app_home=app_home,
            provider_plugin_id=provider_plugin_id,
            memory_scope_id=memory_scope_id,
        )
        return _MemoryActiveGenerationScopeWriterFence(
            _guard=_FENCE_GUARD,
            custody=custody,
        )
    except BaseException:
        if custody is not None:
            with suppress(BaseException):
                custody.release()
        raise


__all__: tuple[str, ...] = ()
