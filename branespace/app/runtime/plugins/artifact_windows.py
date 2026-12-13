"""Bounded Windows artifact staging through retained native handles (ADR-118)."""

from __future__ import annotations

import hashlib
import re
import secrets
from contextlib import ExitStack, suppress
from dataclasses import dataclass, field
from pathlib import Path

from branespace.app.runtime.plugins.artifact_filesystem import (
    PluginRuntimeArtifactError,
    PluginRuntimeArtifactIntegrityError,
)
from branespace.app.runtime.plugins.artifact_windows_native import WindowsArtifactApi
from branespace.kernel.domain.extensions.runtime_artifacts import (
    MAX_RUNTIME_ARTIFACT_AGGREGATE_BYTES,
    MAX_RUNTIME_ARTIFACT_FILE_BYTES,
    MAX_RUNTIME_ARTIFACT_PATH_DEPTH,
    MAX_RUNTIME_ARTIFACT_PATHS,
    RuntimeArtifactFile,
    derive_runtime_artifact_revision,
    normalize_runtime_artifact_files,
    validate_runtime_artifact_path,
)

_ERROR = "Windows runtime artifact custody failed closed."
_ROOT_NAME = "runtime_artifacts"
_RESERVED = re.compile(r"(?:CON|PRN|AUX|NUL|CONIN\$|CONOUT\$|COM[1-9¹²³]|LPT[1-9¹²³])\Z", re.I)


def validate_windows_component(name: str) -> None:
    validate_runtime_artifact_path(name)
    if (
        "/" in name
        or name.endswith((".", " "))
        or any(ord(value) < 32 or value in '<>:"\\|?*' for value in name)
        or _RESERVED.fullmatch(name.split(".", 1)[0])
    ):
        raise PluginRuntimeArtifactIntegrityError(
            "Runtime artifact name is not representable on Windows."
        )


def _paths(paths: tuple[str, ...]) -> dict:
    tree: dict = {}
    aliases: dict[str, str] = {}
    for path in paths:
        validate_runtime_artifact_path(path)
        components = path.split("/")
        branch = tree
        for index, component in enumerate(components):
            validate_windows_component(component)
            prefix = "/".join(components[: index + 1])
            key = prefix.casefold()
            if key in aliases and aliases[key] != prefix:
                raise PluginRuntimeArtifactIntegrityError(
                    "Windows artifact path aliases are not admitted."
                )
            aliases[key] = prefix
            if index == len(components) - 1:
                if component in branch:
                    raise PluginRuntimeArtifactIntegrityError(_ERROR)
                branch[component] = None
            else:
                branch = branch.setdefault(component, {})
                if branch is None:
                    raise PluginRuntimeArtifactIntegrityError(_ERROR)
    return tree


def _executable(name: str) -> bool:
    suffix = name.rsplit(".", 1)[-1]
    return suffix.isascii() and suffix.lower() in {"exe", "com", "bat", "cmd"} and "." in name


@dataclass(frozen=True, slots=True)
class WindowsStage:
    revision: str
    artifacts: tuple[RuntimeArtifactFile, ...]
    contents: tuple[tuple[str, bytes], ...] = field(repr=False)


@dataclass
class _Scan:
    files: list[RuntimeArtifactFile] = field(default_factory=list)
    contents: list[tuple[str, bytes]] = field(default_factory=list)
    identities: set = field(default_factory=set)
    entries: int = 0
    size: int = 0
    capture_contents: bool = True

    def add(self, path: str, facts, executable: bool, content: bytes) -> None:
        if facts.identity in self.identities or len(self.files) >= MAX_RUNTIME_ARTIFACT_PATHS:
            raise PluginRuntimeArtifactIntegrityError(_ERROR)
        self.identities.add(facts.identity)
        self.size += len(content)
        if self.size > MAX_RUNTIME_ARTIFACT_AGGREGATE_BYTES:
            raise PluginRuntimeArtifactIntegrityError(_ERROR)
        self.files.append(
            RuntimeArtifactFile(
                path=path,
                executable=executable,
                size_bytes=len(content),
                content_digest="sha256:" + hashlib.sha256(content).hexdigest(),
            )
        )
        if self.capture_contents:
            self.contents.append((path, content))


