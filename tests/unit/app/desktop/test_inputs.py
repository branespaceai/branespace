"""Distributed application reads must not loosen private instance custody."""

import json
import os
import shutil
import stat
import subprocess
import tempfile
import unittest
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from branespace.app.runtime.desktop import (
    application,
    bundles,
    catalog,
    files,
    inputs,
    inputs_windows,
)
from branespace.app.runtime.desktop.files import DesktopServiceError
from branespace.app.runtime.plugins.artifact_windows_native import (
    DirectoryEntry,
    FileFacts,
    WindowsArtifactApi,
)
from branespace.app.runtime.plugins.artifact_windows_security import WindowsSecurityFacts

ROOT = Path(__file__).resolve().parents[4]


def changed_stat(info, **changes):
    return SimpleNamespace(
        **{
            **{key: getattr(info, key) for key in dir(info) if key.startswith("st_")},
            **changes,
        }
    )


@unittest.skipIf(os.name == "nt", "POSIX shared application ownership")
class SharedApplicationInputsTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory(dir="/tmp"))).resolve()
        self.metadata = self.root / "desktop.json"
        self.value = {
            "schema": application.APP_SCHEMA,
            "compatibility_sha256": "sha256:" + "a" * 64,
        }
        self.metadata.write_text(json.dumps(self.value))
        self.metadata.chmod(0o644)

    def ownership(self, owner, *, all_paths=False):
        original_lstat, original_fstat = Path.lstat, os.fstat

        def lstat(path, *args, **kwargs):
            info = original_lstat(path, *args, **kwargs)
            if all_paths and path.is_relative_to(self.root):
                return changed_stat(info, st_uid=owner)
            return info

        self.enterContext(patch.object(Path, "lstat", lstat))
        self.enterContext(
            patch.object(os, "fstat", lambda fd: changed_stat(original_fstat(fd), st_uid=owner))
        )

    def starter(self):
        root = self.root / "plugins"
        for group in ("stewards", "runtimes"):
            (root / group).mkdir(parents=True)
        plugin = root / "stewards/conversations"
        plugin.mkdir()
        shutil.copyfile(ROOT / "plugins/core.conversations/plugin.json", plugin / "plugin.json")
        self.enterContext(
            patch.object(
                catalog, "starter_plugin_ids", return_value={"ai.branespace.core.conversations"}
            )
        )
        return plugin

    def test_public_metadata_is_accepted_only_by_application_reader(self):
        self.assertEqual(inputs.read_json(self.metadata), self.value)
        with self.assertRaises(DesktopServiceError):
            files.read_json(self.metadata)

    def test_root_owned_metadata_is_not_private_service_authority(self):
        self.metadata.chmod(0o600)
        self.ownership(0)
        self.assertEqual(inputs.read_json(self.metadata), self.value)
        with self.assertRaises(DesktopServiceError):
            files.read_json(self.metadata)

    @unittest.skipIf(os.name == "posix" and os.getuid() == 0, "ordinary-user application reader")
    def test_macos_shared_registration_binds_the_bundle_and_launchd_definition(self):
        import hashlib

        from branespace.app.runtime.custody.registrations import SharedPackageRegistration
        from branespace.app.runtime.desktop import launchd
        from branespace.app.runtime.desktop.selection import DesktopSelection, ServicePaths
        from branespace.app.runtime.web_shell.processes import WebShellLaunchSpec

        app = self.root / "Branespace.app"
        resources = app / "Contents/Resources"
        resources.mkdir(parents=True)
        command = app / "Contents/MacOS/BranespaceCLI"
        command.parent.mkdir()
        command.write_bytes(b"\xcf\xfa\xed\xfe")  # File-admission seam, never executed.
        command.chmod(0o755)
        selection = DesktopSelection(
            WebShellLaunchSpec(
                **{
                    key: resources / "release" / name
                    for key, name in application.RELEASE_FILES.items()
                },
                expected_compatibility_record_sha256="sha256:" + "a" * 64,
                app_home=self.root / "home",
            ),
            "00000000-0000-0000-0000-000000000001",
            resources / "runtime/bin/python3.14",
        )
        paths = ServicePaths(self.root / "home", self.root, "darwin")
        self.assertIsNone(SharedPackageRegistration.for_selection(paths, selection))
        self.ownership(0, all_paths=True)
        shared = SharedPackageRegistration.for_selection(paths, selection)
        self.assertEqual(shared._command, command)
        record = shared._record("preparing").decode().splitlines()
        self.assertEqual(record[1:4], [str(os.getuid()), paths.label, selection.installation_id])
        self.assertEqual(
            record[5], hashlib.sha256(launchd.definition(paths, selection)).hexdigest()
        )
        command.write_bytes(b"\x7fELF")
        with self.assertRaises(DesktopServiceError):
            SharedPackageRegistration.for_selection(paths, selection)

    def test_shared_inputs_reach_spec_without_initializing_home(self):
        self.starter()
        runtime = self.root / "runtime"
        runtime.mkdir()
        self.ownership(0, all_paths=True)
        home = self.root / "instance"
        with (
            patch.object(application.sys, "executable", str(runtime / "bin/python3.14")),
            patch.object(application.sys, "prefix", str(runtime)),
            patch.object(application.sys, "base_prefix", str(runtime)),
        ):
            spec = application.app_spec(self.root, home)
        self.assertEqual(spec.plugin_source_roots, (self.root / "plugins",))
        self.assertFalse(home.exists())
        with self.assertRaises(DesktopServiceError):
            files.directory(self.root)
        with self.assertRaises(DesktopServiceError):
            bundles.fingerprint(self.root)

    def desktop_catalog(self):
        import hashlib

        from branespace.app.runtime.desktop import selection
        from branespace.app.runtime.web_shell import installed_core, release_custody
        from branespace.bootstrap.home import installed_runtime

        plugin_id = "ai.branespace.core.conversations"
        relative = f"stewards/{plugin_id}"
        plugin = self.starter().rename(self.root / "plugins" / relative)
        digest = hashlib.sha256((plugin / "plugin.json").read_bytes()).hexdigest()
        inventory = json.dumps(
            {
                "schema": "branespace.desktop_starter_inventory.v1",
                "plugins": {plugin_id: {"catalog_path": relative}},
                "files": {f"plugins/{relative}/plugin.json": {"sha256": "sha256:" + digest}},
            }
        ).encode()
        (self.root / "starter-plugins.json").write_bytes(inventory)
        runtime = self.root / "runtime"
        runtime.mkdir()
        executable = runtime / "bin/python3.14"
        self.enterContext(patch.object(application.sys, "executable", str(executable)))
        self.enterContext(patch.object(application.sys, "prefix", str(runtime)))
        self.enterContext(patch.object(application.sys, "base_prefix", str(runtime)))
        paths = selection.ServicePaths(self.root / "instance", self.root)
        self.enterContext(patch.object(selection, "paths_for", return_value=paths))
        metadata = installed_runtime.persist_installed_runtime_metadata(
            paths.home, installed_runtime.InstalledRuntimeMetadata.create(shell_port=8765)
        )
        spec = application.app_spec(self.root, paths.home)
        verify = self.enterContext(patch.object(release_custody, "verify_web_shell_release"))
        verify.return_value.compatibility_lock.contents = json.dumps(
            {
                "schema_id": installed_core.DESKTOP_RELEASE_INPUTS_SCHEMA_ID,
                "artifacts": {
                    "starter_inventory": {
                        "sha256": "sha256:" + hashlib.sha256(inventory).hexdigest()
                    }
                },
            }
        ).encode()
        return paths, selection.DesktopSelection(spec, metadata.installation_id, executable), verify

    def test_discovery_caches_only_packaged_directories_and_never_grants_replacement(self):
        paths, _, verify = self.desktop_catalog()
        directory = self.root / "plugins/stewards/ai.branespace.core.conversations"
        self.assertEqual(catalog.verified_starter_directories(), frozenset({directory}))
        self.assertEqual(catalog.verified_starter_directories(), frozenset({directory}))
        verify.assert_called_once()
        manifest = directory / "plugin.json"
        manifest.write_bytes(manifest.read_bytes() + b"\n")
        self.assertIsNone(catalog.verified_starter_catalog(paths.home))
        self.assertEqual(verify.call_count, 2)

    def test_discovery_rejects_inventory_substitution_and_ordinary_interpreter(self):
        _, _, verify = self.desktop_catalog()
        with patch.object(application.sys, "prefix", str(self.root / "venv")):
            self.assertEqual(catalog.verified_starter_directories(), frozenset())
        verify.assert_not_called()
        (self.root / "starter-plugins.json").write_bytes(b"{}")
        self.assertEqual(catalog.verified_starter_directories(), frozenset())

    def test_starter_catalog_verified_before_registration_and_during_origin_rebind(self):
        paths, selected, verify = self.desktop_catalog()
        self.assertEqual(catalog.verified_starter_catalog(paths.home), self.root / "plugins")
        verify.assert_called_once_with(
            **{
                key: self.root / "release" / name for key, name in application.RELEASE_FILES.items()
            },
            expected_compatibility_record_sha256=self.value["compatibility_sha256"],
        )
        self.assertFalse(paths.directory.exists())
        paths.prepare(login=False)
        files.write_bytes(paths.selection, files.json_bytes(selected.payload()))
        self.assertEqual(catalog.verified_starter_catalog(paths.home), self.root / "plugins")

    def test_starter_catalog_rejects_mismatched_selection_or_home(self):
        paths, selected, verify = self.desktop_catalog()
        paths.prepare(login=False)
        for changed in (
            replace(selected, spec=replace(selected.spec, plugin_source_roots=(self.root,))),
            replace(selected, installation_id=str(uuid4())),
            replace(selected, interpreter=self.root / "other"),
        ):
            with self.subTest(changed=changed):
                files.write_bytes(
                    paths.selection, files.json_bytes(changed.payload()), replace=True
                )
                self.assertIsNone(catalog.verified_starter_catalog(paths.home))
        self.assertIsNone(catalog.verified_starter_catalog(self.root / "missing"))
        verify.assert_not_called()

    def test_starter_catalog_requires_running_desktop_and_bound_inventory(self):
        from branespace.app.runtime.web_shell import installed_core

        paths, _, verify = self.desktop_catalog()
        with patch.object(application.sys, "prefix", str(self.root / "venv")):
            self.assertIsNone(catalog.verified_starter_catalog(paths.home))
        with patch.object(application.sys, "base_prefix", str(self.root / "other")):
            self.assertIsNone(catalog.verified_starter_catalog(paths.home))
        verify.assert_not_called()
        verify.return_value.compatibility_lock.contents = b'{"schema_id":"server"}'
        self.assertIsNone(catalog.verified_starter_catalog(paths.home))
        verify.side_effect = installed_core.WebShellReleaseError("starter inventory differs")
        self.assertIsNone(catalog.verified_starter_catalog(paths.home))
        self.assertEqual(verify.call_count, 2)

    def test_foreign_metadata_owner_is_rejected(self):
        self.ownership(os.getuid() + 100)
        with self.assertRaises(DesktopServiceError):
            inputs.read_json(self.metadata)

    def test_foreign_parent_owner_is_rejected_even_when_not_publicly_writable(self):
        original = Path.lstat
        with (
            patch.object(
                Path,
                "lstat",
                lambda path: (
                    changed_stat(original(path), st_uid=os.getuid() + 100)
                    if path == self.root
                    else original(path)
                ),
            ),
            self.assertRaises(DesktopServiceError),
        ):
            inputs.read_json(self.metadata)

    def test_writable_metadata_or_application_directory_is_rejected(self):
        for mode in (0o620, 0o602, 0o666):
            with self.subTest(mode=mode):
                self.metadata.chmod(mode)
                with self.assertRaises(DesktopServiceError):
                    inputs.read_json(self.metadata)
        self.metadata.chmod(0o644)
        for mode in (0o770, 0o707, 0o1777):
            with self.subTest(directory_mode=mode):
                self.root.chmod(mode)
                with self.assertRaises(DesktopServiceError):
                    inputs.read_json(self.metadata)
        self.root.chmod(0o700)

    def test_macos_applications_container_is_distinct_from_mutable_application_inputs(self):
        import grp

        target = Path("/Applications/Fixture.app/Contents/Resources")
        original = Path.lstat
        ordinary = changed_stat(
            original(self.root), st_uid=0, st_gid=0, st_mode=stat.S_IFDIR | 0o755
        )
        applications = changed_stat(ordinary, st_gid=80, st_mode=stat.S_IFDIR | 0o775)

        def observed(path):
            if path == Path("/Applications"):
                return applications
            if path.is_relative_to(Path("/Applications")):
                return ordinary
            return original(path)

        with (
            patch("sys.platform", "darwin"),
            patch.object(grp, "getgrnam", return_value=SimpleNamespace(gr_gid=80)),
            patch.object(Path, "lstat", observed),
        ):
            inputs.directory(target)
            # The exception is only the OS container, never a writable input.
            with self.assertRaises(DesktopServiceError):
                inputs.directory(Path("/Applications"))
            ordinary = changed_stat(ordinary, st_mode=stat.S_IFDIR | 0o775)
            with self.assertRaises(DesktopServiceError):
                inputs.directory(target)
            ordinary = changed_stat(ordinary, st_mode=stat.S_IFDIR | 0o755)
            for owner, group, mode in ((1, 80, 0o775), (0, 81, 0o775), (0, 80, 0o777)):
                applications = changed_stat(
                    applications, st_uid=owner, st_gid=group, st_mode=stat.S_IFDIR | mode
                )
                with (
                    self.subTest(owner=owner, group=group, mode=mode),
                    self.assertRaises(DesktopServiceError),
                ):
                    inputs.directory(target)
            applications = changed_stat(
                applications, st_uid=0, st_gid=80, st_mode=stat.S_IFDIR | 0o775
            )
            with patch("sys.platform", "linux"), self.assertRaises(DesktopServiceError):
                inputs.directory(target)

    def test_path_indirection_and_parent_traversal_are_rejected(self):
        real = self.root / "real"
        real.mkdir()
        alias = self.root / "alias"
        alias.symlink_to(real, target_is_directory=True)
        for path in (Path("relative"), alias, real / "..", alias / "child"):
            with self.subTest(path=path), self.assertRaises(DesktopServiceError):
                inputs.directory(path)
        link = self.root / "metadata-link"
        link.symlink_to(self.metadata)
        with self.assertRaises((DesktopServiceError, OSError)):
            inputs.read_json(link)
        os.link(self.metadata, self.root / "hardlink")
        with self.assertRaises(DesktopServiceError):
            inputs.read_json(self.metadata)

    def test_special_files_fail_without_blocking(self):
        fifo = self.root / "pipe"
        os.mkfifo(fifo, 0o600)
        with self.assertRaises(DesktopServiceError):
            inputs.read_json(fifo)

    def test_metadata_is_bounded_and_rejects_malformed_or_ambiguous_json(self):
        for raw in (
            b"x" * (inputs.MAX_METADATA_BYTES + 1),
            b'{"schema":1,"schema":2}',
            b"[]",
            b"\xff",
            b'{"a":',
            b"[" * 2000,
        ):
            with self.subTest(prefix=raw[:20]):
                self.metadata.write_bytes(raw)
                with self.assertRaises(DesktopServiceError):
                    inputs.read_json(self.metadata)

    def test_change_during_metadata_read_is_rejected(self):
        original = os.fstat
        calls = 0

        def changing(fd):
            nonlocal calls
            calls += 1
            info = original(fd)
            return changed_stat(info, st_mtime_ns=info.st_mtime_ns + calls)

        with patch.object(os, "fstat", changing), self.assertRaises(DesktopServiceError):
            inputs.read_json(self.metadata)

    def test_catalog_checks_nested_files_before_discovery(self):
        plugin = self.starter()
        nested = plugin / "runtime"
        nested.mkdir()
        code = nested / "provider.py"
        code.write_text("raise AssertionError('catalogue must never execute code')\n")
        self.assertEqual(catalog.catalog_roots(self.root), (self.root / "plugins",))
        for mode in (0o666, stat.S_ISVTX | 0o777):
            code.chmod(mode)
            with patch.object(catalog, "discover_source_plugins") as discover:
                with self.assertRaisesRegex(DesktopServiceError, "catalog_unavailable"):
                    catalog.catalog_roots(self.root)
                discover.assert_not_called()
        code.unlink()
        code.symlink_to(plugin / "plugin.json")
        with self.assertRaisesRegex(DesktopServiceError, "catalog_unavailable"):
            catalog.catalog_roots(self.root)

    def test_catalog_rejects_foreign_files_links_specials_and_excess_entries(self):
        plugin = self.starter()
        with patch.object(inputs, "MAX_CATALOG_ENTRIES", 1), self.assertRaises(DesktopServiceError):
            catalog.catalog_roots(self.root)
        path = plugin / "foreign"
        path.write_text("inert")
        original = os.DirEntry.stat
        with (
            patch.object(
                os.DirEntry,
                "stat",
                lambda entry, **kwargs: (
                    changed_stat(original(entry, **kwargs), st_uid=os.getuid() + 100)
                    if entry.name == "foreign"
                    else original(entry, **kwargs)
                ),
            ),
            self.assertRaises(DesktopServiceError),
        ):
            catalog.catalog_roots(self.root)
        path.unlink()
        os.mkfifo(path)
        with self.assertRaises(DesktopServiceError):
            catalog.catalog_roots(self.root)


