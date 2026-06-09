from __future__ import annotations

from typing import Protocol

from branespace.kernel.domain.objects import ObjectId, StoredObject


class ObjectStore(Protocol):
    def put(self, content: bytes) -> StoredObject: ...

    def get(self, object_id: ObjectId) -> bytes: ...

    def exists(self, object_id: ObjectId) -> bool: ...
