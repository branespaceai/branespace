from __future__ import annotations

import errno
import os
import stat
import subprocess
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch
from uuid import UUID, uuid4

from branespace.bootstrap.home import installed_runtime
from branespace.bootstrap.home import paths as home_paths
from branespace.bootstrap.home.installed_runtime import (
    INSTALLED_RUNTIME_FILENAME,
    INSTALLED_RUNTIME_SCHEMA,
    InstalledRuntimeMetadata,
    InstalledRuntimeMetadataError,
    load_installed_runtime_metadata,
    persist_installed_runtime_metadata,
    replace_installed_runtime_metadata,
)
from branespace.bootstrap.home.paths import (
    PRIVATE_DIRECTORY_MODE,
    ensure_home,
    expected_directories,
)
from branespace.bootstrap.storage.binding import CoreStorageBinding
from branespace.bootstrap.storage.files import (
    _directory,
    _publish_bytes,
    _read_bytes,
    publish_binding,
    read_bindings,
)
from branespace.bootstrap.storage.runtime import (
    personal_storage_maintenance,
    personal_storage_runtime,
)
from branespace.bootstrap.windows.custody import _component, _path_parts
from branespace.bootstrap.windows.files import WindowsBootstrapApi
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable

HOME_PATHS_MODULE = "branespace.bootstrap.home.paths"