class WindowsApplicationInputLogicTests(unittest.TestCase):
    """Fault injection supplements, but cannot replace, the native checks below."""

    def setUp(self):
        self.root = Path.cwd().resolve() / "fixture"
        self.facts = FileFacts(1, b"x" * 16, 0x20, 1, 2, 3, 4, False)
        self.api = SimpleNamespace(
            facts=lambda handle: self.facts,
            no_named_streams=lambda handle, facts: None,
            security=SimpleNamespace(inspect=lambda handle: "mutable"),
            root=self.opened,
            root_chain=self.chain,
            opened=self.opened,
            read=lambda handle, maximum: b"{}",
            entries=lambda handle: (),
        )
        self.api.security.describe = lambda handle: WindowsSecurityFacts(
            "S-1-5-21-1001", 0x1004, ()
        )
        self.api.security.private_access = lambda descriptor: self.api.security.inspect(1)
        self.enterContext(patch.object(inputs_windows, "WindowsArtifactApi", return_value=self.api))

    @contextmanager
    def opened(self, *args, **kwargs):
        yield 1

    @contextmanager
    def chain(self, *args, **kwargs):
        yield (1,)

    def test_bounded_read_accepts_only_same_bytes_and_security_state(self):
        self.assertEqual(inputs_windows.read_bytes(self.root / "desktop.json", 2), b"{}")
        with self.assertRaises(DesktopServiceError):
            inputs_windows.read_bytes(self.root / "desktop.json", 1)
        self.api.read = lambda handle, maximum: b"{"
        with self.assertRaises(DesktopServiceError):
            inputs_windows.read_bytes(self.root / "desktop.json", 2)

    def test_changes_during_read_are_rejected(self):
        for field in ("identifier", "size", "change_time", "attributes"):
            before = self.facts

            def changed(handle, maximum, *, field=field, before=before):
                value = b"y" * 16 if field == "identifier" else 99
                self.facts = replace(before, **{field: value})
                return b"{}"

            self.api.read = changed
            with self.subTest(field=field), self.assertRaises(DesktopServiceError):
                inputs_windows.read_bytes(self.root / "desktop.json", 2)
            self.facts = before

    def test_native_failures_and_unrecognized_access_fail_closed(self):
        for error in (OSError("sensitive-path"), PermissionError("sensitive-owner")):
            with (
                patch.object(self.api.security, "inspect", side_effect=error),
                self.assertRaisesRegex(DesktopServiceError, "^invalid_app_bundle$"),
            ):
                inputs_windows.directory(self.root)
        self.api.security.inspect = lambda handle: "public"
        with self.assertRaises(DesktopServiceError):
            inputs_windows.directory(self.root)

    def test_metadata_replacement_and_security_change_are_rejected(self):
        before = self.facts
        observations = iter([before, before, before, replace(before, identifier=b"z" * 16)])
        self.api.facts = lambda handle: next(observations)
        with self.assertRaises(DesktopServiceError):
            inputs_windows.read_bytes(self.root / "desktop.json", 2)
        self.api.facts = lambda handle: before
        access = iter(["mutable", "read", "mutable"])
        self.api.security.inspect = lambda handle: next(access)
        with self.assertRaises(DesktopServiceError):
            inputs_windows.read_bytes(self.root / "desktop.json", 2)

    def test_catalog_rejects_reparses_aliases_invalid_names_and_entry_overflow(self):
        ordinary = DirectoryEntry("one.py", self.facts.identifier, self.facts.attributes)
        for entries, maximum in (
            ((replace(ordinary, attributes=0x400),), 10),
            ((ordinary, replace(ordinary, name="ONE.PY")), 10),
            ((replace(ordinary, name="CON.txt"),), 10),
            ((ordinary,), 0),
            ((replace(ordinary, identifier=b"z" * 16),), 10),
        ):
            self.api.entries = lambda handle, entries=entries: entries
            with self.subTest(entries=entries), self.assertRaises(DesktopServiceError):
                inputs_windows.catalog_tree(self.root, maximum)

    def test_catalog_change_and_excessive_depth_are_rejected(self):
        ordinary = DirectoryEntry("one.py", self.facts.identifier, self.facts.attributes)
        pages = iter([(ordinary,), ()])
        self.api.entries = lambda handle: next(pages)
        with self.assertRaises(DesktopServiceError):
            inputs_windows.catalog_tree(self.root, 10)
        with self.assertRaises(DesktopServiceError):
            inputs_windows._scan(self.api, 1, 10, inputs_windows._MAX_DEPTH + 1)

    def test_windows_dispatch_avoids_posix_read_and_permission_flags(self):
        with (
            patch.object(inputs.os, "name", "nt"),
            patch.object(inputs_windows, "directory") as directory,
            patch.object(inputs_windows, "read_bytes", return_value=b"{}") as read,
            patch.object(inputs_windows, "catalog_tree") as tree,
        ):
            inputs.directory(self.root)
            self.assertEqual(inputs.read_json(self.root), {})
            inputs.catalog_tree(self.root)
        directory.assert_called_once_with(self.root)
        read.assert_called_once_with(self.root, inputs.MAX_METADATA_BYTES)
        tree.assert_called_once_with(self.root, inputs.MAX_CATALOG_ENTRIES)


