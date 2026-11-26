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
            patch.object(
                oracle,
                "inspect_owned",
                return_value={
                    "container_id": "id",
                    "container_name": "brane-prompt-tests-fixture",
                },
            ),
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
            (root / "datasets.json").write_text(
                json.dumps(
                    {
                        scale: {"database_sha256": "unchanged"}
                        for scale in ("small", "large", "short")
                    }
                )
            )
            homes = Mock(root=root)
            homes.exclusive.return_value = nullcontext()
            homes.restore.return_value = {}
            with (
                patch.object(oracle_homes, "FixedHomes", return_value=homes),
                patch.object(oracle_homes, "credentials", return_value=nullcontext()),
                patch.object(oracle_homes, "snapshot", return_value="unchanged"),
                patch.object(oracle_homes, "SCENARIOS", {"fixed_basic": {}}),
                patch.object(oracle_homes, "sample_counts", return_value={"local_send_ms": 10}),
                patch.object(
                    oracle_homes.subprocess,
                    "run",
                    side_effect=[
                        subprocess.TimeoutExpired("fixture", 180, output=b"bounded diagnostic"),
                        *(SimpleNamespace(returncode=0, stdout="{}") for _ in range(5)),
                    ],
                ) as run,
            ):
                result = oracle_homes.measure_matrix(
                    root, "owned", root / "missing", root / "output"
                )
            self.assertEqual(run.call_count, 6)
            self.assertEqual(len(result["failures"]), 2)
            self.assertIn("180-second bound", result["failures"][0])
            self.assertEqual(result["measured"]["short-fixed_basic"]["maximum_ms"], None)
            self.assertEqual(
                (root / "output/small-fixed_basic-0.log").read_text(), "bounded diagnostic"
            )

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


