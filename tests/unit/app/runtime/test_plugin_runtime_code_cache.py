from __future__ import annotations

import builtins
import importlib.util
import subprocess
import sys
import unittest
import warnings
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from branespace.app.runtime.plugins import code_cache
from branespace.app.runtime.plugins.artifacts import PluginRuntimeArtifactSnapshot
from branespace.app.runtime.plugins.snapshot_imports import (
    RuntimeArtifactModuleFinder,
    nested_code_objects,
)


class SnapshotCodeCacheTests(unittest.TestCase):
    def test_reuse_preserves_fresh_globals_execution_and_recursive_provenance(self):
        cache = code_cache._SnapshotCodeCache()
        source = b"""
items = []
def handler():
    return items
def outer():
    def inner():
        return items
    return inner
class Example:
    def method(self):
        return items
"""
        snapshot = PluginRuntimeArtifactSnapshot(
            plugin_id="fixture.cache",
            runtime_artifact_revision="fixture",
            root_path=Path("/fixture/cache"),
            artifacts=(),
            contents=(("fixture_cache.py", source),),
        )
        modules, provenances = [], []
        with (
            patch.object(code_cache, "_SNAPSHOT_CODE_CACHE", cache),
            patch.object(code_cache, "compile", wraps=builtins.compile, create=True) as compiler,
        ):
            for _ in range(3):
                finder = RuntimeArtifactModuleFinder(snapshot)
                spec = finder.find_spec("fixture_cache")
                module = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(module)
                self.assertEqual(module.handler(), [])
                module.items.append("changed")
                modules.append(module)
                provenances.append(finder.provenance())
            self.assertEqual(compiler.call_count, 1)
        for index, provenance in enumerate(provenances):
            for other, module in enumerate(modules):
                for function in (module.handler, module.outer(), module.Example().method):
                    self.assertEqual(provenance.contains_callable(function), index == other)
                    self.assertEqual(
                        provenance.artifact_path_for_callable(function),
                        "fixture_cache.py" if index == other else None,
                    )
            for previous in provenances[:index]:
                self.assertTrue(
                    {id(code) for code in provenance.code_objects}.isdisjoint(
                        id(code) for code in previous.code_objects
                    )
                )

    def test_concurrent_warm_loads_have_disjoint_code_identities(self):
        cache = code_cache._SnapshotCodeCache()
        source = b"def outer():\n    return lambda: 1\n"
        original = cache.compile(source, "/fixture.py")
        with ThreadPoolExecutor(max_workers=4) as workers:
            copies = list(workers.map(lambda _: cache.compile(source, "/fixture.py"), range(16)))
        seen = {id(code) for code in nested_code_objects(original)}
        for copy in copies:
            identities = {id(code) for code in nested_code_objects(copy)}
            self.assertTrue(seen.isdisjoint(identities))
            seen.update(identities)

    def test_nonstandard_warning_state_bypasses_cache(self):
        cache = code_cache._SnapshotCodeCache()
        with (
            patch.object(warnings, "filters", [("invalid",)]),
            patch.object(code_cache, "compile", wraps=builtins.compile, create=True) as compiler,
        ):
            cache.compile(b"value = 1", "/fixture.py")
            cache.compile(b"value = 1", "/fixture.py")
            self.assertEqual(compiler.call_count, 2)
        with patch.dict(warnings.__dict__):
            del warnings.filters
            self.assertEqual(cache.compile(b"value = 1", "/fixture.py").co_filename, "/fixture.py")

    def test_warm_load_preserves_compile_audit_veto(self):
        script = """
import sys
from branespace.app.runtime.plugins.code_cache import _SnapshotCodeCache
cache = _SnapshotCodeCache()
cache.compile(b'value = 1', '/fixture.py')
def reject(event, args):
    if event == 'compile':
        raise RuntimeError('compile rejected')
sys.addaudithook(reject)
try:
    cache.compile(b'value = 1', '/fixture.py')
except RuntimeError as error:
    assert str(error) == 'compile rejected'
else:
    raise AssertionError('warm load bypassed the audit veto')
"""
        result = subprocess.run(
            [sys.executable, "-c", script], capture_output=True, text=True, timeout=10
        )
        self.assertEqual(result.returncode, 0, result.stderr)
