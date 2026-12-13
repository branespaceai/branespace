"""Portable protocol checks plus explicitly native Windows custody rehearsals."""

from __future__ import annotations

import ctypes as c
import os
import sys
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from branespace.app.runtime.plugins import artifact_windows as windows
from branespace.app.runtime.plugins import artifact_windows_native as native
from branespace.app.runtime.plugins import artifacts
from branespace.app.runtime.plugins.artifact_filesystem import PluginRuntimeArtifactError
from branespace.app.runtime.plugins.snapshot_imports import runtime_entrypoint_target

PLUGIN_ID = "ai.branespace.fixture.windows"


class WindowsArtifactProtocolTests(unittest.TestCase):
    def test_sqlserver_fixture_cleanup_rejects_reparse_identity_and_owner_changes(self):
        from contextlib import nullcontext

        from tests.support.substrate import sqlserver

        with tempfile.TemporaryDirectory() as temporary:
            home = Path(temporary)
            (home / "runtime_artifacts").mkdir()
            for failure in ("reparse", "identity", "owner"):
                with self.subTest(failure=failure):
                    api = Mock()
                    api.root.return_value = nullcontext(70)
                    api.entries.return_value = (
                        native.DirectoryEntry(
                            "artifact", b"a" * 16, 0x400 if failure == "reparse" else 0
                        ),
                    )
                    api.facts.return_value = SimpleNamespace(
                        identifier=(b"b" if failure == "identity" else b"a") * 16,
                        directory=False,
                    )
                    api.security.inspect.side_effect = ["mutable", OSError("foreign owner")]
                    create = Mock(return_value=71)
                    with (
                        patch.object(sqlserver, "os", SimpleNamespace(name="nt")),
                        patch.object(native, "WindowsArtifactApi", return_value=api),
                        patch.object(
                            c,
                            "WinDLL",
                            create=True,
                            return_value=SimpleNamespace(CreateFileW=create),
                        ),
                        self.assertRaises(OSError),
                    ):
                        sqlserver.restore_fixture_runtime_artifact_acls(home)
                    api.security._api.SetSecurityInfo.assert_not_called()
                    if failure == "reparse":
                        create.assert_not_called()
                    else:
                        api.close.assert_called_once_with(71)

    def test_windows_names_reject_aliases_without_rewriting_canonical_paths(self):
        invalid = [
            "C:/runtime.py",
            "file:stream",
            "NUL.txt",
            "COM¹.txt",
            "LPT²",
            "CONOUT$",
            "runtime.py.",
            "runtime.py ",
            "file?.py",
            "bad\x01.py",
            "../runtime.py",
        ]
        for path in invalid:
            with (
                self.subTest(path=path),
                self.assertRaises((PluginRuntimeArtifactError, ValueError)),
            ):
                windows._paths((path,))
        for paths in [("A.py", "a.py"), ("A/x.py", "a/y.py"), ("a", "a/b.py")]:
            with self.subTest(paths=paths), self.assertRaises(PluginRuntimeArtifactError):
                windows._paths(paths)
        self.assertEqual(windows._paths(("Český/runtime.py",)), {"Český": {"runtime.py": None}})
        self.assertTrue(windows._executable("helper.CmD"))
        self.assertFalse(windows._executable("helper.py"))
        self.assertFalse(windows._executable("exe"))

    def test_native_layouts_use_windows_fixed_width_fields(self):
        self.assertEqual(c.sizeof(native._BasicInfo), 40)
        self.assertEqual(c.sizeof(native._StandardInfo), 24)
        self.assertEqual(c.sizeof(native._IdInfo), 24)
        if c.sizeof(c.c_void_p) == 8:
            self.assertEqual(c.sizeof(native._ObjectAttributes), 48)
            self.assertEqual(c.sizeof(native._UnicodeString), 16)
            self.assertEqual(native._RenameInfo.name.offset, 20)

    def test_directory_parser_bounds_offsets_unicode_and_file_identity(self):
        name = "runtime.py".encode("utf-16-le")
        buffer = bytearray(88 + len(name))
        buffer[60:64] = len(name).to_bytes(4, "little")
        buffer[72:88] = bytes(range(16))
        buffer[88:] = name
        (entry,) = native.parse_directory_page(bytes(buffer))
        self.assertEqual(entry.name, "runtime.py")
        self.assertEqual(entry.identifier, bytes(range(16)))
        for index, bad in ((0, 1), (0, 65536), (60, 3), (60, 512)):
            malformed = bytearray(buffer)
            malformed[index : index + 4] = bad.to_bytes(4, "little")
            with self.subTest(index=index, value=bad), self.assertRaises(OSError):
                native.parse_directory_page(bytes(malformed))
        buffer[88:90] = b"\x00\xd8"
        with self.assertRaises(OSError):
            native.parse_directory_page(bytes(buffer))

    def test_named_streams_and_multiple_streams_are_not_admitted(self):
        buffer = bytearray(38)
        buffer[4:8] = (14).to_bytes(4, "little")
        buffer[8:16] = (3).to_bytes(8, "little")
        buffer[24:] = "::$DATA".encode("utf-16-le")
        native.require_unnamed_stream_page(bytes(buffer), directory=False, size=3)
        with self.assertRaises(OSError):
            native.require_unnamed_stream_page(bytes(buffer), directory=True, size=3)
        buffer[:4] = (40).to_bytes(4, "little")
        with self.assertRaises(OSError):
            native.require_unnamed_stream_page(bytes(buffer), directory=False, size=3)

    def test_native_open_marshalling_uses_relative_nofollow_and_read_only_sharing(self):
        api = native.WindowsArtifactApi.__new__(native.WindowsArtifactApi)
        recorded = []

        def create(
            result,
            access,
            attributes,
            status,
            allocation,
            attrs,
            share,
            disposition,
            options,
            ea,
            length,
        ):
            value = attributes._obj
            name = value.name.contents
            recorded.append(
                (
                    value.root,
                    c.string_at(name.buffer, name.length).decode("utf-16-le"),
                    access,
                    share,
                    disposition,
                    options,
                )
            )
            result._obj.value = 123
            return 0

        api._create = create
        api.facts = Mock(return_value=SimpleNamespace(directory=False))
        self.assertEqual(api.open(99, "runtime.py", directory=False), 123)
        self.assertEqual(recorded, [(99, "runtime.py", 0x120089, 1, 1, 0x200060)])

    def test_native_rename_never_requests_target_replacement(self):
        api = native.WindowsArtifactApi.__new__(native.WindowsArtifactApi)
        recorded = []

        def rename(handle, status, buffer, length, info_class):
            info = native._RenameInfo.from_buffer(buffer)
            name = c.string_at(
                c.addressof(buffer) + native._RenameInfo.name.offset, info.name_length
            ).decode("utf-16-le")
            recorded.append((handle, info_class, info.replace, info.root, name))
            return -1073741771  # STATUS_OBJECT_NAME_COLLISION

        api._rename = rename
        api._dos_error = Mock(return_value=183)
        self.assertFalse(api.publish(7, 8, "a" * 64))
        self.assertEqual(recorded, [(7, 10, 0, 8, "a" * 64)])
        api._dos_error.assert_called_once_with(-1073741771)
        api._dos_error.return_value = 5
        with self.assertRaises(OSError):
            api.publish(7, 8, "b" * 64)
        api._rename = Mock(return_value=0)
        self.assertTrue(api.publish(7, 8, "c" * 64))

    def test_native_delete_marshalling_uses_one_byte_boolean(self):
        api = native.WindowsArtifactApi.__new__(native.WindowsArtifactApi)
        api._set_info = Mock(return_value=1)
        api.delete(7)
        handle, info_class, pointer, size = api._set_info.call_args.args
        self.assertEqual((handle, info_class, size, pointer._obj.value), (7, 4, 1, 1))

    def test_local_volume_requires_handle_guid_fixed_drive_ntfs_and_persistent_acls(self):
        api = native.WindowsArtifactApi.__new__(native.WindowsArtifactApi)
        path = r"\\?\Volume{01234567-89ab-cdef-0123-456789abcdef}\fixture"
        component_limit = 0

        def final_path(handle, buffer, capacity, flags):
            data = path.encode("utf-16-le")
            c.memmove(buffer, data, len(data))
            return len(data) // 2

        def volume(handle, label, size, serial, maximum, flags, name, capacity):
            maximum._obj.value = component_limit
            flags._obj.value = 8
            c.memmove(name, "NTFS\x00".encode("utf-16-le"), 10)
            return 1

        api._final_path, api._volume = final_path, volume
        api._drive_type = Mock(return_value=3)
        with self.assertRaises(OSError):
            api.local_volume(1)
        component_limit = 255
        self.assertEqual(api.local_volume(1), component_limit)
        api._drive_type.return_value = 4
        with self.assertRaises(OSError):
            api.local_volume(1)
        api._drive_type.return_value = 3
        path = r"\\server\share\fixture"
        with self.assertRaises(OSError):
            api.local_volume(1)

    def test_public_entrypoints_preserve_snapshot_bytes_and_retained_handle_order(self):
        api = _ProtocolApi()
        with (
            patch.object(windows, "WindowsArtifactApi", return_value=api),
            patch.object(artifacts.sys, "platform", "win32"),
        ):
            with patch.object(api, "descriptor", side_effect=AssertionError("unexpected write")):
                revision = artifacts.plugin_runtime_source_revision(
                    plugin_id=PLUGIN_ID,
                    source_root=Path("/source"),
                    artifact_paths=("pkg/runtime.py", "helper.CMD"),
                )
            self.assertFalse(api.handles)
            self.assertFalse(api.home.children)
            first = artifacts.stage_plugin_runtime_artifacts(
                app_home=Path("/home"),
                plugin_id=PLUGIN_ID,
                source_root=Path("/source"),
                artifact_paths=("pkg/runtime.py", "helper.CMD"),
            )
            self.assertEqual(first.runtime_artifact_revision, revision)
            self.assertEqual(
                artifacts.verify_plugin_runtime_artifact_stage(
                    app_home=Path("/home"),
                    plugin_id=PLUGIN_ID,
                    runtime_artifact_revision=first.runtime_artifact_revision,
                ),
                first,
            )
            snapshot = artifacts.snapshot_plugin_runtime_artifact_stage(
                app_home=Path("/home"),
                plugin_id=PLUGIN_ID,
                runtime_artifact_revision=first.runtime_artifact_revision,
            )
            self.assertEqual(
                dict(snapshot.contents)["pkg/runtime.py"], b"def register(): return 7\n"
            )
            self.assertEqual([item.executable for item in snapshot.artifacts], [True, False])
            second = artifacts.stage_plugin_runtime_artifacts(
                app_home=Path("/home"),
                plugin_id=PLUGIN_ID,
                source_root=Path("/source"),
                artifact_paths=("pkg/runtime.py", "helper.CMD"),
            )
            self.assertEqual(second, first)
        self.assertFalse(api.handles)
        self.assertEqual(len(api.home.children["runtime_artifacts"].children), 1)
        self.assertGreater(api.flushes, 0)
        self.assertEqual(api.unsealed, 0)

    def test_mutation_or_acl_drift_fails_before_snapshot_release(self):
        for mutation in ("bytes", "acl"):
            api = _ProtocolApi()
            with patch.object(windows, "WindowsArtifactApi", return_value=api):
                result = windows.stage(
                    app_home=Path("/home"),
                    plugin_id=PLUGIN_ID,
                    source_root=Path("/source"),
                    artifact_paths=("helper.CMD",),
                )
                api.mutate_read = mutation
                with self.subTest(mutation=mutation), self.assertRaises(PluginRuntimeArtifactError):
                    windows.snapshot(
                        app_home=Path("/home"), plugin_id=PLUGIN_ID, revision=result.revision
                    )
            self.assertFalse(api.handles)

    def test_uncertain_publication_preserves_orphan_and_never_deletes_renamed_tree(self):
        api = _ProtocolApi()
        api.fail_after_rename = True
        with (
            patch.object(windows, "WindowsArtifactApi", return_value=api),
            self.assertRaises(OSError),
        ):
            windows.stage(
                app_home=Path("/home"),
                plugin_id=PLUGIN_ID,
                source_root=Path("/source"),
                artifact_paths=("helper.CMD",),
            )
        self.assertFalse(api.handles)
        remaining = api.home.children["runtime_artifacts"].children
        self.assertEqual(len(remaining), 1)
        self.assertEqual(len(next(iter(remaining))), 64)
        self.assertEqual(api.deleted, 0)

    def test_source_mutation_cleans_owned_temporary_handles_without_unsealing(self):
        api = _ProtocolApi()
        api.mutate_read = "bytes"
        with (
            patch.object(windows, "WindowsArtifactApi", return_value=api),
            patch.object(artifacts.sys, "platform", "win32"),
            self.assertRaises(PluginRuntimeArtifactError),
        ):
            artifacts.plugin_runtime_source_revision(
                plugin_id=PLUGIN_ID, source_root=Path("/source"), artifact_paths=("helper.CMD",)
            )
        self.assertFalse(api.handles)
        self.assertFalse(api.home.children)
        with (
            patch.object(windows, "WindowsArtifactApi", return_value=api),
            self.assertRaises(PluginRuntimeArtifactError),
        ):
            windows.stage(
                app_home=Path("/home"),
                plugin_id=PLUGIN_ID,
                source_root=Path("/source"),
                artifact_paths=("helper.CMD",),
            )
        self.assertFalse(api.handles)
        self.assertFalse(api.home.children["runtime_artifacts"].children)
        self.assertEqual(api.unsealed, 0)


