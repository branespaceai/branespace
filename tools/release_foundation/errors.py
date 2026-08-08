"""Leaf release-tooling exceptions shared without package initialization cycles."""


class ReleaseValidationError(RuntimeError):
    """Raised when release inputs, execution, or publication are invalid."""


__all__ = ["ReleaseValidationError"]
