"""Application preparation refuses conflicting outputs and unpinned launchers."""

import hashlib
import os
import tempfile
import unittest
from pathlib import Path

from tools.release_foundation.errors import ReleaseValidationError
from tools.web_shell.windows.preparation.application_runtime import _fresh_paths, capture_launchers

from .test_python_input import image


class ApplicationInputTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.images = {}
        for name in ("Branespace.exe", "BranespaceService.exe"):
            path = self.root / name
            path.write_bytes(image() + name.encode())
            self.images[name] = (path, hashlib.sha256(path.read_bytes()).hexdigest())

    def test_changed_launcher_is_refused_without_changing_either_input(self):
        captured = capture_launchers(self.images)
        self.assertEqual(set(captured), set(self.images))
        path, _digest = self.images["Branespace.exe"]
        path.write_bytes(path.read_bytes() + b"changed")
        with self.assertRaisesRegex(ReleaseValidationError, "explicit pin"):
            capture_launchers(self.images)
        self.assertTrue(path.read_bytes().endswith(b"changed"))
        self.assertEqual(
            self.images["BranespaceService.exe"][0].read_bytes(), captured["BranespaceService.exe"]
        )

    def test_missing_extra_and_linked_launchers_are_refused(self):
        for images in ({}, {**self.images, "unselected.exe": self.images["Branespace.exe"]}):
            with self.assertRaises(ReleaseValidationError):
                capture_launchers(images)
        alias = self.root / "alias.exe"
        if os.name == "nt":
            os.link(self.images["Branespace.exe"][0], alias)
        else:
            alias.symlink_to(self.images["Branespace.exe"][0])
        self.images["Branespace.exe"] = (alias, self.images["Branespace.exe"][1])
        with self.assertRaises((ReleaseValidationError, OSError)):
            capture_launchers(self.images)

    def test_digest_alone_cannot_relabel_launchers_for_another_architecture(self):
        with self.assertRaisesRegex(ReleaseValidationError, "selected PE machine"):
            capture_launchers(self.images, architecture="arm64")
        for name, (path, _) in list(self.images.items()):
            raw = image(0xAA64) + name.encode()
            path.write_bytes(raw)
            self.images[name] = (path, hashlib.sha256(raw).hexdigest())
        self.assertEqual(
            set(capture_launchers(self.images, architecture="arm64")), set(self.images)
        )
        with self.assertRaisesRegex(ReleaseValidationError, "selected PE machine"):
            capture_launchers(self.images, architecture="x86_64")

    def test_existing_output_and_source_overlap_are_rejected_without_mutation(self):
        workspace, output, source = (self.root / name for name in ("work", "output", "source"))
        source.mkdir()
        (source / "input").write_bytes(b"original")
        output.mkdir()
        (output / "previous").write_bytes(b"retained")
        with self.assertRaises(ReleaseValidationError):
            _fresh_paths(workspace, output, (source,))
        for work, result in ((workspace, source / "output"), (source / "work", workspace)):
            with self.subTest(work=work), self.assertRaises(ReleaseValidationError):
                _fresh_paths(work, result, (source,))
        self.assertEqual((output / "previous").read_bytes(), b"retained")
        self.assertEqual((source / "input").read_bytes(), b"original")
        self.assertFalse(workspace.exists())

    def test_separate_fresh_paths_remain_uncreated_during_preflight(self):
        workspace, output = self.root / "work", self.root / "output"
        _fresh_paths(workspace, output, tuple(path for path, _ in self.images.values()))
        self.assertFalse(workspace.exists())
        self.assertFalse(output.exists())
