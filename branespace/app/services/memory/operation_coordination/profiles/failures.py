"""Private failure helpers for Memory profile coordination."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager, suppress

__all__: tuple[str, ...] = ()

_UNAVAILABLE_REASON = "Memory profile coordination unavailable."


class _MemoryProfileCoordinationUnavailable(RuntimeError):
    """Fixed host-only failure for invalid Memory profile coordination."""


@contextmanager
def _revoke_on_profile_coordination_failure(owner: object) -> Iterator[None]:
    """Revoke before propagating host failures or sanitizing ordinary errors."""

    try:
        yield
    except _MemoryProfileCoordinationUnavailable:
        object.__getattribute__(owner, "_revoke")()
        raise
    except Exception:
        object.__getattribute__(owner, "_revoke")()
        raise _unavailable() from None
    except BaseException:
        object.__getattribute__(owner, "_revoke")()
        raise


def _revoke_failed_profile_coordination_no_raise(*owners: object) -> None:
    for owner in owners:
        with suppress(BaseException):
            object.__getattribute__(owner, "_revoke")()


def _unavailable() -> _MemoryProfileCoordinationUnavailable:
    return _MemoryProfileCoordinationUnavailable(_UNAVAILABLE_REASON)