def _entries(api, handle: int, state: _Scan, *, staged: bool = True) -> dict:
    entries = api.entries(handle)
    state.entries += len(entries)
    if state.entries > MAX_RUNTIME_ARTIFACT_PATHS * MAX_RUNTIME_ARTIFACT_PATH_DEPTH:
        raise PluginRuntimeArtifactIntegrityError(_ERROR)
    names: dict = {}
    for entry in entries:
        if staged:
            validate_windows_component(entry.name)
        if entry.name in names or (staged and entry.attributes & 0x400):
            raise PluginRuntimeArtifactIntegrityError(_ERROR)
        names[entry.name] = entry
    return names


def _same_entry(
    api, parent: int, name: str, directory: bool, expected, *, identity_only: bool = False
) -> None:
    with api.opened(parent, name, directory=directory, metadata_only=True) as current:
        observed = api.facts(current)
        if observed.identity != expected.identity if identity_only else observed != expected:
            raise PluginRuntimeArtifactIntegrityError(_ERROR)


def _read(api, handle: int, facts, state: _Scan, *, staged: bool) -> tuple[bytes, bool]:
    limit = min(MAX_RUNTIME_ARTIFACT_FILE_BYTES, MAX_RUNTIME_ARTIFACT_AGGREGATE_BYTES - state.size)
    if facts.directory or facts.size > limit:
        raise PluginRuntimeArtifactIntegrityError(_ERROR)
    access = api.security.inspect(handle) if staged else None
    if staged and access not in {"read", "execute"}:
        raise PluginRuntimeArtifactIntegrityError(_ERROR)
    api.no_named_streams(handle, facts)
    content = api.read(handle, limit)
    if len(content) != facts.size or api.facts(handle) != facts:
        raise PluginRuntimeArtifactIntegrityError(_ERROR)
    api.no_named_streams(handle, facts)
    if staged and api.security.inspect(handle) != access:
        raise PluginRuntimeArtifactIntegrityError(_ERROR)
    return content, access == "execute"


def source_files(
    source_root: Path, artifact_paths: tuple[str, ...]
) -> tuple[RuntimeArtifactFile, ...]:
    tree = _paths(artifact_paths)
    api = WindowsArtifactApi()
    state = _Scan(capture_contents=False)
    with api.root(source_root) as source, ExitStack() as stack:
        identity = api.facts(source).identity
        _capture(api, source, None, tree, (), {}, stack, state)
        _current_root(api, source_root, source, identity)
    return tuple(state.files)


def _capture(
    api,
    source: int,
    destination: int | None,
    tree: dict,
    prefix: tuple[str, ...],
    held: dict,
    stack: ExitStack,
    state: _Scan,
) -> None:
    before = api.facts(source)
    api.no_named_streams(source, before)
    entries = _entries(api, source, state, staged=False)
    for name, subtree in sorted(tree.items()):
        entry = entries.get(name)
        directory = subtree is not None
        if entry is None or entry.directory != directory:
            raise PluginRuntimeArtifactIntegrityError(_ERROR)
        key = prefix + (name,)
        with api.opened(source, name, directory=directory) as selected:
            facts = api.facts(selected)
            if facts.identifier != entry.identifier or facts.volume != before.volume:
                raise PluginRuntimeArtifactIntegrityError(_ERROR)
            copied = None
            if destination is not None:
                with api.security.descriptor("mutable") as descriptor:
                    copied = api.open(
                        destination, name, directory=directory, create=True, descriptor=descriptor
                    )
                held[key] = copied
                stack.callback(_close_owned, api, held, key)
            if directory:
                _capture(api, selected, copied, subtree, key, held, stack, state)
                access = "execute"
            else:
                content, _ = _read(api, selected, facts, state, staged=False)
                executable = _executable(name)
                state.add("/".join(key), facts, executable, content)
                if copied is not None:
                    api.write(copied, content)
                access = "execute" if executable else "read"
            _same_entry(api, source, name, directory, facts)
            if copied is not None:
                api.security.seal(copied, access)
                if not directory:
                    api.flush(copied)
    if api.facts(source) != before:
        raise PluginRuntimeArtifactIntegrityError(_ERROR)
    api.no_named_streams(source, before)


