"""Bounded inert input descriptions for native Core storage setup.

These fields describe non-secret destination values, not code, SQL or credential
authority. The admitted adapter still validates its complete destination.
"""

from branespace.kernel.ports.infrastructure.setup_fields import (
    StorageSetupField,
    storage_setup_fields,
)

__all__ = (
    "StorageSetupField",
    "storage_setup_fields",
)
