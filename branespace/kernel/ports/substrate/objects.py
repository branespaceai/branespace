from __future__ import annotations

from typing import Protocol

from branespace.kernel.domain.substrate.objects import (
    ObjectId,
    StoredObject,
)
from branespace.kernel.ports.substrate.transactions import TransactionScope


class ObjectStore(Protocol):
    def put(self, content: bytes) -> StoredObject: ...

    def get(self, object_id: ObjectId) -> bytes: ...

    def inspect(self, object_id: ObjectId) -> StoredObject: ...

    def exists(self, object_id: ObjectId) -> bool: ...


class StructuredContentStore(Protocol):
    """Structured brane content in the caller's selected database transaction.

    Message bodies, captured commands and versioned business documents are consumers.
    The owning service validates its schema and authorizes the brane. This port
    owns exact UTF-8 JSON content and database references, never physical files,
    permissions or arbitrary plugin SQL. The existing content hash is retained.
    Reads require the caller's coherent database snapshot. Missing content is an
    error, never authority to fall back to a file or another database.
    """

    def publish(
        self,
        *,
        brane_id: str,
        schema_id: str,
        content: bytes,
        scope: TransactionScope,
    ) -> StoredObject: ...

    def read(
        self,
        *,
        brane_id: str,
        schema_id: str,
        object_id: ObjectId,
        max_bytes: int,
    ) -> bytes | None:
        """Exact referenced content; None means it exceeds the caller's bound."""
        ...

    def inspect_reference(
        self, *, brane_id: str, schema_id: str, object_id: ObjectId
    ) -> StoredObject:
        """Reference-scoped metadata for bounded reads; does not verify body bytes."""
        ...

    def remove_references(self, *, brane_id: str, scope: TransactionScope) -> None:
        """Owner-authorized deletion; remove a body only after its last reference.

        Brane deletion is restricted until references are removed. No file-store
        or external effect is dispatched, and transaction rollback restores both.
        """
        ...
