"""Opaque identity token for selected-v2 Memory execution transfer."""

from __future__ import annotations

from typing import NoReturn

_TOKEN_GUARD = object()
_TOKEN_UNAVAILABLE = "selected v2 Memory execution transfer token is unavailable."


class _SequentialResponseConstructionMemoryExecutionTransferToken:
    __slots__ = ()
    __hash__ = None

    def __init__(self, *, _guard: object) -> None:
        if _guard is not _TOKEN_GUARD:
            raise TypeError(_TOKEN_UNAVAILABLE)

    def __copy__(self) -> NoReturn:
        raise TypeError(_TOKEN_UNAVAILABLE)

    def __deepcopy__(self, _memo: object) -> NoReturn:
        raise TypeError(_TOKEN_UNAVAILABLE)

    def __reduce__(self) -> NoReturn:
        raise TypeError(_TOKEN_UNAVAILABLE)

    def __reduce_ex__(self, _protocol: int) -> NoReturn:
        raise TypeError(_TOKEN_UNAVAILABLE)

    def __repr__(self) -> str:
        return "<selected v2 Memory execution transfer identity>"


def _mint_sequential_response_construction_memory_execution_transfer_token() -> (
    _SequentialResponseConstructionMemoryExecutionTransferToken
):
    return _SequentialResponseConstructionMemoryExecutionTransferToken(
        _guard=_TOKEN_GUARD,
    )


__all__: tuple[str, ...] = ()
