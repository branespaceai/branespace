from __future__ import annotations

import stat
from pathlib import Path
from tempfile import NamedTemporaryFile

from branespace.kernel.domain.substrate.objects import (
    ObjectId,
    ObjectNotFoundError,
    ObjectStoreIntegrityError,
    StoredObject,
)


class LocalObjectStore:
    def __init__(self, *, root: Path) -> None:
        self._root = Path(root)
        self._sha256_root = self._root / "sha256"

    def put(self, content: bytes) -> StoredObject:
        object_id = ObjectId.from_bytes(content)
        object_path = self._path_for(object_id)

        if object_path.exists():
            if object_path.read_bytes() != content:
                raise ObjectStoreIntegrityError(f"stored object is corrupt: {object_id}.")
            return StoredObject(object_id=object_id, size_bytes=len(content))

        object_path.parent.mkdir(parents=True, exist_ok=True)
        temporary_path = write_temporary_file(object_path.parent, content)
        try:
            temporary_path.replace(object_path)
        except Exception:
            temporary_path.unlink(missing_ok=True)
            raise

        return StoredObject(object_id=object_id, size_bytes=len(content))

    def get(self, object_id: ObjectId) -> bytes:
        object_path = self._path_for(object_id)
        if not object_path.is_file():
            raise ObjectNotFoundError(f"object not found: {object_id}.")

        content = object_path.read_bytes()
        if ObjectId.from_bytes(content) != object_id:
            raise ObjectStoreIntegrityError(f"stored object is corrupt: {object_id}.")
        return content

    def get_bounded(self, object_id: ObjectId, *, max_bytes: int) -> bytes | None:
        if isinstance(max_bytes, bool) or not isinstance(max_bytes, int):
            raise ValueError("max_bytes must be an integer.")
        if max_bytes < 0:
            raise ValueError("max_bytes must not be negative.")

        object_path = self._path_for(object_id)
        try:
            with object_path.open("rb") as object_file:
                content = object_file.read(max_bytes + 1)
        except FileNotFoundError:
            raise ObjectNotFoundError(f"object not found: {object_id}.") from None
        if len(content) > max_bytes:
            return None
        if ObjectId.from_bytes(content) != object_id:
            raise ObjectStoreIntegrityError(f"stored object is corrupt: {object_id}.")
        return content

    def inspect_metadata(self, object_id: ObjectId) -> StoredObject:
        object_path = self._path_for(object_id)
        try:
            object_stat = object_path.stat()
        except FileNotFoundError:
            raise ObjectNotFoundError(f"object not found: {object_id}.") from None
        if not stat.S_ISREG(object_stat.st_mode):
            raise ObjectNotFoundError(f"object not found: {object_id}.")
        return StoredObject(object_id=object_id, size_bytes=object_stat.st_size)

    def inspect(self, object_id: ObjectId) -> StoredObject:
        object_path = self._path_for(object_id)
        if not object_path.is_file():
            raise ObjectNotFoundError(f"object not found: {object_id}.")

        content = object_path.read_bytes()
        if ObjectId.from_bytes(content) != object_id:
            raise ObjectStoreIntegrityError(f"stored object is corrupt: {object_id}.")
        return StoredObject(object_id=object_id, size_bytes=len(content))

    def exists(self, object_id: ObjectId) -> bool:
        return self._path_for(object_id).is_file()

    def _path_for(self, object_id: ObjectId) -> Path:
        digest = object_id.value
        return self._sha256_root / digest[:2] / digest


def write_temporary_file(directory: Path, content: bytes) -> Path:
    with NamedTemporaryFile(dir=directory, prefix=".tmp-", delete=False) as temporary_file:
        temporary_file.write(content)
        return Path(temporary_file.name)
