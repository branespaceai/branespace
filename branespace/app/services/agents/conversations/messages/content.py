"""Exact message content, scoped to its parent in the selected database."""

from dataclasses import dataclass, field

from branespace.kernel.domain.substrate.message_content import (
    MESSAGE_CONTENT_SCHEMA_ID,
    message_content_payload_from_bytes,
)
from branespace.kernel.domain.substrate.objects import (
    ObjectId,
    ObjectStoreIntegrityError,
    StoredObject,
)
from branespace.kernel.ports.substrate.objects import StructuredContentStore


@dataclass(frozen=True, slots=True)
class PreparedMessageContent:
    """In-memory bytes only; preparation neither persists nor accepts a message."""

    content: bytes = field(repr=False)

    def __post_init__(self):
        message_content_payload_from_bytes(self.content)

    @property
    def object_id(self) -> ObjectId:
        return ObjectId.from_bytes(self.content)

    @property
    def size_bytes(self) -> int:
        return len(self.content)


class MessageContentReader:
    """A caller-authorized message's body; a digest alone never selects content."""

    def __init__(self, store: StructuredContentStore, message_id: str):
        self._store = store
        self._message_id = message_id

    def inspect_metadata(self, object_id: ObjectId) -> StoredObject:
        return self._store.inspect_reference(
            brane_id=self._message_id, schema_id=MESSAGE_CONTENT_SCHEMA_ID, object_id=object_id
        )

    def get_bounded(self, object_id: ObjectId, *, max_bytes: int) -> bytes | None:
        return self._store.read(
            brane_id=self._message_id,
            schema_id=MESSAGE_CONTENT_SCHEMA_ID,
            object_id=object_id,
            max_bytes=max_bytes,
        )

    def get(self, object_id: ObjectId) -> bytes:
        content = self.get_bounded(object_id, max_bytes=2**31 - 1)
        if content is None:
            raise ObjectStoreIntegrityError("Message content exceeds its supported size.")
        return content

    def inspect(self, object_id: ObjectId) -> StoredObject:
        return StoredObject(object_id, len(self.get(object_id)))
