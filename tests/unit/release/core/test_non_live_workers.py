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

    @unittest.skipUnless(os.name == "posix", "POSIX SQLite schema-template publication")
    def test_concurrent_shared_home_publication_preserves_settled_sqlite_events(self):
        if os.name != "posix":
            self.skipTest("POSIX SQLite schema-template publication")
        import time
        from concurrent.futures import ThreadPoolExecutor, wait
        from threading import Event

        from branespace.app.runtime.storage import selection as storage_selection
        from tests.support.substrate import home as home_fixture

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            try:
                home_fixture.ensure_home(root / "preflight" / ".branespace")
            except PermissionError as exc:
                raise unittest.SkipTest(
                    f"private home custody unavailable in sandbox: {exc}"
                ) from exc

            def verify_overlap(label: str, builder, publish_owner, extra_patch=None):
                shared_root = root / label
                published, resume = Event(), Event()
                real_publish = publish_owner.publish_binding

                def pause_once(*args, **kwargs):
                    binding = real_publish(*args, **kwargs)
                    if not kwargs.get("current", False) and not published.is_set():
                        published.set()
                        if not resume.wait(10):
                            raise TimeoutError("timed out releasing paused publisher")
                    return binding

                patch_ctx = contextlib.nullcontext() if extra_patch is None else extra_patch
                with (
                    self.subTest(mode=label),
                    patch_ctx,
                    patch.object(publish_owner, "publish_binding", pause_once),
                    ThreadPoolExecutor(2) as pool,
                ):
                    first = pool.submit(builder, shared_root)
                    before_events: tuple[str, ...] = ()
                    try:
                        deadline = time.monotonic() + 10.0
                        while not published.wait(0.05):
                            if first.done():
                                first.result()
                                break
                            if time.monotonic() >= deadline:
                                self.fail(f"{label}: timed out waiting for first initializer")
                        second = pool.submit(builder, shared_root)
                        self.assertTrue(bool(wait([second], timeout=10).done))
                        settled_home = second.result(timeout=10)
                        before_events = tuple(
                            e.id for e in home_fixture.durable_snapshot(settled_home)[0]
                        )
                        self.assertGreaterEqual(len(before_events), 6)
                    finally:
                        resume.set()
                    resumed_home = first.result(timeout=10)
                    if extra_patch is not None:
                        candidate = shared_root / "unpublished.sqlite3"
                        destination = shared_root / "absent.sqlite3"
                        candidate.touch()
                        self.assertFalse(home_fixture._rename_noreplace(candidate, destination))
                        self.assertTrue(candidate.is_file())
                        self.assertFalse(destination.exists())
                after_events = tuple(e.id for e in home_fixture.durable_snapshot(resumed_home)[0])
                self.assertTrue(set(before_events) <= set(after_events))
                reopened = home_fixture.ensure_home(shared_root / ".branespace")
                home_fixture.initialize_selected_core(reopened)

            def genuine_home(target: Path) -> Path:
                app_home = home_fixture.ensure_home(target / ".branespace")
                home_fixture.initialize_selected_core(app_home)
                return app_home

            verify_overlap("genuine-control", genuine_home, storage_selection)
            verify_overlap("native-accelerated", home_fixture.initialized_home, home_fixture)
            verify_overlap(
                "forwarding-replace-wrapper",
                home_fixture.initialized_home,
                home_fixture,
                patch.object(home_fixture.os, "replace", wraps=os.replace),
            )
            verify_overlap(
                "missing-libc-symbol",
                home_fixture.initialized_home,
                home_fixture,
                patch.object(home_fixture, "_process_libc", return_value=object()),
            )
            interrupted_root = root / "interrupted-publication"
            if home_fixture._can_use_schema_template(
                interrupted_root, interrupted_root / ".branespace"
            ):
                with (
                    patch.object(
                        home_fixture,
                        "_rename_noreplace",
                        side_effect=OSError("injected publication interruption"),
                    ),
                    self.assertRaisesRegex(OSError, "injected publication interruption"),
                ):
                    home_fixture.initialized_home(interrupted_root)
                self.assertEqual(
                    tuple((interrupted_root / ".branespace" / "data").glob(".staged-*")),
                    (),
                )
                recovered = home_fixture.initialized_home(interrupted_root)
                self.assertGreaterEqual(len(home_fixture.durable_snapshot(recovered)[0]), 6)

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

            def fixture_error():
                raise RuntimeError("fixture setup boom")

            for owner, name in ((module.Fixture, "setUpClass"), (module, "setUpModule")):
                with (
                    self.subTest(error_fixture=name),
                    patch.object(owner, name, staticmethod(fixture_error), create=True),
                ):
                    errored = workers.run_checked(_suite(module), ids, 1)
                    self.assertEqual(
                        (errored["count"], errored["ran"], errored["skips"], errored["passed"]),
                        (3, 0, 0, False),
                    )

            for scope_owner, scope_name in (
                (module.Fixture, "setUpClass"),
                (module, "setUpModule"),
            ):
                for setup_exc in (RuntimeError, unittest.SkipTest):
                    for cleanup_exc in (RuntimeError, unittest.SkipTest):

                        def make_hook(
                            is_class: bool,
                            first_exc: type[Exception] = setup_exc,
                            second_exc: type[Exception] = cleanup_exc,
                        ):
                            def cleanup_cb():
                                raise second_exc("registered cleanup outcome")

                            if is_class:

                                @classmethod
                                def cls_hook(cls):
                                    cls.addClassCleanup(cleanup_cb)
                                    raise first_exc("setup outcome")

                                return cls_hook

                            def mod_hook():
                                unittest.addModuleCleanup(cleanup_cb)
                                raise first_exc("setup outcome")

                            return staticmethod(mod_hook)

                        hook = make_hook(scope_name == "setUpClass")
                        expected_skips = int(setup_exc is unittest.SkipTest) + int(
                            cleanup_exc is unittest.SkipTest
                        )
                        expected_passed = (
                            setup_exc is unittest.SkipTest and cleanup_exc is unittest.SkipTest
                        )
                        with (
                            self.subTest(
                                fixture=scope_name,
                                setup=setup_exc.__name__,
                                cleanup=cleanup_exc.__name__,
                            ),
                            patch.object(scope_owner, scope_name, hook, create=True),
                        ):
                            observed = workers.run_checked(_suite(module), ids, 1)
                            self.assertEqual(
                                (
                                    observed["count"],
                                    observed["ran"],
                                    observed["skips"],
                                    observed["passed"],
                                ),
                                (3, 0, expected_skips, expected_passed),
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
            for refused in (
                "tests.unit.synthetic.test_new",
                "tests.unit.app.services.relevance.test_maintenance_worker",
            ):
                (root / "selection.json").write_text(json.dumps({"modules": [refused]}))
                with (
                    patch.object(
                        tiers, "load_test_inventory", side_effect=AssertionError("imported")
                    ),
                    self.assertRaisesRegex(ValueError, "unreviewed"),
                ):
                    workers.run_worker(root, 1)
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

    def test_shard_spec_and_lane_sharding_keep_whole_modules_disjoint_and_complete(self):
        self.assertEqual(tiers.parse_shard_spec("1/4"), (1, 4))
        self.assertEqual(tiers.parse_shard_spec("16/16"), (16, 16))
        for invalid in ("", "1", "0/4", "5/4", "1/0", "1/17", "01/4", "-1/4", "1/2/3", "a/b"):
            with self.subTest(raw=invalid), self.assertRaises(tiers.TestTierManifestError):
                tiers.parse_shard_spec(invalid)
        for bad_tuple in ((0, 4), (5, 4), (1, 17), (True, 2), (1, False)):
            with self.subTest(shard=bad_tuple), self.assertRaises(tiers.TestTierManifestError):
                tiers.run_lane("fast", verbosity=1, shard=bad_tuple)
        with (
            patch.object(tiers, "load_test_tier_manifest", side_effect=AssertionError("discovery")),
            self.assertRaisesRegex(tiers.TestTierManifestError, "non-live release lane"),
        ):
            tiers.run_lane("live", verbosity=1, shard=(1, 2))
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(tiers.main(["run", "live", "--shard", "1/2"]), 2)

        # Verify small mixed parallel/serial lane never produces an empty shard when modules == N,
        # and refuses when modules < N.
        small_modules = (
            "tests.unit.a.test_one",
            "tests.unit.a.test_two",
            "tests.unit.a.test_three",
            "tests.unit.a.test_serial",
        )
        small_ids = (
            "tests.unit.a.test_one.Case.test_1",
            "tests.unit.a.test_one.Case.test_2",
            "tests.unit.a.test_two.Case.test_1",
            "tests.unit.a.test_three.Case.test_1",
            "tests.unit.a.test_serial.Case.test_1",
        )
        small_shards = tiers.partition_lane_shards(
            small_ids,
            small_modules,
            eligible=small_modules[:3],
            shard_count=4,
        )
        self.assertEqual(len(small_shards), 4)
        self.assertTrue(all(mods and ids for mods, ids in small_shards))
        self.assertEqual(
            sorted(tid for _mods, ids in small_shards for tid in ids),
            sorted(small_ids),
        )
        with self.assertRaisesRegex(tiers.TestTierManifestError, "non-empty shards"):
            tiers.partition_lane_shards(
                small_ids[:3],
                small_modules[:2],
                eligible=small_modules[:2],
                shard_count=3,
            )

        # Verify actual fast inventory 4-way sharding covers 100% of modules and test IDs
        # disjointly with matching SHA-256 digest and balanced parallel + serial buckets.
        manifest = tiers.load_test_tier_manifest()
        structure = tiers.validate_manifest_structure(tiers.PROJECT_ROOT, manifest)
        eligible = manifest.parallel_modules
        fast_modules = tiers._module_names_for_lane("fast", structure, manifest)
        inventory = tiers.load_test_inventory(fast_modules)
        selected = tiers._selected_lane_ids(
            lane="fast",
            manifest=manifest,
            inventory=inventory,
            structure=structure,
        )
        fast_shards = tiers.partition_lane_shards(
            selected,
            structure.assignments,
            eligible=eligible,
            shard_count=4,
        )
        seen_modules: set[str] = set()
        seen_ids: list[str] = []
        id_counts: list[int] = []
        serial_counts: list[int] = []
        for shard_modules, shard_ids in fast_shards:
            self.assertTrue(shard_modules)
            self.assertTrue(shard_ids)
            self.assertFalse(seen_modules & set(shard_modules))
            seen_modules.update(shard_modules)
            seen_ids.extend(shard_ids)
            id_counts.append(len(shard_ids))
            serial_counts.append(sum(1 for mod in shard_modules if mod not in eligible))
        self.assertEqual(seen_modules, set(fast_modules))
        self.assertEqual(len(seen_ids), len(selected))
        self.assertEqual(tiers.test_id_digest(seen_ids), tiers.test_id_digest(selected))
        self.assertLessEqual(max(id_counts) - min(id_counts), 10)
        self.assertLessEqual(max(serial_counts) - min(serial_counts), 2)
