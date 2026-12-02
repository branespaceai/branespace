from __future__ import annotations

import contextlib
import io
import json
import os
import signal
import subprocess
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import patch

from tools.release_gate_runner import nonlive_tests as workers
from tools.repository import test_tiers as tiers


def _case_module():
    module = types.ModuleType("example_nonlive_fixture")

    class Fixture(unittest.TestCase):
        def test_pass(self):
            pass

        @unittest.skip("existing optional service")
        def test_skip(self):
            pass

        @unittest.expectedFailure
        def test_expected(self):
            self.fail("expected")

    Fixture.__module__ = module.__name__
    Fixture.__qualname__ = "Fixture"
    module.Fixture = Fixture
    return module


def _suite(module):
    return {module.__name__: unittest.defaultTestLoader.loadTestsFromTestCase(module.Fixture)}


class NonLiveWorkerTests(unittest.TestCase):
    def test_partition_keeps_whole_modules_and_defaults_to_exclusive(self):
        cases = {"a": range(8), "b": range(3), "c": range(4), "new": range(20)}
        self.assertEqual(
            workers.partition(cases, eligible={"c", "a", "b"}, workers=2),
            ([["a"], ["b", "c"]], ["new"]),
        )
        for limit in (0, workers.MAX_WORKERS + 1):
            with self.subTest(limit=limit), self.assertRaises(ValueError):
                workers.partition(cases, eligible=set(), workers=limit)
        with self.assertRaisesRegex(ValueError, "unknown module"):
            workers.isolated_modules({"a"})

    def test_live_and_non_private_environment_refuse_before_discovery(self):
        with patch.object(
            tiers, "load_test_tier_manifest", side_effect=AssertionError("discovery")
        ):
            with self.assertRaisesRegex(tiers.TestTierManifestError, "non-live release lane"):
                tiers.run_lane("live", verbosity=1, parallel=True)
            with tempfile.TemporaryDirectory() as tmp:
                environment = workers.worker_environment(Path(tmp).resolve() / "child")
                with patch.dict(os.environ, environment, clear=True):
                    self.assertTrue(workers.has_closed_environment())
                    os.environ["__CF_USER_TEXT_ENCODING"] = "fixture"
                    self.assertEqual(workers.has_closed_environment(), sys.platform == "darwin")
                    if sys.platform == "darwin":
                        self.assertNotIn("__CF_USER_TEXT_ENCODING", os.environ)
                with (
                    patch.dict(os.environ, {**environment, "UNDECLARED": "fixture"}, clear=True),
                    self.assertRaisesRegex(tiers.TestTierManifestError, "closed test"),
                ):
                    tiers.run_lane("extended", verbosity=1, parallel=True)
                for command in (
                    ("run", "extended"),
                    ("first-stable-focused",),
                    ("first-stable-remaining",),
                ):
                    with self.subTest(command=command):
                        entry = subprocess.run(
                            [
                                sys.executable,
                                "-B",
                                str(Path(tiers.__file__)),
                                *command,
                                "-v",
                                "--parallel",
                            ],
                            env={**environment, "UNDECLARED": "fixture"},
                            cwd=Path(tmp),
                            capture_output=True,
                            timeout=15,
                            check=False,
                        )
                        self.assertEqual(entry.returncode, 2, entry.stderr.decode())
                        self.assertIn(b"require the closed test environment", entry.stderr)

    def test_worker_homes_are_private_disjoint_and_remove_controller_authority(self):
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.dict(os.environ, {"UNDECLARED": "fixture"}),
        ):
            homes = [Path(tmp).resolve() / name for name in ("a", "b")]
            for home in homes:
                environment = workers.worker_environment(home)
                self.assertNotIn("UNDECLARED", environment)
                self.assertEqual(environment["HOME"], str(home))
                self.assertEqual(environment["PYTHONHASHSEED"], "0")
                for key in ("TMPDIR", "XDG_DATA_HOME", "XDG_CONFIG_HOME", "XDG_CACHE_HOME"):
                    path = Path(environment[key])
                    self.assertTrue(path.is_dir() and path.is_relative_to(home))
                    if os.name == "posix":
                        self.assertEqual(path.stat().st_mode & 0o777, 0o700)

    def test_missing_duplicate_unexpected_and_cross_shard_selection_refuse(self):
        module = _case_module()
        suites = _suite(module)
        ids = tuple(tiers._test_ids(suites[module.__name__]))
        with self.assertRaises(ValueError):
            workers.selected_modules(suites, (*ids, ids[0]))
        with self.assertRaises(ValueError):
            workers.selected_modules(suites, (*ids, "foreign.case"))
        with (
            patch.object(
                workers, "partition", return_value=([[module.__name__]], [module.__name__])
            ),
            self.assertRaisesRegex(ValueError, "ownership"),
        ):
            workers.run_selection(suites, ids, 1, 2, eligible={module.__name__})
        with (
            patch.dict(sys.modules, {module.__name__: module}),
            contextlib.redirect_stderr(io.StringIO()),
        ):
            with self.assertRaisesRegex(ValueError, "incomplete"):
                workers.run_checked(_suite(module), {module.__name__: (*ids, "absent")}, 1)
            repeated = module.Fixture("test_pass")
            duplicate = {module.__name__: unittest.TestSuite([repeated, repeated])}
            with self.assertRaisesRegex(ValueError, "duplicate"):
                workers.run_checked(duplicate, {module.__name__: [repeated.id()]}, 1)

    def test_unittest_outcomes_and_both_fixture_skip_scopes(self):
        combined = io.StringIO()
        first, second = workers.WorkerOutput(combined), workers.WorkerOutput(combined)
        first.write("first ... ")
        first.flush()
        second.write("second ... ")
        second.write("ok\n")
        first.write("skipped\n")
        self.assertEqual(combined.getvalue(), "second ... ok\nfirst ... skipped\n")
        module = _case_module()
        suites = _suite(module)
        ids = {module.__name__: tuple(tiers._test_ids(suites[module.__name__]))}
        with (
            patch.dict(sys.modules, {module.__name__: module}),
            contextlib.redirect_stderr(io.StringIO()),
        ):
            result = workers.run_checked(suites, ids, 1)
            self.assertEqual(
                (result["count"], result["ran"], result["skips"], result["passed"]), (3, 3, 1, True)
            )

            def fixture_skip():
                raise unittest.SkipTest("optional fixture")

            for owner, name in ((module.Fixture, "setUpClass"), (module, "setUpModule")):
                with (
                    self.subTest(name=name),
                    patch.object(owner, name, staticmethod(fixture_skip), create=True),
                ):
                    skipped = workers.run_checked(_suite(module), ids, 1)
                    self.assertEqual(
                        (skipped["count"], skipped["ran"], skipped["skips"], skipped["passed"]),
                        (3, 0, 1, True),
                    )

            def fails(_test):
                raise AssertionError("normal test failure")

            with patch.object(module.Fixture, "test_pass", fails):
                self.assertFalse(workers.run_checked(_suite(module), ids, 1)["passed"])

            def writes_diagnostic(_test):
                """An optional short description."""
                print("diagnostic emitted during the test", file=sys.stderr)

            with (
                patch.object(module.Fixture, "test_pass", writes_diagnostic),
                contextlib.redirect_stderr(io.StringIO()) as output,
                contextlib.redirect_stdout(io.StringIO()),
            ):
                self.assertTrue(
                    workers.run_selection(
                        _suite(module), ids[module.__name__], 2, 1, eligible=set()
                    )
                )
            lines = output.getvalue().splitlines()
            self.assertIn("diagnostic emitted during the test", lines)
            self.assertIn(f"{module.Fixture('test_pass')} ... ok", lines)

    def test_worker_refuses_crossed_discovery_before_any_test_starts(self):
        name = "tests.integration.computer.persistence.test_sqlite_quarantine"
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "selection.json").write_text(
                json.dumps({"modules": [name], "count": 1, "sha256": "0" * 64})
            )
            with (
                patch.object(workers, "run_checked", side_effect=AssertionError("ran")),
                self.assertRaisesRegex(ValueError, "worker discovery"),
            ):
                workers.run_worker(root, 1)
            self.assertFalse((root / "result.json").exists())

    def test_worker_crash_cleans_up_other_real_child_and_signal_during_spawn(self):
        spawn = subprocess.Popen
        for signal_during_spawn in (False, True):
            with (
                self.subTest(signal_during_spawn=signal_during_spawn),
                tempfile.TemporaryDirectory() as tmp,
            ):
                children = []

                def owned_child(
                    _argv, *, children=children, signal_during_spawn=signal_during_spawn, **options
                ):
                    self.assertTrue(options["close_fds"])
                    self.assertFalse(options.get("start_new_session", False))
                    self.assertEqual(options["stdin"], subprocess.DEVNULL)
                    code = (
                        "import time; time.sleep(8)"
                        if not children or signal_during_spawn
                        else "raise SystemExit(2)"
                    )
                    child = spawn([sys.executable, "-B", "-c", code])
                    children.append(child)
                    if signal_during_spawn and len(children) == 2:
                        signal.raise_signal(signal.SIGTERM)
                    return child

                with (
                    patch.object(workers.subprocess, "Popen", side_effect=owned_child),
                    self.assertRaises((InterruptedError, RuntimeError)),
                ):
                    workers.run_shards(
                        [["a"], ["b"]],
                        {"a": ["a.case"], "b": ["b.case"]},
                        1,
                        Path(tmp).resolve(),
                    )
                self.assertEqual(len(children), 2)
                self.assertTrue(all(child.poll() is not None for child in children))

    def test_malformed_success_receipt_is_refused(self):
        class Exited:
            def poll(self):
                return 0

            def wait(self):
                return 0

        for changes in (
            {"count": True},
            {"sha256": "wrong"},
            {"passed": 1},
            {"ran": -1},
            {"extra": True},
            {"big": "b" * 512},
        ):
            with self.subTest(fields=tuple(changes)), tempfile.TemporaryDirectory() as tmp:

                def fake_child(_argv, *, changes=changes, **options):
                    home = Path(options["env"]["HOME"])
                    receipt = {
                        "count": 1,
                        "sha256": tiers.test_id_digest(["a.case"]),
                        "passed": True,
                        "ran": 1,
                        "skips": 0,
                    }
                    (home / "result.json").write_text(json.dumps({**receipt, **changes}))
                    return Exited()

                with (
                    patch.object(workers.subprocess, "Popen", side_effect=fake_child),
                    self.assertRaises(ValueError),
                ):
                    workers.run_shards([["a"]], {"a": ["a.case"]}, 1, Path(tmp).resolve())
