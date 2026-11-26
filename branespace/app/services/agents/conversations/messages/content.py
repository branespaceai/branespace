"""Exact message content, scoped to its parent in the selected database."""

from contextlib import contextmanager
from dataclasses import dataclass, field
from hashlib import sha256

from branespace.kernel.domain.substrate.message_content import (
    MESSAGE_CONTENT_SCHEMA_ID,
    message_content_payload_from_bytes,
)
from branespace.kernel.domain.substrate.objects import (
    MAX_CONTENT_BATCH_ITEM_BYTES,
    MAX_CONTENT_BATCH_ITEMS,
    MAX_CONTENT_SET_ITEMS,
    ObjectId,
    ObjectStoreIntegrityError,
    StoredObject,
    StructuredContentReadRequest,
    StructuredContentReadResult,
    StructuredContentReadState,
)
from branespace.kernel.ports.substrate.objects import StructuredContentStore
from branespace.kernel.ports.substrate.transactions import TransactionScopeError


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


class MessageContentDecode:
    """One walk's bounded pure decodes, keyed by freshly acquired complete bytes.

    This object belongs to the caller's stack, never a service, storage owner or
    prompt cache. Each message still proves its own current reference and graph.
    """

    def __init__(self):
        self._blocks, self._bytes = {}, 0
        self._summaries = {}

    def blocks(self, content):
        if content in self._blocks:
            return self._blocks[content]
        blocks = tuple(
            block["text"] for block in message_content_payload_from_bytes(content)["blocks"]
        )
        if len(self._blocks) < 64 and self._bytes + len(content) <= 1024 * 1024:
            self._blocks[content] = blocks
            self._bytes += len(content)
        return blocks

    def summary(self, content):
        """Derive text evidence once per exact body in this one authorized walk."""
        previous = self._summaries.get(content)
        if previous is not None:
            return previous
        blocks = self.blocks(content)
        text = "\n\n".join(blocks)
        encoded = text.encode("utf-8")
        value = (
            blocks,
            (len(text), len(encoded), sha256(encoded).hexdigest()),
            sum(map(len, blocks)),
        )
        if content in self._blocks:
            self._summaries[content] = value
        return value


_SCALAR_MESSAGE_READ = MessageContentReader.get_bounded


def _same_reader(actual, original):
    return getattr(actual, "__self__", None) is getattr(original, "__self__", None) and getattr(
        actual, "__func__", actual
    ) is getattr(original, "__func__", original)


class _MessageContentBatch:
    """One ordered authorized walk; no lookup, replay or lifetime beyond its context."""

    def __init__(self, store, requests):
        self._store, self._requests = store, requests
        self._scalar, self._batch = store.read, store.read_batch
        self._set = getattr(store, "read_set", None)
        self._index = self._stop = 0
        self._pending = None
        self._disabled = self._closed = False

    def _discard(self):
        pending, self._pending = self._pending, None
        if pending is not None:
            close = getattr(pending, "close", None)
            if callable(close):
                close()

    def close(self):
        self._closed = True
        self._requests = ()
        self._discard()

    def inspect_reference(self, **values):
        if self._closed:
            raise TransactionScopeError("Message content batch is closed.")
        return self._store.inspect_reference(**values)

    def read(self, *, brane_id, schema_id, object_id, max_bytes):
        if self._closed:
            raise TransactionScopeError("Message content batch is closed.")
        values = dict(
            brane_id=brane_id, schema_id=schema_id, object_id=object_id, max_bytes=max_bytes
        )
        selected = self._requests[self._index] if self._index < len(self._requests) else None
        if (
            self._disabled
            or selected is None
            or (brane_id, schema_id, object_id)
            != (selected.brane_id, selected.schema_id, selected.object_id)
            or type(max_bytes) is not int
            or max_bytes < MAX_CONTENT_BATCH_ITEM_BYTES
            or MessageContentReader.get_bounded is not _SCALAR_MESSAGE_READ
            or not _same_reader(self._store.read, self._scalar)
            or not _same_reader(getattr(self._store, "read_set", None), self._set)
            or not _same_reader(getattr(self._store, "read_batch", None), self._batch)
        ):
            self._disabled = True
            self._discard()
            return self._store.read(**values)
        if self._pending is None:
            size = MAX_CONTENT_SET_ITEMS if callable(self._set) else MAX_CONTENT_BATCH_ITEMS
            remaining = self._requests[self._index : self._index + size]
            if len(remaining) == 1:
                self._index += 1
                return self._store.read(**values)
            read = self._set if callable(self._set) else self._batch
            pending = read(remaining, max_bytes=MAX_CONTENT_BATCH_ITEM_BYTES)
            if pending is None:
                self._disabled = True
                return self._store.read(**values)
            self._pending, self._stop = iter(pending), self._index + len(remaining)
        result = next(self._pending, None)
        if type(result) is not StructuredContentReadResult or result.request != selected:
            raise ObjectStoreIntegrityError("Message content batch differs from its selectors.")
        self._index += 1
        if self._index == self._stop:
            if next(self._pending, None) is not None:
                raise ObjectStoreIntegrityError("Message content batch exceeds its selectors.")
            self._discard()
        if result.state is StructuredContentReadState.TOO_LARGE:
            return self._store.read(**values)
        return result.resolve()


@contextmanager
def message_content_batch(store, selectors):
    """Probe small bodies after caller authorization; preserve scalar reader hooks.

    Each selector is (message_id, object_id). No bytes are read on construction.
    Large bodies use their original bound only when the consumer reaches them.
    """
    if (
        type(selectors) is not tuple
        or len(selectors) < 2
        or MessageContentReader.get_bounded is not _SCALAR_MESSAGE_READ
        or not callable(getattr(store, "read_batch", None))
    ):
        yield store
        return
    try:
        requests = tuple(
            StructuredContentReadRequest(identity, MESSAGE_CONTENT_SCHEMA_ID, ObjectId(value))
            for identity, value in selectors
        )
    except TypeError, ValueError:
        # A malformed later selector must still fail at its original scalar call.
        yield store
        return
    selected = _MessageContentBatch(store, requests)
    try:
        yield selected
    finally:
        selected.close()
