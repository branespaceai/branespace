"""Restoration replaces run output without ever accepting an arbitrary home."""

import os
import tempfile
import unittest
from pathlib import Path

from tests.support.agents.performance.homes import FixedHomes


class PromptFixedHomeTests(unittest.TestCase):
    def test_every_run_restores_exact_bytes_and_removes_new_output(self):
        with tempfile.TemporaryDirectory() as temporary:
            homes = FixedHomes.create(Path(temporary) / "fixture")
            (homes.work / "state").write_bytes(b"fixed input")
            with homes.exclusive():
                identity = homes.capture("small")
                for _ in range(2):
                    (homes.work / "state").write_bytes(b"changed")
                    (homes.work / "output").write_bytes(b"new")
                    restored = homes.restore("small")
                    self.assertEqual(restored["input_sha256"], identity)
                    self.assertEqual((homes.work / "state").read_bytes(), b"fixed input")
                    self.assertFalse((homes.work / "output").exists())

    def test_changed_seed_and_foreign_directory_are_rejected(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            with self.assertRaises((FileNotFoundError, ValueError)):
                FixedHomes(root)
            homes = FixedHomes.create(root / "fixture")
            (homes.work / "state").write_bytes(b"input")
            homes.capture("small")
            (homes.root / "snapshots/small/work/state").write_bytes(b"tampered")
            with self.assertRaisesRegex(RuntimeError, "snapshot was changed"):
                homes.restore("small")

    def test_sealed_fixture_artifacts_can_be_restored(self):
        with tempfile.TemporaryDirectory() as temporary:
            homes = FixedHomes.create(Path(temporary) / "fixture")
            sealed = homes.work / "sealed"
            sealed.mkdir()
            (sealed / "artifact").write_bytes(b"fixed")
            homes.capture("small")
            os.chmod(sealed, 0o500)
            homes.restore("small")
            self.assertEqual((sealed / "artifact").read_bytes(), b"fixed")

    def test_symlink_cannot_copy_external_data_or_retarget_restore(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            outside = root / "outside"
            outside.write_bytes(b"not fixture data")
            homes = FixedHomes.create(root / "fixture")
            (homes.work / "link").symlink_to(outside)
            with self.assertRaises(ValueError):
                homes.capture("small")