@unittest.skipUnless(os.name == "nt", "native local NTFS is required")
class WindowsApplicationInputsTests(unittest.TestCase):
    def setUp(self):
        self.parent = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.api = WindowsArtifactApi()
        self.root = self.make(self.parent / "personal app")
        self.value = {
            "schema": application.APP_SCHEMA,
            "compatibility_sha256": "sha256:" + "a" * 64,
        }
        self.metadata = self.make(self.root / "desktop.json", json.dumps(self.value).encode())

    def make(self, path, raw=None):
        with (
            self.api.root(path.parent) as parent,
            self.api.security.descriptor("mutable") as descriptor,
            self.api.opened(
                parent, path.name, directory=raw is None, create=True, descriptor=descriptor
            ) as handle,
        ):
            if raw is not None:
                self.api.write(handle, raw)
        return path

    def starter(self):
        plugins = self.make(self.root / "plugins")
        stewards = self.make(plugins / "stewards")
        self.make(plugins / "runtimes")
        plugin = self.make(stewards / "fixture")
        # Copy a real inert manifest supplied with the test payload; discovery
        # must never import or execute the sibling runtime file.
        raw = (ROOT / "plugins/core.conversations/plugin.json").read_bytes()
        self.make(plugin / "plugin.json", raw)
        self.make(plugin / "never_execute.py", b"raise AssertionError('must stay inert')\n")
        self.enterContext(
            patch.object(catalog, "starter_plugin_ids", return_value={json.loads(raw)["id"]})
        )
        return plugin

    def test_private_metadata_and_catalog_reach_app_spec_without_instance_mutation(self):
        self.starter()
        runtime = self.make(self.root / "runtime")
        home = self.parent / "uncreated instance"
        for prefix in ("", "\\\\?\\"):
            with (
                self.subTest(prefix=prefix),
                patch.object(application.sys, "executable", prefix + str(runtime / "python.exe")),
                patch.object(application.sys, "prefix", prefix + str(runtime)),
                patch.object(application.sys, "base_prefix", prefix + str(runtime)),
            ):
                spec = application.app_spec(self.root, home)
                self.assertEqual(spec.app_home, home)
                self.assertEqual(spec.plugin_source_roots, (self.root / "plugins",))
                with (
                    patch.object(application.sys, "base_prefix", prefix + str(self.parent)),
                    self.assertRaisesRegex(DesktopServiceError, "app_runtime_unavailable"),
                ):
                    application.app_spec(self.root, home)
        self.assertFalse(home.exists())

    def test_unprotected_metadata_and_directory_are_rejected_without_changing_acl(self):
        for path in (self.metadata, self.root):
            result = subprocess.run(
                ["icacls.exe", str(path), "/grant", "*S-1-1-0:(R)"],
                capture_output=True,
                timeout=10,
            )
            self.assertEqual(result.returncode, 0)
            with self.assertRaises(DesktopServiceError):
                if path == self.root:
                    inputs.directory(path)
                else:
                    inputs.read_json(path)
        with self.assertRaises(DesktopServiceError):
            inputs.directory(self.parent)

    def test_hardlinks_alternate_streams_and_active_writer_are_rejected(self):
        link = self.root / "alias"
        os.link(self.metadata, link)
        with self.assertRaises(DesktopServiceError):
            inputs.read_json(self.metadata)
        link.unlink()
        stream = Path(str(self.metadata) + ":hidden")
        stream.write_bytes(b"inert")
        try:
            with self.assertRaises(DesktopServiceError):
                inputs.read_json(self.metadata)
        finally:
            stream.unlink()
        with self.metadata.open("r+b"), self.assertRaises(DesktopServiceError):
            inputs.read_json(self.metadata)
        self.assertEqual(inputs.read_json(self.metadata), self.value)

    def test_junction_root_and_nested_catalog_junction_are_rejected(self):
        plugin = self.starter()
        alias = self.root / "alias"
        result = subprocess.run(
            ["cmd.exe", "/d", "/c", "mklink", "/J", str(alias), str(plugin)],
            capture_output=True,
            timeout=10,
        )
        self.assertEqual(result.returncode, 0)
        try:
            with self.assertRaises(DesktopServiceError):
                inputs.directory(alias)
            with self.assertRaises(DesktopServiceError):
                inputs.catalog_tree(self.root)
        finally:
            alias.rmdir()

    def test_catalog_inspects_nested_file_acl_and_count_before_discovery(self):
        plugin = self.starter()
        self.assertEqual(catalog.catalog_roots(self.root), (self.root / "plugins",))
        with patch.object(inputs, "MAX_CATALOG_ENTRIES", 1), self.assertRaises(DesktopServiceError):
            catalog.catalog_roots(self.root)
        result = subprocess.run(
            ["icacls.exe", str(plugin / "never_execute.py"), "/grant", "*S-1-1-0:(R)"],
            capture_output=True,
            timeout=10,
        )
        self.assertEqual(result.returncode, 0)
        with patch.object(catalog, "discover_source_plugins") as discover:
            with self.assertRaises(DesktopServiceError):
                catalog.catalog_roots(self.root)
            discover.assert_not_called()

    def test_metadata_rejects_overflow_and_ambiguous_json(self):
        for raw in (b"x" * (inputs.MAX_METADATA_BYTES + 1), b'{"x":1,"x":2}', b"[]", b"\xff"):
            self.metadata.write_bytes(raw)
            with self.subTest(size=len(raw)), self.assertRaises(DesktopServiceError):
                inputs.read_json(self.metadata)


