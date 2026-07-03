from __future__ import annotations


class RuntimeConnectionResolutionError(RuntimeError):
    """Raised when an invocation-scoped runtime connection cannot be used."""
