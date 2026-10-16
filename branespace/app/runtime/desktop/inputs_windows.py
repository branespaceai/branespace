"""Private personal application inputs using the existing native NTFS custody.

Shared Windows package ownership is not admitted here. Reading these inert
inputs grants neither runtime admission nor private instance/service authority.
"""

from contextlib import contextmanager
from pathlib import Path

from branespace.app.runtime.plugins.artifact_filesystem import PluginRuntimeArtifactError
from branespace.app.runtime.plugins.artifact_windows import validate_windows_component
from branespace.app.runtime.plugins.artifact_windows_native import WindowsArtifactApi

from .files import DesktopServiceError

_ERROR = "invalid_app_bundle"
_MAX_DEPTH = 256


def _inspect(api, handle):
    facts = api.facts(handle)
    api.no_named_streams(handle, facts)
    # Each accepted descriptor belongs to this user, is protected against
    # inheritance, and grants access only to this user and trusted host admins.
    access = api.security.inspect(handle)
    if access not in {"mutable", "read", "execute"}:
        raise DesktopServiceError(_ERROR)
    return facts, access


@contextmanager
def _root(path):
    try:
        if not path.is_absolute() or path == path.parent or ".." in path.parts:
            raise DesktopServiceError(_ERROR)
        api = WindowsArtifactApi()
        with api.root(path) as handle:
            before = _inspect(api, handle)
            yield api, handle
            if _inspect(api, handle) != before:
                raise DesktopServiceError(_ERROR)
            with api.root(path) as named:
                if _inspect(api, named) != before:
                    raise DesktopServiceError(_ERROR)
    except (OSError, PluginRuntimeArtifactError) as error:
        raise DesktopServiceError(_ERROR) from error


def directory(path: Path) -> None:
    with _root(path):
        pass


def read_bytes(path: Path, maximum: int) -> bytes:
    with _root(path.parent) as (api, parent):
        validate_windows_component(path.name)
        with api.opened(parent, path.name, directory=False) as handle:
            before = _inspect(api, handle)
            if before[0].size > maximum:
                raise DesktopServiceError(_ERROR)
            raw = api.read(handle, maximum)
            if len(raw) != before[0].size or _inspect(api, handle) != before:
                raise DesktopServiceError(_ERROR)
            with api.opened(parent, path.name, directory=False) as named:
                if _inspect(api, named) != before:
                    raise DesktopServiceError(_ERROR)
            return raw


def _entries(api, handle):
    entries = api.entries(handle)
    names = set()
    for entry in entries:
        validate_windows_component(entry.name)
        if entry.attributes & 0x400 or entry.name.casefold() in names:
            raise DesktopServiceError(_ERROR)
        names.add(entry.name.casefold())
    return {entry.name: entry for entry in entries}


def _scan(api, handle, remaining, depth):
    if depth > _MAX_DEPTH:
        raise DesktopServiceError(_ERROR)
    entries = _entries(api, handle)
    remaining -= len(entries)
    if remaining < 0:
        raise DesktopServiceError(_ERROR)
    for entry in entries.values():
        with api.opened(handle, entry.name, directory=entry.directory) as child:
            before = _inspect(api, child)
            if (before[0].identifier, before[0].attributes) != (
                entry.identifier,
                entry.attributes,
            ):
                raise DesktopServiceError(_ERROR)
            if entry.directory:
                remaining = _scan(api, child, remaining, depth + 1)
            if _inspect(api, child) != before:
                raise DesktopServiceError(_ERROR)
            with api.opened(handle, entry.name, directory=entry.directory) as named:
                if _inspect(api, named) != before:
                    raise DesktopServiceError(_ERROR)
    if _entries(api, handle) != entries:
        raise DesktopServiceError(_ERROR)
    return remaining


def catalog_tree(path: Path, maximum: int) -> None:
    """Inspect without executing plugin code, reading payloads or changing ACLs."""
    with _root(path) as (api, handle):
        _scan(api, handle, maximum, 0)