@dataclass
class _Node:
    identifier: int
    directory: bool
    access: str = "mutable"
    content: bytes = b""
    children: dict = field(default_factory=dict)
    change: int = 0
    parent: object = None
    name: str = ""
    deleted: bool = False


class _ProtocolApi:
    """Protocol double only: does not model Win32 ABI, ACLs, or filesystem races."""

    def __init__(self):
        self.serial = 1
        self.home, self.source = self.node(True), self.node(True)
        package = self.add(self.source, "pkg", True)
        self.add(package, "runtime.py", False, b"def register(): return 7\n")
        self.add(self.source, "helper.CMD", False, b"echo test\n")
        self.handles = {}
        self.writable_handles = set()
        self.handle_serial = 100
        self.security = self
        self.flushes = self.unsealed = self.deleted = 0
        self.mutate_read = None
        self.fail_after_rename = False

    def node(self, directory, content=b""):
        self.serial += 1
        return _Node(self.serial, directory, content=content)

    def add(self, parent, name, directory, content=b""):
        result = self.node(directory, content)
        result.parent, result.name = parent, name
        parent.children[name] = result
        parent.change += 1
        return result

    def handle(self, node):
        self.handle_serial += 1
        self.handles[self.handle_serial] = node
        return self.handle_serial

    def close(self, handle):
        node = self.handles.pop(handle)
        self.writable_handles.discard(handle)
        if node.deleted and not any(value is node for value in self.handles.values()):
            node.parent.children.pop(node.name)
            node.parent.change += 1

    @contextmanager
    def root(self, path):
        handle = self.handle(self.home if path.name == "home" else self.source)
        try:
            yield handle
        finally:
            self.close(handle)

    @contextmanager
    def opened(self, *args, **kwargs):
        handle = self.open(*args, **kwargs)
        try:
            yield handle
        finally:
            self.close(handle)

    def open(self, parent, name, *, directory, create=False, metadata_only=False, descriptor=None):
        parent = self.handles[parent]
        if create:
            if name in parent.children:
                raise FileExistsError()
            handle = self.handle(self.add(parent, name, directory))
            self.writable_handles.add(handle)
            return handle
        if name not in parent.children:
            raise FileNotFoundError()
        node = parent.children[name]
        if node.directory != directory:
            raise OSError()
        if (
            not directory
            and not metadata_only
            and any(self.handles[handle] is node for handle in self.writable_handles)
        ):
            raise OSError("protocol fixture models a Windows read-sharing conflict")
        return self.handle(node)

    def facts(self, handle):
        node = self.handles[handle]
        return native.FileFacts(
            1,
            node.identifier.to_bytes(16, "little"),
            16 if node.directory else 0,
            1,
            len(node.content),
            node.change,
            node.change,
            node.directory,
        )

    def entries(self, handle):
        return tuple(
            native.DirectoryEntry(
                name, value.identifier.to_bytes(16, "little"), 16 if value.directory else 0
            )
            for name, value in self.handles[handle].children.items()
        )

    @contextmanager
    def descriptor(self, access):
        yield SimpleNamespace(pointer=None)

    def inspect(self, handle):
        return self.handles[handle].access

    def seal(self, handle, access):
        if access == "mutable":
            self.unsealed += 1
        self.handles[handle].access = access
        self.handles[handle].change += 1

    def no_named_streams(self, handle, facts):
        pass

    def read(self, handle, maximum):
        node = self.handles[handle]
        if self.mutate_read == "bytes":
            node.change += 1
        elif self.mutate_read == "acl":
            node.access = "mutable"
        if len(node.content) > maximum:
            raise OSError()
        return node.content

    def write(self, handle, content):
        self.handles[handle].content = content
        self.handles[handle].change += 1

    def flush(self, handle):
        self.flushes += 1

    def publish(self, handle, parent, name):
        parent, node = self.handles[parent], self.handles[handle]
        if any(not self.handles[held].directory for held in self.writable_handles):
            raise OSError("published files must not retain Core write-sharing handles")
        if name in parent.children:
            return False
        del parent.children[node.name]
        node.name = name
        parent.children[name] = node
        parent.change += 1
        node.change += 1
        if self.fail_after_rename:
            raise OSError("fixed injected publication uncertainty")
        return True

    def delete(self, handle):
        node = self.handles[handle]
        if node.directory and node.children:
            raise OSError("directory is not empty")
        self.deleted += 1
        node.deleted = True


