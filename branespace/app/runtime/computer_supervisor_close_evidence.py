"""Private content-free completion evidence for one supervisor manager."""

from __future__ import annotations

from typing import Any, NoReturn

_CLOSE_EVIDENCE_GUARD = object()
_UNAVAILABLE = "computer supervisor close evidence is unavailable."


class _ComputerProviderSupervisorManagerCloseEvidence:
    __slots__ = ("_manager_seal",)
    __hash__ = None

    def __init__(self, *, _guard: object, manager_seal: object) -> None:
        if _guard is not _CLOSE_EVIDENCE_GUARD or type(manager_seal) is not object:
            del _guard, manager_seal
            raise TypeError(_UNAVAILABLE) from None
        object.__setattr__(self, "_manager_seal", manager_seal)

    def __copy__(self) -> NoReturn:
        raise TypeError(_UNAVAILABLE) from None

    def __deepcopy__(self, memo: dict[int, Any]) -> NoReturn:
        del memo
        raise TypeError(_UNAVAILABLE) from None

    def __reduce__(self) -> NoReturn:
        raise TypeError(_UNAVAILABLE) from None

    def __reduce_ex__(self, protocol: int) -> NoReturn:
        del protocol
        raise TypeError(_UNAVAILABLE) from None

    def __repr__(self) -> str:
        return "<computer supervisor close evidence>"

    def __setattr__(self, name: str, value: Any) -> NoReturn:
        del name, value
        raise AttributeError(_UNAVAILABLE) from None


def _mint_computer_provider_supervisor_manager_close_evidence(
    *,
    manager_seal: object,
) -> _ComputerProviderSupervisorManagerCloseEvidence:
    return _ComputerProviderSupervisorManagerCloseEvidence(
        _guard=_CLOSE_EVIDENCE_GUARD,
        manager_seal=manager_seal,
    )


__all__: tuple[str, ...] = ()