def _inspect_directory(
    api, handle: int, prefix: tuple[str, ...], state: _Scan, held: dict | None = None
) -> None:
    before = api.facts(handle)
    if not before.directory or api.security.inspect(handle) != "execute":
        raise PluginRuntimeArtifactIntegrityError(_ERROR)
    api.no_named_streams(handle, before)
    entries = _entries(api, handle, state)
    if prefix and not entries:
        raise PluginRuntimeArtifactIntegrityError(_ERROR)
    for name, entry in sorted(entries.items()):
        key = prefix + (name,)
        path = "/".join(key)
        validate_runtime_artifact_path(path)
        if len(key) > MAX_RUNTIME_ARTIFACT_PATH_DEPTH or (
            entry.directory and len(key) >= MAX_RUNTIME_ARTIFACT_PATH_DEPTH
        ):
            raise PluginRuntimeArtifactIntegrityError(_ERROR)
        with ExitStack() as stack:
            child = held.get(key) if held is not None else None
            if child is None:
                child = stack.enter_context(api.opened(handle, name, directory=entry.directory))
            facts = api.facts(child)
            if facts.identifier != entry.identifier or facts.volume != before.volume:
                raise PluginRuntimeArtifactIntegrityError(_ERROR)
            if entry.directory:
                _inspect_directory(api, child, key, state, held)
            else:
                content, executable = _read(api, child, facts, state, staged=True)
                state.add(path, facts, executable, content)
            _same_entry(api, handle, name, entry.directory, facts)
    if api.facts(handle) != before or api.security.inspect(handle) != "execute":
        raise PluginRuntimeArtifactIntegrityError(_ERROR)
    api.no_named_streams(handle, before)


def _inspect(
    api,
    handle: int,
    plugin_id: str,
    expected: str,
    held: dict | None = None,
    *,
    capture_contents: bool = True,
) -> WindowsStage:
    state = _Scan(capture_contents=capture_contents)
    _inspect_directory(api, handle, (), state, held)
    files = normalize_runtime_artifact_files(state.files)
    _paths(tuple(item.path for item in files))
    revision = derive_runtime_artifact_revision(plugin_id=plugin_id, artifacts=files)
    if revision != expected:
        raise PluginRuntimeArtifactIntegrityError(
            "Windows runtime artifact revision does not match."
        )
    return WindowsStage(revision, files, tuple(sorted(state.contents)))


def _current_root(api, path: Path, handle: int, identity) -> None:
    if api.facts(handle).identity != identity:
        raise PluginRuntimeArtifactIntegrityError(_ERROR)
    with api.root(path) as current:
        if api.facts(current).identity != identity:
            raise PluginRuntimeArtifactIntegrityError(_ERROR)


def _open_runtime_root(api, home: int, *, create: bool) -> int:
    if create:
        try:
            with api.security.descriptor("mutable") as descriptor:
                result = api.open(
                    home, _ROOT_NAME, directory=True, create=True, descriptor=descriptor
                )
        except FileExistsError:
            result = api.open(home, _ROOT_NAME, directory=True)
    else:
        result = api.open(home, _ROOT_NAME, directory=True)
    try:
        if api.security.inspect(result) != "mutable":
            raise PluginRuntimeArtifactIntegrityError(
                "Windows runtime artifact root is not private."
            )
        return result
    except BaseException:
        api.close(result)
        raise


def _close_owned(api, held: dict, key: tuple[str, ...]) -> None:
    handle = held.pop(key, None)
    if handle is not None:
        api.close(handle)


def _cleanup(api, temporary: int, held: dict) -> None:
    # Only pre-seal owned handles are eligible. Never reopen a path or weaken a
    # seal to regain cleanup rights; a failed cleanup leaves an unused stage.
    for key in sorted(held, key=lambda item: (-len(item), item)):
        api.delete(held[key])
        _close_owned(api, held, key)
    api.delete(temporary)


