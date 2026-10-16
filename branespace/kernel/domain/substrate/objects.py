from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass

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
