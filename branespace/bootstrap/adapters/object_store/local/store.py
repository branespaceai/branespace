from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from tempfile import NamedTemporaryFile

from branespace.kernel.domain.objects import (
    ObjectId,
    ObjectNotFoundError,
    ObjectStoreIntegrityError,
    StoredObject,
)


@dataclass(frozen=True)
class LocalObjectPutResult:
    stored_object: StoredObject
    created: bool


class LocalObjectStore:
    def __init__(self, *, root: Path) -> None:
        self._root = Path(root)
        self._sha256_root = self._root / "sha256"

    def put(self, content: bytes) -> StoredObject:
        return self.put_with_status(content).stored_object

    def put_with_status(self, content: bytes) -> LocalObjectPutResult:
        object_id = ObjectId.from_bytes(content)
        object_path = self._path_for(object_id)
        stored_object = StoredObject(object_id=object_id, size_bytes=len(content))

        object_path.parent.mkdir(parents=True, exist_ok=True)
        temporary_path = write_temporary_file(object_path.parent, content)
        try:
            os.link(temporary_path, object_path)
        except FileExistsError:
            temporary_path.unlink(missing_ok=True)
            if object_path.read_bytes() != content:
                raise ObjectStoreIntegrityError(f"stored object is corrupt: {object_id}.") from None
            return LocalObjectPutResult(stored_object=stored_object, created=False)
        except Exception:
            temporary_path.unlink(missing_ok=True)
            raise
        else:
            temporary_path.unlink(missing_ok=True)

        return LocalObjectPutResult(stored_object=stored_object, created=True)

    def get(self, object_id: ObjectId) -> bytes:
        object_path = self._path_for(object_id)
        if not object_path.is_file():
            raise ObjectNotFoundError(f"object not found: {object_id}.")

        content = object_path.read_bytes()
        if ObjectId.from_bytes(content) != object_id:
            raise ObjectStoreIntegrityError(f"stored object is corrupt: {object_id}.")
        return content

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

    def delete_if_exists(self, object_id: ObjectId) -> bool:
        """Best-effort local cleanup for unreferenced writes, not semantic object deletion."""
        object_path = self._path_for(object_id)
        try:
            object_path.unlink()
        except FileNotFoundError:
            return False
        return True

    def _path_for(self, object_id: ObjectId) -> Path:
        digest = object_id.value
        return self._sha256_root / digest[:2] / digest


def write_temporary_file(directory: Path, content: bytes) -> Path:
    with NamedTemporaryFile(dir=directory, prefix=".tmp-", delete=False) as temporary_file:
        temporary_file.write(content)
        return Path(temporary_file.name)
