"""Fixture custody prevents a test invocation from reaching an existing home."""

import unittest
from copy import deepcopy

from tests.support.agents.performance.oracle import require_owned


class PromptOracleContainerTests(unittest.TestCase):
    def setUp(self):
        self.metadata = dict(
            schema_version=1,
            container_id="fixture-container",
            image_id="image",
            nonce="fixture-nonce",
            port=11521,
        )
        self.actual = dict(
            id="fixture-container",
            name="/brane-prompt-tests-fixture-nonc",
            image="image",
            mounts=[],
            labels={"ai.branespace.disposable-prompt-tests": "fixture-nonce"},
            ports={"1521/tcp": [{"HostIp": "127.0.0.1", "HostPort": "11521"}]},
        )

    def test_exact_owned_container_is_admitted(self):
        require_owned(self.metadata, self.actual)

    def test_foreign_container_or_mount_or_binding_is_rejected(self):
        for change in (
            {"id": "other"},
            {"name": "/oracle26ai"},
            {"labels": {}},
            {"image": "other"},
            {"mounts": [{"Type": "bind", "Source": "/home"}]},
            {"ports": {"1521/tcp": [{"HostIp": "127.0.0.1", "HostPort": "1521"}]}},
            {"ports": {"1521/tcp": [{"HostIp": "0.0.0.0", "HostPort": "11521"}]}},
        ):
            with self.subTest(change=change), self.assertRaises(RuntimeError):
                require_owned(self.metadata, deepcopy(self.actual) | change)

    def test_runner_keeps_failure_status_and_bounds_a_stalled_child(self):
        import subprocess
        from types import SimpleNamespace
        from unittest.mock import patch

        from tests.support.agents.performance import oracle

        with (
            patch.object(oracle, "test_environment", return_value={"fixture": "owned"}),
            patch.object(
                oracle.subprocess, "run", return_value=SimpleNamespace(returncode=1)
            ) as run,
        ):
            self.assertEqual(oracle.run_tests("owned", ["fixture.test"]), 1)
            self.assertEqual(run.call_args.kwargs["timeout"], 5400)
            self.assertEqual(run.call_args.kwargs["env"], {"fixture": "owned"})
            self.assertIn("-v", run.call_args.args[0])
            run.side_effect = subprocess.TimeoutExpired("fixture", 5400)
            with self.assertRaisesRegex(RuntimeError, "90-minute bound"):
                oracle.run_tests("owned", ["fixture.test"])

    def test_cleanup_removes_only_the_verified_owned_name(self):
        from unittest.mock import patch

        from tests.support.agents.performance import oracle

        with (
            patch.object(oracle, "inspect_owned", return_value={
                "container_id": "id", "container_name": "brane-prompt-tests-fixture",
            }),
            patch.object(oracle, "_docker") as docker,
        ):
            oracle.stop("owned")
        docker.assert_called_once_with("rm", "--force", "--volumes", "brane-prompt-tests-fixture")

    def test_runner_refuses_foreign_target_before_spawning_child(self):
        from unittest.mock import patch

        from tests.support.agents.performance import oracle

        with (
            patch.object(oracle, "test_environment", side_effect=RuntimeError("foreign")),
            patch.object(oracle.subprocess, "run") as run,
        ):
            with self.assertRaisesRegex(RuntimeError, "foreign"):
                oracle.run_tests("foreign", ["fixture.test"])
            run.assert_not_called()


class PromptOracleNetworkTests(unittest.TestCase):
    def test_native_counts_subtract_observer_and_refuse_missing_or_reset_windows(self):
        from unittest.mock import Mock

        from tests.support.agents.performance.oracle import NetworkRoundTrips

        counter = NetworkRoundTrips("owned")
        with self.assertRaises(RuntimeError):
            counter.report()
        counter._counts = Mock(side_effect=((100, 4), (151, 5), (20, 6)))
        counter.begin()
        counter.finish()
        self.assertEqual(counter.report()["round_trips_upper_bound"], 50)
        self.assertEqual(counter.report()["observer_round_trips"], 1)
        counter.finish()
        with self.assertRaises(RuntimeError):
            counter.report()


