"""Snapshot callback imports must not serialize unrelated network waits."""

from __future__ import annotations

import sys
import tempfile
import threading
import unittest
from pathlib import Path
from types import ModuleType

from branespace.app.runtime.plugins.artifacts import PluginRuntimeArtifactSnapshot
from branespace.app.runtime.plugins.snapshot_imports import (
    isolated_runtime_modules,
    plugin_runtime_callback_gate,
    runtime_entrypoint_target,
)
from branespace.app.services.extensions.runtime.loading.commands import (
    retained_handler_with_runtime_import_scope,
    retained_model_provider_options_resolver_with_runtime_import_scope,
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

    def test_colliding_plugin_names_keep_lazy_imports_bound_to_exact_snapshot(self):
        callbacks = []
        for value in ("one", "two"):
            snapshot = self.snapshot(
                {
                    "provider.py": (
                        "def handle(ready, release):\n"
                        "    ready.set()\n"
                        "    if not release.wait(3): raise TimeoutError()\n"
                        "    from shared.helper import value\n"
                        "    return value\n"
                    ),
                    "shared/__init__.py": "",
                    "shared/helper.py": f"value = {value!r}\n",
                }
            )
            callbacks.append(self.handler(snapshot))
            (snapshot.root_path / "shared/helper.py").write_text("value = 'tampered'\n")
        previous = sys.modules.get("shared")
        host_module = ModuleType("shared")
        sys.modules["shared"] = host_module
        try:
            self.assertCountEqual(self.overlap(*callbacks), ["one", "two"])
            self.assertIs(sys.modules["shared"], host_module)
            self.assertNotIn("shared.helper", sys.modules)
        finally:
            if previous is None:
                sys.modules.pop("shared", None)
            else:
                sys.modules["shared"] = previous

    def test_relative_absolute_and_dynamic_imports_preserve_package_semantics(self):
        snapshot = self.snapshot(
            {
                "package/__init__.py": "",
                "package/entry.py": (
                    "def handle(*args):\n"
                    "    from . import helper\n"
                    "    import package.helper\n"
                    "    import importlib\n"
                    "    from importlib import import_module\n"
                    "    return (helper.VALUE, package.helper.VALUE,\n"
                    "        importlib.import_module('.helper', __package__).VALUE,\n"
                    "        import_module('package.helper').VALUE)\n"
                ),
                "package/helper.py": "VALUE = 42\n",
            }
        )
        callback = self.handler(snapshot, "package.entry:handle")
        self.assertEqual(callback(), (42, 42, 42, 42))
        self.assertNotIn("package", sys.modules)

    def test_lazy_dataclass_import_and_module_cleanup(self):
        snapshot = self.snapshot(
            {
                "provider.py": (
                    "def handle(*args):\n"
                    "    from helper import Value\n"
                    "    return Value('ok').value\n"
                ),
                "helper.py": (
                    "from dataclasses import dataclass\n@dataclass\nclass Value:\n    value: str\n"
                ),
            }
        )
        callback = self.handler(snapshot)
        self.assertEqual(callback(), "ok")
        self.assertFalse(any(name.startswith("_branespace_plugin_") for name in sys.modules))

    def test_undeclared_local_import_cannot_fall_back_to_host_module(self):
        snapshot = self.snapshot(
            {
                "package/__init__.py": "",
                "package/entry.py": ("def handle(*args):\n    import package.undeclared\n"),
            }
        )
        callback = self.handler(snapshot, "package.entry:handle")
        with self.assertRaises(ModuleNotFoundError):
            callback()

    def test_package_recursive_child_load_executes_once(self):
        snapshot = self.snapshot(
            {
                "package/__init__.py": "from .child import Value\n",
                "package/child.py": (
                    "class Value: pass\n"
                    "def handle(*args):\n"
                    "    from package import Value as ParentValue\n"
                    "    return Value is ParentValue\n"
                ),
            }
        )
        self.assertTrue(self.handler(snapshot, "package.child:handle")())

    def test_star_import_and_dynamic_self_package_import(self):
        snapshot = self.snapshot(
            {
                "package/__init__.py": (
                    "__all__ = ['helper']\n"
                    "def dynamic():\n"
                    "    import importlib.util\n"
                    "    return importlib.import_module(__name__ + '.helper')\n"
                ),
                "package/helper.py": "VALUE = 7\n",
                "provider.py": (
                    "from package import *\n"
                    "def handle(*args):\n"
                    "    import package\n"
                    "    return helper.VALUE, package.dynamic().VALUE\n"
                ),
            }
        )
        self.assertEqual(self.handler(snapshot)(), (7, 7))

    def test_callback_reflection_and_local_dataclass_keep_defining_module(self):
        snapshot = self.snapshot(
            {
                "provider.py": (
                    "from __future__ import annotations\n"
                    "from dataclasses import dataclass\n"
                    "from decimal import Decimal\n"
                    "from typing import get_type_hints\n"
                    "import inspect\n"
                    "class Value:\n"
                    "    amount: Decimal\n"
                    "def handle(*args):\n"
                    "    @dataclass\n"
                    "    class Local:\n"
                    "        value: str\n"
                    "    return Local('ok').value, get_type_hints(Value)['amount'].__name__, inspect.getfile(Value)\n"
                ),
            }
        )
        self.assertEqual(
            self.handler(snapshot)(), ("ok", "Decimal", str(snapshot.root_path / "provider.py"))
        )

    def test_registration_provenance_records_transitive_logical_module_names(self):
        snapshot = self.snapshot(
            {
                "package/__init__.py": "",
                "package/helper.py": "VALUE = 7\n",
                "package/entry.py": "from . import helper\ndef handle(*args): return helper.VALUE\n",
            }
        )
        with runtime_entrypoint_target(
            "package.entry:handle",
            manifest_path=str(snapshot.root_path / "plugin.json"),
            runtime_artifact_snapshot=snapshot,
        ) as (_, finder):
            self.assertEqual(
                set(finder.provenance().module_names),
                {"package", "package.entry", "package.helper"},
            )

    def test_options_and_host_transaction_admission_progress_during_inference(self):
        snapshot = self.snapshot(
            {
                "provider.py": (
                    "def handle(ready, release):\n"
                    "    ready.set()\n"
                    "    if not release.wait(3): raise TimeoutError()\n"
                    "    return 'inference'\n"
                    "def options(query, context):\n"
                    "    query.set()\n"
                    "    return 'options'\n"
                )
            }
        )
        handler = self.handler(snapshot)
        arguments = dict(
            manifest_path=str(snapshot.root_path / "plugin.json"),
            runtime_artifact_snapshot=snapshot,
        )
        with runtime_entrypoint_target("provider:options", **arguments) as (resolver, _):
            options = retained_model_provider_options_resolver_with_runtime_import_scope(
                resolver, module_name="provider", **arguments
            )

        def inspect_and_enter_writer_gate(ready, release):
            result = options(threading.Event(), None)
            with plugin_runtime_callback_gate():
                ready.set()
                return result

        self.assertCountEqual(
            self.overlap(handler, inspect_and_enter_writer_gate), ["inference", "options"]
        )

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

    def test_legacy_cleanup_cannot_remove_or_resurrect_private_modules(self):
        snapshot = self.snapshot({"provider.py": "def handle(*args): return 1\n"})
        arguments = dict(
            manifest_path=str(snapshot.root_path / "plugin.json"),
            runtime_artifact_snapshot=snapshot,
        )
        private = runtime_entrypoint_target("provider:handle", **arguments)
        handler, _ = private.__enter__()
        unique_name = handler.__module__
        legacy = isolated_runtime_modules("legacy", manifest_path=arguments["manifest_path"])
        legacy.__enter__()
        try:
            # Legacy cleanup from the same source directory must not remove an
            # active private registration simply because its file origin matches.
            with isolated_runtime_modules("nested", manifest_path=arguments["manifest_path"]):
                pass
            self.assertIn(unique_name, sys.modules)
            private.__exit__(None, None, None)
            self.assertNotIn(unique_name, sys.modules)
        finally:
            legacy.__exit__(None, None, None)
        self.assertNotIn(unique_name, sys.modules)
