from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass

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
