"""ADR-176 package custody using ADR-118's native NTFS handle operations.

Private mutable cache bytes are derived custody, never execution authority.
Publication is no-replace and checked by readback. A failed/uncertain call may
leave inert staging bytes; it is not retried. No power-loss durability or
hostile-same-user containment is claimed.
"""

from contextlib import contextmanager
from pathlib import Path
from uuid import uuid4

from branespace.app.runtime.plugins.artifact_filesystem import PluginRuntimeArtifactError
from branespace.app.runtime.plugins.artifact_windows import validate_windows_component
from branespace.app.runtime.plugins.artifact_windows_native import WindowsArtifactApi

from .archive import package_bytes, verify_archive
from .profile import MAX_PACKAGE, AcquisitionRejected, digest, path, sha, token

_ERROR = "Windows package custody is missing, changed or inaccessible."


def _private(api, handle):
    facts = api.facts(handle)
    api.no_named_streams(handle, facts)
    if api.security.inspect(handle) != "mutable":
        raise AcquisitionRejected(_ERROR)
    return facts


def _same(api, parent, name, facts):
    with api.opened(parent, name, directory=facts.directory) as current:
        observed = _private(api, current)
        # Creating a child changes its directory timestamps, not its identity.
        if observed.identity != facts.identity if facts.directory else observed != facts:
            raise AcquisitionRejected(_ERROR)


def _names(api, handle):
    entries = api.entries(handle)
    names = set()
    aliases = set()
    for entry in entries:
        validate_windows_component(entry.name)
        if entry.attributes & 0x400 or entry.name.casefold() in aliases:
            raise AcquisitionRejected(_ERROR)
        names.add(entry.name)
        aliases.add(entry.name.casefold())
    return names


@contextmanager
def _child(api, parent, name, *, create=False):
    validate_windows_component(name)
    handle = None
    if create:
        try:
            with api.security.descriptor("mutable") as descriptor:
                handle = api.open(parent, name, directory=True, create=True, descriptor=descriptor)
        except FileExistsError:
            pass
    if handle is None:
        handle = api.open(parent, name, directory=True)
    try:
        before = _private(api, handle)
        yield handle
        if _private(api, handle).identity != before.identity:
            raise AcquisitionRejected(_ERROR)
        _same(api, parent, name, before)
    finally:
        api.close(handle)


def _read(api, directory, name, maximum):
    validate_windows_component(name)
    with api.opened(directory, name, directory=False) as handle:
        before = _private(api, handle)
        if before.size > maximum:
            raise AcquisitionRejected(_ERROR)
        raw = api.read(handle, maximum)
        if len(raw) != before.size or _private(api, handle) != before:
            raise AcquisitionRejected(_ERROR)
        _same(api, directory, name, before)
        return raw


@contextmanager
def _written(api, directory, name, raw):
    validate_windows_component(name)
    with (
        api.security.descriptor("mutable") as descriptor,
        api.opened(directory, name, directory=False, create=True, descriptor=descriptor) as handle,
    ):
        _private(api, handle)
        api.write(handle, raw)
        api.flush(handle)
        facts = _private(api, handle)
        if facts.size != len(raw) or api.read(handle, len(raw)) != raw:
            raise AcquisitionRejected(_ERROR)
        if _private(api, handle) != facts:
            raise AcquisitionRejected(_ERROR)
        yield handle


