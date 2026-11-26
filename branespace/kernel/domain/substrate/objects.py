from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from enum import StrEnum

from branespace.kernel.domain.substrate.json_values import (
    json_object_without_duplicate_keys,
    validate_json_object,
)

SHA256_HEX_PATTERN = re.compile(r"^[0-9a-f]{64}$")


class ObjectValidationError(ValueError):
    """Raised when object domain data is malformed."""


class ObjectIdValidationError(ObjectValidationError):
    """Raised when an object id is not a valid SHA-256 hex digest."""


class ObjectNotFoundError(FileNotFoundError):
    """Raised when an object store cannot find an object by id."""


class ObjectStoreIntegrityError(ValueError):
    """Raised when stored bytes do not match their content address."""


@dataclass(frozen=True)
class ObjectId:
    value: str

    def __post_init__(self) -> None:
        if not isinstance(self.value, str):
            raise ObjectIdValidationError("object id must be a string.")
        if not SHA256_HEX_PATTERN.fullmatch(self.value):
            raise ObjectIdValidationError("object id must be a lowercase SHA-256 hex digest.")

    @classmethod
    def from_bytes(cls, content: bytes) -> ObjectId:
        if not isinstance(content, bytes):
            raise TypeError("object content must be bytes.")
        return cls(hashlib.sha256(content).hexdigest())

    def __str__(self) -> str:
        return self.value


@dataclass(frozen=True)
class StoredObject:
    object_id: ObjectId
    size_bytes: int

    def __post_init__(self) -> None:
        if not isinstance(self.object_id, ObjectId):
            raise ObjectValidationError("object_id must be an ObjectId.")
        if isinstance(self.size_bytes, bool) or not isinstance(self.size_bytes, int):
            raise ObjectValidationError("size_bytes must be an integer.")
        if self.size_bytes < 0:
            raise ObjectValidationError("size_bytes must not be negative.")


def structured_content_identity(content: bytes) -> tuple[StoredObject, str]:
    """Validate a structured body without reserializing or changing its hash.

    Physical file bytes do not use this contract. Message and domain-record
    owners remain responsible for their schemas; storage accepts only UTF-8 JSON
    objects with the existing finite-number, duplicate-key and nesting rules.
    """
    try:
        if type(content) is not bytes:
            raise ValueError
        text = content.decode("utf-8", errors="strict")
        value = json.loads(text, object_pairs_hook=json_object_without_duplicate_keys)
        validate_json_object(value)
    except TypeError, ValueError, RecursionError:
        raise ObjectValidationError(
            "Structured content must be a valid UTF-8 JSON object."
        ) from None
    return StoredObject(ObjectId.from_bytes(content), len(content)), text


def require_structured_content_reference(brane_id: str, schema_id: str) -> None:
    for value in (brane_id, schema_id):
        if (
            type(value) is not str
            or not 1 <= len(value) <= 512
            or value.strip() != value
            or "\x00" in value
        ):
            raise ObjectValidationError("Structured content reference is invalid.")


def require_content_read_limit(max_bytes: int) -> None:
    if type(max_bytes) is not int or not 1 <= max_bytes <= 2**31 - 1:
        raise ObjectValidationError("Structured content read limit is invalid.")


def verified_structured_content(object_id: ObjectId, size_bytes: int, text: str) -> bytes:
    """Verify exact stored bytes on reads and deduplication, with content-free errors."""
    try:
        if type(text) is not str or type(size_bytes) is not int:
            raise ValueError
        content = text.encode("utf-8", errors="strict")
        actual, _ = structured_content_identity(content)
        if actual != StoredObject(object_id, size_bytes):
            raise ValueError
    except TypeError, ValueError, RecursionError:
        raise ObjectStoreIntegrityError("Structured content integrity check failed.") from None
    return content


MAX_CONTENT_BATCH_ITEMS = 16
MAX_CONTENT_BATCH_ITEM_BYTES = 65_536


@dataclass(frozen=True, slots=True)
class StructuredContentReadRequest:
    brane_id: str
    schema_id: str
    object_id: ObjectId

    def __post_init__(self):
        require_structured_content_reference(self.brane_id, self.schema_id)
        if type(self.object_id) is not ObjectId:
            raise ObjectValidationError("Structured content identity is invalid.")
        self.object_id.__post_init__()


class StructuredContentReadState(StrEnum):
    AVAILABLE = "available"
    TOO_LARGE = "too_large"
    MISSING = "missing"
    INVALID = "invalid"


@dataclass(frozen=True, slots=True)
class StructuredContentReadResult:
    """One aligned read outcome; content failures are raised only when consumed."""

    request: StructuredContentReadRequest
    state: StructuredContentReadState
    content: bytes | None = field(default=None, repr=False)

    def __post_init__(self):
        if (
            type(self.request) is not StructuredContentReadRequest
            or type(self.state) is not StructuredContentReadState
        ):
            raise ObjectValidationError("Structured content read result is invalid.")
        if (self.state is StructuredContentReadState.AVAILABLE) != (type(self.content) is bytes):
            raise ObjectValidationError("Structured content read result is invalid.")
        if self.state is not StructuredContentReadState.AVAILABLE and self.content is not None:
            raise ObjectValidationError("Structured content read result is invalid.")

    def resolve(self) -> bytes | None:
        if self.state is StructuredContentReadState.MISSING:
            raise ObjectNotFoundError("Referenced structured content is unavailable.")
        if self.state is StructuredContentReadState.INVALID:
            raise ObjectStoreIntegrityError("Structured content integrity check failed.")
        return self.content


MAX_CONTENT_SET_ITEMS = 512


def require_content_set(requests, max_bytes):
    """One finite acquisition, at most 512 selectors and 64 KiB per item."""
    if type(requests) is not tuple or len(requests) > MAX_CONTENT_SET_ITEMS:
        raise ObjectValidationError("Structured content set exceeds its selector bound.")
    for offset in range(0, max(1, len(requests)), MAX_CONTENT_BATCH_ITEMS):
        require_content_batch(requests[offset : offset + MAX_CONTENT_BATCH_ITEMS], max_bytes)


def require_content_batch(requests, max_bytes):
    """The SQL/locator character bound is at most 16 times 64 KiB per read."""
    if type(requests) is not tuple or len(requests) > MAX_CONTENT_BATCH_ITEMS:
        raise ObjectValidationError("Structured content batch exceeds its selector bound.")
    if type(max_bytes) is not int or not 1 <= max_bytes <= MAX_CONTENT_BATCH_ITEM_BYTES:
        raise ObjectValidationError("Structured content batch exceeds its byte bound.")
    for request in requests:
        if type(request) is not StructuredContentReadRequest:
            raise ObjectValidationError("Structured content batch selector is invalid.")
        request.__post_init__()


def structured_content_read_result(request, *, found, size_bytes, text, max_bytes, complete):
    """Keep scalar missing/oversize/integrity semantics per input position."""
    state = StructuredContentReadState
    if not found:
        return StructuredContentReadResult(request, state.MISSING)
    try:
        if type(size_bytes) is not int or size_bytes < 1:
            raise ObjectStoreIntegrityError("Structured content size is invalid.")
        if size_bytes > max_bytes:
            return StructuredContentReadResult(request, state.TOO_LARGE)
        if complete is not True:
            raise ObjectStoreIntegrityError("Structured content body was truncated.")
        content = verified_structured_content(request.object_id, size_bytes, text)
    except ObjectStoreIntegrityError:
        return StructuredContentReadResult(request, state.INVALID)
    return StructuredContentReadResult(request, state.AVAILABLE, content)