@unittest.skipUnless(sys.platform == "win32", "requires native Windows 11 x64 and local NTFS")
class NativeWindowsArtifactTests(unittest.TestCase):
    def test_real_concurrent_same_revision_publication_has_no_reader_sharing_conflict(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            home, source = root / "home", root / "source"
            home.mkdir()
            source.mkdir()
            (source / "runtime.py").write_bytes(b"def register(): return 7\n")
            barrier = threading.Barrier(2)
            publish = native.WindowsArtifactApi.publish

            def synchronized_publish(api, *args):
                barrier.wait(timeout=10)
                return publish(api, *args)

            def stage():
                return artifacts.stage_plugin_runtime_artifacts(
                    app_home=home,
                    plugin_id=PLUGIN_ID,
                    source_root=source,
                    artifact_paths=("runtime.py",),
                )

            try:
                with (
                    patch.object(native.WindowsArtifactApi, "publish", synchronized_publish),
                    ThreadPoolExecutor(max_workers=2) as pool,
                ):
                    first, second = pool.submit(stage), pool.submit(stage)
                    self.assertEqual(first.result(timeout=20), second.result(timeout=20))
                completed = tuple(
                    path
                    for path in (home / "runtime_artifacts").iterdir()
                    if not path.name.startswith(".tmp-")
                )
                self.assertEqual(len(completed), 1)
            finally:
                for generated in (home / "runtime_artifacts").iterdir():
                    _restore_fixture_acl(generated, ("runtime.py",))

    def test_real_install_enable_activate_pins_snapshot_loader_bytes(self):
        from branespace.app.runtime.storage.selection import initialize_selected_core
        from branespace.app.services.extensions.management.lifecycle.commands import activate_plugin
        from branespace.bootstrap.home.paths import ensure_home
        from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
        from tests.support.extensions.runtime_artifacts import (
            PLUGIN_ID as ACTIVATION_PLUGIN_ID,
        )
        from tests.support.extensions.runtime_artifacts import (
            activation_events,
            install_enable,
            write_plugin_release,
        )

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            home = ensure_home(root / ".branespace")
            initialize_selected_core(home)
            sources = root / "plugins"
            manifest = write_plugin_release(
                sources,
                version="0.1.0",
                artifact_contents={"runtime.py": b"def register(*args): return 7\n"},
                declared_paths=("runtime.py",),
            )
            stage = None
            try:
                install_enable(home, sources)
                result = activate_plugin(
                    home=home,
                    plugin_id=ACTIVATION_PLUGIN_ID,
                    plugin_source_roots=(sources,),
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                    actor_id="test-user",
                )
                self.assertTrue(result.activated)
                (event,) = activation_events(home)
                revision = event.payload["runtime_artifact_revision"]
                snapshot = artifacts.snapshot_plugin_runtime_artifact_stage(
                    app_home=home,
                    plugin_id=ACTIVATION_PLUGIN_ID,
                    runtime_artifact_revision=revision,
                )
                stage = snapshot.root_path
                (manifest.parent / "runtime.py").write_bytes(b"def register(*args): return 8\n")
                with runtime_entrypoint_target(
                    "runtime:register",
                    manifest_path=str(manifest),
                    runtime_artifact_snapshot=snapshot,
                ) as (function, _):
                    self.assertEqual(function(), 7)
            finally:
                if stage is not None:
                    _restore_fixture_acl(stage, ("runtime.py",))

    def test_real_stage_verify_snapshot_import_and_explicit_new_revision(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            home, source = root / "home", root / "source"
            home.mkdir()
            source.mkdir()
            (source / "runtime.py").write_bytes(b"def register(): return 7\n")
            (source / "helper.CMD").write_bytes(b"echo fixture\n")
            revision = artifacts.plugin_runtime_source_revision(
                plugin_id=PLUGIN_ID, source_root=source, artifact_paths=("runtime.py", "helper.CMD")
            )
            try:
                first = artifacts.stage_plugin_runtime_artifacts(
                    app_home=home,
                    plugin_id=PLUGIN_ID,
                    source_root=source,
                    artifact_paths=("runtime.py", "helper.CMD"),
                )
                self.assertEqual(first.runtime_artifact_revision, revision)
                self.assertEqual(
                    artifacts.verify_plugin_runtime_artifact_stage(
                        app_home=home,
                        plugin_id=PLUGIN_ID,
                        runtime_artifact_revision=first.runtime_artifact_revision,
                    ),
                    first,
                )
                snapshot = artifacts.snapshot_plugin_runtime_artifact_stage(
                    app_home=home,
                    plugin_id=PLUGIN_ID,
                    runtime_artifact_revision=first.runtime_artifact_revision,
                )
                (source / "runtime.py").write_bytes(b"def register(): return 8\n")
                with runtime_entrypoint_target(
                    "runtime:register",
                    manifest_path=str(source / "plugin.json"),
                    runtime_artifact_snapshot=snapshot,
                ) as (function, _):
                    self.assertEqual(function(), 7)
                second = artifacts.stage_plugin_runtime_artifacts(
                    app_home=home,
                    plugin_id=PLUGIN_ID,
                    source_root=source,
                    artifact_paths=("runtime.py", "helper.CMD"),
                )
                self.assertNotEqual(
                    first.runtime_artifact_revision, second.runtime_artifact_revision
                )
                self.assertTrue(first.root_path.is_dir())
                self.assertEqual([item.executable for item in first.artifacts], [True, False])
            finally:
                # Also restore exact test-owned orphan stages if publication
                # failed, so cleanup does not mask the original native error.
                for stage in (home / "runtime_artifacts").iterdir():
                    _restore_fixture_acl(stage, ("runtime.py", "helper.CMD"))

    def test_real_hardlink_refused_without_publishing_stage(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            home, source = root / "home", root / "source"
            home.mkdir()
            source.mkdir()
            (source / "runtime.py").write_bytes(b"fixture")
            os.link(source / "runtime.py", source / "alias.py")
            with self.assertRaises(PluginRuntimeArtifactError):
                artifacts.stage_plugin_runtime_artifacts(
                    app_home=home,
                    plugin_id=PLUGIN_ID,
                    source_root=source,
                    artifact_paths=("runtime.py",),
                )
            self.assertFalse(tuple((home / "runtime_artifacts").iterdir()))

    def test_real_named_stream_refused_without_publishing_stage(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            home, source = root / "home", root / "source"
            home.mkdir()
            source.mkdir()
            (source / "runtime.py").write_bytes(b"fixture")
            (source / "runtime.py:unexpected").write_bytes(b"hidden stream")
            with self.assertRaises(PluginRuntimeArtifactError):
                artifacts.stage_plugin_runtime_artifacts(
                    app_home=home,
                    plugin_id=PLUGIN_ID,
                    source_root=source,
                    artifact_paths=("runtime.py",),
                )
            self.assertFalse(tuple((home / "runtime_artifacts").iterdir()))

    def test_real_seal_blocks_content_write_and_rejects_acl_drift(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            home, source = root / "home", root / "source"
            home.mkdir()
            source.mkdir()
            (source / "runtime.py").write_bytes(b"fixture")
            try:
                stage = artifacts.stage_plugin_runtime_artifacts(
                    app_home=home,
                    plugin_id=PLUGIN_ID,
                    source_root=source,
                    artifact_paths=("runtime.py",),
                )
                with self.assertRaises(PermissionError):
                    (stage.root_path / "runtime.py").write_bytes(b"changed")
                _restore_fixture_acl(stage.root_path, ("runtime.py",))
                with self.assertRaises(PluginRuntimeArtifactError):
                    artifacts.snapshot_plugin_runtime_artifact_stage(
                        app_home=home,
                        plugin_id=PLUGIN_ID,
                        runtime_artifact_revision=stage.runtime_artifact_revision,
                    )
            finally:
                for generated in (home / "runtime_artifacts").iterdir():
                    _restore_fixture_acl(generated, ("runtime.py",))


def _restore_fixture_acl(root: Path, names: tuple[str, ...]) -> None:
    """Test-only owner cleanup of the exact generated regular fixture paths."""
    api = native.WindowsArtifactApi()
    kernel = c.WinDLL("kernel32", use_last_error=True)
    create = kernel.CreateFileW
    create.argtypes = [
        c.c_wchar_p,
        c.c_uint32,
        c.c_uint32,
        c.c_void_p,
        c.c_uint32,
        c.c_uint32,
        c.c_void_p,
    ]
    create.restype = c.c_void_p
    for path in (root, *(root / name for name in names)):
        handle = create(str(path), 0x60080, 7, None, 3, 0x02200000, None)
        if handle in {None, c.c_void_p(-1).value}:
            raise OSError("native fixture cleanup could not open owned path")
        try:
            api.facts(handle)  # Reject reparse/nonregular entries before changing their ACL.
            api.security.inspect(handle)  # Exact fixture owner/closed descriptor required.
            with api.security.descriptor("mutable") as descriptor:
                present, defaulted, dacl = c.c_int32(), c.c_int32(), c.c_void_p()
                security = api.security._api
                if (
                    not security.GetSecurityDescriptorDacl(
                        descriptor.pointer, c.byref(present), c.byref(dacl), c.byref(defaulted)
                    )
                    or not present.value
                    or defaulted.value
                ):
                    raise OSError("native fixture cleanup descriptor is unavailable")
                if security.SetSecurityInfo(handle, 1, 0x80000004, None, None, dacl, None):
                    raise OSError("native fixture cleanup could not restore owned ACL")
        finally:
            api.close(handle)
