"""Opaque exact retained-result receipt for the selected-v2 local CLI fence."""

from __future__ import annotations

from typing import NoReturn

_RECEIPT_GUARD = object()
_UNAVAILABLE = "selected v2 local.cli result retention is unavailable."


class _RuntimeFenceResultRetainedReceipt:
    """Proof minted only after the exact destination retains its result."""

    __slots__ = ("_destination_binding", "_retention_binding", "_state", "_state_seal")
    __hash__ = None

    def __init__(
        self,
        *,
        _guard: object,
        state: object,
        retention_binding: object,
        destination_binding: object,
    ) -> None:
        from branespace.app.services.agent_runs.sequential.response_construction_local_cli_result_retention import (
            _ResultRetentionState,
        )

        if (
            _guard is not _RECEIPT_GUARD
            or type(state) is not _ResultRetentionState
            or retention_binding is not state._retention_binding
            or destination_binding is not state._destination_binding
        ):
            del _guard, state, retention_binding, destination_binding
            raise TypeError(_UNAVAILABLE) from None
        object.__setattr__(self, "_state", state)
        object.__setattr__(self, "_state_seal", state._state_seal)
        object.__setattr__(self, "_retention_binding", retention_binding)
        object.__setattr__(self, "_destination_binding", destination_binding)

    def __copy__(self) -> NoReturn:
        _raise_unavailable()

    def __deepcopy__(self, _memo: object) -> NoReturn:
        _raise_unavailable()

    def __reduce__(self) -> NoReturn:
        _raise_unavailable()

    def __reduce_ex__(self, _protocol: int) -> NoReturn:
        _raise_unavailable()

    def __setattr__(self, _name: str, _value: object) -> NoReturn:
        _raise_unavailable(AttributeError)

    def __repr__(self) -> str:
        return "<selected v2 local.cli result-retained receipt>"


def _raise_unavailable(error_type: type[BaseException] = TypeError) -> NoReturn:
    raise error_type(_UNAVAILABLE) from None


__all__: tuple[str, ...] = ()