@unittest.skipUnless(os.name == "posix", "POSIX permission bits are required")
class HomePathPermissionTests(unittest.TestCase):
    def test_ensure_home_creates_every_declared_directory_with_private_permissions(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")

            for directory in (app_home, *expected_directories(app_home)):
                with self.subTest(directory=directory):
                    self.assertEqual(
                        stat.S_IMODE(directory.stat().st_mode),
                        PRIVATE_DIRECTORY_MODE,
                    )

    def test_ensure_home_repairs_existing_modes_without_replacing_content(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")
            marker = app_home / "config" / "existing.json"
            marker.write_text('{"preserved":true}\n', encoding="utf-8")

            app_home.chmod(0o775)
            for directory in expected_directories(app_home):
                directory.chmod(0o755)

            repaired_home = ensure_home(app_home)

            self.assertEqual(repaired_home, app_home)
            self.assertEqual(marker.read_text(encoding="utf-8"), '{"preserved":true}\n')
            for directory in (app_home, *expected_directories(app_home)):
                with self.subTest(directory=directory):
                    self.assertEqual(
                        stat.S_IMODE(directory.stat().st_mode),
                        PRIVATE_DIRECTORY_MODE,
                    )

    def test_ensure_home_rejects_symlinked_declared_directory(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = root / ".branespace"
            external = root / "external-data"
            app_home.mkdir(mode=PRIVATE_DIRECTORY_MODE)
            external.mkdir(mode=0o755)
            external.chmod(0o755)
            (app_home / "data").symlink_to(external, target_is_directory=True)

            with self.assertRaises(NotADirectoryError):
                ensure_home(app_home)

            self.assertTrue((app_home / "data").is_symlink())
            self.assertEqual(stat.S_IMODE(external.stat().st_mode), 0o755)

    def test_ensure_home_persists_objects_inode_then_app_home_entry(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            requested_home = Path(tmpdir) / ".branespace"
            sync_events: list[tuple[int, int]] = []

            def record_directory_sync(descriptor: int) -> None:
                status = os.fstat(descriptor)
                sync_events.append((status.st_dev, status.st_ino))

            with patch(
                f"{HOME_PATHS_MODULE}._fsync_directory_descriptor",
                side_effect=record_directory_sync,
            ):
                app_home = ensure_home(requested_home)

            home_identity = filesystem_identity(app_home)
            objects_identity = filesystem_identity(app_home / "objects")
            objects_sync_index = sync_events.index(objects_identity)
            self.assertEqual(sync_events[objects_sync_index + 1], home_identity)
            self.assertIn(home_identity, sync_events)

    def test_retry_reacknowledges_objects_after_parent_fsync_failure(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            requested_home = Path(tmpdir) / ".branespace"
            objects_inode_was_synced = False

            def fail_after_objects_inode_sync(descriptor: int) -> None:
                nonlocal objects_inode_was_synced
                descriptor_status = os.fstat(descriptor)
                descriptor_identity = (
                    descriptor_status.st_dev,
                    descriptor_status.st_ino,
                )
                objects = requested_home / "objects"
                if objects.exists() and descriptor_identity == filesystem_identity(objects):
                    objects_inode_was_synced = True
                    return
                if (
                    objects_inode_was_synced
                    and requested_home.exists()
                    and descriptor_identity == filesystem_identity(requested_home)
                ):
                    raise OSError(errno.EIO, "app-home directory fsync failed")

            with (
                patch(
                    f"{HOME_PATHS_MODULE}._fsync_directory_descriptor",
                    side_effect=fail_after_objects_inode_sync,
                ),
                self.assertRaisesRegex(OSError, "app-home directory fsync failed"),
            ):
                ensure_home(requested_home)

            self.assertTrue(objects_inode_was_synced)
            self.assertTrue((requested_home / "objects").is_dir())
            repaired_home = ensure_home(requested_home)
            self.assertEqual(repaired_home, requested_home.resolve())
            self.assertEqual(
                stat.S_IMODE((repaired_home / "objects").stat().st_mode),
                PRIVATE_DIRECTORY_MODE,
            )

    def test_retry_reacknowledges_an_existing_ancestor_after_parent_fsync_failure(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            existing_parent = Path(tmpdir).resolve()
            uncertain_ancestor = existing_parent / "uncertain-ancestor"
            requested_home = uncertain_ancestor / ".branespace"
            ancestor_inode_was_synced = False

            def fail_after_ancestor_inode_sync(descriptor: int) -> None:
                nonlocal ancestor_inode_was_synced
                descriptor_status = os.fstat(descriptor)
                descriptor_identity = (
                    descriptor_status.st_dev,
                    descriptor_status.st_ino,
                )
                if uncertain_ancestor.exists() and descriptor_identity == filesystem_identity(
                    uncertain_ancestor
                ):
                    ancestor_inode_was_synced = True
                    return
                if ancestor_inode_was_synced and descriptor_identity == filesystem_identity(
                    existing_parent
                ):
                    raise OSError(errno.EIO, "ancestor parent fsync failed")

            with (
                patch(
                    f"{HOME_PATHS_MODULE}._fsync_directory_descriptor",
                    side_effect=fail_after_ancestor_inode_sync,
                ),
                self.assertRaisesRegex(OSError, "ancestor parent fsync failed"),
            ):
                ensure_home(requested_home)

            self.assertTrue(ancestor_inode_was_synced)
            self.assertTrue(uncertain_ancestor.is_dir())
            self.assertFalse(requested_home.exists())

            retry_sync_events: list[tuple[int, int]] = []

            def record_retry_sync(descriptor: int) -> None:
                status = os.fstat(descriptor)
                retry_sync_events.append((status.st_dev, status.st_ino))

            with patch(
                f"{HOME_PATHS_MODULE}._fsync_directory_descriptor",
                side_effect=record_retry_sync,
            ):
                repaired_home = ensure_home(requested_home)

            ancestor_identity = filesystem_identity(uncertain_ancestor)
            retry_index = retry_sync_events.index(ancestor_identity)
            self.assertEqual(
                retry_sync_events[retry_index + 1],
                filesystem_identity(existing_parent),
            )
            self.assertEqual(repaired_home, requested_home)

    def test_ensure_home_rejects_a_directory_swap_during_inode_sync(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = ensure_home(root / ".branespace")
            logs = app_home / "logs"
            moved_logs = root / "moved-logs"
            victim = root / "victim"
            victim.mkdir()
            real_sync = home_paths._fsync_directory_descriptor
            swapped = False

            def sync_then_swap(descriptor: int) -> None:
                nonlocal swapped
                real_sync(descriptor)
                descriptor_status = os.fstat(descriptor)
                if not swapped and (
                    descriptor_status.st_dev,
                    descriptor_status.st_ino,
                ) == filesystem_identity(logs):
                    logs.rename(moved_logs)
                    logs.symlink_to(victim, target_is_directory=True)
                    swapped = True

            with (
                patch(
                    f"{HOME_PATHS_MODULE}._fsync_directory_descriptor",
                    side_effect=sync_then_swap,
                ),
                self.assertRaisesRegex(NotADirectoryError, "changed while opening"),
            ):
                ensure_home(app_home)

            self.assertTrue(swapped)
            self.assertTrue(logs.is_symlink())
            self.assertTrue(moved_logs.is_dir())


@unittest.skipUnless(os.name == "posix", "POSIX file custody is required")
class InstalledRuntimeMetadataTests(unittest.TestCase):
    def test_persists_and_reads_one_private_exact_metadata_record(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")
            metadata = InstalledRuntimeMetadata.create(shell_port=49152)

            persisted = persist_installed_runtime_metadata(app_home, metadata)
            loaded = load_installed_runtime_metadata(app_home)

            self.assertEqual(persisted, metadata)
            self.assertEqual(loaded, metadata)
            self.assertEqual(UUID(metadata.installation_id).version, 4)
            metadata_path = app_home / "config" / INSTALLED_RUNTIME_FILENAME
            self.assertEqual(stat.S_IMODE(metadata_path.stat().st_mode), 0o600)
            self.assertEqual(
                metadata_path.read_text(encoding="utf-8"),
                (
                    '{"initial_pairing_issued":false,'
                    f'"installation_id":"{metadata.installation_id}",'
                    f'"schema":"{INSTALLED_RUNTIME_SCHEMA}",'
                    '"shell_host":"127.0.0.1","shell_port":49152}\n'
                ),
            )

    def test_repeated_exact_persist_is_idempotent_but_conflict_fails_closed(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")
            metadata = InstalledRuntimeMetadata.create(shell_port=49152)

            self.assertEqual(persist_installed_runtime_metadata(app_home, metadata), metadata)
            self.assertEqual(persist_installed_runtime_metadata(app_home, metadata), metadata)
            with self.assertRaisesRegex(InstalledRuntimeMetadataError, "conflicts"):
                persist_installed_runtime_metadata(
                    app_home,
                    InstalledRuntimeMetadata.create(shell_port=49153),
                )

    def test_exact_compare_and_swap_marks_initial_pairing_once(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")
            original = InstalledRuntimeMetadata.create(shell_port=49152)
            persist_installed_runtime_metadata(app_home, original)
            replacement = original.mark_initial_pairing_issued()

            observed = replace_installed_runtime_metadata(
                app_home,
                expected=original,
                replacement=replacement,
            )

            self.assertEqual(observed, replacement)
            self.assertEqual(load_installed_runtime_metadata(app_home), replacement)
            with self.assertRaisesRegex(InstalledRuntimeMetadataError, "changed"):
                replace_installed_runtime_metadata(
                    app_home,
                    expected=original,
                    replacement=original,
                )

    def test_rejects_symlink_permissive_mode_unknown_fields_and_malformed_identity(self) -> None:
        invalid_documents = (
            (
                '{"initial_pairing_issued":false,"installation_id":'
                '"not-a-uuid","schema":"branespace.installed_runtime.v1",'
                '"shell_host":"127.0.0.1","shell_port":49152}\n'
            ),
            (
                '{"extra":true,"initial_pairing_issued":false,"installation_id":'
                '"00000000-0000-4000-8000-000000000001",'
                '"schema":"branespace.installed_runtime.v1",'
                '"shell_host":"127.0.0.1","shell_port":49152}\n'
            ),
        )
        for document in invalid_documents:
            with self.subTest(document=document), tempfile.TemporaryDirectory() as tmpdir:
                app_home = ensure_home(Path(tmpdir) / ".branespace")
                metadata_path = app_home / "config" / INSTALLED_RUNTIME_FILENAME
                metadata_path.write_text(document, encoding="utf-8")
                metadata_path.chmod(0o600)
                with self.assertRaises(InstalledRuntimeMetadataError):
                    load_installed_runtime_metadata(app_home)

        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = ensure_home(root / ".branespace")
            external = root / "runtime.json"
            external.write_text("{}", encoding="utf-8")
            (app_home / "config" / INSTALLED_RUNTIME_FILENAME).symlink_to(external)
            with self.assertRaises(InstalledRuntimeMetadataError):
                load_installed_runtime_metadata(app_home)

        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")
            metadata = InstalledRuntimeMetadata.create(shell_port=49152)
            persist_installed_runtime_metadata(app_home, metadata)
            (app_home / "config" / INSTALLED_RUNTIME_FILENAME).chmod(0o644)
            with self.assertRaisesRegex(InstalledRuntimeMetadataError, "mode"):
                load_installed_runtime_metadata(app_home)

    def test_final_home_tree_validation_rejects_a_late_directory_swap(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = ensure_home(root / ".branespace")
            logs = app_home / "logs"
            moved_logs = root / "moved-logs"
            victim = root / "victim"
            victim.mkdir()
            real_ensure_relative = home_paths._ensure_private_relative_directory
            swapped = False

            def ensure_then_swap(
                home_descriptor: int,
                components: tuple[str, ...],
            ) -> None:
                nonlocal swapped
                real_ensure_relative(home_descriptor, components)
                if components == ("logs",) and not swapped:
                    logs.rename(moved_logs)
                    logs.symlink_to(victim, target_is_directory=True)
                    swapped = True

            with (
                patch(
                    f"{HOME_PATHS_MODULE}._ensure_private_relative_directory",
                    side_effect=ensure_then_swap,
                ),
                self.assertRaises(NotADirectoryError),
            ):
                ensure_home(app_home)

            self.assertTrue(swapped)
            self.assertTrue(logs.is_symlink())
            self.assertTrue(moved_logs.is_dir())


def filesystem_identity(path: Path) -> tuple[int, int]:
    status = path.stat()
    return status.st_dev, status.st_ino


class WindowsBootstrapNamesTests(unittest.TestCase):
    def test_ambiguous_components_and_nonlocal_paths_are_rejected(self):
        for value in ("", ".", "..", "x.", "x ", "x:y", "NUL.txt", "x/y", "x\\y", "x\0y"):
            with self.subTest(value=value), self.assertRaises(CoreStorageUnavailable):
                _component(value)
        for value in ("fixture", r"\\server\share\home", "C:/", r"C:\home\..\other"):
            with self.subTest(value=value), self.assertRaises(CoreStorageUnavailable):
                _path_parts(Path(value))
        _component("Příliš-žluťoučký.json")


@unittest.skipUnless(sys.platform == "win32", "requires native Windows and local NTFS")
class NativeWindowsBootstrapTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.home = ensure_home(Path(self.temporary.name) / "home")

    def test_private_creation_bounded_read_and_atomic_record_replacement(self):
        self.assertEqual(ensure_home(self.home), self.home)
        with _directory(self.home, create_lock=True) as directory:
            self.assertIsNone(_read_bytes(directory, "fixture.json"))
            _publish_bytes(directory, "fixture.json", b"first")
            _publish_bytes(directory, "fixture.json", b"second")
            self.assertEqual(_read_bytes(directory, "fixture.json"), b"second")
            with self.assertRaises(CoreStorageUnavailable):
                _read_bytes(directory, "fixture.json", max_bytes=3)
        with self.assertRaises(CoreStorageUnavailable):
            directory.read("fixture.json", 100)

    def test_binding_publication_keeps_first_identity_and_reopens_exact_bytes(self):
        def candidate():
            return CoreStorageBinding(
                "test.storage",
                "personal-core.v1",
                "core.storage.v1",
                "a" * 64,
                "data/fixture.sqlite3",
                str(uuid4()),
                str(uuid4()),
                str(uuid4()),
                "a" * 64,
            )

        first, second = candidate(), candidate()
        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(publish_binding, self.home, value) for value in (first, second)]
            results = [future.result(timeout=6) for future in futures]
        self.assertEqual(results[0], results[1])
        retained = results[0]
        self.assertIn(retained, (first, second))
        self.assertEqual(publish_binding(self.home, retained, current=True), retained)
        self.assertEqual(read_bindings(self.home), (retained, retained))

    def test_shared_runtime_and_exclusive_maintenance_intersect(self):
        with (
            personal_storage_runtime(self.home),
            personal_storage_runtime(self.home),
            self.assertRaises(CoreStorageUnavailable),
            personal_storage_maintenance(self.home),
        ):
            self.fail("maintenance overlapped runtime")
        with personal_storage_maintenance(self.home) as custody:
            custody.require(self.home)
            with self.assertRaises(CoreStorageUnavailable), personal_storage_runtime(self.home):
                self.fail("runtime overlapped maintenance")
        with self.assertRaises(CoreStorageUnavailable):
            custody.require(self.home)
        with personal_storage_runtime(self.home, require_existing=True):
            pass

    def test_hardlink_and_named_stream_are_refused(self):
        with _directory(self.home, create_lock=True) as directory:
            _publish_bytes(directory, "fixture.json", b"test")
        source = self.home / "config/fixture.json"
        alias = self.home / "config/alias.json"
        os.link(source, alias)
        with self.assertRaises(OSError), _directory(self.home) as directory:
            _read_bytes(directory, "fixture.json")
        alias.unlink()
        Path(str(source) + ":unexpected").write_bytes(b"hidden")
        with self.assertRaises(OSError), _directory(self.home) as directory:
            _read_bytes(directory, "fixture.json")

    def test_process_death_releases_maintenance_lock(self):
        process = subprocess.Popen(
            [sys.executable, "-I", "-B", "-m", __name__, "hold", str(self.home)],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        try:
            # communicate bounds both acquiring the lock and releasing after EOF.
            stdout, stderr = process.communicate(b"release", timeout=5)
            self.assertEqual(process.returncode, 0, stderr)
            self.assertEqual(stdout, b"HELD\r\n" if os.name == "nt" else b"HELD\n")
            with personal_storage_runtime(self.home):
                pass
        finally:
            if process.poll() is None:
                process.kill()
            process.wait(timeout=3)

    def test_lost_rename_acknowledgement_preserves_complete_record_for_inspection(self):
        publish = WindowsBootstrapApi.publish

        def lost_acknowledgement(api, *args, **kwargs):
            self.assertTrue(publish(api, *args, **kwargs))
            raise OSError("injected publication acknowledgement loss")

        with _directory(self.home, create_lock=True) as directory:
            with (
                patch.object(WindowsBootstrapApi, "publish", lost_acknowledgement),
                self.assertRaises(OSError),
            ):
                _publish_bytes(directory, "fixture.json", b"retained")
            self.assertEqual(_read_bytes(directory, "fixture.json"), b"retained")

    def test_retained_directory_cannot_be_renamed_during_lock_custody(self):
        with _directory(self.home, create_lock=True), self.assertRaises(PermissionError):
            (self.home / "config").rename(self.home / "moved-config")

    def test_inherited_public_acl_is_not_silently_adopted(self):
        public = Path(self.temporary.name) / "inherited"
        public.mkdir()
        with self.assertRaises(CoreStorageUnavailable):
            ensure_home(public)

    def test_junction_is_rejected_before_touching_its_target(self):
        # A directory junction needs no developer mode or symlink privilege.
        target = Path(self.temporary.name) / "target"
        target.mkdir()
        junction = Path(self.temporary.name) / "junction"
        command = Path(os.environ["SYSTEMROOT"]) / "System32/cmd.exe"
        result = subprocess.run(
            [str(command), "/d", "/c", "mklink", "/J", str(junction), str(target)],
            capture_output=True,
            timeout=3,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        try:
            with self.assertRaises(CoreStorageUnavailable):
                ensure_home(junction)
            self.assertEqual(tuple(target.iterdir()), ())
        finally:
            junction.rmdir()


@unittest.skipUnless(sys.platform == "win32", "requires native Windows and local NTFS")
class NativeWindowsInstalledRuntimeTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.home = ensure_home(Path(self.temporary.name) / "home")
        self.original = InstalledRuntimeMetadata.create(shell_port=49152)
        self.path = self.home / "config" / INSTALLED_RUNTIME_FILENAME

    def test_exact_identity_idempotence_and_compare_and_swap(self):
        from branespace.app.runtime.web_shell.installed_endpoints import (
            _acquire_installed_runtime_lock,
        )

        # Metadata publication is nested inside the supervisor's lifetime lock.
        # The short metadata lock must not try to reacquire that same byte range.
        self.enterContext(personal_storage_runtime(self.home))
        self.enterContext(_acquire_installed_runtime_lock(self.home))
        self.assertIsNone(load_installed_runtime_metadata(self.home))
        for _ in range(2):
            self.assertEqual(
                persist_installed_runtime_metadata(self.home, self.original), self.original
            )
        self.assertEqual(load_installed_runtime_metadata(self.home), self.original)
        with self.assertRaisesRegex(InstalledRuntimeMetadataError, "conflicts"):
            persist_installed_runtime_metadata(
                self.home, InstalledRuntimeMetadata.create(shell_port=49153)
            )
        replacement = self.original.mark_initial_pairing_issued()
        self.assertEqual(
            replace_installed_runtime_metadata(
                self.home, expected=self.original, replacement=replacement
            ),
            replacement,
        )
        with self.assertRaisesRegex(InstalledRuntimeMetadataError, "changed"):
            replace_installed_runtime_metadata(
                self.home, expected=self.original, replacement=self.original
            )
        self.assertEqual(load_installed_runtime_metadata(self.home), replacement)

    def test_concurrent_first_publications_retain_one_exact_identity(self):
        candidates = (self.original, InstalledRuntimeMetadata.create(shell_port=49153))
        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [
                pool.submit(persist_installed_runtime_metadata, self.home, m) for m in candidates
            ]
            outcomes = []
            for future in futures:
                try:
                    outcomes.append(future.result(timeout=6))
                except InstalledRuntimeMetadataError:
                    outcomes.append(None)
        self.assertEqual(outcomes.count(None), 1)
        self.assertEqual(load_installed_runtime_metadata(self.home), next(m for m in outcomes if m))

    def test_concurrent_replacements_cannot_accept_stale_expected_record(self):
        persist_installed_runtime_metadata(self.home, self.original)
        candidates = (
            self.original.mark_initial_pairing_issued(),
            self.original.rebind_shell_port(49153),
        )
        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [
                pool.submit(
                    replace_installed_runtime_metadata,
                    self.home,
                    expected=self.original,
                    replacement=value,
                )
                for value in candidates
            ]
            outcomes = []
            for future in futures:
                try:
                    outcomes.append(future.result(timeout=6))
                except InstalledRuntimeMetadataError:
                    outcomes.append(None)
        self.assertEqual(outcomes.count(None), 1)
        self.assertEqual(load_installed_runtime_metadata(self.home), next(m for m in outcomes if m))

    def test_malformed_or_oversized_record_does_not_regenerate_identity(self):
        persist_installed_runtime_metadata(self.home, self.original)
        for content in (
            b"",
            b"{}",
            b"x" * 1025,
            installed_runtime._metadata_bytes(self.original) + b" ",
        ):
            with self.subTest(size=len(content)):
                self.path.write_bytes(content)
                with self.assertRaises(InstalledRuntimeMetadataError):
                    load_installed_runtime_metadata(self.home)
                with self.assertRaises(InstalledRuntimeMetadataError):
                    persist_installed_runtime_metadata(self.home, self.original)
                self.assertEqual(self.path.read_bytes(), content)

    def test_hardlink_stream_and_public_acl_never_use_path_only_read(self):
        persist_installed_runtime_metadata(self.home, self.original)
        alias = self.home / "config/alias.json"
        os.link(self.path, alias)
        with self.assertRaises(InstalledRuntimeMetadataError):
            load_installed_runtime_metadata(self.home)
        alias.unlink()
        Path(str(self.path) + ":unexpected").write_bytes(b"hidden")
        with self.assertRaises(InstalledRuntimeMetadataError):
            load_installed_runtime_metadata(self.home)
        public = Path(self.temporary.name) / "public"
        (public / "config").mkdir(parents=True)
        (public / "config" / INSTALLED_RUNTIME_FILENAME).write_bytes(
            installed_runtime._metadata_bytes(self.original)
        )
        with self.assertRaises(InstalledRuntimeMetadataError):
            load_installed_runtime_metadata(public)

    def test_initial_publication_never_overwrites_an_uncoordinated_winner(self):
        publish = WindowsBootstrapApi.publish
        winner = InstalledRuntimeMetadata.create(shell_port=49153)
        winner_bytes = installed_runtime._metadata_bytes(winner)

        def concurrent_creation(api, handle, parent, name, *, replace=True):
            self.assertFalse(replace)
            self.path.write_bytes(winner_bytes)
            return publish(api, handle, parent, name, replace=replace)

        with (
            patch.object(WindowsBootstrapApi, "publish", concurrent_creation),
            self.assertRaises(InstalledRuntimeMetadataError),
        ):
            persist_installed_runtime_metadata(self.home, self.original)
        self.assertEqual(self.path.read_bytes(), winner_bytes)

    def test_lost_acknowledgement_is_reported_without_retry_or_rollback(self):
        publish = WindowsBootstrapApi.publish
        calls = []

        def lost_acknowledgement(api, *args, **kwargs):
            calls.append(True)
            self.assertTrue(publish(api, *args, **kwargs))
            raise OSError("injected acknowledgement loss")

        with (
            patch.object(WindowsBootstrapApi, "publish", lost_acknowledgement),
            self.assertRaisesRegex(InstalledRuntimeMetadataError, "could not be confirmed"),
        ):
            persist_installed_runtime_metadata(self.home, self.original)
        self.assertEqual(len(calls), 1)
        self.assertEqual(load_installed_runtime_metadata(self.home), self.original)


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "hold":
        with personal_storage_maintenance(Path(sys.argv[2])):
            print("HELD", flush=True)
            sys.stdin.buffer.read()
            # Exit without context cleanup to exercise OS release of the exact lock.
            os._exit(0)
    else:
        unittest.main()
