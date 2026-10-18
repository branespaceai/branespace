"""Exact non-secret boot coordinates accompany, but cannot authenticate, a backup."""

import base64
import hashlib
import json
import os
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from uuid import uuid4

from branespace.app.runtime.storage import backup_configuration as config
from branespace.bootstrap.home.paths import ensure_home
from branespace.bootstrap.storage.binding import CoreStorageBinding
from branespace.bootstrap.storage.destination import publish_destination
from branespace.bootstrap.storage.files import publish_binding
from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable


class BackupConfigurationTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.home = ensure_home(self.root / "home")
        self.binding = CoreStorageBinding(
            provider_id="test.storage",
            profile="personal-core.v1",
            contract_id="core.storage.v1",
            artifact_digest="a" * 64,
            initial_artifact_digest="a" * 64,
            destination="data/branespace.sqlite3",
            store_id=str(uuid4()),
            history_id=str(uuid4()),
            initialization_id=str(uuid4()),
        )
        publish_binding(self.home, self.binding)
        publish_binding(self.home, self.binding, current=True)
        self.archive = self.root / "archive"
        self.archive.mkdir(mode=0o700)

    def verify(self, index):
        return config.verify_configuration(self.archive, index, self.binding.admitted_revision)

    def test_only_closed_nonsecret_boot_inputs_are_captured(self):
        (self.home / "config" / "unrelated.txt").write_text("synthetic-private-value")
        index = config.capture_configuration(self.home, self.archive, self.binding)
        captured = self.verify(index)
        self.assertEqual(captured.binding, self.binding)
        self.assertIsNone(captured.destination)
        self.assertEqual({p.name for p in self.archive.iterdir()}, {"configuration.json"})
        raw = (self.archive / "configuration.json").read_bytes()
        self.assertNotIn(b"synthetic-private-value", raw)
        self.assertNotIn(b"core-history", raw)
        self.assertEqual(
            (index.digest, index.size_bytes), (hashlib.sha256(raw).hexdigest(), len(raw))
        )
        self.assertEqual(os.stat(self.archive / "configuration.json").st_mode & 0o777, 0o600)
        with self.assertRaises(CoreStorageUnavailable):
            config.capture_configuration(self.home, self.archive, self.binding)

    def test_remote_coordinates_are_exact_and_hash_bound_to_selection(self):
        destination = b'{"host":"db.example.test","secret_ref":"vault:database"}'
        digest = publish_destination(self.home, destination)
        self.binding = replace(
            self.binding,
            destination="config/core-storage.destination.json",
            destination_digest=digest,
        )
        # Synthetic fixture replaces both initial/current selections, never real user state.
        for name in ("core-storage.staged.json", "core-storage.json"):
            (self.home / "config" / name).write_bytes(self.binding.to_bytes())
        index = config.capture_configuration(self.home, self.archive, self.binding)
        self.assertEqual(self.verify(index).destination, destination)
        (self.home / "config" / "core-storage.destination.json").write_bytes(b"changed")
        with self.assertRaises(CoreStorageUnavailable):
            config.current_configuration(self.home, self.binding)
        # A retained copy is independent of a subsequently missing source.
        self.assertEqual(self.verify(index).destination, destination)

    def test_malformed_and_noncanonical_configuration_is_rejected(self):
        raw = config.CapturedConfiguration(self.binding, None).to_bytes()
        values = json.loads(raw)
        bad = [raw + b"\n", raw[:-1] + b',"schema":1}', b"[]", b"null"]
        for key, value in (
            ("schema", True),
            ("extra", "field"),
            ("destination_base64", "???"),
            ("destination_base64", base64.b64encode(b"unbound").decode()),
        ):
            bad.append(
                json.dumps({**values, key: value}, sort_keys=True, separators=(",", ":")).encode()
            )
        for candidate in bad:
            with self.subTest(candidate=candidate), self.assertRaises(CoreStorageUnavailable):
                config.CapturedConfiguration.from_bytes(candidate)

    def test_changed_revision_tampered_bytes_and_linked_input_are_rejected(self):
        index = config.capture_configuration(self.home, self.archive, self.binding)
        with self.assertRaises(CoreStorageUnavailable):
            config.verify_configuration(
                self.archive,
                index,
                replace(self.binding.admitted_revision, artifact_digest="b" * 64),
            )
        path = self.archive / "configuration.json"
        original = path.read_bytes()
        path.write_bytes(original + b" ")
        with self.assertRaises(CoreStorageUnavailable):
            self.verify(index)
        path.write_bytes(original)
        os.link(path, self.root / "shared")
        with self.assertRaises(CoreStorageUnavailable):
            self.verify(index)
        path.unlink()
        path.symlink_to(self.root / "shared")
        with self.assertRaises(CoreStorageUnavailable):
            self.verify(index)

    def test_selection_change_is_not_silently_adopted(self):
        changed = replace(self.binding, selection_revision=2, artifact_digest="b" * 64)
        (self.home / "config" / "core-storage.json").write_bytes(changed.to_bytes())
        with self.assertRaises(CoreStorageUnavailable):
            config.capture_configuration(self.home, self.archive, self.binding)
        self.assertFalse((self.archive / "configuration.json").exists())
