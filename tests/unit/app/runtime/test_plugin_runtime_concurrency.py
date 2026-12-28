"""Snapshot callback imports must not serialize unrelated network waits."""

from __future__ import annotations

import sys
import tempfile
import threading
import unittest
from pathlib import Path

from branespace.app.runtime.plugins.artifacts import PluginRuntimeArtifactSnapshot
from branespace.app.runtime.plugins.snapshot_imports import (
    runtime_entrypoint_target,
)
from branespace.app.services.extensions.runtime.loading.commands import (
    retained_handler_with_runtime_import_scope,
)


class PluginRuntimeConcurrencyTests(unittest.TestCase):
    def snapshot(self, files):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        for name, content in files.items():
            path = root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content, encoding="utf-8")
        return PluginRuntimeArtifactSnapshot(
            "fixture",
            "sha256:" + "a" * 64,
            root,
            (),
            tuple((name, content.encode()) for name, content in files.items()),
        )

    def handler(self, snapshot, entrypoint="provider:handle"):
        arguments = dict(
            manifest_path=str(snapshot.root_path / "plugin.json"),
            runtime_artifact_snapshot=snapshot,
        )
        with runtime_entrypoint_target(entrypoint, **arguments) as (handler, provenance):
            self.assertTrue(provenance.provenance().contains_callable(handler))
            return retained_handler_with_runtime_import_scope(
                handler, module_name=entrypoint.partition(":")[0], **arguments
            )

    def overlap(self, first, second):
        entered, other_entered, release = (threading.Event() for _ in range(3))
        outcomes = []
        errors = []

        def invoke(callback, ready):
            try:
                outcomes.append(callback(ready, release))
            except BaseException as error:
                errors.append(error)

        threads = [
            threading.Thread(target=invoke, args=(first, entered)),
            threading.Thread(target=invoke, args=(second, other_entered)),
        ]
        try:
            threads[0].start()
            self.assertTrue(entered.wait(3))
            threads[1].start()
            self.assertTrue(other_entered.wait(1), "second callback waited for unrelated I/O")
        finally:
            release.set()
            for thread in threads:
                if thread.ident is not None:
                    thread.join(3)
        self.assertFalse(any(thread.is_alive() for thread in threads))
        self.assertEqual(errors, [])
        return outcomes

    def test_same_release_callbacks_overlap_while_first_waits(self):
        snapshot = self.snapshot(
            {
                "provider.py": (
                    "def handle(ready, release):\n"
                    "    ready.set()\n"
                    "    if not release.wait(3): raise TimeoutError()\n"
                    "    return 'same'\n"
                )
            }
        )
        handler = self.handler(snapshot)
        self.assertEqual(self.overlap(handler, handler), ["same", "same"])

    def test_failed_registration_and_lazy_import_leave_no_private_module(self):
        failed = self.snapshot({"provider.py": "raise RuntimeError('registration failed')\n"})
        before = {name for name in sys.modules if name.startswith("_branespace_plugin_")}
        with self.assertRaises(RuntimeError):
            self.handler(failed)
        self.assertEqual(
            {name for name in sys.modules if name.startswith("_branespace_plugin_")}, before
        )
        lazy = self.snapshot(
            {
                "provider.py": "def handle(*args):\n    import helper\n",
                "helper.py": "raise RuntimeError('lazy import failed')\n",
            }
        )
        callback = self.handler(lazy)
        for _ in range(2):
            with self.assertRaisesRegex(RuntimeError, "lazy import failed"):
                callback()
            self.assertEqual(
                {name for name in sys.modules if name.startswith("_branespace_plugin_")}, before
            )