class PromptOracleLogicalSnapshotTests(unittest.TestCase):
    def fixture(self):
        import json
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from unittest.mock import Mock

        from tests.support.agents.performance.oracle_homes import LogicalOracleSnapshots

        root = Path(self.enterContext(TemporaryDirectory()))
        owner = LogicalOracleSnapshots.__new__(LogicalOracleSnapshots)
        owner.roles = ("BRANE_T_0123456789AB", "BRANE_R_0123456789AB")
        owner.manifests = root
        owner.fixture = root / "private"
        owner._owned = Mock(return_value={"container_id": "owned"})
        owner._dump_digest = Mock(return_value="dump-bytes")
        owner._fingerprint = Mock(return_value="logical-bytes")
        owner._identity = Mock(return_value={"database_id": 7, "startup_time": "fixed"})
        owner._idle = Mock()
        manifest = dict(
            schema="owned-oracle-logical-snapshot.v1",
            container_id="owned",
            roles=list(owner.roles),
            dump_file="seed-small.dmp",
            dump_sha256="dump-bytes",
            logical_sha256="logical-bytes",
            instance=owner._identity.return_value,
            external_grants=[["SYS", "DBMS_CRYPTO", owner.roles[0], "EXECUTE", "NO"]],
            scale="small",
            source_artifact=None,
        )
        path = root / "seed-small.json"
        path.write_text(json.dumps(manifest))
        return owner, path, manifest

    def test_foreign_manifest_or_changed_dump_refuses_before_connecting(self):
        import json
        from unittest.mock import Mock

        for change in (
            {"container_id": "other"},
            {"roles": ["home", "owner"]},
            {"dump_file": "../home.dmp"},
            {"dump_sha256": "changed"},
        ):
            with self.subTest(change=change):
                owner, path, manifest = self.fixture()
                path.write_text(json.dumps(manifest | change))
                owner._admin = Mock()
                with self.assertRaises(RuntimeError):
                    owner.restore("small")
                owner._admin.assert_not_called()

    def test_restore_drops_only_exact_roles_and_never_restarts_the_instance(self):
        from unittest.mock import MagicMock, Mock, patch

        from tests.support.agents.performance import oracle_homes

        owner, _, _ = self.fixture()
        connection = MagicMock()
        cursor = connection.cursor.return_value.__enter__.return_value
        owner._admin = MagicMock()
        owner._admin.return_value.__enter__.return_value = connection
        owner._pump = Mock()
        with patch.object(oracle_homes, "_sql", side_effect=AssertionError("restart forbidden")):
            result = owner.restore("small")
        self.assertEqual(
            [call.args[0] for call in cursor.execute.call_args_list],
            [
                'DROP USER "BRANE_R_0123456789AB" CASCADE',
                'DROP USER "BRANE_T_0123456789AB" CASCADE',
                'GRANT EXECUTE ON "SYS"."DBMS_CRYPTO" TO "BRANE_T_0123456789AB"',
            ],
        )
        self.assertEqual(owner._pump.call_count, 2)
        self.assertEqual(owner._pump.call_args_list[0].kwargs, {"users_only": True})
        owner._pump.assert_called_with(connection, "IMPORT", "seed-small.dmp")
        self.assertFalse(result["database_restarted"])
        self.assertEqual(result["database_sha256"], "logical-bytes")
        self.assertFalse((owner.manifests / "restore-in-progress.json").exists())

    def test_restarted_instance_or_live_client_refuses_before_dropping_roles(self):
        from unittest.mock import MagicMock, Mock

        for reason in ("instance", "client"):
            with self.subTest(reason=reason):
                owner, _, _ = self.fixture()
                owner._admin = MagicMock()
                cursor = owner._admin.return_value.__enter__.return_value.cursor.return_value.__enter__.return_value
                owner._pump = Mock()
                if reason == "instance":
                    owner._identity.return_value = {"database_id": 7, "startup_time": "changed"}
                else:
                    owner._idle.side_effect = RuntimeError("client remains")
                with self.assertRaises(RuntimeError):
                    owner.restore("small")
                cursor.execute.assert_not_called()
                owner._pump.assert_not_called()

    def test_changed_logical_rows_preserve_unknown_restore_and_forbid_replay(self):
        from unittest.mock import MagicMock, Mock

        owner, _, _ = self.fixture()
        owner._admin = MagicMock()
        owner._pump = Mock()
        owner._fingerprint.return_value = "different-rows"
        with self.assertRaisesRegex(RuntimeError, "differs"):
            owner.restore("small")
        self.assertTrue((owner.manifests / "restore-in-progress.json").exists())
        with self.assertRaises(FileExistsError):
            owner.restore("small")
        self.assertEqual(owner._pump.call_count, 2)

    def test_external_grant_escape_refuses_before_any_database_operation(self):
        import json
        from unittest.mock import Mock

        owner, path, manifest = self.fixture()
        manifest["external_grants"][0][2] = "ANOTHER_USER"
        path.write_text(json.dumps(manifest))
        owner._admin = Mock()
        with self.assertRaisesRegex(RuntimeError, "custody"):
            owner.restore("small")
        owner._admin.assert_not_called()

    def test_fingerprint_breakdown_keeps_schema_sequence_and_grants_but_no_row_content(self):
        import json
        from unittest.mock import MagicMock, Mock

        from tests.support.agents.performance.oracle_homes import LogicalOracleSnapshots

        owner, _, _ = self.fixture()
        connection = MagicMock()
        cursor = connection.cursor.return_value.__enter__.return_value
        content, length, next_value = ["private synthetic row value"], [20], [3]
        grants = [["SYS", "DBMS_LOCK", owner.roles[0], "EXECUTE", "NO"]]
        owner._external_grants = Mock(return_value=grants)

        def execute(sql, binds=(), **_options):
            rows = []
            if "FROM dba_tables" in sql:
                rows = [("FIXTURE",)] if binds[0] == owner.roles[0] else []
            elif "FROM dba_tab_columns" in sql:
                rows = [("VALUE", "VARCHAR2", length[0], None, None, "Y")]
            elif "FROM dba_sequences" in sql:
                rows = [("FIXTURE.ID", 1, 1000, 1, "N", "N", 20, next_value[0])]
            elif "SELECT * FROM" in sql:
                cursor.fetchmany.side_effect = [[(content[0],)], []]
            cursor.fetchall.return_value = rows
            return cursor

        cursor.execute.side_effect = execute

        def fingerprint():
            details = {}
            digest = LogicalOracleSnapshots._fingerprint(owner, connection, record=details)
            return digest, details

        before, details = fingerprint()
        self.assertNotIn(content[0], json.dumps(details))
        self.assertEqual(details[owner.roles[0] + ".FIXTURE"]["rows"], 1)
        self.assertEqual(details[owner.roles[0] + ".sequences"][0][-1], 3)
        self.assertEqual(details["external_grants"], grants)
        for value in (content, length, next_value):
            original = value[0]
            value[0] = "changed row" if value is content else original + 1
            self.assertNotEqual(fingerprint()[0], before)
            value[0] = original
        self.assertEqual(fingerprint()[0], before)
        grants.clear()
        self.assertNotEqual(fingerprint()[0], before)

    def test_difference_evidence_names_only_changed_components_and_keeps_strict_failure(self):
        import hashlib
        import json
        from unittest.mock import MagicMock, Mock

        owner, path, manifest = self.fixture()
        expected = {
            "one.FIXTURE": {"rows": 1, "digest": "before", "columns": []},
            "one.sequences": [["SEQ", 1]],
            "external_grants": [],
        }
        manifest.update(
            logical_components=expected,
            logical_sha256=hashlib.sha256(owner._encoded(expected)).hexdigest(),
        )
        path.write_text(json.dumps(manifest))
        actual = deepcopy(expected)
        actual["one.sequences"][0][-1] = 2
        owner._admin, owner._pump = MagicMock(), Mock()

        def fingerprint(_connection, *, record):
            record.update(actual)
            return hashlib.sha256(owner._encoded(actual)).hexdigest()

        owner._fingerprint.side_effect = fingerprint
        with self.assertRaisesRegex(RuntimeError, "differs"):
            owner.restore("small")
        (evidence,) = owner.manifests.glob("restore-difference-*.json")
        difference = json.loads(evidence.read_text())
        self.assertEqual(set(difference["changed_components"]), {"one.sequences"})
        self.assertTrue(difference["expected_components_available"])
        self.assertTrue((owner.manifests / "restore-in-progress.json").exists())

    def test_tampered_component_manifest_refuses_before_native_connection(self):
        import json
        from unittest.mock import Mock

        owner, path, manifest = self.fixture()
        manifest["logical_components"] = {"invented": []}
        path.write_text(json.dumps(manifest))
        owner._admin = Mock()
        with self.assertRaisesRegex(RuntimeError, "component evidence"):
            owner.restore("small")
        owner._admin.assert_not_called()

    def test_sequence_frontier_setup_keeps_cache_and_identity_generation_mode(self):
        from unittest.mock import MagicMock

        owner, _, _ = self.fixture()
        role = owner.roles[0]
        components = {
            role + ".sequences": [
                ["HISTORY.REVISION", 1, 999999, 1, "N", "N", 20, 21],
                ["ORDINARY_SEQUENCE", 5, 100, 2, "Y", "Y", 0, 7],
            ]
        }
        connection = MagicMock()
        cursor = connection.cursor.return_value.__enter__.return_value
        cursor.execute.return_value.fetchone.return_value = (0,)
        cursor.execute.return_value.fetchall.return_value = []
        owner._prepare_sequence_frontiers(connection, components)
        statements = [call.args[0] for call in cursor.execute.call_args_list]
        self.assertEqual(
            [sql for sql in statements if sql.startswith("ALTER")],
            [
                f'ALTER TABLE "{role}"."HISTORY" MODIFY "REVISION" GENERATED AS IDENTITY '
                "(START WITH 21 MINVALUE 1 MAXVALUE 999999 INCREMENT BY 1 NOCYCLE NOORDER CACHE 20)",
                f'ALTER SEQUENCE "{role}"."ORDINARY_SEQUENCE" RESTART START WITH 7 '
                "MINVALUE 5 MAXVALUE 100 INCREMENT BY 2 CYCLE ORDER NOCACHE",
            ],
        )
        cursor.execute.reset_mock()
        cursor.execute.return_value.fetchone.return_value = (1,)
        with self.assertRaisesRegex(RuntimeError, "ordinary persistent"):
            owner._prepare_sequence_frontiers(connection, components)
        self.assertEqual(cursor.execute.call_count, 1)

    def test_recompiles_only_newly_invalidated_identity_table_triggers(self):
        from unittest.mock import MagicMock

        owner, _, _ = self.fixture()
        role = owner.roles[0]
        components = {role + ".sequences": [["HISTORY.REVISION", 1, 100, 1, "N", "N", 20, 21]]}
        trigger = (role, "TRIGGER", "HISTORY_GUARD", role, "HISTORY")
        other_table = (role, "TRIGGER", "OTHER_GUARD", role, "OTHER")
        foreign = (owner.roles[1], "TRIGGER", "OTHER_GUARD", role, "HISTORY")
        view = (role, "VIEW", "HISTORY_VIEW", None, None)
        escaped = (role, "TRIGGER", 'GUARD" ESCAPE', role, "HISTORY")
        for reads, error, resets, compiles in (
            ([[], [trigger], []], None, 1, 1),
            ([[trigger]], "before resetting", 0, 0),
            *[
                ([[], [trigger, invalid]], "Unexpected invalid", 1, 0)
                for invalid in (other_table, foreign, view, escaped)
            ],
            ([[], [trigger], [trigger]], "could not be recompiled", 1, 1),
        ):
            with self.subTest(reads=reads, error=error):
                connection = MagicMock()
                cursor = connection.cursor.return_value.__enter__.return_value
                cursor.execute.return_value.fetchone.return_value = (0,)
                cursor.execute.return_value.fetchall.side_effect = reads
                if error is None:
                    owner._prepare_sequence_frontiers(connection, components)
                else:
                    with self.assertRaisesRegex(RuntimeError, error):
                        owner._prepare_sequence_frontiers(connection, components)
                statements = [call.args[0] for call in cursor.execute.call_args_list]
                self.assertEqual(sum(sql.startswith("ALTER TABLE") for sql in statements), resets)
                self.assertEqual(
                    [sql for sql in statements if sql.startswith("ALTER TRIGGER")],
                    [f'ALTER TRIGGER "{role}"."HISTORY_GUARD" COMPILE REUSE SETTINGS'] * compiles,
                )

    def test_sequence_names_and_numbers_cannot_escape_fixture_definitions(self):
        owner, _, _ = self.fixture()
        record = ["HISTORY.REVISION", 1, 100, 1, "N", "N", 20, 21]
        for index, value in (
            (0, "OTHER.TABLE.COLUMN"),
            (0, 'X"; DROP USER HOME'),
            (1, "1; DROP USER HOME"),
            (3, 0),
            (6, 1),
            (7, 101),
        ):
            with self.subTest(index=index, value=value):
                changed = list(record)
                changed[index] = value
                with self.assertRaisesRegex(RuntimeError, "sequence definition"):
                    owner._sequence_statements({owner.roles[0] + ".sequences": [changed]})

    def test_prepared_frontiers_restore_after_import_before_strict_fingerprint(self):
        import hashlib
        import json
        from unittest.mock import MagicMock, Mock

        owner, path, manifest = self.fixture()
        components = {
            owner.roles[0] + ".sequences": [["HISTORY.REVISION", 1, 100, 1, "N", "N", 20, 21]]
        }
        digest = hashlib.sha256(owner._encoded(components)).hexdigest()
        manifest.update(
            logical_components=components, logical_sha256=digest, sequence_frontiers_prepared=True
        )
        path.write_text(json.dumps(manifest))
        owner._admin = MagicMock()
        calls = []
        owner._pump = Mock(
            side_effect=lambda *_args, **kwargs: calls.append("users" if kwargs else "schema")
        )
        owner._prepare_sequence_frontiers = Mock(
            side_effect=lambda *_args: calls.append("frontiers")
        )
        owner._fingerprint = Mock(
            side_effect=lambda *_args, **_kwargs: (calls.append("fingerprint"), digest)[1]
        )
        owner.restore("small")
        self.assertEqual(calls, ["users", "schema", "frontiers", "fingerprint"])