class WindowsSharedApplicationPolicyTests(unittest.TestCase):
    def setUp(self):
        self.descriptor = WindowsSecurityFacts(
            inputs_windows._ADMIN,
            0x1004,
            (
                (inputs_windows._ADMIN, inputs_windows._FULL, 0, 0),
                (inputs_windows._SYSTEM, inputs_windows._FULL, 0, 0),
                (inputs_windows._USERS, inputs_windows._EXECUTE, 0, 0),
            ),
        )

    def test_shared_files_require_exact_protected_admin_system_and_user_access(self):
        for owner in (inputs_windows._ADMIN, inputs_windows._SYSTEM):
            facts = replace(self.descriptor, owner=owner)
            self.assertEqual(inputs_windows._shared_access(facts, directory=True), "shared-execute")
        entries = self.descriptor.entries
        rejected = (
            replace(self.descriptor, owner="S-1-5-21-1001"),
            replace(self.descriptor, owner=inputs_windows._INSTALLER),
            replace(self.descriptor, control=4),
            replace(self.descriptor, entries=entries[:-1]),
            replace(self.descriptor, entries=entries + (("S-1-1-0", 1, 0, 0),)),
            replace(
                self.descriptor, entries=entries[:-1] + ((inputs_windows._USERS, 0x1301BF, 0, 0),)
            ),
            replace(
                self.descriptor, entries=entries[:-1] + ((inputs_windows._USERS, 0x1200A9, 0, 16),)
            ),
            replace(
                self.descriptor, entries=entries[:-1] + ((inputs_windows._USERS, 0x1200A9, 1, 0),)
            ),
        )
        for descriptor in rejected:
            with self.subTest(descriptor=descriptor), self.assertRaises(DesktopServiceError):
                inputs_windows._shared_access(descriptor, directory=False)

    def test_read_only_files_do_not_authorize_directory_traversal(self):
        facts = replace(
            self.descriptor,
            entries=self.descriptor.entries[:-1] + ((inputs_windows._USERS, 0x120089, 0, 0),),
        )
        self.assertEqual(inputs_windows._shared_access(facts, directory=False), "shared-read")
        with self.assertRaises(DesktopServiceError):
            inputs_windows._shared_access(facts, directory=True)

    def test_os_ancestor_sibling_creation_cannot_authorize_replacement(self):
        # Standard OS owners and inherited read/execute are acceptable above the
        # protected tree. Creating a new sibling grants no existing-child delete.
        for owner in (inputs_windows._ADMIN, inputs_windows._SYSTEM, inputs_windows._INSTALLER):
            facts = replace(
                self.descriptor,
                owner=owner,
                control=4,
                entries=((inputs_windows._USERS, 0x1200AF, 0, 16),),
            )
            inputs_windows._ancestor_access(facts)
        for mask in (0x40, 0x10000, 0x40000, 0x80000, 0x10, 0x100, 0x40000000, 0x10000000):
            facts = replace(self.descriptor, entries=(("S-1-1-0", mask, 0, 0),))
            with self.subTest(mask=mask), self.assertRaises(DesktopServiceError):
                inputs_windows._ancestor_access(facts)
        with self.assertRaises(DesktopServiceError):
            inputs_windows._ancestor_access(replace(self.descriptor, owner="S-1-5-21-1001"))