class WindowsPackageCustody:
    def __init__(self, home: Path):
        self.home = home.absolute()
        # Discovery records resolved source paths. Expand DOS short-name/case
        # aliases only after native no-reparse inspection, then prove that the
        # resolved spelling still addresses the same private home.
        try:
            api = WindowsArtifactApi()
            with api.root(self.home) as original:
                before = _private(api, original)
                resolved = self.home.resolve(strict=True)
                with api.root(resolved) as current:
                    if _private(api, current).identity != before.identity:
                        raise AcquisitionRejected(_ERROR)
                if _private(api, original).identity != before.identity:
                    raise AcquisitionRejected(_ERROR)
            self.home = resolved
        except OSError, PluginRuntimeArtifactError:
            raise AcquisitionRejected(_ERROR) from None
        self.root = self.home / "data" / "registry-acquisition"

    @contextmanager
    def _directory(self, kind, *, create=False):
        try:
            api = WindowsArtifactApi()
            data_path = self.home / "data"
            with api.root(data_path) as data:
                before = _private(api, data)
                with (
                    _child(api, data, "registry-acquisition", create=create) as custody,
                    _child(api, custody, kind, create=create) as directory,
                ):
                    yield api, directory
                with api.root(data_path) as current:
                    if _private(api, current).identity != before.identity:
                        raise AcquisitionRejected(_ERROR)
        except OSError, PluginRuntimeArtifactError:
            raise AcquisitionRejected(_ERROR) from None

    def put_blob(self, raw: bytes):
        if len(raw) > MAX_PACKAGE:
            raise AcquisitionRejected("Custodied blob exceeds its admitted limit.")
        name = digest(raw)
        with self._directory("metadata", create=True) as (api, directory):
            try:
                existing = _read(api, directory, name, len(raw))
            except FileNotFoundError:
                temporary = "pending-" + uuid4().hex
                with _written(api, directory, temporary, raw) as handle:
                    api.publish(handle, directory, name)
                existing = _read(api, directory, name, len(raw))
            if existing != raw:
                raise AcquisitionRejected(_ERROR)
        return name

    def blob(self, expected_digest, maximum):
        with self._directory("metadata") as (api, directory):
            raw = _read(api, directory, sha(expected_digest), maximum)
        if digest(raw) != expected_digest:
            raise AcquisitionRejected("Verified metadata custody differs from canonical history.")
        return raw

    def source_root(self, package_sha256):
        return self.root / "packages" / sha(package_sha256) / "catalog"

    def materialize(self, raw, release):
        contents = verify_archive(raw, release)
        name = sha(release["package"]["sha256"])
        plugin_id = token(release["pluginId"])
        # Refuse native aliases/device names before creating even inert bytes.
        try:
            validate_windows_component(plugin_id)
            aliases = {}
            for relative in contents:
                components = path(relative).split("/")
                for index, component in enumerate(components):
                    validate_windows_component(component)
                    prefix = "/".join(components[: index + 1])
                    key = prefix.casefold()
                    if key in aliases and aliases[key] != prefix:
                        raise AcquisitionRejected(_ERROR)
                    aliases[key] = prefix
        except PluginRuntimeArtifactError:
            raise AcquisitionRejected(_ERROR) from None
        with self._directory("packages", create=True) as (api, directory):
            if name not in _names(api, directory):
                temporary = "pending-" + uuid4().hex
                # Keep the root's exact publication handle. No path-based
                # deletion or recursive cleanup follows an uncertain rename.
                with (
                    api.security.descriptor("mutable") as descriptor,
                    api.opened(
                        directory, temporary, directory=True, create=True, descriptor=descriptor
                    ) as staging,
                ):
                    _private(api, staging)
                    with (
                        _child(api, staging, "catalog", create=True) as catalog,
                        _child(api, catalog, plugin_id, create=True) as plugin,
                    ):
                        self._write_tree(api, plugin, contents)
                    self._verify_package(api, staging, release)
                    api.publish(staging, directory, name)
            with _child(api, directory, name) as package:
                self._verify_package(api, package, release)
        return self.source_root(name)

    def _write_tree(self, api, directory, contents):
        children = {}
        for name, raw in contents.items():
            first, *rest = path(name).split("/", 1)
            if rest:
                children.setdefault(first, {})[rest[0]] = raw
            else:
                with _written(api, directory, first, raw):
                    pass
        for name, items in children.items():
            with _child(api, directory, name, create=True) as child:
                self._write_tree(api, child, items)

    def _read_tree(self, api, directory, inventory):
        children, result = {}, {}
        for name, item in inventory.items():
            first, *rest = path(name).split("/", 1)
            if rest:
                children.setdefault(first, {})[rest[0]] = item
            else:
                result[first] = _read(api, directory, first, item["sizeBytes"])
        expected = set(children) | set(result)
        if _names(api, directory) != expected:
            raise AcquisitionRejected(_ERROR)
        for name, items in children.items():
            with _child(api, directory, name) as child:
                result.update(
                    {
                        name + "/" + key: value
                        for key, value in self._read_tree(api, child, items).items()
                    }
                )
        if _names(api, directory) != expected:
            raise AcquisitionRejected(_ERROR)
        return result

    def _verify_package(self, api, package, release):
        plugin_id = token(release["pluginId"])
        if _names(api, package) != {"catalog"}:
            raise AcquisitionRejected(_ERROR)
        with _child(api, package, "catalog") as catalog:
            if _names(api, catalog) != {plugin_id}:
                raise AcquisitionRejected(_ERROR)
            with _child(api, catalog, plugin_id) as plugin:
                contents = self._read_tree(
                    api, plugin, {item["path"]: item for item in release["files"]}
                )
            if _names(api, catalog) != {plugin_id}:
                raise AcquisitionRejected(_ERROR)
        if _names(api, package) != {"catalog"}:
            raise AcquisitionRejected(_ERROR)
        verify_archive(package_bytes(contents), release)

    def verify_tree(self, release):
        name = sha(release["package"]["sha256"])
        with (
            self._directory("packages") as (api, directory),
            _child(api, directory, name) as package,
        ):
            self._verify_package(api, package, release)
