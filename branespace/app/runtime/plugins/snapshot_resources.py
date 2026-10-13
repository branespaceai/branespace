"""Read-only importlib resources backed by the captured artifact bytes."""

from __future__ import annotations

import io
import os
from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field
from importlib.resources.abc import Traversable, TraversableResources
from pathlib import PurePosixPath
from types import MappingProxyType


@dataclass(frozen=True, slots=True)
class SnapshotResourcePath(Traversable):
    _path: tuple[str, ...]
    _files: Mapping[tuple[str, ...], bytes] = field(repr=False)
    _children: Mapping[tuple[str, ...], tuple[str, ...]] = field(repr=False)

    @classmethod
    def from_contents(cls, contents: tuple[tuple[str, bytes], ...]) -> SnapshotResourcePath:
        files = {PurePosixPath(path).parts: content for path, content in contents}
        children: dict[tuple[str, ...], set[str]] = {(): set()}
        for path in files:
            for index, name in enumerate(path):
                children.setdefault(path[:index], set()).add(name)
        return cls(
            (),
            MappingProxyType(files),
            MappingProxyType({path: tuple(sorted(names)) for path, names in children.items()}),
        )

    @property
    def name(self) -> str:
        return self._path[-1] if self._path else ""

    def is_file(self) -> bool:
        return self._path in self._files

    def is_dir(self) -> bool:
        return self._path in self._children

    def iterdir(self) -> Iterator[SnapshotResourcePath]:
        if not self.is_dir():
            if self.is_file():
                raise NotADirectoryError(self.name)
            raise FileNotFoundError(self.name)
        return (self.joinpath(name) for name in self._children[self._path])

    def joinpath(self, *descendants: str | os.PathLike[str]) -> SnapshotResourcePath:
        path = self._path
        for descendant in descendants:
            value = os.fspath(descendant)
            component = PurePosixPath(value)
            if component.is_absolute() or ".." in component.parts or "\\" in value:
                raise ValueError("Artifact resource paths must remain relative to their anchor.")
            path += component.parts
        return type(self)(path, self._files, self._children)

    def open(self, mode="r", *args, **kwargs):
        if mode not in ("r", "rb"):
            raise ValueError("Artifact resources support only r and rb modes.")
        if self.is_dir():
            raise IsADirectoryError(self.name)
        try:
            content = self._files[self._path]
        except KeyError:
            raise FileNotFoundError(self.name) from None
        if mode == "rb":
            if args or kwargs:
                raise ValueError("Binary resource reads do not accept text options.")
            return io.BytesIO(content)
        return io.TextIOWrapper(io.BytesIO(content), *args, **kwargs)

    def read_text(self, encoding=None, errors=None) -> str:
        with self.open("r", encoding=encoding, errors=errors) as stream:
            return stream.read()


@dataclass(frozen=True, slots=True)
class SnapshotResourceReader(TraversableResources):
    root: SnapshotResourcePath

    def files(self) -> SnapshotResourcePath:
        return self.root
