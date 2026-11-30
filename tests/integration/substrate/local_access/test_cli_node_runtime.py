from __future__ import annotations

import os
import shlex
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from branespace.app.runtime.web_shell.processes import WebShellLaunchError
from branespace.app.services.agents.sessions import AgentSessionService
from branespace.bootstrap.home.paths import BRANESPACE_HOME_DIRS, ensure_home, resolve_home
from branespace.data_layer.sqlite.database.manager import (
    DEFAULT_DB_FILENAME,
    MIGRATION_TABLE,
    applied_migrations,
    connect_database,
    database_path,
    load_migrations,
    run_migrations,
)
from tests.support.substrate.cli import (
    LocalCliTestCase,
    lifecycle_records_and_event_types,
    write_manifest,
)


class BranespaceCliTests(LocalCliTestCase):
    def test_init_accepts_an_existing_empty_owned_home(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            app_home = Path(temporary) / "selected"
            if os.name == "nt":
                from branespace.bootstrap.windows.custody import create_private_directory

                create_private_directory(app_home)
            else:
                app_home.mkdir(mode=0o755)
            code, output, errors = self.run_cli(["init", "--home", str(app_home)])
            self.assertEqual((code, errors), (0, ""))
            self.assertIn("home initialized", output)
            self.assertTrue(database_path(app_home).is_file())
            if os.name == "posix":
                self.assertEqual(app_home.stat().st_mode & 0o777, 0o700)
            self.assertIn("already initialized", self.run_cli(["init", "--home", str(app_home)])[1])

    def test_init_leaves_an_unknown_existing_home_untouched(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            app_home = Path(temporary) / "selected"
            if os.name == "nt":
                from branespace.bootstrap.windows.custody import create_private_directory

                create_private_directory(app_home)
            else:
                app_home.mkdir(mode=0o755)
            unknown = app_home / ".unrelated"
            unknown.write_bytes(b"retain")
            mode = app_home.stat().st_mode
            code, _, _ = self.run_cli(["init", "--home", str(app_home)])
            self.assertEqual(code, 1)
            self.assertEqual(list(app_home.iterdir()), [unknown])
            self.assertEqual(unknown.read_bytes(), b"retain")
            self.assertEqual(app_home.stat().st_mode, mode)

    @unittest.skipUnless(os.name == "posix", "POSIX empty-directory ownership and links")
    def test_init_refuses_shared_or_indirect_empty_homes(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            target = Path(temporary) / "owned"
            target.mkdir(mode=0o700)
            link = target.with_name("linked")
            link.symlink_to(target, target_is_directory=True)
            self.assertEqual(self.run_cli(["init", "--home", str(link)])[0], 1)
            self.assertEqual(list(target.iterdir()), [])
            target.chmod(0o770)
            self.assertEqual(self.run_cli(["init", "--home", str(target)])[0], 1)
            self.assertEqual(list(target.iterdir()), [])
            self.assertEqual(target.stat().st_mode & 0o777, 0o770)
            parent = target.with_name("shared")
            parent.mkdir()
            parent.chmod(0o777)
            selected = parent / "private"
            selected.mkdir(mode=0o700)
            self.assertEqual(self.run_cli(["init", "--home", str(selected)])[0], 1)
            self.assertEqual(list(selected.iterdir()), [])

    def test_init_creates_expected_directories_and_database(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"
            code, stdout, stderr = self.run_cli(["init", "--home", str(app_home)])
            self.assertEqual(code, 0)
            self.assertIn(str(app_home), stdout)
            self.assertEqual(stderr, "")
            self.assertTrue(app_home.is_dir())
            for relative_dir in BRANESPACE_HOME_DIRS:
                self.assertTrue((app_home / relative_dir).is_dir(), relative_dir)
            self.assertTrue((app_home / "data" / DEFAULT_DB_FILENAME).is_file())
            self.assertIn("SQLite database initialized", stdout)
            self.assertIn("Applied migrations:", stdout)

    def test_init_is_idempotent(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"
            first_code, _, _ = self.run_cli(["init", "--home", str(app_home)])
            second_code, stdout, stderr = self.run_cli(["init", "--home", str(app_home)])
            self.assertEqual(first_code, 0)
            self.assertEqual(second_code, 0)
            self.assertIn("already initialized", stdout)
            self.assertIn("Applied migrations: 0", stdout)
            self.assertEqual(stderr, "")

    def test_doctor_reports_missing_home_without_creating_it(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"
            with patch(
                "branespace.app.cli.main.tls_trust_store_status",
                return_value="available",
            ):
                code, stdout, stderr = self.run_cli(["doctor", "--home", str(app_home)])
            self.assertEqual(code, 0)
            self.assertIn("not initialized", stdout)
            self.assertIn("Required Python: 3.14", stdout)
            expected_target = "supported" if sys.version_info[:2] == (3, 14) else "unsupported"
            self.assertIn(f"Python target: {expected_target}", stdout)
            self.assertIn("Virtual environment:", stdout)
            self.assertIn("Python TLS trust store: available", stdout)
            self.assertEqual(stderr, "")
            self.assertFalse(app_home.exists())

    def test_doctor_reports_unavailable_python_tls_trust_store(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"

            with patch(
                "branespace.app.cli.main.tls_trust_store_status",
                return_value="unavailable",
            ):
                code, stdout, stderr = self.run_cli(["doctor", "--home", str(app_home)])

            self.assertEqual(code, 0)
            self.assertIn("Python TLS trust store: unavailable", stdout)
            self.assertEqual(stderr, "")
            self.assertFalse(app_home.exists())

    def test_doctor_reports_blank_kernel_status_after_init(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"
            self.run_cli(["init", "--home", str(app_home)])

            code, stdout, stderr = self.run_cli(["doctor", "--home", str(app_home)])

            self.assertEqual(code, 0)
            self.assertEqual(stderr, "")
            self.assertIn("Kernel status: healthy", stdout)
            self.assertIn("database: pass", stdout)
            self.assertIn("migrations: pass (selected schema current)", stdout)
            self.assertIn("event ledger: pass", stdout)
            self.assertIn("brane registry: pass", stdout)
            self.assertIn("runtime tables: pass", stdout)
            self.assertIn("object store: pass", stdout)
            self.assertIn(
                "source plugin manifests: pass (0 discovered, 0 invalid, 0 conflicts)", stdout
            )
            self.assertIn("installed plugins: pass (0 installed)", stdout)
            self.assertIn("enabled plugins: pass (0 enabled)", stdout)
            self.assertIn("permission grants: pass (0 active grants)", stdout)
            self.assertIn("activation preflight: pass (0 eligible, 0 blocked)", stdout)
            self.assertIn("activated plugins: pass (0 activated)", stdout)
            self.assertIn("runtime-loaded plugins: pass (0 runtime loaded)", stdout)
            self.assertIn(
                "declared capabilities: pass (0 declared (0 provides, 0 requires))", stdout
            )
            self.assertIn(
                "declared plugin contracts: pass "
                "(0 declared (0 brane types, 0 relation types, 0 event types, "
                "0 projections, 0 streams))",
                stdout,
            )
            self.assertIn("declared settings schemas: pass (0 declared)", stdout)
            self.assertIn("active capability providers: pass (0 active providers)", stdout)

    def test_doctor_reports_explicit_plugin_source_catalog_status(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = root / ".branespace"
            plugin_source_root = root / "plugin-sources"
            write_manifest(
                plugin_source_root / "fixture.provider" / "plugin.json",
                plugin_id="ai.branespace.fixture.provider",
                provides=("fixture.echo",),
                brane_types=("fixture.conversation",),
                relation_types=("fixture.references",),
                event_types=("fixture.message.created",),
                projections=("fixture.conversation.list",),
                streams=("fixture.tokens",),
                settings_schema={"type": "object"},
            )
            self.run_cli(["init", "--home", str(app_home)])

            code, stdout, stderr = self.run_cli(
                [
                    "doctor",
                    "--home",
                    str(app_home),
                    "--plugin-source-root",
                    str(plugin_source_root),
                ]
            )

            self.assertEqual(code, 0)
            self.assertEqual(stderr, "")
            self.assertIn("Kernel status: healthy", stdout)
            self.assertIn(
                "source plugin manifests: pass (1 discovered, 0 invalid, 0 conflicts)", stdout
            )
            self.assertIn(
                "declared capabilities: pass (1 declared (1 provides, 0 requires))", stdout
            )
            self.assertIn(
                "declared plugin contracts: pass "
                "(5 declared (1 brane type, 1 relation type, 1 event type, "
                "1 projection, 1 stream))",
                stdout,
            )
            self.assertIn("declared settings schemas: pass (1 declared)", stdout)
            self.assertIn("active capability providers: pass (0 active providers)", stdout)

    def test_doctor_does_not_create_database_when_home_exists_without_database(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")
            db_path = database_path(app_home)
            self.assertFalse(db_path.exists())

            code, stdout, stderr = self.run_cli(["doctor", "--home", str(app_home)])

            self.assertEqual(code, 0)
            self.assertEqual(stderr, "")
            self.assertIn("Kernel status: unhealthy", stdout)
            self.assertIn("database: fail", stdout)
            self.assertIn("activation preflight: fail (database unavailable)", stdout)
            self.assertFalse(db_path.exists())

    def test_dev_prepares_local_home_database_and_reports_readiness(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"

            code, stdout, stderr = self.run_cli(["dev", "--home", str(app_home)])

            self.assertEqual(code, 0)
            self.assertEqual(stderr, "")
            self.assertTrue(app_home.is_dir())
            self.assertTrue((app_home / "data" / DEFAULT_DB_FILENAME).is_file())
            self.assertIn("Branespace development home ready", stdout)
            self.assertIn("Kernel status: healthy", stdout)
            self.assertIn("migrations: pass (selected schema current)", stdout)
            self.assertIn("branespace serve --home", stdout)

    def test_serve_command_wires_bound_loopback_server_without_mutating_store(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"
            self.assertEqual(self.run_cli(["init", "--home", str(app_home)])[0], 0)
            before = database_path(app_home).read_bytes()

            with patch("branespace.app.cli.main.run_server") as run_server:
                run_server.return_value = 0
                code, stdout, stderr = self.run_cli(["serve", "--home", str(app_home)])

            self.assertEqual(code, 0)
            self.assertIn("Starting Branespace HTTP server", stdout)
            self.assertEqual(stderr, "")
            self.assertEqual(database_path(app_home).read_bytes(), before)
            run_server.assert_called_once_with(
                app_home=resolve_home(app_home),
                host="127.0.0.1",
                port=8765,
                plugin_source_roots=(),
                shell_launch_url=None,
            )

    def test_serve_refuses_partial_staged_schema_and_exact_init_finishes(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")
            migrations = load_migrations()

            def interrupted(connection, selected_migrations):
                self.assertEqual(selected_migrations, migrations)
                run_migrations(connection, migrations[:-1])
                raise OSError("disposable initialization interruption")

            with patch(
                "branespace.data_layer.sqlite.runtime.initialization.run_migrations",
                side_effect=interrupted,
            ):
                self.assertEqual(self.run_cli(["init", "--home", str(app_home)])[0], 1)

            with patch("branespace.app.cli.main.run_server", return_value=0) as run_server:
                code, stdout, stderr = self.run_cli(["serve", "--home", str(app_home)])

            self.assertEqual(code, 1)
            self.assertEqual(stdout, "")
            self.assertIn("Core storage initialization is incomplete", stderr)
            self.assertIn("run branespace init", stderr)
            with closing(connect_database(database_path(app_home))) as connection:
                self.assertEqual(
                    tuple(migration.version for migration in applied_migrations(connection)),
                    tuple(migration.version for migration in migrations[:-1]),
                )
            run_server.assert_not_called()

            init_code, init_stdout, init_stderr = self.run_cli(["init", "--home", str(app_home)])
            self.assertEqual(init_code, 0)
            self.assertEqual(init_stderr, "")
            self.assertIn("Applied migrations: 1", init_stdout)
            self.assertEqual(
                AgentSessionService(
                    app_home=app_home,
                    plugin_source_roots=(),
                ).list_sessions(),
                (),
            )

    def test_serve_refuses_changed_migration_history_before_server_composition(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"
            init_code, _, init_stderr = self.run_cli(["init", "--home", str(app_home)])
            self.assertEqual(init_code, 0)
            self.assertEqual(init_stderr, "")
            with closing(connect_database(database_path(app_home))) as connection:
                connection.execute(
                    f"UPDATE {MIGRATION_TABLE} SET checksum = ? WHERE version = '0024'",
                    ("0" * 64,),
                )

            with patch("branespace.app.cli.main.run_server", return_value=0) as run_server:
                code, stdout, stderr = self.run_cli(["serve", "--home", str(app_home)])

            self.assertEqual(code, 1)
            self.assertEqual(stdout, "")
            self.assertIn("Selected Core schema requires explicit maintenance", stderr)
            self.assertNotIn("branespace init", stderr)
            run_server.assert_not_called()

    def test_serve_does_not_offer_init_for_an_unexpected_migration(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"
            init_code, _, init_stderr = self.run_cli(["init", "--home", str(app_home)])
            self.assertEqual(init_code, 0)
            self.assertEqual(init_stderr, "")
            with closing(connect_database(database_path(app_home))) as connection:
                connection.execute(
                    f"""
                    INSERT INTO {MIGRATION_TABLE} (version, name, checksum)
                    VALUES ('9999', 'unknown_future', ?)
                    """,
                    ("f" * 64,),
                )

            with patch("branespace.app.cli.main.run_server", return_value=0) as run_server:
                code, stdout, stderr = self.run_cli(["serve", "--home", str(app_home)])

            self.assertEqual(code, 1)
            self.assertEqual(stdout, "")
            self.assertIn("Selected Core schema requires explicit maintenance", stderr)
            self.assertNotIn("branespace init", stderr)
            run_server.assert_not_called()

    def test_serve_does_not_offer_init_for_an_interior_migration_hole(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"
            init_code, _, init_stderr = self.run_cli(["init", "--home", str(app_home)])
            self.assertEqual(init_code, 0)
            self.assertEqual(init_stderr, "")
            with closing(connect_database(database_path(app_home))) as connection:
                connection.execute(f"DELETE FROM {MIGRATION_TABLE} WHERE version = '0022'")

            with patch("branespace.app.cli.main.run_server", return_value=0) as run_server:
                code, stdout, stderr = self.run_cli(["serve", "--home", str(app_home)])

            self.assertEqual(code, 1)
            self.assertEqual(stdout, "")
            self.assertIn("Selected Core schema requires explicit maintenance", stderr)
            self.assertNotIn("branespace init", stderr)
            run_server.assert_not_called()

    def test_serve_does_not_initialize_an_unrecognized_database_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")
            db_path = database_path(app_home)
            with closing(connect_database(db_path)) as connection:
                connection.execute("CREATE TABLE unrelated_fixture (value TEXT NOT NULL)")
                connection.execute("INSERT INTO unrelated_fixture (value) VALUES ('preserve-me')")

            with patch("branespace.app.cli.main.run_server", return_value=0) as run_server:
                code, stdout, stderr = self.run_cli(["serve", "--home", str(app_home)])

            self.assertEqual(code, 1)
            self.assertEqual(stdout, "")
            self.assertIn(
                "Core storage binding has not been initialized",
                stderr,
            )
            with closing(connect_database(db_path)) as connection:
                self.assertEqual(
                    connection.execute("SELECT value FROM unrelated_fixture").fetchone()["value"],
                    "preserve-me",
                )
                self.assertNotIn(
                    MIGRATION_TABLE,
                    {
                        row["name"]
                        for row in connection.execute(
                            "SELECT name FROM sqlite_master WHERE type = 'table'"
                        )
                    },
                )
            run_server.assert_not_called()

    def test_serve_does_not_initialize_an_empty_database_file(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")
            db_path = database_path(app_home)
            db_path.parent.mkdir(parents=True, exist_ok=True)
            db_path.touch()

            with patch("branespace.app.cli.main.run_server", return_value=0) as run_server:
                code, stdout, stderr = self.run_cli(["serve", "--home", str(app_home)])

            self.assertEqual(code, 1)
            self.assertEqual(stdout, "")
            self.assertIn(
                "Core storage binding has not been initialized",
                stderr,
            )
            self.assertEqual(db_path.stat().st_size, 0)
            run_server.assert_not_called()

    def test_serve_command_passes_explicit_plugin_source_roots(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = root / ".branespace"
            plugin_source_root = root / "plugin-sources"
            self.assertEqual(self.run_cli(["init", "--home", str(app_home)])[0], 0)

            with patch("branespace.app.cli.main.run_server") as run_server:
                run_server.return_value = 0
                code, stdout, stderr = self.run_cli(
                    [
                        "serve",
                        "--home",
                        str(app_home),
                        "--plugin-source-root",
                        str(plugin_source_root),
                    ]
                )

            self.assertEqual(code, 0)
            self.assertIn("Starting Branespace HTTP server", stdout)
            self.assertEqual(stderr, "")
            run_server.assert_called_once_with(
                app_home=resolve_home(app_home),
                host="127.0.0.1",
                port=8765,
                plugin_source_roots=(plugin_source_root,),
                shell_launch_url=None,
            )

    def test_serve_warns_without_replacing_a_changed_plugin_source_release(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = root / ".branespace"
            first_plugin_source_root = root / "first plugin sources"
            second_plugin_source_root = root / "second plugin sources"
            first_plugin_source_root.mkdir(parents=True)
            plugin_id = "ai.branespace.fixture.provider"
            manifest_path = second_plugin_source_root / "fixture.provider" / "plugin.json"
            write_manifest(
                manifest_path,
                plugin_id=plugin_id,
                version="0.1.9",
                entrypoints={"python": "fixture_provider:register"},
            )
            self.run_cli(["init", "--home", str(app_home)])
            install_code, _, install_stderr = self.run_cli(
                [
                    "plugins",
                    "install",
                    plugin_id,
                    "--home",
                    str(app_home),
                    "--plugin-source-root",
                    str(first_plugin_source_root),
                    "--plugin-source-root",
                    str(second_plugin_source_root),
                ]
            )
            self.assertEqual(install_code, 0)
            self.assertEqual(install_stderr, "")
            enable_code, _, enable_stderr = self.run_cli(
                [
                    "plugins",
                    "enable",
                    plugin_id,
                    "--home",
                    str(app_home),
                ]
            )
            self.assertEqual(enable_code, 0)
            self.assertEqual(enable_stderr, "")
            activate_code, activate_stdout, activate_stderr = self.run_cli(
                [
                    "plugins",
                    "activate",
                    plugin_id,
                    "--home",
                    str(app_home),
                    "--plugin-source-root",
                    str(first_plugin_source_root),
                    "--plugin-source-root",
                    str(second_plugin_source_root),
                ]
            )
            self.assertEqual(activate_code, 0, activate_stdout + activate_stderr)
            self.assertEqual(activate_stderr, "")
            before_records_and_events = lifecycle_records_and_event_types(app_home)
            write_manifest(
                manifest_path,
                plugin_id=plugin_id,
                version="0.1.11",
                entrypoints={"python": "fixture_provider:register"},
            )

            with patch("branespace.app.cli.main.run_server") as run_server:
                run_server.return_value = 0
                code, stdout, stderr = self.run_cli(
                    [
                        "serve",
                        "--home",
                        str(app_home),
                        "--plugin-source-root",
                        str(first_plugin_source_root),
                        "--plugin-source-root",
                        str(second_plugin_source_root),
                    ]
                )

            self.assertEqual(code, 0)
            self.assertIn("Starting Branespace HTTP server", stdout)
            self.assertIn(
                f"{plugin_id}: installed 0.1.9, source 0.1.11",
                stderr,
            )
            self.assertIn(
                "Restarting Branespace does not replace or reactivate plugin releases",
                stderr,
            )
            source_root_args = (
                "--plugin-source-root",
                str(first_plugin_source_root),
                "--plugin-source-root",
                str(second_plugin_source_root),
            )
            self.assertIn(
                shlex.join(
                    (
                        "branespace",
                        "plugins",
                        "install",
                        plugin_id,
                        "--home",
                        str(resolve_home(app_home)),
                        *source_root_args,
                    )
                ),
                stderr,
            )
            self.assertIn(
                shlex.join(
                    (
                        "branespace",
                        "plugins",
                        "enable",
                        plugin_id,
                        "--home",
                        str(resolve_home(app_home)),
                    )
                ),
                stderr,
            )
            self.assertIn(
                shlex.join(
                    (
                        "branespace",
                        "plugins",
                        "activate",
                        plugin_id,
                        "--home",
                        str(resolve_home(app_home)),
                        *source_root_args,
                    )
                ),
                stderr,
            )
            self.assertEqual(
                lifecycle_records_and_event_types(app_home),
                before_records_and_events,
            )
            run_server.assert_called_once_with(
                app_home=resolve_home(app_home),
                host="127.0.0.1",
                port=8765,
                plugin_source_roots=(first_plugin_source_root, second_plugin_source_root),
                shell_launch_url=None,
            )

    def test_serve_stale_installed_release_guidance_does_not_enable_or_activate(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = root / ".branespace"
            plugin_source_root = root / "plugin-sources"
            plugin_id = "ai.branespace.fixture.disabled_provider"
            manifest_path = plugin_source_root / "fixture.provider" / "plugin.json"
            write_manifest(manifest_path, plugin_id=plugin_id, version="0.1.9")
            self.run_cli(["init", "--home", str(app_home)])
            install_code, _, install_stderr = self.run_cli(
                [
                    "plugins",
                    "install",
                    plugin_id,
                    "--home",
                    str(app_home),
                    "--plugin-source-root",
                    str(plugin_source_root),
                ]
            )
            self.assertEqual(install_code, 0)
            self.assertEqual(install_stderr, "")
            before_records_and_events = lifecycle_records_and_event_types(app_home)
            write_manifest(manifest_path, plugin_id=plugin_id, version="0.1.11")

            with patch("branespace.app.cli.main.run_server", return_value=0):
                code, _, stderr = self.run_cli(
                    [
                        "serve",
                        "--home",
                        str(app_home),
                        "--plugin-source-root",
                        str(plugin_source_root),
                    ]
                )

            self.assertEqual(code, 0)
            self.assertIn(f"{plugin_id}: installed 0.1.9, source 0.1.11", stderr)
            self.assertIn(f"plugins install {plugin_id}", stderr)
            self.assertNotIn(f"plugins enable {plugin_id}", stderr)
            self.assertNotIn(f"plugins activate {plugin_id}", stderr)
            self.assertEqual(
                lifecycle_records_and_event_types(app_home),
                before_records_and_events,
            )

    def test_supervised_serve_releases_only_preflight_custody_before_native_owner(self):
        from branespace.app.cli.main import node
        from branespace.bootstrap.storage.runtime import personal_storage_maintenance
        from branespace.kernel.domain.substrate.storage import CoreStorageUnavailable

        with tempfile.TemporaryDirectory() as tmpdir:
            home = Path(tmpdir) / ".branespace"
            self.assertEqual(self.run_cli(["init", "--home", str(home)])[0], 0)
            original = node.validate_existing_database_before_serve
            seen = []

            def preflight(app_home):
                with (
                    self.assertRaises(CoreStorageUnavailable),
                    personal_storage_maintenance(app_home),
                ):
                    pass
                seen.append("protected preflight")
                original(app_home)

            for supervised in (False, True):
                with self.subTest(supervised=supervised):

                    def runner(*, supervised=supervised, **kwargs):
                        if supervised:
                            with personal_storage_maintenance(kwargs["app_home"]):
                                seen.append("native owns custody")
                        else:
                            with (
                                self.assertRaises(CoreStorageUnavailable),
                                personal_storage_maintenance(kwargs["app_home"]),
                            ):
                                pass
                            seen.append("plain serve retains custody")
                        return 0

                    arguments = ["serve", "--home", str(home)]
                    if supervised:
                        arguments += ["--shell-url", "http://127.0.0.1:5173/"]
                    with (
                        patch.object(node, "validate_existing_database_before_serve", preflight),
                        patch("branespace.app.cli.main.run_server", runner),
                    ):
                        code, _, stderr = self.run_cli(arguments)
                    self.assertEqual(code, 0, stderr)
            self.assertEqual(
                seen,
                [
                    "protected preflight",
                    "plain serve retains custody",
                    "protected preflight",
                    "native owns custody",
                ],
            )

    def test_serve_command_forwards_shell_url(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"
            self.assertEqual(self.run_cli(["init", "--home", str(app_home)])[0], 0)
            shell_url = "http://127.0.0.1:5173/?dev=1#old"

            with patch("branespace.app.cli.main.run_server") as run_server:
                run_server.return_value = 0
                code, stdout, stderr = self.run_cli(
                    [
                        "serve",
                        "--home",
                        str(app_home),
                        "--shell-url",
                        shell_url,
                    ]
                )

            self.assertEqual(code, 0)
            self.assertIn("Starting Branespace HTTP server", stdout)
            self.assertEqual(stderr, "")
            run_server.assert_called_once_with(
                app_home=resolve_home(app_home),
                host="127.0.0.1",
                port=8765,
                plugin_source_roots=(),
                shell_launch_url=shell_url,
            )

    def test_serve_command_reports_invalid_shell_url_without_traceback(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"
            self.assertEqual(self.run_cli(["init", "--home", str(app_home)])[0], 0)

            for shell_url in (
                " ",
                " http://127.0.0.1:5173/",
                "http://127.0.0.1:5173/ ",
                "not-a-url",
                "://missing",
                "file:///tmp/index.html",
                "javascript:alert(1)",
                "http://127.0.0.1/",
                "https://localhost/",
                "http://[::1]/",
                "http://127.0.0.1:0/",
            ):
                with self.subTest(shell_url=shell_url):
                    code, stdout, stderr = self.run_cli(
                        [
                            "serve",
                            "--home",
                            str(app_home),
                            "--shell-url",
                            shell_url,
                        ]
                    )

                    self.assertEqual(code, 1)
                    self.assertIn("Starting Branespace HTTP server", stdout)
                    self.assertIn("shell_url", stderr)
                    self.assertNotIn("Traceback", stderr)
                    if shell_url.strip():
                        self.assertNotIn(shell_url, stderr)
                    self.assertNotIn("handoff-secret", stdout + stderr)
                    self.assertNotIn("local-secret", stdout + stderr)
                    self.assertTrue(app_home.exists())

    def test_serve_command_rejects_malformed_shell_url_without_leaks(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"
            self.assertEqual(self.run_cli(["init", "--home", str(app_home)])[0], 0)

            for shell_url in (
                "http://exa mple.com/",
                "http://example.com/a b",
                "http://example.com:bad/path",
                "https://example.com/",
                "http://192.168.1.10:5173/",
                "http://0.0.0.0:5173/",
            ):
                with (
                    self.subTest(shell_url=shell_url),
                    patch("branespace.app.server.application.main.create_server_app") as create_app,
                    patch("uvicorn.run") as uvicorn_run,
                ):
                    create_app.return_value = object()
                    uvicorn_run.return_value = None

                    code, stdout, stderr = self.run_cli(
                        [
                            "serve",
                            "--home",
                            str(app_home),
                            "--shell-url",
                            shell_url,
                        ]
                    )

                    self.assertEqual(code, 1)
                    self.assertIn("Starting Branespace HTTP server", stdout)
                    self.assertIn("shell_url", stderr)
                    self.assertNotIn("Traceback", stderr)
                    self.assertNotIn(shell_url, stdout + stderr)
                    self.assertNotIn("example.com", stdout + stderr)
                    self.assertNotIn("192.168.1.10", stdout + stderr)
                    self.assertNotIn("0.0.0.0", stdout + stderr)
                    self.assertNotIn("bad", stdout + stderr)
                    self.assertNotIn("branespace_handoff", stdout + stderr)
                    self.assertNotIn("handoff-secret", stdout + stderr)
                    self.assertNotIn("local-secret", stdout + stderr)
                    self.assertTrue(app_home.exists())

    def test_serve_command_rejects_unsafe_shell_url_characters_without_leaks(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"
            self.assertEqual(self.run_cli(["init", "--home", str(app_home)])[0], 0)
            cases = (
                ("nul", "http://127.0.0.1:5173/\x00"),
                ("escape", "http://127.0.0.1:5173/\x1b[31m"),
                ("delete", "http://127.0.0.1:5173/\x7f"),
                ("backslash", "http://example.com\\@evil.com/path"),
            )

            for label, shell_url in cases:
                with (
                    self.subTest(label=label),
                    patch("branespace.app.server.application.main.create_server_app") as create_app,
                    patch("uvicorn.run") as uvicorn_run,
                ):
                    create_app.return_value = object()
                    uvicorn_run.return_value = None

                    code, stdout, stderr = self.run_cli(
                        [
                            "serve",
                            "--home",
                            str(app_home),
                            "--shell-url",
                            shell_url,
                        ]
                    )

                    self.assertEqual(code, 1)
                    self.assertIn("Starting Branespace HTTP server", stdout)
                    self.assertIn("shell_url", stderr)
                    self.assertNotIn("Traceback", stderr)
                    self.assertNotIn("127.0.0.1", stderr)
                    self.assertNotIn("example.com", stderr)
                    self.assertNotIn("evil.com", stderr)
                    self.assertNotIn("branespace_handoff", stdout + stderr)
                    self.assertNotIn("handoff-secret", stdout + stderr)
                    self.assertNotIn("local-secret", stdout + stderr)
                    create_app.assert_not_called()
                    uvicorn_run.assert_not_called()
                    self.assertTrue(app_home.exists())

    def test_serve_command_reports_supervised_startup_failure_without_traceback(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"
            self.assertEqual(self.run_cli(["init", "--home", str(app_home)])[0], 0)

            with patch(
                "branespace.app.runtime.web_shell.development_supervisor.run_development_server",
                side_effect=WebShellLaunchError(
                    "development Core could not become ready; launch stopped."
                ),
            ):
                code, stdout, stderr = self.run_cli(
                    [
                        "serve",
                        "--home",
                        str(app_home),
                        "--shell-url",
                        "http://127.0.0.1:5173/",
                    ]
                )

            self.assertEqual(code, 1)
            self.assertIn("Starting Branespace HTTP server", stdout)
            self.assertIn("development Core could not become ready", stderr)
            self.assertNotIn("Traceback", stderr)
            self.assertNotIn("bad code", stdout + stderr)
            self.assertNotIn("branespace_handoff", stdout + stderr)
            self.assertNotIn("local-secret", stdout + stderr)
            self.assertTrue(app_home.exists())


if __name__ == "__main__":
    unittest.main()
