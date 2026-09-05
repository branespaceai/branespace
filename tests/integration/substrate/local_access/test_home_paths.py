from __future__ import annotations

import errno
import os
import stat
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from uuid import UUID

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


if __name__ == "__main__":
    unittest.main()