class PromptOracleSnapshotTests(unittest.TestCase):
    def test_matrix_retains_timeout_and_continues_without_a_sqlite_reference(self):
        import json
        import subprocess
        from contextlib import nullcontext
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from types import SimpleNamespace
        from unittest.mock import Mock, patch

        from tests.support.agents.performance import oracle_homes

        with TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "datasets.json").write_text(json.dumps({
                scale: {"database_sha256": "unchanged"}
                for scale in ("small", "large", "short")
            }))
            homes = Mock(root=root)
            homes.exclusive.return_value = nullcontext()
            homes.restore.return_value = {}
            with (
                patch.object(oracle_homes, "FixedHomes", return_value=homes),
                patch.object(oracle_homes, "credentials", return_value=nullcontext()),
                patch.object(oracle_homes, "snapshot", return_value="unchanged"),
                patch.object(oracle_homes, "SCENARIOS", {"fixed_basic": {}}),
                patch.object(oracle_homes, "sample_counts", return_value={"local_send_ms": 10}),
                patch.object(oracle_homes.subprocess, "run", side_effect=[
                    subprocess.TimeoutExpired("fixture", 180, output=b"bounded diagnostic"),
                    *(SimpleNamespace(returncode=0, stdout="{}") for _ in range(5)),
                ]) as run,
            ):
                result = oracle_homes.measure_matrix(root, "owned", root / "missing", root / "output")
            self.assertEqual(run.call_count, 6)
            self.assertEqual(len(result["failures"]), 2)
            self.assertIn("180-second bound", result["failures"][0])
            self.assertEqual(result["measured"]["short-fixed_basic"]["maximum_ms"], None)
            self.assertEqual((root / "output/small-fixed_basic-0.log").read_text(), "bounded diagnostic")

    def test_restore_is_offline_and_checks_the_owned_snapshot_before_copy(self):
        from unittest.mock import patch

        from tests.support.agents.performance import oracle_homes

        calls = []

        def inside(directory, arguments, **options):
            calls.append(("inside", arguments))
            return "a" * 64 + "  SHA256SUMS"

        with (
            patch.object(
                oracle_homes, "_sql", side_effect=lambda _, value: calls.append(("sql", value))
            ),
            patch.object(oracle_homes, "_inside", side_effect=inside),
        ):
            self.assertEqual(oracle_homes.snapshot("owned", "small", restore=True), "a" * 64)
        self.assertEqual(calls[0], ("sql", "SHUTDOWN IMMEDIATE;"))
        command = calls[1][1][-1]
        self.assertLess(command.index("sha256sum -c"), command.index("rm -rf"))
        self.assertIn("/opt/oracle/prompt-snapshots/small", command)
        self.assertTrue(calls[-1][1].startswith("STARTUP;"))

    def test_failed_copy_still_starts_only_the_same_owned_database(self):
        from unittest.mock import patch

        from tests.support.agents.performance import oracle_homes

        with (
            patch.object(oracle_homes, "_sql") as sql,
            patch.object(oracle_homes, "_inside", side_effect=RuntimeError("copy failed")),
            self.assertRaisesRegex(RuntimeError, "copy failed"),
        ):
            oracle_homes.snapshot("owned", "large")
        self.assertEqual([call.args[0] for call in sql.call_args_list], ["owned", "owned"])
        self.assertTrue(sql.call_args_list[-1].args[1].startswith("STARTUP;"))

    def test_unknown_snapshot_is_rejected_before_any_container_operation(self):
        from unittest.mock import patch

        from tests.support.agents.performance import oracle_homes

        with patch.object(oracle_homes, "_sql") as sql, self.assertRaises(ValueError):
            oracle_homes.snapshot("owned", "../home", restore=True)
        sql.assert_not_called()
        for artifact in ("../home", "A" * 64, 123, "f" * 63):
            with self.subTest(artifact=artifact), patch.object(oracle_homes, "_sql") as sql:
                with self.assertRaises(ValueError):
                    oracle_homes.snapshot("owned", "small", artifact=artifact)
                sql.assert_not_called()