def stage(
    *, app_home: Path, plugin_id: str, source_root: Path, artifact_paths: tuple[str, ...]
) -> WindowsStage:
    tree = _paths(artifact_paths)
    api = WindowsArtifactApi()
    with ExitStack() as lifetime:
        home = lifetime.enter_context(api.root(app_home))
        source = lifetime.enter_context(api.root(source_root))
        home_identity, source_identity = api.facts(home).identity, api.facts(source).identity
        runtime = _open_runtime_root(api, home, create=True)
        lifetime.callback(api.close, runtime)
        runtime_identity = api.facts(runtime).identity
        temporary = None
        for _ in range(32):
            try:
                temporary_name = ".tmp-" + secrets.token_hex(16)
                with api.security.descriptor("mutable") as descriptor:
                    temporary = api.open(
                        runtime, temporary_name, directory=True, create=True, descriptor=descriptor
                    )
                break
            except FileExistsError:
                pass
        if temporary is None:
            raise PluginRuntimeArtifactIntegrityError(_ERROR)
        with ExitStack() as owned:
            owned.callback(api.close, temporary)
            held: dict = {}
            published = False
            cleanup_allowed = True
            try:
                state = _Scan(capture_contents=False)
                _capture(api, source, temporary, tree, (), held, owned, state)
                api.security.seal(temporary, "execute")
                files = normalize_runtime_artifact_files(state.files)
                revision = derive_runtime_artifact_revision(plugin_id=plugin_id, artifacts=files)
                if (
                    _inspect(
                        api, temporary, plugin_id, revision, held, capture_contents=False
                    ).artifacts
                    != files
                ):
                    raise PluginRuntimeArtifactIntegrityError(_ERROR)
                _current_root(api, source_root, source, source_identity)
                with ExitStack() as target_lifetime:
                    try:
                        target = target_lifetime.enter_context(
                            api.opened(runtime, revision.removeprefix("sha256:"), directory=True)
                        )
                    except FileNotFoundError:
                        # Readers use read-only sharing. Close all child write/delete
                        # handles before exposing the stage to concurrent readers.
                        # Cleanup rights are deliberately relinquished, never regained
                        # by weakening a seal if publication fails or loses a race.
                        cleanup_allowed = False
                        for key in tuple(held):
                            _close_owned(api, held, key)
                        _inspect(api, temporary, plugin_id, revision, capture_contents=False)
                        published = api.publish(
                            temporary, runtime, revision.removeprefix("sha256:")
                        )
                        target = target_lifetime.enter_context(
                            api.opened(runtime, revision.removeprefix("sha256:"), directory=True)
                        )
                    if published and api.facts(target).identity != api.facts(temporary).identity:
                        raise PluginRuntimeArtifactIntegrityError(_ERROR)
                    result = _inspect(
                        api,
                        target,
                        plugin_id,
                        revision,
                        capture_contents=False,
                    )
                    if result.artifacts != files:
                        raise PluginRuntimeArtifactIntegrityError(_ERROR)
                    _same_entry(
                        api, runtime, revision.removeprefix("sha256:"), True, api.facts(target)
                    )
                if api.security.inspect(runtime) != "mutable":
                    raise PluginRuntimeArtifactIntegrityError(_ERROR)
                _same_entry(api, home, _ROOT_NAME, True, api.facts(runtime), identity_only=True)
                if api.facts(runtime).identity != runtime_identity:
                    raise PluginRuntimeArtifactIntegrityError(_ERROR)
                _current_root(api, app_home, home, home_identity)
                return result
            finally:
                if cleanup_allowed:
                    with suppress(OSError, PluginRuntimeArtifactError):
                        _cleanup(api, temporary, held)


def snapshot(
    *, app_home: Path, plugin_id: str, revision: str, capture_contents: bool = True
) -> WindowsStage:
    api = WindowsArtifactApi()
    with ExitStack() as lifetime:
        home = lifetime.enter_context(api.root(app_home))
        home_identity = api.facts(home).identity
        runtime = _open_runtime_root(api, home, create=False)
        lifetime.callback(api.close, runtime)
        runtime_identity = api.facts(runtime).identity
        with api.opened(runtime, revision.removeprefix("sha256:"), directory=True) as target:
            before = api.facts(target)
            result = _inspect(api, target, plugin_id, revision, capture_contents=capture_contents)
            _same_entry(api, runtime, revision.removeprefix("sha256:"), True, before)
        if (
            api.security.inspect(runtime) != "mutable"
            or api.facts(runtime).identity != runtime_identity
        ):
            raise PluginRuntimeArtifactIntegrityError(_ERROR)
        _same_entry(api, home, _ROOT_NAME, True, api.facts(runtime), identity_only=True)
        _current_root(api, app_home, home, home_identity)
        return result
