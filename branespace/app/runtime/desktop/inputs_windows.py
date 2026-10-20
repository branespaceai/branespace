"""Personal or protected shared application inputs, never private instance data.

Shared admission is specific to inert application reads. Runtime admission,
private files and installer mutation remain separate owners.
"""

from contextlib import contextmanager
from pathlib import Path

from branespace.app.runtime.plugins.artifact_filesystem import PluginRuntimeArtifactError
from branespace.app.runtime.plugins.artifact_windows import validate_windows_component
from branespace.app.runtime.plugins.artifact_windows_native import WindowsArtifactApi

from .files import DesktopServiceError

_ERROR = "invalid_app_bundle"
_MAX_DEPTH = 256


_ADMIN = "S-1-5-32-544"
_SYSTEM = "S-1-5-18"
_USERS = "S-1-5-32-545"
# The Windows servicing owner may own OS ancestors, never the application tree.
_INSTALLER = "S-1-5-80-956008885-3418522649-1831038044-1853292631-2271478464"
_READ = 0x120089
_EXECUTE = 0x1200A9
_FULL = 0x1F01FF


def _shared_access(descriptor, *, directory):
    entries = descriptor.entries
    if (
        descriptor.owner not in {_ADMIN, _SYSTEM}
        or descriptor.control & 0x1004 != 0x1004
        or len(entries) != 3
        or {entry[0] for entry in entries} != {_ADMIN, _SYSTEM, _USERS}
        or any(kind != 0 or flags != 0 for _, _, kind, flags in entries)
    ):
        raise DesktopServiceError(_ERROR)
    masks = {sid: mask for sid, mask, _, _ in entries}
    if masks[_ADMIN] != _FULL or masks[_SYSTEM] != _FULL:
        raise DesktopServiceError(_ERROR)
    if masks[_USERS] == _EXECUTE:
        return "shared-execute"
    if masks[_USERS] == _READ and not directory:
        return "shared-read"
    raise DesktopServiceError(_ERROR)


def _ancestor_access(descriptor):
    trusted = {_ADMIN, _SYSTEM, _INSTALLER}
    if descriptor.owner not in trusted or not descriptor.control & 4:
        raise DesktopServiceError(_ERROR)
    for sid, mask, kind, flags in descriptor.entries:
        if kind not in {0, 1} or flags & ~0x1F:
            raise DesktopServiceError(_ERROR)
        if kind == 1 or flags & 8 or sid in trusted:
            continue
        # Standard drive roots let users create new siblings. Existing protected
        # components cannot be removed/replaced: DELETE, DELETE_CHILD, WRITE_DAC,
        # WRITE_OWNER, write attributes and write EA remain forbidden.
        if mask & ~(_EXECUTE | 0x6 | 0x80000000 | 0x20000000):
            raise DesktopServiceError(_ERROR)


def _inspect(api, handle, *, profile=None):
    facts = api.facts(handle)
    api.no_named_streams(handle, facts)
    descriptor = api.security.describe(handle)
    if profile != "shared":
        try:
            access = api.security.private_access(descriptor)
        except OSError:
            if profile == "private":
                raise
        else:
            if access not in {"mutable", "read", "execute"}:
                raise DesktopServiceError(_ERROR)
            return facts, access, descriptor
    access = _shared_access(descriptor, directory=facts.directory)
    return facts, access, descriptor


def _ancestor(api, handle):
    facts = api.facts(handle)
    api.no_named_streams(handle, facts)
    descriptor = api.security.describe(handle)
    _ancestor_access(descriptor)
    return facts, descriptor


@contextmanager
def _root(path):
    try:
        if not path.is_absolute() or path == path.parent or ".." in path.parts:
            raise DesktopServiceError(_ERROR)
        api = WindowsArtifactApi()
        with api.root_chain(path) as handles:
            handle = handles[-1]
            before = _inspect(api, handle)
            profile = "shared" if before[1].startswith("shared-") else "private"
            ancestors = (
                tuple(_ancestor(api, parent) for parent in handles[:-1])
                if profile == "shared"
                else ()
            )
            yield api, handle, profile
            if _inspect(api, handle, profile=profile) != before:
                raise DesktopServiceError(_ERROR)
            if profile == "shared" and ancestors != tuple(
                _ancestor(api, parent) for parent in handles[:-1]
            ):
                raise DesktopServiceError(_ERROR)
            with api.root(path) as named:
                if _inspect(api, named, profile=profile) != before:
                    raise DesktopServiceError(_ERROR)
    except (OSError, PluginRuntimeArtifactError) as error:
        raise DesktopServiceError(_ERROR) from error


def directory(path: Path) -> None:
    with _root(path):
        pass


def shared_directory(path: Path) -> bool:
    """Classify only after native path, identity and access checks succeed."""
    with _root(path) as (_api, _handle, profile):
        return profile == "shared"


def read_bytes(path: Path, maximum: int) -> bytes:
    with _root(path.parent) as (api, parent, profile):
        validate_windows_component(path.name)
        with api.opened(parent, path.name, directory=False) as handle:
            before = _inspect(api, handle, profile=profile)
            if before[0].size > maximum:
                raise DesktopServiceError(_ERROR)
            raw = api.read(handle, maximum)
            if len(raw) != before[0].size or _inspect(api, handle, profile=profile) != before:
                raise DesktopServiceError(_ERROR)
            with api.opened(parent, path.name, directory=False) as named:
                if _inspect(api, named, profile=profile) != before:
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


def _scan(api, handle, remaining, depth, *, profile="private"):
    if depth > _MAX_DEPTH:
        raise DesktopServiceError(_ERROR)
    entries = _entries(api, handle)
    remaining -= len(entries)
    if remaining < 0:
        raise DesktopServiceError(_ERROR)
    for entry in entries.values():
        with api.opened(handle, entry.name, directory=entry.directory) as child:
            before = _inspect(api, child, profile=profile)
            if (before[0].identifier, before[0].attributes) != (
                entry.identifier,
                entry.attributes,
            ):
                raise DesktopServiceError(_ERROR)
            if entry.directory:
                remaining = _scan(api, child, remaining, depth + 1, profile=profile)
            if _inspect(api, child, profile=profile) != before:
                raise DesktopServiceError(_ERROR)
            with api.opened(handle, entry.name, directory=entry.directory) as named:
                if _inspect(api, named, profile=profile) != before:
                    raise DesktopServiceError(_ERROR)
    if _entries(api, handle) != entries:
        raise DesktopServiceError(_ERROR)
    return remaining


def catalog_tree(path: Path, maximum: int) -> None:
    """Inspect without executing plugin code, reading payloads or changing ACLs."""
    with _root(path) as (api, handle, profile):
        _scan(api, handle, maximum, 0, profile=profile)
