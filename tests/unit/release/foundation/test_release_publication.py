from __future__ import annotations

import os
import stat
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from tools.release_foundation import publication
from tools.release_support.identity import ReleaseValidationError


class ReleasePublicationTests(unittest.TestCase):
    def test_directory_publication_never_replaces_an_existing_target(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = _private_directory(root / "source")
            destination = root / "published"
            _private_file(source / "value", b"first")

            publication.publish_directory_no_replace(source, destination)

            self.assertEqual((destination / "value").read_text(encoding="utf-8"), "first")
            competing = _private_directory(root / "competing")
            _private_file(competing / "value", b"second")
            with self.assertRaisesRegex(ReleaseValidationError, "already exists"):
                publication.publish_directory_no_replace(competing, destination)
            self.assertEqual((destination / "value").read_text(encoding="utf-8"), "first")

    def test_directory_publication_rejects_a_source_symlink(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            real = _private_directory(root / "real")
            source = root / "source"
            source.symlink_to(real, target_is_directory=True)
            destination = root / "published"

            with self.assertRaisesRegex(ReleaseValidationError, "stage is unavailable"):
                publication.publish_directory_no_replace(source, destination)

            self.assertTrue(source.is_symlink())
            self.assertFalse(destination.exists())

    def test_directory_publication_rejects_the_same_path(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            source = _private_directory(Path(temporary) / "source")

            with self.assertRaisesRegex(ReleaseValidationError, "different directories"):
                publication.publish_directory_no_replace(source, source)

            self.assertTrue(source.is_dir())

    def test_directory_publication_rejects_parent_alias_spellings(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            parent = _private_directory(root / "parent")
            source = _private_directory(parent / "source")
            alias = root / "alias"
            alias.symlink_to(parent, target_is_directory=True)

            with self.assertRaisesRegex(ReleaseValidationError, "sibling paths"):
                publication.publish_directory_no_replace(source, alias / "published")

            self.assertTrue(source.is_dir())
            self.assertFalse((parent / "published").exists())

    def test_directory_publication_rejects_dotdot_parent_aliases_and_unsafe_names(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            parent = _private_directory(root / "parent")
            source = _private_directory(root / "source")
            aliased_source = parent / ".." / source.name
            aliased_destination = parent / ".." / "published"

            with self.assertRaisesRegex(ReleaseValidationError, "parent aliases"):
                publication.publish_directory_no_replace(
                    aliased_source,
                    aliased_destination,
                )

            unsafe = _private_directory(root / "unsafe ")
            with self.assertRaisesRegex(ReleaseValidationError, "safe basenames"):
                publication.publish_directory_no_replace(unsafe, root / "published")
            self.assertTrue(source.is_dir())
            self.assertTrue(unsafe.is_dir())

    def test_directory_publication_rejects_a_replaced_source_without_unlinking_it(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = _private_directory(root / "source")
            _private_file(source / "value", b"qualified")
            replacement = _private_directory(root / "replacement")
            _private_file(replacement / "value", b"foreign")
            held = root / "held"
            destination = root / "published"
            real_rename = publication._rename_directory_no_replace

            def replace_source_then_rename(
                parent_descriptor: int,
                source_name: str,
                destination_name: str,
                output: Path,
            ) -> None:
                source.replace(held)
                replacement.replace(source)
                real_rename(parent_descriptor, source_name, destination_name, output)

            with (
                patch.object(
                    publication,
                    "_rename_directory_no_replace",
                    side_effect=replace_source_then_rename,
                ),
                self.assertRaisesRegex(ReleaseValidationError, "final qualification failed"),
            ):
                publication.publish_directory_no_replace(source, destination)

            self.assertEqual((destination / "value").read_bytes(), b"foreign")
            self.assertEqual((held / "value").read_bytes(), b"qualified")

    def test_directory_publication_never_unlinks_a_swapped_target(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = _private_directory(root / "source")
            _private_file(source / "value", b"qualified")
            foreign = _private_directory(root / "foreign")
            _private_file(foreign / "value", b"foreign")
            displaced = root / "displaced"
            destination = root / "published"
            real_rename = publication._rename_directory_no_replace

            def rename_then_replace_target(
                parent_descriptor: int,
                source_name: str,
                destination_name: str,
                output: Path,
            ) -> None:
                real_rename(parent_descriptor, source_name, destination_name, output)
                destination.replace(displaced)
                foreign.replace(destination)

            with (
                patch.object(
                    publication,
                    "_rename_directory_no_replace",
                    side_effect=rename_then_replace_target,
                ),
                self.assertRaisesRegex(ReleaseValidationError, "final qualification failed"),
            ):
                publication.publish_directory_no_replace(source, destination)

            self.assertEqual((destination / "value").read_bytes(), b"foreign")
            self.assertEqual((displaced / "value").read_bytes(), b"qualified")

    def test_directory_publication_detects_an_in_tree_file_swap(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = _private_directory(root / "source")
            value = _private_file(source / "value", b"qualified")
            replacement = _private_file(root / "replacement", b"foreign")
            destination = root / "published"
            real_snapshot = publication._snapshot_directory_tree
            calls = 0

            def snapshot_then_swap(descriptor: int, *, flush: bool):
                nonlocal calls
                result = real_snapshot(descriptor, flush=flush)
                calls += 1
                if calls == 1:
                    replacement.replace(value)
                return result

            with (
                patch.object(
                    publication,
                    "_snapshot_directory_tree",
                    side_effect=snapshot_then_swap,
                ),
                self.assertRaisesRegex(ReleaseValidationError, "changed while it was flushed"),
            ):
                publication.publish_directory_no_replace(source, destination)

            self.assertEqual(value.read_bytes(), b"foreign")
            self.assertFalse(destination.exists())

    def test_directory_publication_detects_a_late_file_after_rename(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = _private_directory(root / "source")
            _private_file(source / "value", b"qualified")
            destination = root / "published"
            real_rename = publication._rename_directory_no_replace

            def add_file_then_rename(
                parent_descriptor: int,
                source_name: str,
                destination_name: str,
                output: Path,
            ) -> None:
                _private_file(source / "late", b"late")
                real_rename(parent_descriptor, source_name, destination_name, output)

            with (
                patch.object(
                    publication,
                    "_rename_directory_no_replace",
                    side_effect=add_file_then_rename,
                ),
                self.assertRaisesRegex(ReleaseValidationError, "final qualification failed"),
            ):
                publication.publish_directory_no_replace(source, destination)

            self.assertEqual((destination / "late").read_bytes(), b"late")

    def test_directory_publication_rejects_root_mode_mutation(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = _private_directory(root / "source")
            destination = root / "published"
            real_rename = publication._rename_directory_no_replace

            def chmod_then_rename(
                parent_descriptor: int,
                source_name: str,
                destination_name: str,
                output: Path,
            ) -> None:
                source.chmod(0o755)
                real_rename(parent_descriptor, source_name, destination_name, output)

            with (
                patch.object(
                    publication,
                    "_rename_directory_no_replace",
                    side_effect=chmod_then_rename,
                ),
                self.assertRaisesRegex(ReleaseValidationError, "final qualification failed"),
            ):
                publication.publish_directory_no_replace(source, destination)

            self.assertEqual(stat.S_IMODE(destination.stat().st_mode), 0o755)

    def test_directory_publication_rejects_unsafe_initial_modes_and_ownership(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "source"
            source.mkdir(mode=0o755)
            destination = root / "published"

            with self.assertRaisesRegex(ReleaseValidationError, "mode 0700"):
                publication.publish_directory_no_replace(source, destination)
            source.chmod(0o700)
            with (
                patch.object(publication.os, "geteuid", return_value=os.geteuid() + 1),
                self.assertRaisesRegex(ReleaseValidationError, "owned by the current user"),
            ):
                publication.publish_directory_no_replace(source, destination)

            child = _private_file(source / "value", b"unsafe")
            child.chmod(0o666)
            with self.assertRaisesRegex(ReleaseValidationError, "unsafe regular-file mode"):
                publication.publish_directory_no_replace(source, destination)
            self.assertFalse(destination.exists())

    def test_directory_publication_rejects_links_and_special_entries(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            destination = root / "published"
            symlink_stage = _private_directory(root / "symlink-stage")
            _private_file(root / "outside", b"outside")
            (symlink_stage / "link").symlink_to(root / "outside")
            with self.assertRaisesRegex(ReleaseValidationError, "unsafe filesystem entry"):
                publication.publish_directory_no_replace(symlink_stage, destination)

            hardlink_stage = _private_directory(root / "hardlink-stage")
            original = _private_file(hardlink_stage / "original", b"value")
            os.link(original, hardlink_stage / "second")
            with self.assertRaisesRegex(ReleaseValidationError, "one filesystem link"):
                publication.publish_directory_no_replace(hardlink_stage, destination)

            special_stage = _private_directory(root / "special-stage")
            os.mkfifo(special_stage / "fifo", mode=0o600)
            with self.assertRaisesRegex(ReleaseValidationError, "unsafe filesystem entry"):
                publication.publish_directory_no_replace(special_stage, destination)

    def test_tree_fsync_rejects_a_root_path_swap_and_preserves_the_replacement(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = _private_directory(root / "source")
            _private_file(source / "value", b"qualified")
            replacement = _private_directory(root / "replacement")
            _private_file(replacement / "value", b"foreign")
            held = root / "held"
            real_snapshot = publication._snapshot_directory_tree
            calls = 0

            def snapshot_then_swap(descriptor: int, *, flush: bool):
                nonlocal calls
                result = real_snapshot(descriptor, flush=flush)
                calls += 1
                if calls == 1:
                    source.replace(held)
                    replacement.replace(source)
                return result

            with (
                patch.object(
                    publication,
                    "_snapshot_directory_tree",
                    side_effect=snapshot_then_swap,
                ),
                self.assertRaisesRegex(ReleaseValidationError, "stage changed"),
            ):
                publication.fsync_directory_tree(source)

            self.assertEqual((source / "value").read_bytes(), b"foreign")
            self.assertEqual((held / "value").read_bytes(), b"qualified")

    def test_file_publication_rejects_a_replaced_stage_without_foreign_unlink(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = _private_file(root / "source.json", b"qualified")
            replacement = _private_file(root / "replacement.json", b"substituted")
            destination = root / "published.json"
            real_link = publication.os.link

            def replace_source_then_link(
                source_name: str,
                destination_name: str,
                *,
                src_dir_fd: int,
                dst_dir_fd: int,
                follow_symlinks: bool,
            ) -> None:
                replacement.replace(source)
                real_link(
                    source_name,
                    destination_name,
                    src_dir_fd=src_dir_fd,
                    dst_dir_fd=dst_dir_fd,
                    follow_symlinks=follow_symlinks,
                )

            with (
                patch.object(publication.os, "link", side_effect=replace_source_then_link),
                self.assertRaisesRegex(ReleaseValidationError, "changed during publication"),
            ):
                publication.publish_file_no_replace(source, destination)

            self.assertEqual(destination.read_bytes(), b"substituted")
            self.assertEqual(source.read_bytes(), b"substituted")

    def test_file_publication_never_rolls_back_a_swapped_target(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = _private_file(root / "source.json", b"qualified")
            foreign = root / "foreign.json"
            destination = root / "published.json"
            foreign.write_bytes(b"foreign")
            real_link = publication.os.link

            def link_then_replace_target(
                source_name: str,
                destination_name: str,
                *,
                src_dir_fd: int,
                dst_dir_fd: int,
                follow_symlinks: bool,
            ) -> None:
                real_link(
                    source_name,
                    destination_name,
                    src_dir_fd=src_dir_fd,
                    dst_dir_fd=dst_dir_fd,
                    follow_symlinks=follow_symlinks,
                )
                foreign.replace(destination)

            with (
                patch.object(publication.os, "link", side_effect=link_then_replace_target),
                self.assertRaisesRegex(ReleaseValidationError, "changed during publication"),
            ):
                publication.publish_file_no_replace(source, destination)

            self.assertEqual(destination.read_bytes(), b"foreign")
            self.assertEqual(source.read_bytes(), b"qualified")

    def test_file_publication_collision_preserves_existing_target(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = _private_file(root / "source.json", b"qualified")
            destination = root / "published.json"
            destination.write_bytes(b"existing")

            with self.assertRaisesRegex(ReleaseValidationError, "already exists"):
                publication.publish_file_no_replace(source, destination)

            self.assertEqual(destination.read_bytes(), b"existing")
            self.assertEqual(source.read_bytes(), b"qualified")

    def test_file_publication_moves_the_exact_bound_private_file(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = _private_file(root / "source.json", b"qualified")
            destination = root / "published.json"

            publication.publish_file_no_replace(source, destination)

            self.assertFalse(source.exists())
            self.assertEqual(destination.read_bytes(), b"qualified")
            self.assertEqual(stat.S_IMODE(destination.stat().st_mode), 0o600)

    def test_file_publication_rejects_mode_mutation_and_rolls_back_bound_target(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = _private_file(root / "source.json", b"qualified")
            destination = root / "published.json"
            real_link = publication.os.link

            def chmod_then_link(
                source_name: str,
                destination_name: str,
                *,
                src_dir_fd: int,
                dst_dir_fd: int,
                follow_symlinks: bool,
            ) -> None:
                source.chmod(0o644)
                real_link(
                    source_name,
                    destination_name,
                    src_dir_fd=src_dir_fd,
                    dst_dir_fd=dst_dir_fd,
                    follow_symlinks=follow_symlinks,
                )

            with (
                patch.object(publication.os, "link", side_effect=chmod_then_link),
                self.assertRaisesRegex(ReleaseValidationError, "changed during publication"),
            ):
                publication.publish_file_no_replace(source, destination)

            self.assertFalse(destination.exists())
            self.assertEqual(source.read_bytes(), b"qualified")
            self.assertEqual(stat.S_IMODE(source.stat().st_mode), 0o644)

    def test_file_publication_rejects_a_non_private_initial_stage(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "source.json"
            destination = root / "published.json"
            source.write_bytes(b"qualified")
            source.chmod(0o644)

            with self.assertRaisesRegex(ReleaseValidationError, "current user with mode 0600"):
                publication.publish_file_no_replace(source, destination)

            self.assertFalse(destination.exists())
            self.assertEqual(source.read_bytes(), b"qualified")


def _private_file(path: Path, contents: bytes) -> Path:
    path.write_bytes(contents)
    path.chmod(0o600)
    return path


def _private_directory(path: Path) -> Path:
    path.mkdir(mode=0o700)
    path.chmod(0o700)
    return path
