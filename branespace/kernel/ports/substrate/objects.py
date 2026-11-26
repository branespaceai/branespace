from __future__ import annotations

from collections.abc import Iterator
from typing import Protocol

from branespace.kernel.domain.substrate.objects import (
    ObjectId,
    StoredObject,
    StructuredContentReadRequest,
    StructuredContentReadResult,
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


class StructuredContentBatchStore(Protocol):
    """Optional bounded read composition in the caller's original read snapshot.

    At most 16 full selectors and 64 KiB per body are probed. Results retain
    input order and duplicates, and each iterator step checks the original read
    lifetime. No cursor or native locator escapes. Content failures are per
    selector so a caller can stop before an unconsumed suffix; native failures
    still abort the read. None means the scalar/custom reader must be used.
    The caller authorizes every selector before invoking this port. This is not
    a content grant, a cross-snapshot cache or a replacement for release checks.
    """

    def read_batch(
        self, requests: tuple[StructuredContentReadRequest, ...], *, max_bytes: int
    ) -> Iterator[StructuredContentReadResult] | None: ...

    def read_set(
        self, requests: tuple[StructuredContentReadRequest, ...], *, max_bytes: int
    ) -> tuple[StructuredContentReadResult, ...] | None:
        """Eager facts from one reader/writer, bounded to 512 selectors/64 KiB each.

        All selectors must be authorized before acquisition. The complete set is
        read and verified before return; no cursor, callbacks or deferred reads
        escape. Its owning host stage discards the values before leaving scope.
        This does not change the lazy read_batch contract or release authority.
        """
        ...
