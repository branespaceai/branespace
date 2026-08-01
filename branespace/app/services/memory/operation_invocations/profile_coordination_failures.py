"""Private failure helpers for Memory profile coordination."""

from __future__ import annotations

from contextlib import suppress

__all__: tuple[str, ...] = ()

_UNAVAILABLE_REASON = "Memory profile coordination unavailable."


class _MemoryProfileCoordinationUnavailable(RuntimeError):
    """Fixed host-only failure for invalid Memory profile coordination."""


def _revoke_failed_profile_coordination_no_raise(*owners: object) -> None:
    for owner in owners:
        with suppress(BaseException):
            object.__getattribute__(owner, "_revoke")()


def _unavailable() -> _MemoryProfileCoordinationUnavailable:
    return _MemoryProfileCoordinationUnavailable(_UNAVAILABLE_REASON)