@unittest.skipUnless(
    os.name == "nt" and os.environ.get("BRANESPACE_DISPOSABLE_SHARED_APPLICATION_TEST") == "1",
    "explicit disposable hosted Windows administrator fixture",
)
class WindowsSharedApplicationNativeTests(unittest.TestCase):
    def setUp(self):
        self.assertEqual(os.environ.get("GITHUB_ACTIONS"), "true")
        self.root = Path(os.environ["PROGRAMFILES"]) / ("BranespaceRnD-" + uuid4().hex)
        self.assertFalse(self.root.exists())
        self.root.mkdir()
        self.addCleanup(shutil.rmtree, self.root)
        self.api = WindowsArtifactApi()
        self.sddl = "O:BAG:BAD:P(A;;FA;;;BA)(A;;FA;;;SY)(A;;0x1200a9;;;BU)"
        self.secure(self.root)
        self.metadata = self.make(self.root / "desktop.json", b'{"fixture":true}')

    def secure(self, path, sddl=None):
        # Fixture-only native descriptor installation, never an application reader.
        import ctypes as c

        api = c.WinDLL("advapi32", use_last_error=True)
        kernel = c.WinDLL("kernel32", use_last_error=True)
        convert = api.ConvertStringSecurityDescriptorToSecurityDescriptorW
        convert.argtypes = [c.c_wchar_p, c.c_uint32, c.POINTER(c.c_void_p), c.c_void_p]
        convert.restype = c.c_int32
        apply = api.SetFileSecurityW
        apply.argtypes = [c.c_wchar_p, c.c_uint32, c.c_void_p]
        apply.restype = c.c_int32
        kernel.LocalFree.argtypes = [c.c_void_p]
        kernel.LocalFree.restype = c.c_void_p
        descriptor = c.c_void_p()
        self.assertTrue(convert(sddl or self.sddl, 1, c.byref(descriptor), None))
        try:
            self.assertTrue(apply(str(path), 0x80000005, descriptor), c.get_last_error())
        finally:
            self.assertFalse(kernel.LocalFree(descriptor))

    def make(self, path, raw=None):
        if raw is None:
            path.mkdir()
        else:
            path.write_bytes(raw)
        self.secure(path)
        return path

    def test_real_program_files_application_reads_do_not_grant_private_file_authority(self):
        self.assertEqual(inputs.read_json(self.metadata), {"fixture": True})
        nested = self.make(self.root / "plugins")
        self.make(nested / "inert.py", b"raise AssertionError('never execute')")
        inputs.catalog_tree(self.root)
        with self.assertRaises(DesktopServiceError):
            files.read_json(self.metadata)
        with self.api.root(self.root) as handle, self.assertRaises(OSError):
            self.api.security.inspect(handle)

    def test_user_writable_metadata_or_catalog_child_is_rejected(self):
        self.secure(self.metadata, self.sddl.replace("0x1200a9;;;BU", "FA;;;BU"))
        with self.assertRaises(DesktopServiceError):
            inputs.read_json(self.metadata)
        with self.assertRaises(DesktopServiceError):
            inputs.catalog_tree(self.root)

    def test_shared_tree_beneath_a_private_user_parent_is_rejected(self):
        with (
            self.api.root(self.root) as parent,
            self.api.security.descriptor("mutable") as descriptor,
            self.api.opened(
                parent, "ordinary-owner", directory=True, create=True, descriptor=descriptor
            ),
        ):
            pass
        nested = self.make(self.root / "ordinary-owner" / "shared")
        metadata = self.make(nested / "desktop.json", b"{}")
        with self.assertRaises(DesktopServiceError):
            inputs.read_json(metadata)

    def test_unprotected_and_extra_grants_are_rejected_without_repair(self):
        for sddl in (
            self.sddl.replace("D:P", "D:"),
            self.sddl + "(A;;FR;;;WD)",
        ):
            self.secure(self.metadata, sddl)
            if "D:P" not in sddl:
                # The fixture setter protects by default; explicitly clear only
                # this disposable file's inheritance protection for this case.
                result = subprocess.run(
                    ["icacls.exe", str(self.metadata), "/inheritancelevel:e"],
                    capture_output=True,
                    timeout=10,
                )
                self.assertEqual(result.returncode, 0, result.stderr)
            with (
                self.api.root(self.root) as parent,
                self.api.opened(parent, "desktop.json", directory=False) as handle,
            ):
                before = self.api.security.describe(handle)
            with self.assertRaises(DesktopServiceError):
                inputs.read_json(self.metadata)
            with (
                self.api.root(self.root) as parent,
                self.api.opened(parent, "desktop.json", directory=False) as handle,
            ):
                self.assertEqual(self.api.security.describe(handle), before)
