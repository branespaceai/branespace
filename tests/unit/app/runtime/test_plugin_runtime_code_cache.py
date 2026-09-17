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

from branespace.app.runtime import plugin_runtime_code_cache as code_cache
from branespace.app.runtime.plugin_runtime_artifacts import PluginRuntimeArtifactSnapshot
from branespace.app.runtime.plugin_runtime_snapshot_imports import (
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

    def test_source_and_origin_changes_miss_and_keep_exact_filenames(self):
        cache = code_cache._SnapshotCodeCache()
        with patch.object(code_cache, "compile", wraps=builtins.compile, create=True) as compiler:
            first = cache.compile(b"value = 1", "/first.py")
            second = cache.compile(b"value = 2", "/first.py")
            third = cache.compile(b"value = 1", "/second.py")
            again = cache.compile(b"value = 1", "/first.py")
            self.assertEqual(compiler.call_count, 3)
        for code, value, filename in (
            (first, 1, "/first.py"),
            (second, 2, "/first.py"),
            (third, 1, "/second.py"),
            (again, 1, "/first.py"),
        ):
            namespace = {}
            exec(code, namespace)
            self.assertEqual(namespace["value"], value)
            self.assertEqual(code.co_filename, filename)
        self.assertIsNot(first, again)

    def test_lru_eviction_and_oversized_bypass_preserve_useful_entries(self):
        cache = code_cache._SnapshotCodeCache(max_entries=2, max_bytes=1024)
        with patch.object(code_cache, "compile", wraps=builtins.compile, create=True) as compiler:
            for value in (1, 2, 1, 3, 1, 2):
                cache.compile(f"value = {value}".encode(), "/fixture.py")
            self.assertEqual(compiler.call_count, 4)
            oversized = b"value = 4\n#" + b"x" * 2048
            for _ in range(2):
                cache.compile(oversized, "/fixture.py")
            cache.compile(b"value = 2", "/fixture.py")
            self.assertEqual(compiler.call_count, 6)
        self.assertLessEqual(len(cache._entries), 2)
        self.assertLessEqual(cache._retained_bytes, 1024)

    def test_retained_byte_budget_evicts_before_entry_budget(self):
        cache = code_cache._SnapshotCodeCache(max_entries=256, max_bytes=1024)
        first = b"value = 1\n#" + b"a" * 500
        second = b"value = 2\n#" + b"b" * 500
        with patch.object(code_cache, "compile", wraps=builtins.compile, create=True) as compiler:
            for source in (first, first, second, first):
                cache.compile(source, "/fixture.py")
            self.assertEqual(compiler.call_count, 3)
        self.assertEqual(len(cache._entries), 1)
        self.assertLessEqual(cache._retained_bytes, 1024)

    def test_compilation_failures_are_not_retained(self):
        cache = code_cache._SnapshotCodeCache()
        with patch.object(code_cache, "compile", wraps=builtins.compile, create=True) as compiler:
            for _ in range(2):
                with self.assertRaises(SyntaxError):
                    cache.compile(b"def broken(", "/fixture.py")
            self.assertEqual(compiler.call_count, 2)
        self.assertEqual(cache._retained_bytes, 0)

    def test_serialized_code_over_budget_is_not_retained(self):
        cache = code_cache._SnapshotCodeCache(max_bytes=512)
        source = b"value = 1\n" * 40
        self.assertLess(len(source), 512)
        with patch.object(code_cache, "compile", wraps=builtins.compile, create=True) as compiler:
            cache.compile(source, "/fixture.py")
            cache.compile(source, "/fixture.py")
            self.assertEqual(compiler.call_count, 2)
        self.assertEqual(cache._retained_bytes, 0)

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

    def test_warning_policy_change_honors_new_errors_and_always_diagnostics(self):
        cache = code_cache._SnapshotCodeCache()
        source = b"value = (1 is 2)"
        with warnings.catch_warnings(record=True) as observed:
            warnings.simplefilter("ignore", SyntaxWarning)
            cache.compile(source, "/fixture.py")
            warnings.simplefilter("error", SyntaxWarning)
            with self.assertRaises(SyntaxError):
                cache.compile(source, "/fixture.py")
            warnings.simplefilter("always", SyntaxWarning)
            cache.compile(source, "/fixture.py")
            cache.compile(source, "/fixture.py")
            self.assertEqual(len(observed), 2)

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

    def test_unrelated_repeated_runtime_warning_keeps_compilation_reusable(self):
        class LibraryWarning(UserWarning):
            pass

        cache = code_cache._SnapshotCodeCache()
        source = b"warnings.warn('runtime warning', LibraryWarning)"
        with (
            warnings.catch_warnings(record=True) as observed,
            patch.object(code_cache, "compile", wraps=builtins.compile, create=True) as compiler,
        ):
            warnings.simplefilter("always", LibraryWarning)
            for _ in range(2):
                exec(
                    cache.compile(source, "/fixture.py"),
                    {"warnings": warnings, "LibraryWarning": LibraryWarning},
                )
            self.assertEqual(compiler.call_count, 1)
            self.assertEqual([item.category for item in observed], [LibraryWarning] * 2)

    def test_repeated_builtin_diagnostics_still_bypass_compilation_cache(self):
        for category in (Warning, SyntaxWarning, DeprecationWarning):
            with self.subTest(category=category), warnings.catch_warnings():
                warnings.simplefilter("always", category)
                cache = code_cache._SnapshotCodeCache()
                with patch.object(
                    code_cache, "compile", wraps=builtins.compile, create=True
                ) as compiler:
                    cache.compile(b"value = 1", "/fixture.py")
                    cache.compile(b"value = 1", "/fixture.py")
                    self.assertEqual(compiler.call_count, 2)

    def test_warm_load_preserves_compile_audit_veto(self):
        script = """
import sys
from branespace.app.runtime.plugin_runtime_code_cache import _SnapshotCodeCache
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
