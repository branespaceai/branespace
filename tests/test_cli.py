from __future__ import annotations

import io
import sys
import tempfile
import unittest
from contextlib import closing
from json import dumps, loads
from pathlib import Path
from unittest.mock import patch

from branespace.app.cli.main import main, print_json_map, print_text_message_creation_result
from branespace.app.services.capability_invocation_traces import (
    CapabilityProviderTracedInvocationResult,
)
from branespace.app.services.capability_invocations.dtos import (
    CapabilityProviderInvocationResult,
)
from branespace.app.services.conversations import TextMessageCreationResult
from branespace.app.services.model_inference import LocalModelInferenceInvocationResult
from branespace.bootstrap.home.paths import BRANESPACE_HOME_DIRS, ensure_home, resolve_home
from branespace.data_layer.sqlite.database.manager import (
    DEFAULT_DB_FILENAME,
    MIGRATION_TABLE,
    connect_database,
    database_path,
    load_migrations,
)
from branespace.data_layer.sqlite.events.store import SQLiteEventStore
from branespace.data_layer.sqlite.permissions.store import SQLitePermissionGrantStore
from branespace.data_layer.sqlite.plugins.migrations import (
    PLUGIN_MIGRATION_TABLE,
    PluginMigration,
    applied_plugin_migrations,
    connect_plugin_database,
    plugin_database_path,
    run_plugin_migrations,
)
from branespace.data_layer.sqlite.plugins.store import SQLitePluginLifecycleStore
from branespace.data_layer.sqlite.transactions.unit_of_work import SQLiteUnitOfWork
from branespace.kernel.domain.capability_invocation_traces import (
    CAPABILITY_INVOCATION_TRACE_EVENT_SOURCE,
    CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,
    capability_invocation_trace_payload,
)
from branespace.kernel.domain.capability_invocations import (
    CapabilityInvocationRequestEnvelope,
    CapabilityInvocationResponseEnvelope,
)
from branespace.kernel.domain.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.domain.model_inference import MODEL_INFER_CAPABILITY_NAME
from branespace.kernel.domain.permissions import (
    PERMISSION_EVENT_SOURCE,
    PERMISSION_GRANTED_EVENT_TYPE,
    PermissionGrantRecord,
    RiskClass,
)
from branespace.kernel.domain.plugins import PluginLifecycleRecord, PluginLifecycleState
from branespace.kernel.domain.secrets import SecretRef, SecretValue
from branespace.kernel.services.permissions.grants import PermissionGrantService
from tests.test_model_capability_request_causality import (
    append_capability_trace_event,
    append_model_invocation_event,
)
from tests.test_model_inference_invocation import model_request
from tests.test_model_inference_scoped_authority import (
    SCOPED_MODEL_CALLER_PLUGIN_ID,
    SCOPED_MODEL_CONNECTION_TYPE_ID,
    SCOPED_MODEL_DATA_EGRESS_CLASS,
    SCOPED_MODEL_PROVIDER_CLASS,
    SCOPED_MODEL_PROVIDER_ID,
    SCOPED_MODEL_PROVIDER_PLUGIN_ID,
    grant_scoped_model_infer,
    scoped_fixture,
)
from tests.test_turn_step_chain_inspection import create_model_input_relation

PROJECT_ROOT = Path(__file__).resolve().parents[1]
PERMISSION_GATE_PROVIDER_PLUGIN_ID = "ai.branespace.system.permission_gate_probe"
PERMISSION_GATE_PROVIDER_ID = "ai.branespace.system.permission_gate_probe.default"
PERMISSION_GATE_CALLER_PLUGIN_ID = "ai.branespace.system.permission_gate_probe_caller"
PERMISSION_GATE_CAPABILITY_NAME = "system.permission_gate_probe.observe"
CLI_BINDING_CAPABILITY_NAME = "context.composer"
CLI_BINDING_PROVIDER_PLUGIN_ID = "ai.branespace.fixture.cli_context_composer"
CLI_BINDING_PROVIDER_ID = "ai.branespace.fixture.cli_context_composer.default"
CLI_BINDING_AUDITOR_CAPABILITY_NAME = "context.auditor"


def expected_migration_status_line() -> str:
    migrations = load_migrations()
    return f"migrations: pass ({len(migrations)} applied, latest {migrations[-1].version})"


class BranespaceCliTests(unittest.TestCase):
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
            self.assertIn(MIGRATION_TABLE, stdout)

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
            self.assertIn(expected_migration_status_line(), stdout)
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
            self.assertIn(expected_migration_status_line(), stdout)
            self.assertIn("branespace serve --home", stdout)

    def test_serve_command_wires_loopback_server_without_initializing_home(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"

            with patch("branespace.app.cli.main.run_server") as run_server:
                run_server.return_value = 0
                code, stdout, stderr = self.run_cli(["serve", "--home", str(app_home)])

            self.assertEqual(code, 0)
            self.assertIn("Starting Branespace HTTP server", stdout)
            self.assertEqual(stderr, "")
            self.assertFalse(app_home.exists())
            run_server.assert_called_once_with(
                app_home=resolve_home(app_home),
                host="127.0.0.1",
                port=8765,
                plugin_source_roots=(),
                shell_launch_url=None,
            )

    def test_serve_command_passes_explicit_plugin_source_roots(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = root / ".branespace"
            plugin_source_root = root / "plugin-sources"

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

    def test_serve_command_forwards_shell_url(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"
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
                    self.assertFalse(app_home.exists())

    def test_serve_command_rejects_malformed_shell_url_without_leaks(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"

            for shell_url in (
                "http://exa mple.com/",
                "http://example.com/a b",
                "http://example.com:bad/path",
                "https://example.com/",
                "http://192.168.1.10:5173/",
                "http://0.0.0.0:5173/",
            ):
                with self.subTest(shell_url=shell_url):
                    with (
                        patch("branespace.app.server.main.create_server_app") as create_app,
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
                    self.assertFalse(app_home.exists())

    def test_serve_command_rejects_unsafe_shell_url_characters_without_leaks(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"
            cases = (
                ("nul", "http://127.0.0.1:5173/\x00"),
                ("escape", "http://127.0.0.1:5173/\x1b[31m"),
                ("delete", "http://127.0.0.1:5173/\x7f"),
                ("backslash", "http://example.com\\@evil.com/path"),
            )

            for label, shell_url in cases:
                with self.subTest(label=label):
                    with (
                        patch("branespace.app.server.main.create_server_app") as create_app,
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
                    self.assertFalse(app_home.exists())

    def test_serve_command_reports_invalid_generated_handoff_code_without_traceback(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"

            with patch(
                "branespace.app.server.main.generate_shell_authority_handoff_code",
                return_value="bad code",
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
            self.assertIn("handoff_code", stderr)
            self.assertNotIn("Traceback", stderr)
            self.assertNotIn("bad code", stdout + stderr)
            self.assertNotIn("branespace_handoff", stdout + stderr)
            self.assertNotIn("local-secret", stdout + stderr)
            self.assertFalse(app_home.exists())

    def test_plugins_list_reports_source_and_durable_lifecycle_states(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = root / ".branespace"
            plugin_source_root = root / "plugin-sources"
            enabled_manifest = plugin_source_root / "fixture.provider" / "plugin.json"
            source_only_manifest = plugin_source_root / "fixture.source_only" / "plugin.json"
            write_manifest(
                enabled_manifest,
                plugin_id="ai.branespace.fixture.provider",
                name="Fixture Provider",
            )
            write_manifest(
                source_only_manifest,
                plugin_id="ai.branespace.fixture.source_only",
                name="Source Only",
            )
            self.run_cli(["init", "--home", str(app_home)])
            with closing(connect_database(database_path(app_home))) as connection:
                store = SQLitePluginLifecycleStore(connection)
                store.install(
                    plugin_id="ai.branespace.fixture.provider",
                    name="Fixture Provider",
                    version="0.1.0",
                    source_root=str(plugin_source_root),
                    manifest_path=str(enabled_manifest),
                )
                store.update_state(
                    plugin_id="ai.branespace.fixture.provider",
                    state=PluginLifecycleState.ENABLED,
                )

            code, stdout, stderr = self.run_cli(
                [
                    "plugins",
                    "list",
                    "--home",
                    str(app_home),
                    "--plugin-source-root",
                    str(plugin_source_root),
                ]
            )

            self.assertEqual(code, 0)
            self.assertEqual(stderr, "")
            self.assertIn("Source manifests: 2 discovered, 0 invalid, 0 conflicts", stdout)
            self.assertIn("Lifecycle registry: 1 durable record", stdout)
            self.assertIn("Activation registry: available", stdout)
            self.assertIn("ai.branespace.fixture.provider", stdout)
            self.assertIn("  source: discovered", stdout)
            self.assertIn("  installed: yes", stdout)
            self.assertIn("  enabled: yes", stdout)
            self.assertIn("  activated: no", stdout)
            self.assertIn("  runtime_loaded: no", stdout)
            self.assertIn("ai.branespace.fixture.source_only", stdout)
            self.assertIn("  name: Source Only", stdout)
            self.assertIn("  installed: no", stdout)
            self.assertIn("  enabled: no", stdout)

    def test_plugins_list_reports_current_activation_from_events_and_source_digest(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = root / ".branespace"
            plugin_source_root = root / "plugin-sources"
            manifest_path = plugin_source_root / "fixture.provider" / "plugin.json"
            plugin_id = "ai.branespace.fixture.provider"
            write_manifest(
                manifest_path,
                plugin_id=plugin_id,
                name="Fixture Provider",
                entrypoints={"python": "fixture_runtime:Plugin"},
            )
            self.run_cli(["init", "--home", str(app_home)])
            install_lifecycle_record(
                app_home,
                plugin_id=plugin_id,
                name="Fixture Provider",
                state=PluginLifecycleState.ENABLED,
                source_root=str(plugin_source_root),
                manifest_path=str(manifest_path),
            )
            self.run_cli(
                [
                    "plugins",
                    "activate",
                    plugin_id,
                    "--home",
                    str(app_home),
                    "--plugin-source-root",
                    str(plugin_source_root),
                ]
            )

            code, stdout, stderr = self.run_cli(
                [
                    "plugins",
                    "list",
                    "--home",
                    str(app_home),
                    "--plugin-source-root",
                    str(plugin_source_root),
                ]
            )

            self.assertEqual(code, 0)
            self.assertEqual(stderr, "")
            self.assertIn(plugin_id, stdout)
            self.assertIn("  activated: yes", stdout)
            self.assertIn("  runtime_loaded: no", stdout)

    def test_plugins_list_reports_malformed_activation_events_as_unavailable(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = root / ".branespace"
            plugin_source_root = root / "plugin-sources"
            manifest_path = plugin_source_root / "fixture.provider" / "plugin.json"
            plugin_id = "ai.branespace.fixture.provider"
            write_manifest(
                manifest_path,
                plugin_id=plugin_id,
                name="Fixture Provider",
                entrypoints={"python": "fixture_runtime:Plugin"},
            )
            self.run_cli(["init", "--home", str(app_home)])
            install_lifecycle_record(
                app_home,
                plugin_id=plugin_id,
                name="Fixture Provider",
                state=PluginLifecycleState.ENABLED,
                source_root=str(plugin_source_root),
                manifest_path=str(manifest_path),
            )
            append_malformed_activation_event(app_home, plugin_id=plugin_id)

            code, stdout, stderr = self.run_cli(
                [
                    "plugins",
                    "list",
                    "--home",
                    str(app_home),
                    "--plugin-source-root",
                    str(plugin_source_root),
                ]
            )

            self.assertEqual(code, 0)
            self.assertEqual(stderr, "")
            self.assertIn("Activation registry: unavailable", stdout)
            self.assertIn("registry invalid:", stdout)
            self.assertIn(plugin_id, stdout)
            self.assertIn("  activated: no", stdout)
            self.assertIn("  runtime_loaded: no", stdout)

    def test_plugins_list_does_not_initialize_missing_home(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = root / ".branespace"
            plugin_source_root = root / "plugin-sources"
            write_manifest(
                plugin_source_root / "fixture.provider" / "plugin.json",
                plugin_id="ai.branespace.fixture.provider",
            )

            code, stdout, stderr = self.run_cli(
                [
                    "plugins",
                    "list",
                    "--home",
                    str(app_home),
                    "--plugin-source-root",
                    str(plugin_source_root),
                ]
            )

            self.assertEqual(code, 0)
            self.assertEqual(stderr, "")
            self.assertIn("Source manifests: 1 discovered, 0 invalid, 0 conflicts", stdout)
            self.assertIn("Lifecycle registry: unavailable (database missing)", stdout)
            self.assertIn("Activation registry: unavailable (database missing)", stdout)
            self.assertIn("ai.branespace.fixture.provider", stdout)
            self.assertIn("  source: discovered", stdout)
            self.assertIn("  installed: unavailable", stdout)
            self.assertIn("  enabled: unavailable", stdout)
            self.assertFalse(app_home.exists())

    def test_permission_grants_list_reports_bounded_filtered_grants(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"
            self.run_cli(["init", "--home", str(app_home)])
            expected = grant_permission(
                app_home,
                caller_plugin_id="core.chat",
                capability_name="filesystem.read",
                risk_class=RiskClass.LOW,
            )
            grant_permission(
                app_home,
                caller_plugin_id="core.chat",
                capability_name="filesystem.write",
                risk_class=RiskClass.HIGH,
            )
            grant_permission(
                app_home,
                caller_plugin_id="core.agent",
                capability_name="filesystem.read",
                risk_class=RiskClass.LOW,
            )

            code, stdout, stderr = self.run_cli(
                [
                    "permission-grants",
                    "list",
                    "--home",
                    str(app_home),
                    "--caller-plugin-id",
                    "core.chat",
                    "--limit",
                    "1",
                ]
            )

            self.assertEqual(code, 0)
            self.assertEqual(stderr, "")
            self.assertIn(f"Branespace home: {resolve_home(app_home)}", stdout)
            self.assertIn("Filters:", stdout)
            self.assertIn("  caller_plugin_id: core.chat", stdout)
            self.assertIn("  capability_name: all", stdout)
            self.assertIn("Permission grants: 1 returned (limit 1)", stdout)
            self.assertIn("Grants:", stdout)
            self.assertIn(expected.caller_plugin_id, stdout)
            self.assertIn(f"  capability: {expected.capability_name}", stdout)
            self.assertIn(f"  risk_class: {expected.risk_class.value}", stdout)
            self.assertIn("  granted_by: system", stdout)
            self.assertIn(f"  granted_at: {expected.granted_at}", stdout)
            self.assertIn("  status: active", stdout)
            self.assertIn("  revoked_by: none", stdout)
            self.assertIn("  revoked_at: none", stdout)
            self.assertNotIn("filesystem.write", stdout)
            self.assertNotIn("core.agent", stdout)

    def test_permission_grants_list_reports_revoked_lifecycle_fields(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"
            self.run_cli(["init", "--home", str(app_home)])
            self.run_cli(
                [
                    "permission-grants",
                    "grant",
                    "--home",
                    str(app_home),
                    "--caller-plugin-id",
                    "core.chat",
                    "--capability-name",
                    "filesystem.write",
                    "--risk-class",
                    "high",
                ]
            )
            self.run_cli(
                [
                    "permission-grants",
                    "revoke",
                    "--home",
                    str(app_home),
                    "--caller-plugin-id",
                    "core.chat",
                    "--capability-name",
                    "filesystem.write",
                    "--risk-class",
                    "high",
                    "--actor-id",
                    "local-user",
                ]
            )

            code, stdout, stderr = self.run_cli(
                ["permission-grants", "list", "--home", str(app_home)]
            )

            self.assertEqual(code, 0)
            self.assertEqual(stderr, "")
            self.assertIn("Permission grants: 1 returned (limit 50)", stdout)
            self.assertIn("  status: revoked", stdout)
            self.assertIn("  revoked_by: local-user", stdout)
            self.assertRegex(stdout, r"  revoked_at: 20\d\d-")

    def test_permission_grants_list_reports_missing_database_without_creating_home(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"

            code, stdout, stderr = self.run_cli(
                [
                    "permission-grants",
                    "list",
                    "--home",
                    str(app_home),
                    "--capability-name",
                    "filesystem.read",
                ]
            )

            self.assertEqual(code, 0)
            self.assertEqual(stderr, "")
            self.assertIn(f"Branespace home: {resolve_home(app_home)}", stdout)
            self.assertIn("  caller_plugin_id: all", stdout)
            self.assertIn("  capability_name: filesystem.read", stdout)
            self.assertIn("Permission grant registry: unavailable (database missing)", stdout)
            self.assertNotIn("Grants:", stdout)
            self.assertFalse(app_home.exists())

    def test_permission_grants_audit_lists_grant_revoke_and_regrant_history(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"
            init_code, init_stdout, init_stderr = self.run_cli(["init", "--home", str(app_home)])
            self.assertEqual(init_code, 0, init_stdout + init_stderr)
            self.assertEqual(init_stderr, "")
            self.run_cli(
                [
                    "permission-grants",
                    "grant",
                    "--home",
                    str(app_home),
                    "--caller-plugin-id",
                    "core.chat",
                    "--capability-name",
                    "filesystem.write",
                    "--risk-class",
                    "high",
                    "--actor-id",
                    "grant-user",
                ]
            )
            self.run_cli(
                [
                    "permission-grants",
                    "revoke",
                    "--home",
                    str(app_home),
                    "--caller-plugin-id",
                    "core.chat",
                    "--capability-name",
                    "filesystem.write",
                    "--risk-class",
                    "high",
                    "--actor-id",
                    "revoke-user",
                ]
            )
            self.run_cli(
                [
                    "permission-grants",
                    "grant",
                    "--home",
                    str(app_home),
                    "--caller-plugin-id",
                    "core.chat",
                    "--capability-name",
                    "filesystem.write",
                    "--risk-class",
                    "high",
                    "--actor-id",
                    "grant-user-2",
                ]
            )

            code, stdout, stderr = self.run_cli(
                [
                    "permission-grants",
                    "audit",
                    "--home",
                    str(app_home),
                ]
            )

        self.assertEqual(code, 0, stdout + stderr)
        self.assertEqual(stderr, "")
        self.assertIn("Permission grant audit entries: 3 returned (limit 50)", stdout)
        self.assertIn("database_error: none", stdout)
        self.assertIn("invalid_entry_count: 0", stdout)
        self.assertIn("action: granted", stdout)
        self.assertIn("action: revoked", stdout)
        self.assertIn("actor_id: grant-user", stdout)
        self.assertIn("actor_id: revoke-user", stdout)
        self.assertIn("actor_id: grant-user-2", stdout)
        self.assertIn("caller_plugin_id: core.chat", stdout)
        self.assertIn("capability_name: filesystem.write", stdout)
        self.assertIn("risk_class: high", stdout)
        self.assertIn("invalid_entries: none", stdout)

    def test_permission_grants_audit_filters_and_paginates(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"
            init_code, init_stdout, init_stderr = self.run_cli(["init", "--home", str(app_home)])
            self.assertEqual(init_code, 0, init_stdout + init_stderr)
            self.assertEqual(init_stderr, "")
            self.run_cli(
                [
                    "permission-grants",
                    "grant",
                    "--home",
                    str(app_home),
                    "--caller-plugin-id",
                    "core.chat",
                    "--capability-name",
                    "filesystem.write",
                    "--risk-class",
                    "high",
                ]
            )
            self.run_cli(
                [
                    "permission-grants",
                    "grant",
                    "--home",
                    str(app_home),
                    "--caller-plugin-id",
                    "core.mail",
                    "--capability-name",
                    "network.send",
                    "--risk-class",
                    "high",
                ]
            )

            code, stdout, stderr = self.run_cli(
                [
                    "permission-grants",
                    "audit",
                    "--home",
                    str(app_home),
                    "--caller-plugin-id",
                    "core.mail",
                    "--capability-name",
                    "network.send",
                    "--limit",
                    "1",
                ]
            )

        self.assertEqual(code, 0, stdout + stderr)
        self.assertEqual(stderr, "")
        self.assertIn("caller_plugin_id: core.mail", stdout)
        self.assertIn("capability_name: network.send", stdout)
        self.assertIn("Permission grant audit entries: 1 returned (limit 1)", stdout)
        self.assertIn("capability_name: network.send", stdout)
        self.assertNotIn("filesystem.write", stdout)

    def test_permission_grants_audit_missing_database_exits_zero_without_creating_database(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"

            code, stdout, stderr = self.run_cli(
                [
                    "permission-grants",
                    "audit",
                    "--home",
                    str(app_home),
                ]
            )

            self.assertEqual(code, 0, stdout + stderr)
            self.assertEqual(stderr, "")
            self.assertIn("Permission grant audit entries: 0 returned", stdout)
            self.assertIn("database_error: database does not exist.", stdout)
            self.assertFalse(database_path(app_home).exists())

    def test_permission_grants_audit_rejects_invalid_limit_and_plugin_source_root(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"
            init_code, init_stdout, init_stderr = self.run_cli(["init", "--home", str(app_home)])
            self.assertEqual(init_code, 0, init_stdout + init_stderr)
            self.assertEqual(init_stderr, "")

            code, stdout, stderr = self.run_cli(
                [
                    "permission-grants",
                    "audit",
                    "--home",
                    str(app_home),
                    "--limit",
                    "0",
                ]
            )
            self.assertEqual(code, 1, stdout + stderr)
            self.assertEqual(stdout, "")
            self.assertIn("limit must be between 1 and 100", stderr)

            code, stdout, stderr = self.run_cli(
                [
                    "permission-grants",
                    "audit",
                    "--home",
                    str(app_home),
                    "--plugin-source-root",
                    str(PROJECT_ROOT / "plugins"),
                ]
            )
            self.assertEqual(code, 2, stdout + stderr)
            self.assertEqual(stdout, "")
            self.assertIn("unrecognized arguments: --plugin-source-root", stderr)

    def test_permission_grants_audit_prints_invalid_entries_without_raw_payload(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"
            init_code, init_stdout, init_stderr = self.run_cli(["init", "--home", str(app_home)])
            self.assertEqual(init_code, 0, init_stdout + init_stderr)
            self.assertEqual(init_stderr, "")
            with closing(connect_database(database_path(app_home))) as connection:
                SQLiteEventStore(connection).append(
                    event_type=PERMISSION_GRANTED_EVENT_TYPE,
                    actor_id="grant-user",
                    source=PERMISSION_EVENT_SOURCE,
                    payload={
                        "caller_plugin_id": "core.chat",
                        "capability_name": "filesystem.write",
                        "risk_class": "high",
                        "note": "never-print-this",
                    },
                )

            code, stdout, stderr = self.run_cli(
                [
                    "permission-grants",
                    "audit",
                    "--home",
                    str(app_home),
                ]
            )

        self.assertEqual(code, 0, stdout + stderr)
        self.assertEqual(stderr, "")
        self.assertIn("Permission grant audit entries: 0 returned", stdout)
        self.assertIn("invalid_entry_count: 1", stdout)
        self.assertIn("invalid_entries:", stdout)
        self.assertIn("event_type: kernel.permission.granted", stdout)
        self.assertIn("permission grant audit payload fields do not match schema", stdout)
        self.assertNotIn("never-print-this", stdout)
        self.assertNotIn("note", stdout)
        self.assertNotIn("Traceback", stdout)
        self.assertNotIn("Traceback", stderr)

    def test_permission_grants_grant_persists_grant_and_event(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"
            self.run_cli(["init", "--home", str(app_home)])

            code, stdout, stderr = self.run_cli(
                [
                    "permission-grants",
                    "grant",
                    "--home",
                    str(app_home),
                    "--caller-plugin-id",
                    "core.chat",
                    "--capability-name",
                    "filesystem.write",
                    "--risk-class",
                    "high",
                    "--actor-id",
                    "local-user",
                ]
            )

            self.assertEqual(code, 0)
            self.assertEqual(stderr, "")
            self.assertIn("Granted permission", stdout)
            self.assertIn("capability: filesystem.write", stdout)
            self.assertIn("risk_class: high", stdout)
            self.assertIn("granted_by: local-user", stdout)
            self.assertIn("already_granted: no", stdout)
            grants, event_types = permission_grants_and_event_types(app_home)
            self.assertEqual(len(grants), 1)
            self.assertEqual(grants[0].caller_plugin_id, "core.chat")
            self.assertEqual(grants[0].capability_name, "filesystem.write")
            self.assertEqual(grants[0].risk_class, RiskClass.HIGH)
            self.assertEqual(grants[0].granted_by, "local-user")
            self.assertEqual(event_types, ("kernel.permission.granted",))

    def test_permission_grants_grant_is_idempotent(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"
            self.run_cli(["init", "--home", str(app_home)])
            command = [
                "permission-grants",
                "grant",
                "--home",
                str(app_home),
                "--caller-plugin-id",
                "core.chat",
                "--capability-name",
                "filesystem.write",
                "--risk-class",
                "high",
            ]

            first_code, first_stdout, first_stderr = self.run_cli(command)
            second_code, second_stdout, second_stderr = self.run_cli(command)

            self.assertEqual(first_code, 0)
            self.assertEqual(first_stderr, "")
            self.assertIn("Granted permission", first_stdout)
            self.assertIn("granted_by: unknown", first_stdout)
            self.assertIn("already_granted: no", first_stdout)
            self.assertEqual(second_code, 0)
            self.assertEqual(second_stderr, "")
            self.assertIn("Permission already granted", second_stdout)
            self.assertIn("granted_by: unknown", second_stdout)
            self.assertIn("already_granted: yes", second_stdout)
            grants, event_types = permission_grants_and_event_types(app_home)
            self.assertEqual(len(grants), 1)
            self.assertEqual(event_types, ("kernel.permission.granted",))

    def test_permission_grants_grant_permission_gate_tuple_is_idempotent(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"
            plugin_source_root = PROJECT_ROOT / "plugins"
            init_code, init_stdout, init_stderr = self.run_cli(["init", "--home", str(app_home)])
            self.assertEqual(init_code, 0, init_stdout + init_stderr)
            self.assertEqual(init_stderr, "")
            self.install_enable_activate_permission_gate_plugins(app_home, plugin_source_root)
            command = [
                "permission-grants",
                "grant",
                "--home",
                str(app_home),
                "--caller-plugin-id",
                PERMISSION_GATE_CALLER_PLUGIN_ID,
                "--capability-name",
                PERMISSION_GATE_CAPABILITY_NAME,
                "--risk-class",
                "high",
            ]

            first_code, first_stdout, first_stderr = self.run_cli(command)
            second_code, second_stdout, second_stderr = self.run_cli(command)

            self.assertEqual(first_code, 0)
            self.assertEqual(first_stderr, "")
            self.assertIn("Granted permission", first_stdout)
            self.assertIn(f"capability: {PERMISSION_GATE_CAPABILITY_NAME}", first_stdout)
            self.assertIn("risk_class: high", first_stdout)
            self.assertIn("already_granted: no", first_stdout)
            self.assertEqual(second_code, 0)
            self.assertEqual(second_stderr, "")
            self.assertIn("Permission already granted", second_stdout)
            self.assertIn("already_granted: yes", second_stdout)
            grants, event_types = permission_grants_and_event_types(app_home)
            self.assertEqual(len(grants), 1)
            self.assertEqual(grants[0].caller_plugin_id, PERMISSION_GATE_CALLER_PLUGIN_ID)
            self.assertEqual(grants[0].capability_name, PERMISSION_GATE_CAPABILITY_NAME)
            self.assertEqual(grants[0].risk_class, RiskClass.HIGH)
            self.assertEqual(event_types.count("kernel.permission.granted"), 1)

    def test_permission_grants_grant_rejects_invalid_risk_class(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"
            self.run_cli(["init", "--home", str(app_home)])

            code, stdout, stderr = self.run_cli(
                [
                    "permission-grants",
                    "grant",
                    "--home",
                    str(app_home),
                    "--caller-plugin-id",
                    "core.chat",
                    "--capability-name",
                    "filesystem.write",
                    "--risk-class",
                    "extreme",
                ]
            )

            self.assertEqual(code, 1)
            self.assertEqual(stdout, "")
            self.assertIn("risk_class is not supported", stderr)
            grants, event_types = permission_grants_and_event_types(app_home)
            self.assertEqual(grants, ())
            self.assertEqual(event_types, ())

    def test_permission_grants_grant_reports_missing_database_without_creating_home(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"

            code, stdout, stderr = self.run_cli(
                [
                    "permission-grants",
                    "grant",
                    "--home",
                    str(app_home),
                    "--caller-plugin-id",
                    "core.chat",
                    "--capability-name",
                    "filesystem.write",
                    "--risk-class",
                    "high",
                ]
            )

            self.assertEqual(code, 1)
            self.assertEqual(stdout, "")
            self.assertIn("Branespace home is not initialized", stderr)
            self.assertIn("app_home does not exist", stderr)
            self.assertFalse(app_home.exists())

    def test_permission_grants_revoke_marks_grant_revoked(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"
            self.run_cli(["init", "--home", str(app_home)])
            grant_code, grant_stdout, grant_stderr = self.run_cli(
                [
                    "permission-grants",
                    "grant",
                    "--home",
                    str(app_home),
                    "--caller-plugin-id",
                    "core.chat",
                    "--capability-name",
                    "filesystem.write",
                    "--risk-class",
                    "high",
                ]
            )
            self.assertEqual(grant_code, 0, grant_stdout + grant_stderr)

            revoke_code, revoke_stdout, revoke_stderr = self.run_cli(
                [
                    "permission-grants",
                    "revoke",
                    "--home",
                    str(app_home),
                    "--caller-plugin-id",
                    "core.chat",
                    "--capability-name",
                    "filesystem.write",
                    "--risk-class",
                    "high",
                    "--actor-id",
                    "local-user",
                ]
            )

            self.assertEqual(revoke_code, 0)
            self.assertEqual(revoke_stderr, "")
            self.assertIn("Revoked permission: core.chat", revoke_stdout)
            self.assertIn("capability: filesystem.write", revoke_stdout)
            self.assertIn("risk_class: high", revoke_stdout)
            self.assertIn("status: revoked", revoke_stdout)
            self.assertIn("revoked_by: local-user", revoke_stdout)
            self.assertIn("grant_found: yes", revoke_stdout)
            self.assertIn("already_revoked: no", revoke_stdout)
            grants, event_types = permission_grants_and_event_types(app_home)
            self.assertEqual(len(grants), 1)
            self.assertEqual(grants[0].status.value, "revoked")
            self.assertEqual(
                event_types,
                (
                    "kernel.permission.granted",
                    "kernel.permission.revoked",
                ),
            )

    def test_permission_grants_revoke_is_idempotent_for_missing_tuple(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"
            self.run_cli(["init", "--home", str(app_home)])

            code, stdout, stderr = self.run_cli(
                [
                    "permission-grants",
                    "revoke",
                    "--home",
                    str(app_home),
                    "--caller-plugin-id",
                    "core.chat",
                    "--capability-name",
                    "filesystem.write",
                    "--risk-class",
                    "high",
                ]
            )

            self.assertEqual(code, 0)
            self.assertEqual(stderr, "")
            self.assertIn("Permission already revoked: core.chat", stdout)
            self.assertIn("grant_found: no", stdout)
            self.assertIn("already_revoked: yes", stdout)
            grants, event_types = permission_grants_and_event_types(app_home)
            self.assertEqual(grants, ())
            self.assertEqual(event_types, ())

    def test_permission_grants_grant_reactivates_revoked_tuple(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"
            self.run_cli(["init", "--home", str(app_home)])
            grant_command = [
                "permission-grants",
                "grant",
                "--home",
                str(app_home),
                "--caller-plugin-id",
                "core.chat",
                "--capability-name",
                "filesystem.write",
                "--risk-class",
                "high",
            ]
            self.run_cli(grant_command)
            self.run_cli(
                [
                    "permission-grants",
                    "revoke",
                    "--home",
                    str(app_home),
                    "--caller-plugin-id",
                    "core.chat",
                    "--capability-name",
                    "filesystem.write",
                    "--risk-class",
                    "high",
                ]
            )

            code, stdout, stderr = self.run_cli(grant_command)

            self.assertEqual(code, 0)
            self.assertEqual(stderr, "")
            self.assertIn("Reactivated permission: core.chat", stdout)
            self.assertIn("status: active", stdout)
            self.assertIn("reactivated: yes", stdout)
            grants, event_types = permission_grants_and_event_types(app_home)
            self.assertEqual(len(grants), 1)
            self.assertEqual(grants[0].status.value, "active")
            self.assertEqual(
                event_types,
                (
                    "kernel.permission.granted",
                    "kernel.permission.revoked",
                    "kernel.permission.granted",
                ),
            )

    def test_permission_decisions_inspect_reports_allowed_probe_decision(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"
            plugin_source_root = PROJECT_ROOT / "plugins"
            init_code, init_stdout, init_stderr = self.run_cli(["init", "--home", str(app_home)])
            self.assertEqual(init_code, 0, init_stdout + init_stderr)
            self.assertEqual(init_stderr, "")
            self.install_enable_activate(
                app_home,
                "ai.branespace.system.provider_probe",
                plugin_source_root,
            )
            self.install_enable_activate(
                app_home,
                "ai.branespace.system.caller_probe",
                plugin_source_root,
            )

            code, stdout, stderr = self.run_cli(
                [
                    "permission-decisions",
                    "inspect",
                    "--home",
                    str(app_home),
                    "--caller-plugin-id",
                    "ai.branespace.system.caller_probe",
                    "--capability-name",
                    "system.provider_probe.observe",
                    "--plugin-source-root",
                    str(plugin_source_root),
                ]
            )

            self.assertEqual(code, 0)
            self.assertEqual(stderr, "")
            self.assertIn("Permission decision: allowed", stdout)
            self.assertIn("reason: declared low-risk capability allowed.", stdout)
            self.assertIn("provider_id: ai.branespace.system.provider_probe.default", stdout)
            self.assertIn("risk_class: low", stdout)
            self.assertIn("caller_active: yes", stdout)
            self.assertIn("caller_declares_capability: yes", stdout)

    def test_permission_decisions_inspect_reports_denied_broker_decision(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"
            plugin_source_root = PROJECT_ROOT / "plugins"
            init_code, init_stdout, init_stderr = self.run_cli(["init", "--home", str(app_home)])
            self.assertEqual(init_code, 0, init_stdout + init_stderr)
            self.assertEqual(init_stderr, "")
            self.install_enable_activate(
                app_home,
                "ai.branespace.system.provider_probe",
                plugin_source_root,
            )

            code, stdout, stderr = self.run_cli(
                [
                    "permission-decisions",
                    "inspect",
                    "--home",
                    str(app_home),
                    "--caller-plugin-id",
                    "ai.branespace.system.caller_probe",
                    "--capability-name",
                    "system.provider_probe.observe",
                    "--plugin-source-root",
                    str(plugin_source_root),
                ]
            )

            self.assertEqual(code, 0)
            self.assertEqual(stderr, "")
            self.assertIn("Permission decision: denied", stdout)
            self.assertIn("reason: caller plugin is not registered.", stdout)
            self.assertIn("provider_status: unambiguous", stdout)
            self.assertIn("caller_active: no", stdout)

    def test_permission_decisions_inspect_reports_unavailable_missing_database(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")
            plugin_source_root = PROJECT_ROOT / "plugins"

            code, stdout, stderr = self.run_cli(
                [
                    "permission-decisions",
                    "inspect",
                    "--home",
                    str(app_home),
                    "--caller-plugin-id",
                    "ai.branespace.system.caller_probe",
                    "--capability-name",
                    "system.provider_probe.observe",
                    "--plugin-source-root",
                    str(plugin_source_root),
                ]
            )

            self.assertEqual(code, 0)
            self.assertEqual(stderr, "")
            self.assertIn("Permission decision: unavailable", stdout)
            self.assertIn("reason: database unavailable (database missing)", stdout)
            self.assertFalse(database_path(app_home).exists())

    def test_permission_decisions_inspect_reports_unavailable_runtime_failure(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = root / ".branespace"
            plugin_source_root = root / "plugins"
            write_manifest(
                plugin_source_root / "broken_runtime" / "plugin.json",
                plugin_id="ai.branespace.fixture.broken_runtime",
                provides=("system.provider_probe.observe",),
                entrypoints={"python": "missing_runtime:register"},
            )
            init_code, init_stdout, init_stderr = self.run_cli(["init", "--home", str(app_home)])
            self.assertEqual(init_code, 0, init_stdout + init_stderr)
            self.assertEqual(init_stderr, "")
            self.install_enable_activate(
                app_home,
                "ai.branespace.fixture.broken_runtime",
                plugin_source_root,
            )

            code, stdout, stderr = self.run_cli(
                [
                    "permission-decisions",
                    "inspect",
                    "--home",
                    str(app_home),
                    "--caller-plugin-id",
                    "ai.branespace.system.caller_probe",
                    "--capability-name",
                    "system.provider_probe.observe",
                    "--plugin-source-root",
                    str(plugin_source_root),
                ]
            )

            self.assertEqual(code, 0)
            self.assertEqual(stderr, "")
            self.assertIn("Permission decision: unavailable", stdout)
            self.assertIn(
                "reason: runtime loading unavailable "
                "(failed_import_count=1, failed_entrypoint_count=0, "
                "failed_provider_validation_count=0)",
                stdout,
            )
            self.assertIn("runtime_failed_import_count: 1", stdout)

    def test_permission_decisions_inspect_rejects_invalid_input(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"

            code, stdout, stderr = self.run_cli(
                [
                    "permission-decisions",
                    "inspect",
                    "--home",
                    str(app_home),
                    "--caller-plugin-id",
                    " padded ",
                    "--capability-name",
                    "system.provider_probe.observe",
                ]
            )

            self.assertEqual(code, 1)
            self.assertEqual(stdout, "")
            self.assertIn("caller_plugin_id must not be empty or padded.", stderr)
            self.assertFalse(app_home.exists())

    def test_permission_prompts_inspect_system_gate_reports_promptable_before_grant(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"
            plugin_source_root = PROJECT_ROOT / "plugins"
            init_code, init_stdout, init_stderr = self.run_cli(["init", "--home", str(app_home)])
            self.assertEqual(init_code, 0, init_stdout + init_stderr)
            self.assertEqual(init_stderr, "")
            self.install_enable_activate(
                app_home,
                "ai.branespace.system.permission_gate_probe",
                plugin_source_root,
            )
            self.install_enable_activate(
                app_home,
                "ai.branespace.system.permission_gate_probe_caller",
                plugin_source_root,
            )

            code, stdout, stderr = self.run_cli(
                [
                    "permission-prompts",
                    "inspect-system-gate",
                    "--home",
                    str(app_home),
                    "--plugin-source-root",
                    str(plugin_source_root),
                ]
            )

            self.assertEqual(code, 0)
            self.assertEqual(stderr, "")
            self.assertIn("Permission promptability: promptable", stdout)
            self.assertIn(
                "reason: permission grant required for selected high-risk provider",
                stdout,
            )
            self.assertIn(
                "caller_plugin_id: ai.branespace.system.permission_gate_probe_caller",
                stdout,
            )
            self.assertIn("capability: system.permission_gate_probe.observe", stdout)
            self.assertIn(
                "selected_provider_id: ai.branespace.system.permission_gate_probe.default",
                stdout,
            )
            self.assertIn("selected_risk_class: high", stdout)
            self.assertIn("effective_grant_state: absent", stdout)
            self.assertIn("missing_subject_facts: none", stdout)
            self.assertNotIn(str(plugin_source_root), stdout)

    def test_permission_prompts_inspect_system_gate_reports_not_promptable_after_grant(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"
            plugin_source_root = PROJECT_ROOT / "plugins"
            self.run_cli(["init", "--home", str(app_home)])
            self.install_enable_activate(
                app_home,
                "ai.branespace.system.permission_gate_probe",
                plugin_source_root,
            )
            self.install_enable_activate(
                app_home,
                "ai.branespace.system.permission_gate_probe_caller",
                plugin_source_root,
            )
            self.run_cli(
                [
                    "permission-grants",
                    "grant",
                    "--home",
                    str(app_home),
                    "--caller-plugin-id",
                    "ai.branespace.system.permission_gate_probe_caller",
                    "--capability-name",
                    "system.permission_gate_probe.observe",
                    "--risk-class",
                    "high",
                ]
            )

            code, stdout, stderr = self.run_cli(
                [
                    "permission-prompts",
                    "inspect-system-gate",
                    "--home",
                    str(app_home),
                    "--plugin-source-root",
                    str(plugin_source_root),
                ]
            )

            self.assertEqual(code, 0)
            self.assertEqual(stderr, "")
            self.assertIn("Permission promptability: not_promptable", stdout)
            self.assertIn("reason: permission already admitted", stdout)
            self.assertIn("effective_grant_state: active", stdout)
            self.assertIn("preflight_state: ready", stdout)

    def test_permission_prompts_recover_system_gate_recovers_before_grant(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"
            plugin_source_root = PROJECT_ROOT / "plugins"
            self.run_cli(["init", "--home", str(app_home)])
            self.install_enable_activate_permission_gate_plugins(app_home, plugin_source_root)
            before_recovery_grants, before_recovery_event_types = permission_grants_and_event_types(
                app_home
            )
            self.assertEqual(before_recovery_grants, ())

            code, stdout, stderr = self.run_cli(
                [
                    "permission-prompts",
                    "recover-system-gate",
                    "--home",
                    str(app_home),
                    "--plugin-source-root",
                    str(plugin_source_root),
                    "--actor-id",
                    "local-user",
                ]
            )

            self.assertEqual(code, 0)
            self.assertEqual(stderr, "")
            self.assertIn("Permission recovery: recovered", stdout)
            self.assertIn(
                "reason: fixed system permission gate promptability recovered",
                stdout,
            )
            self.assertIn("promptability: promptable", stdout)
            self.assertIn(
                "promptability_reason: permission grant required for selected high-risk provider",
                stdout,
            )
            self.assertIn("effective_grant_state_before: absent", stdout)
            self.assertIn(
                "caller_plugin_id: ai.branespace.system.permission_gate_probe_caller",
                stdout,
            )
            self.assertIn("capability: system.permission_gate_probe.observe", stdout)
            self.assertIn("selected_risk_class: high", stdout)
            self.assertIn("grant_status: active", stdout)
            self.assertIn("granted_by: local-user", stdout)
            self.assertIn("already_granted: no", stdout)
            self.assertIn("reactivated: no", stdout)
            self.assertNotIn(str(plugin_source_root), stdout)
            self.assertNotIn(str(app_home), stdout)
            grants, event_types = permission_grants_and_event_types(app_home)
            self.assertEqual(len(grants), 1)
            self.assertEqual(grants[0].caller_plugin_id, PERMISSION_GATE_CALLER_PLUGIN_ID)
            self.assertEqual(grants[0].capability_name, PERMISSION_GATE_CAPABILITY_NAME)
            self.assertEqual(grants[0].risk_class, RiskClass.HIGH)
            self.assertEqual(grants[0].status.value, "active")
            self.assertEqual(grants[0].granted_by, "local-user")
            self.assertEqual(
                event_types[len(before_recovery_event_types) :],
                ("kernel.permission.granted",),
            )

    def test_permission_prompts_recover_system_gate_refuses_after_grant(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"
            plugin_source_root = PROJECT_ROOT / "plugins"
            self.run_cli(["init", "--home", str(app_home)])
            self.install_enable_activate_permission_gate_plugins(app_home, plugin_source_root)
            self.run_cli(
                [
                    "permission-grants",
                    "grant",
                    "--home",
                    str(app_home),
                    "--caller-plugin-id",
                    PERMISSION_GATE_CALLER_PLUGIN_ID,
                    "--capability-name",
                    PERMISSION_GATE_CAPABILITY_NAME,
                    "--risk-class",
                    "high",
                ]
            )
            before_recovery_grants, before_recovery_event_types = permission_grants_and_event_types(
                app_home
            )
            self.assertEqual(len(before_recovery_grants), 1)
            self.assertEqual(before_recovery_grants[0].status.value, "active")
            self.assertEqual(before_recovery_grants[0].risk_class, RiskClass.HIGH)

            code, stdout, stderr = self.run_cli(
                [
                    "permission-prompts",
                    "recover-system-gate",
                    "--home",
                    str(app_home),
                    "--plugin-source-root",
                    str(plugin_source_root),
                ]
            )

            self.assertEqual(code, 1)
            self.assertEqual(stderr, "")
            self.assertIn("Permission recovery: not_recovered", stdout)
            self.assertIn("promptability: not_promptable", stdout)
            self.assertIn("promptability_reason: permission already admitted", stdout)
            self.assertIn("effective_grant_state_before: active", stdout)
            self.assertIn("grant_status: none", stdout)
            self.assertNotIn(str(plugin_source_root), stdout)
            self.assertNotIn(str(app_home), stdout)
            grants, event_types = permission_grants_and_event_types(app_home)
            self.assertEqual(len(grants), 1)
            self.assertEqual(grants[0].caller_plugin_id, PERMISSION_GATE_CALLER_PLUGIN_ID)
            self.assertEqual(grants[0].capability_name, PERMISSION_GATE_CAPABILITY_NAME)
            self.assertEqual(grants[0].risk_class, RiskClass.HIGH)
            self.assertEqual(grants[0].status.value, "active")
            self.assertEqual(event_types, before_recovery_event_types)

    def test_permission_prompts_recover_system_gate_reactivates_revoked_grant(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"
            plugin_source_root = PROJECT_ROOT / "plugins"
            self.run_cli(["init", "--home", str(app_home)])
            self.install_enable_activate_permission_gate_plugins(app_home, plugin_source_root)
            grant_command = [
                "permission-grants",
                "grant",
                "--home",
                str(app_home),
                "--caller-plugin-id",
                PERMISSION_GATE_CALLER_PLUGIN_ID,
                "--capability-name",
                PERMISSION_GATE_CAPABILITY_NAME,
                "--risk-class",
                "high",
            ]
            self.run_cli(grant_command)
            self.run_cli(
                [
                    "permission-grants",
                    "revoke",
                    "--home",
                    str(app_home),
                    "--caller-plugin-id",
                    PERMISSION_GATE_CALLER_PLUGIN_ID,
                    "--capability-name",
                    PERMISSION_GATE_CAPABILITY_NAME,
                    "--risk-class",
                    "high",
                ]
            )
            before_recovery_grants, before_recovery_event_types = permission_grants_and_event_types(
                app_home
            )

            code, stdout, stderr = self.run_cli(
                [
                    "permission-prompts",
                    "recover-system-gate",
                    "--home",
                    str(app_home),
                    "--plugin-source-root",
                    str(plugin_source_root),
                ]
            )

            self.assertEqual(code, 0)
            self.assertEqual(stderr, "")
            self.assertIn("Permission recovery: recovered", stdout)
            self.assertIn("effective_grant_state_before: revoked", stdout)
            self.assertIn("grant_status: active", stdout)
            self.assertIn("reactivated: yes", stdout)
            self.assertNotIn(str(plugin_source_root), stdout)
            self.assertNotIn(str(app_home), stdout)
            grants, event_types = permission_grants_and_event_types(app_home)
            self.assertEqual(len(before_recovery_grants), 1)
            self.assertEqual(before_recovery_grants[0].status.value, "revoked")
            self.assertEqual(len(grants), 1)
            self.assertEqual(grants[0].caller_plugin_id, PERMISSION_GATE_CALLER_PLUGIN_ID)
            self.assertEqual(grants[0].capability_name, PERMISSION_GATE_CAPABILITY_NAME)
            self.assertEqual(grants[0].risk_class, RiskClass.HIGH)
            self.assertEqual(grants[0].status.value, "active")
            self.assertIsNone(grants[0].revoked_by)
            self.assertIsNone(grants[0].revoked_at)
            self.assertEqual(
                event_types[len(before_recovery_event_types) :],
                ("kernel.permission.granted",),
            )

    def test_permission_prompts_recover_system_gate_rejects_generic_controls(
        self,
    ) -> None:
        forbidden_args = (
            ("--caller-plugin-id", "ai.branespace.system.permission_gate_probe_caller"),
            ("--capability-name", "system.permission_gate_probe.observe"),
            ("--provider-id", "provider"),
            ("--payload-json", "{}"),
            ("--risk-class", "high"),
            ("--source-surface", "local_http"),
            ("--prompt-id", "prompt-1"),
            ("--request-id", "request-1"),
            ("--idempotency-key", "idem-1"),
            ("--source-root", str(PROJECT_ROOT / "plugins")),
        )

        for flag, value in forbidden_args:
            with self.subTest(flag=flag):
                code, stdout, stderr = self.run_cli(
                    ["permission-prompts", "recover-system-gate", flag, value]
                )

                self.assertEqual(code, 2)
                self.assertEqual(stdout, "")
                self.assertIn("unrecognized arguments", stderr)
                self.assertIn(flag, stderr)

    def test_capability_admissions_inspect_reports_admitted_probe_request(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"
            plugin_source_root = PROJECT_ROOT / "plugins"
            init_code, init_stdout, init_stderr = self.run_cli(["init", "--home", str(app_home)])
            self.assertEqual(init_code, 0, init_stdout + init_stderr)
            self.assertEqual(init_stderr, "")
            self.install_enable_activate(
                app_home,
                "ai.branespace.system.provider_probe",
                plugin_source_root,
            )
            self.install_enable_activate(
                app_home,
                "ai.branespace.system.caller_probe",
                plugin_source_root,
            )

            code, stdout, stderr = self.run_cli(
                [
                    "capability-admissions",
                    "inspect",
                    "--home",
                    str(app_home),
                    "--caller-plugin-id",
                    "ai.branespace.system.caller_probe",
                    "--capability-name",
                    "system.provider_probe.observe",
                    "--plugin-source-root",
                    str(plugin_source_root),
                ]
            )

            self.assertEqual(code, 0)
            self.assertEqual(stderr, "")
            self.assertIn("Capability admission: admitted", stdout)
            self.assertIn("reason: declared low-risk capability allowed.", stdout)
            self.assertIn("route_state: selected", stdout)
            self.assertIn("permission_allowed: yes", stdout)
            self.assertIn(
                "selected_provider_id: ai.branespace.system.provider_probe.default",
                stdout,
            )
            self.assertIn("provider_omitted_count: 0", stdout)

    def test_capability_admissions_inspect_reports_missing_database_unavailable(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")
            plugin_source_root = PROJECT_ROOT / "plugins"

            code, stdout, stderr = self.run_cli(
                [
                    "capability-admissions",
                    "inspect",
                    "--home",
                    str(app_home),
                    "--caller-plugin-id",
                    "ai.branespace.system.caller_probe",
                    "--capability-name",
                    "system.provider_probe.observe",
                    "--plugin-source-root",
                    str(plugin_source_root),
                ]
            )

            self.assertEqual(code, 0)
            self.assertEqual(stderr, "")
            self.assertIn("Capability admission: unavailable", stdout)
            self.assertIn("reason: database unavailable (database missing)", stdout)
            self.assertFalse(database_path(app_home).exists())

    def test_capability_admissions_inspect_rejects_invalid_input(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"

            code, stdout, stderr = self.run_cli(
                [
                    "capability-admissions",
                    "inspect",
                    "--home",
                    str(app_home),
                    "--caller-plugin-id",
                    " padded ",
                    "--capability-name",
                    "system.provider_probe.observe",
                ]
            )

            self.assertEqual(code, 1)
            self.assertEqual(stdout, "")
            self.assertIn("caller_plugin_id must not be empty or padded.", stderr)
            self.assertFalse(app_home.exists())

    def test_capability_invocations_preflight_reports_ready_probe_request(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"
            plugin_source_root = PROJECT_ROOT / "plugins"
            init_code, init_stdout, init_stderr = self.run_cli(["init", "--home", str(app_home)])
            self.assertEqual(init_code, 0, init_stdout + init_stderr)
            self.assertEqual(init_stderr, "")
            self.install_enable_activate(
                app_home,
                "ai.branespace.system.provider_probe",
                plugin_source_root,
            )
            self.install_enable_activate(
                app_home,
                "ai.branespace.system.caller_probe",
                plugin_source_root,
            )

            code, stdout, stderr = self.run_cli(
                [
                    "capability-invocations",
                    "preflight",
                    "--home",
                    str(app_home),
                    "--caller-plugin-id",
                    "ai.branespace.system.caller_probe",
                    "--capability-name",
                    "system.provider_probe.observe",
                    "--plugin-source-root",
                    str(plugin_source_root),
                ]
            )

            self.assertEqual(code, 0)
            self.assertEqual(stderr, "")
            self.assertIn("Capability invocation preflight: ready", stdout)
            self.assertIn("reason: declared low-risk capability allowed.", stdout)
            self.assertIn(
                "command_name: kernel.capability_invocations.invoke",
                stdout,
            )
            self.assertIn("command_origin: local.cli", stdout)
            self.assertIn("command_allowed: yes", stdout)
            self.assertIn("admission_state: admitted", stdout)
            self.assertIn("route_state: selected", stdout)
            self.assertIn("permission_allowed: yes", stdout)
            self.assertIn(
                "selected_provider_id: ai.branespace.system.provider_probe.default",
                stdout,
            )
            self.assertIn("handler_ready: yes", stdout)
            self.assertIn("selected_provider_handler_registered: yes", stdout)
            self.assertIn("provider_handler_count: 1", stdout)
            self.assertIn("    handler_registered: yes", stdout)

    def test_capability_invocations_preflight_reports_handler_missing(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = root / ".branespace"
            plugin_source_root = root / "plugins"
            provider_plugin_id, caller_plugin_id, capability_name, provider_id = (
                write_cli_low_risk_handlerless_fixture(plugin_source_root)
            )
            init_code, init_stdout, init_stderr = self.run_cli(["init", "--home", str(app_home)])
            self.assertEqual(init_code, 0, init_stdout + init_stderr)
            self.assertEqual(init_stderr, "")
            self.install_enable_activate(app_home, provider_plugin_id, plugin_source_root)
            self.install_enable_activate(app_home, caller_plugin_id, plugin_source_root)

            code, stdout, stderr = self.run_cli(
                [
                    "capability-invocations",
                    "preflight",
                    "--home",
                    str(app_home),
                    "--caller-plugin-id",
                    caller_plugin_id,
                    "--capability-name",
                    capability_name,
                    "--plugin-source-root",
                    str(plugin_source_root),
                ]
            )

            self.assertEqual(code, 0)
            self.assertEqual(stderr, "")
            self.assertIn("Capability invocation preflight: handler_missing", stdout)
            self.assertIn("reason: selected provider has no registered handler.", stdout)
            self.assertIn(f"selected_provider_id: {provider_id}", stdout)
            self.assertIn("permission_allowed: yes", stdout)
            self.assertIn("handler_ready: no", stdout)
            self.assertIn("selected_provider_handler_registered: no", stdout)
            self.assertIn("provider_handler_count: 0", stdout)
            self.assertIn("    handler_registered: no", stdout)

    def test_capability_invocations_preflight_reports_missing_database_unavailable(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")
            plugin_source_root = PROJECT_ROOT / "plugins"

            code, stdout, stderr = self.run_cli(
                [
                    "capability-invocations",
                    "preflight",
                    "--home",
                    str(app_home),
                    "--caller-plugin-id",
                    "ai.branespace.system.caller_probe",
                    "--capability-name",
                    "system.provider_probe.observe",
                    "--plugin-source-root",
                    str(plugin_source_root),
                ]
            )

            self.assertEqual(code, 0)
            self.assertEqual(stderr, "")
            self.assertIn("Capability invocation preflight: unavailable", stdout)
            self.assertIn("reason: database unavailable (database missing)", stdout)
            self.assertIn("command_allowed: yes", stdout)
            self.assertIn("admission_state: unavailable", stdout)
            self.assertIn("handler_ready: unknown", stdout)
            self.assertIn("selected_provider_handler_registered: unknown", stdout)
            self.assertIn("provider_handler_count: 0", stdout)
            self.assertFalse(database_path(app_home).exists())

    def test_capability_invocations_preflight_rejects_invalid_input(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"

            code, stdout, stderr = self.run_cli(
                [
                    "capability-invocations",
                    "preflight",
                    "--home",
                    str(app_home),
                    "--caller-plugin-id",
                    " padded ",
                    "--capability-name",
                    "system.provider_probe.observe",
                ]
            )

            self.assertEqual(code, 1)
            self.assertEqual(stdout, "")
            self.assertIn("caller_plugin_id must not be empty or padded.", stderr)
            self.assertFalse(app_home.exists())

    def test_capability_invocations_preflight_does_not_accept_command_origin(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"

            code, stdout, stderr = self.run_cli(
                [
                    "capability-invocations",
                    "preflight",
                    "--home",
                    str(app_home),
                    "--caller-plugin-id",
                    "ai.branespace.system.caller_probe",
                    "--capability-name",
                    "system.provider_probe.observe",
                    "--command-origin",
                    "local.http",
                ]
            )

            self.assertEqual(code, 2)
            self.assertEqual(stdout, "")
            self.assertIn("unrecognized arguments: --command-origin local.http", stderr)
            self.assertFalse(app_home.exists())

    def test_capability_invocations_help_describes_preflight_and_local_invoke(
        self,
    ) -> None:
        code, stdout, stderr = self.run_cli(["capability-invocations", "--help"])

        self.assertEqual(code, 0)
        self.assertEqual(stderr, "")
        self.assertIn(
            "Inspect capability invocation preflight and run trusted local invocations.",
            stdout,
        )
        self.assertIn("preflight", stdout)
        self.assertIn("invoke", stdout)

    def test_model_inference_help_describes_local_invoke(self) -> None:
        code, stdout, stderr = self.run_cli(["model-inference", "--help"])

        self.assertEqual(code, 0)
        self.assertEqual(stderr, "")
        self.assertIn("Invoke models through trusted local model inference commands.", stdout)
        self.assertIn("invoke", stdout)

    def test_model_inference_authority_help_describes_grant_and_revoke(self) -> None:
        code, stdout, stderr = self.run_cli(["model-inference", "authority", "--help"])

        self.assertEqual(code, 0)
        self.assertEqual(stderr, "")
        self.assertIn("grant", stdout)
        self.assertIn("revoke", stdout)

    def test_conversations_help_describes_trusted_local_graph_inspect_and_create(self) -> None:
        code, stdout, stderr = self.run_cli(["conversations", "--help"])

        self.assertEqual(code, 0)
        self.assertEqual(stderr, "")
        self.assertIn("Inspect and create trusted local conversation graph entries.", stdout)
        self.assertIn("list", stdout)
        self.assertIn("inspect", stdout)
        self.assertIn("create-text-message", stdout)
        self.assertIn("append-capability-result-message", stdout)
        self.assertIn("model-turn", stdout)

    def test_conversations_main_help_describes_ensure_inspect_and_window(self) -> None:
        code, stdout, stderr = self.run_cli(["conversations", "main", "--help"])

        self.assertEqual(code, 0)
        self.assertEqual(stderr, "")
        self.assertIn("ensure", stdout)
        self.assertIn("inspect", stdout)
        self.assertIn("window", stdout)

    def test_conversations_context_help_describes_preview(self) -> None:
        code, stdout, stderr = self.run_cli(["conversations", "context", "--help"])

        self.assertEqual(code, 0)
        self.assertEqual(stderr, "")
        self.assertIn("preview", stdout)

    def test_conversations_context_preview_returns_metadata_without_text_by_default(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"
            self.run_cli(["init", "--home", str(app_home)])
            create_code, create_stdout, create_stderr = self.run_cli(
                [
                    "conversations",
                    "create-text-message",
                    "--home",
                    str(app_home),
                    "--plugin-source-root",
                    str(PROJECT_ROOT / "plugins"),
                    "--text",
                    "m0",
                ]
            )
            self.assertEqual(create_code, 0, create_stdout + create_stderr)
            created = loads(create_stdout)
            for text in ("m1", "m2", "m3"):
                append_code, append_stdout, append_stderr = self.run_cli(
                    [
                        "conversations",
                        "append-text-message",
                        created["conversation_id"],
                        "--home",
                        str(app_home),
                        "--plugin-source-root",
                        str(PROJECT_ROOT / "plugins"),
                        "--text",
                        text,
                    ]
                )
                self.assertEqual(append_code, 0, append_stdout + append_stderr)

            code, stdout, stderr = self.run_cli(
                [
                    "conversations",
                    "context",
                    "preview",
                    created["conversation_id"],
                    "--home",
                    str(app_home),
                    "--message-limit",
                    "4",
                    "--text-character-budget",
                    "4",
                ]
            )

        self.assertEqual(code, 0, stdout + stderr)
        self.assertEqual(stderr, "")
        payload = loads(stdout)
        self.assertEqual(payload["command_name"], "kernel.conversations.context.preview")
        self.assertEqual(payload["conversation_id"], created["conversation_id"])
        self.assertEqual(payload["included_count"], 2)
        self.assertEqual(payload["omitted_count"], 2)
        self.assertEqual(
            [message["included"] for message in payload["messages"]],
            [False, False, True, True],
        )
        text_blocks = [
            text
            for message in payload["messages"]
            for content in message["content_objects"]
            for text in content["text_blocks"]
        ]
        self.assertEqual(text_blocks, [])

    def test_conversations_context_preview_reveals_selected_text_only_when_requested(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"
            self.run_cli(["init", "--home", str(app_home)])
            create_code, create_stdout, create_stderr = self.run_cli(
                [
                    "conversations",
                    "create-text-message",
                    "--home",
                    str(app_home),
                    "--plugin-source-root",
                    str(PROJECT_ROOT / "plugins"),
                    "--text",
                    "m0",
                ]
            )
            self.assertEqual(create_code, 0, create_stdout + create_stderr)
            created = loads(create_stdout)
            for text in ("m1", "m2", "m3"):
                append_code, append_stdout, append_stderr = self.run_cli(
                    [
                        "conversations",
                        "append-text-message",
                        created["conversation_id"],
                        "--home",
                        str(app_home),
                        "--plugin-source-root",
                        str(PROJECT_ROOT / "plugins"),
                        "--text",
                        text,
                    ]
                )
                self.assertEqual(append_code, 0, append_stdout + append_stderr)

            code, stdout, stderr = self.run_cli(
                [
                    "conversations",
                    "context",
                    "preview",
                    created["conversation_id"],
                    "--home",
                    str(app_home),
                    "--message-limit",
                    "4",
                    "--text-character-budget",
                    "4",
                    "--reveal-selected-text",
                ]
            )

        self.assertEqual(code, 0, stdout + stderr)
        self.assertEqual(stderr, "")
        payload = loads(stdout)
        self.assertEqual(
            [
                content["text_blocks"]
                for message in payload["messages"]
                for content in message["content_objects"]
            ],
            [[], [], ["m2"], ["m3"]],
        )

    def test_conversations_context_preview_rejects_invalid_budget_without_home_creation(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"

            code, stdout, stderr = self.run_cli(
                [
                    "conversations",
                    "context",
                    "preview",
                    "missing",
                    "--home",
                    str(app_home),
                    "--text-character-budget",
                    "0",
                ]
            )

        self.assertNotEqual(code, 0)
        self.assertEqual(stdout, "")
        self.assertFalse(app_home.exists())
        self.assertIn("text-character-budget must be greater than zero.", stderr)
        self.assertNotIn(str(app_home), stderr)

    def test_conversations_main_ensure_creates_and_reuses_main(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"
            self.run_cli(["init", "--home", str(app_home)])

            created_code, created_stdout, created_stderr = self.run_cli(
                [
                    "conversations",
                    "main",
                    "ensure",
                    "--home",
                    str(app_home),
                    "--plugin-source-root",
                    str(PROJECT_ROOT / "plugins"),
                ]
            )
            reused_code, reused_stdout, reused_stderr = self.run_cli(
                [
                    "conversations",
                    "main",
                    "ensure",
                    "--home",
                    str(app_home),
                    "--plugin-source-root",
                    str(PROJECT_ROOT / "plugins"),
                ]
            )

        self.assertEqual(created_code, 0, created_stdout + created_stderr)
        self.assertEqual(reused_code, 0, reused_stdout + reused_stderr)
        created_payload = loads(created_stdout)
        reused_payload = loads(reused_stdout)
        self.assertEqual(created_payload["state"], "created")
        self.assertEqual(reused_payload["state"], "found")
        self.assertEqual(created_payload["conversation_id"], reused_payload["conversation_id"])
        self.assertEqual(
            created_payload["relation_type"],
            "core.conversations.local_main_conversation",
        )

    def test_conversations_main_window_latest_and_older_before(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"
            self.run_cli(["init", "--home", str(app_home)])
            ensured_code, ensured_stdout, ensured_stderr = self.run_cli(
                [
                    "conversations",
                    "main",
                    "ensure",
                    "--home",
                    str(app_home),
                    "--plugin-source-root",
                    str(PROJECT_ROOT / "plugins"),
                ]
            )
            self.assertEqual(ensured_code, 0, ensured_stdout + ensured_stderr)
            conversation_id = loads(ensured_stdout)["conversation_id"]
            for index in range(4):
                append_code, append_stdout, append_stderr = self.run_cli(
                    [
                        "conversations",
                        "append-text-message",
                        conversation_id,
                        "--home",
                        str(app_home),
                        "--plugin-source-root",
                        str(PROJECT_ROOT / "plugins"),
                        "--text",
                        f"message {index}",
                    ]
                )
                self.assertEqual(append_code, 0, append_stdout + append_stderr)

            latest_code, latest_stdout, latest_stderr = self.run_cli(
                [
                    "conversations",
                    "main",
                    "window",
                    "--mode",
                    "latest",
                    "--limit",
                    "2",
                    "--include-content",
                    "--home",
                    str(app_home),
                ]
            )
            latest_payload = loads(latest_stdout)
            older_code, older_stdout, older_stderr = self.run_cli(
                [
                    "conversations",
                    "main",
                    "window",
                    "--mode",
                    "older-before",
                    "--before-cursor",
                    str(latest_payload["oldest_cursor"]),
                    "--limit",
                    "2",
                    "--include-content",
                    "--home",
                    str(app_home),
                ]
            )

        self.assertEqual(latest_code, 0, latest_stdout + latest_stderr)
        self.assertEqual(older_code, 0, older_stdout + older_stderr)
        older_payload = loads(older_stdout)
        self.assertEqual(latest_payload["mode"], "latest")
        self.assertIsNone(latest_payload["before_cursor"])
        self.assertEqual(older_payload["mode"], "older_before")
        self.assertEqual(older_payload["before_cursor"], latest_payload["oldest_cursor"])
        self.assertLess(older_payload["newest_cursor"], latest_payload["oldest_cursor"])
        self.assertEqual(latest_payload["returned_count"], 2)
        self.assertEqual(older_payload["returned_count"], 2)
        self.assertEqual(
            [
                content["text_blocks"][0]
                for message in latest_payload["messages"]
                for content in message["content_objects"]
            ],
            ["message 2", "message 3"],
        )
        self.assertEqual(
            [
                content["text_blocks"][0]
                for message in older_payload["messages"]
                for content in message["content_objects"]
            ],
            ["message 0", "message 1"],
        )
        self.assertTrue(latest_payload["has_older"])
        self.assertFalse(older_payload["has_older"])

    def test_conversations_main_window_rejects_invalid_older_before_cursor_without_home_creation(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"

            code, stdout, stderr = self.run_cli(
                [
                    "conversations",
                    "main",
                    "window",
                    "--mode",
                    "older-before",
                    "--before-cursor",
                    "0",
                    "--home",
                    str(app_home),
                ]
            )

        self.assertNotEqual(code, 0)
        self.assertEqual(stdout, "")
        self.assertFalse(app_home.exists())
        self.assertNotIn(str(app_home), stderr)

    def test_conversations_main_window_rejects_invalid_mode_without_echoing_value_or_home(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"
            bad_mode = f"{app_home}/older-before"

            code, stdout, stderr = self.run_cli(
                [
                    "conversations",
                    "main",
                    "window",
                    "--mode",
                    bad_mode,
                    "--home",
                    str(app_home),
                ]
            )

        self.assertNotEqual(code, 0)
        self.assertEqual(stdout, "")
        self.assertFalse(app_home.exists())
        self.assertNotIn(str(app_home), stderr)
        self.assertNotIn(bad_mode, stderr)

    def test_conversations_main_window_rejects_large_limit_without_home_creation(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"

            with patch(
                "branespace.app.cli.main.read_local_main_conversation_latest_window",
                side_effect=ValueError("limit must not exceed 100."),
            ) as read_latest_window:
                code, stdout, stderr = self.run_cli(
                    [
                        "conversations",
                        "main",
                        "window",
                        "--limit",
                        "101",
                        "--home",
                        str(app_home),
                    ]
                )

        self.assertNotEqual(code, 0)
        self.assertEqual(stdout, "")
        self.assertFalse(app_home.exists())
        self.assertNotIn(str(app_home), stderr)
        self.assertIn("limit must not exceed 100.", stderr)
        read_latest_window.assert_not_called()

    def test_conversations_create_text_message_reports_graph_ids_without_echoing_text(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"
            init_code, init_stdout, init_stderr = self.run_cli(["init", "--home", str(app_home)])
            self.assertEqual(init_code, 0, init_stdout + init_stderr)
            self.assertEqual(init_stderr, "")

            code, stdout, stderr = self.run_cli(
                [
                    "conversations",
                    "create-text-message",
                    "--home",
                    str(app_home),
                    "--plugin-source-root",
                    str(PROJECT_ROOT / "plugins"),
                    "--text",
                    "hello cli graph",
                    "--actor-id",
                    "local-user",
                ]
            )

            self.assertEqual(code, 0, stdout + stderr)
            self.assertEqual(stderr, "")
            payload = loads(stdout)
            self.assertEqual(
                set(payload),
                {
                    "app_home",
                    "command_name",
                    "command_origin",
                    "content_schema_id",
                    "conversation_id",
                    "message_id",
                    "content_object_id",
                    "content_size_bytes",
                    "conversation_message_relation_id",
                    "message_content_relation_id",
                },
            )
            self.assertEqual(payload["app_home"], str(resolve_home(app_home)))
            self.assertEqual(payload["command_name"], "kernel.conversations.create_text_message")
            self.assertEqual(payload["command_origin"], "local.cli")
            self.assertEqual(payload["content_schema_id"], "core.message.content.v1")
            self.assertRegex(payload["conversation_id"], r"^[0-9a-f-]{36}$")
            self.assertRegex(payload["message_id"], r"^[0-9a-f-]{36}$")
            self.assertRegex(payload["content_object_id"], r"^[0-9a-f]{64}$")
            self.assertGreater(payload["content_size_bytes"], 0)
            self.assertRegex(
                payload["conversation_message_relation_id"],
                r"^[0-9a-f-]{36}$",
            )
            self.assertRegex(payload["message_content_relation_id"], r"^[0-9a-f-]{36}$")
            self.assertNotIn("hello cli graph", stdout)

    def test_conversations_create_text_message_reads_stdin_when_text_is_omitted(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"
            init_code, init_stdout, init_stderr = self.run_cli(["init", "--home", str(app_home)])
            self.assertEqual(init_code, 0, init_stdout + init_stderr)
            self.assertEqual(init_stderr, "")

            with patch("sys.stdin", io.StringIO("hello stdin graph")):
                code, stdout, stderr = self.run_cli(
                    [
                        "conversations",
                        "create-text-message",
                        "--home",
                        str(app_home),
                        "--plugin-source-root",
                        str(PROJECT_ROOT / "plugins"),
                    ]
                )

            self.assertEqual(code, 0, stdout + stderr)
            self.assertEqual(stderr, "")
            self.assertEqual(
                loads(stdout)["command_name"], "kernel.conversations.create_text_message"
            )
            self.assertNotIn("hello stdin graph", stdout)

    def test_conversations_append_text_message_appends_to_existing_conversation(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"
            init_code, init_stdout, init_stderr = self.run_cli(["init", "--home", str(app_home)])
            self.assertEqual(init_code, 0, init_stdout + init_stderr)
            self.assertEqual(init_stderr, "")
            create_code, create_stdout, create_stderr = self.run_cli(
                [
                    "conversations",
                    "create-text-message",
                    "--home",
                    str(app_home),
                    "--plugin-source-root",
                    str(PROJECT_ROOT / "plugins"),
                    "--text",
                    "first cli message",
                ]
            )
            self.assertEqual(create_code, 0, create_stdout + create_stderr)
            created = loads(create_stdout)

            code, stdout, stderr = self.run_cli(
                [
                    "conversations",
                    "append-text-message",
                    created["conversation_id"],
                    "--home",
                    str(app_home),
                    "--plugin-source-root",
                    str(PROJECT_ROOT / "plugins"),
                    "--text",
                    "second cli message",
                ]
            )

            self.assertEqual(code, 0, stdout + stderr)
            self.assertEqual(stderr, "")
            payload = loads(stdout)
            self.assertEqual(payload["command_name"], "kernel.conversations.append_text_message")
            self.assertEqual(payload["conversation_id"], created["conversation_id"])
            self.assertNotEqual(payload["message_id"], created["message_id"])
            self.assertNotIn("second cli message", stdout)

    def test_conversations_append_capability_result_message_reports_metadata_without_text(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"
            init_code, init_stdout, init_stderr = self.run_cli(["init", "--home", str(app_home)])
            self.assertEqual(init_code, 0, init_stdout + init_stderr)
            create_code, create_stdout, create_stderr = self.run_cli(
                [
                    "conversations",
                    "create-text-message",
                    "--home",
                    str(app_home),
                    "--plugin-source-root",
                    str(PROJECT_ROOT / "plugins"),
                    "--text",
                    "first cli message",
                ]
            )
            self.assertEqual(create_code, 0, create_stdout + create_stderr)
            created = loads(create_stdout)
            trace_event = append_cli_capability_trace_event(app_home)

            code, stdout, stderr = self.run_cli(
                [
                    "conversations",
                    "append-capability-result-message",
                    created["conversation_id"],
                    "--home",
                    str(app_home),
                    "--plugin-source-root",
                    str(PROJECT_ROOT / "plugins"),
                    "--trace-event-id",
                    trace_event.id,
                    "--text",
                    "private cli result",
                ]
            )

        self.assertEqual(code, 0, stdout + stderr)
        self.assertEqual(stderr, "")
        payload = loads(stdout)
        self.assertEqual(
            payload["command_name"],
            "kernel.conversations.append_capability_result_message",
        )
        self.assertEqual(payload["conversation_id"], created["conversation_id"])
        self.assertEqual(payload["trace_event_id"], trace_event.id)
        self.assertEqual(payload["trace_event_type"], CAPABILITY_INVOCATION_TRACED_EVENT_TYPE)
        self.assertEqual(payload["trace_invocation_id"], "cli-capability-invocation-1")
        self.assertEqual(payload["trace_invocation_state"], "succeeded")
        self.assertEqual(payload["trace_capability_name"], "fixture.search")
        self.assertIsNotNone(payload["message_id"])
        self.assertIsNotNone(payload["capability_result_provenance_relation_id"])
        self.assertNotIn("private cli result", stdout)

    def test_conversations_record_model_capability_request_reports_metadata_and_is_idempotent(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"
            init_code, init_stdout, init_stderr = self.run_cli(["init", "--home", str(app_home)])
            self.assertEqual(init_code, 0, init_stdout + init_stderr)
            model_event = append_model_invocation_event(app_home, terminal_state="completed")
            trace_event = append_capability_trace_event(app_home)

            first_code, first_stdout, first_stderr = self.run_cli(
                [
                    "conversations",
                    "record-model-capability-request",
                    "--home",
                    str(app_home),
                    "--plugin-source-root",
                    str(PROJECT_ROOT / "plugins"),
                    "--model-invocation-event-id",
                    model_event.id,
                    "--capability-invocation-trace-event-id",
                    trace_event.id,
                ]
            )
            second_code, second_stdout, second_stderr = self.run_cli(
                [
                    "conversations",
                    "record-model-capability-request",
                    "--home",
                    str(app_home),
                    "--plugin-source-root",
                    str(PROJECT_ROOT / "plugins"),
                    "--model-invocation-event-id",
                    model_event.id,
                    "--capability-invocation-trace-event-id",
                    trace_event.id,
                ]
            )

        self.assertEqual(first_code, 0, first_stdout + first_stderr)
        self.assertEqual(second_code, 0, second_stdout + second_stderr)
        first_payload = loads(first_stdout)
        second_payload = loads(second_stdout)
        self.assertEqual(
            first_payload["command_name"],
            "kernel.conversations.record_model_capability_request",
        )
        self.assertEqual(first_payload["state"], "created")
        self.assertEqual(second_payload["state"], "found")
        self.assertEqual(second_payload["relation_id"], first_payload["relation_id"])
        self.assertEqual(
            first_payload["relation_type"],
            "core.model_invocation.requested_capability_invocation",
        )
        self.assertEqual(first_payload["model_invocation_event_id"], model_event.id)
        self.assertEqual(first_payload["capability_invocation_trace_event_id"], trace_event.id)
        self.assertEqual(first_payload["model_invocation_id"], "model-invocation-1")
        self.assertEqual(first_payload["trace_invocation_id"], "capability-invocation-1")
        self.assertNotIn("private model output", first_stdout)
        self.assertNotIn("private capability result", first_stdout)
        self.assertEqual(first_stderr, "")
        self.assertEqual(second_stderr, "")

    def test_conversations_causality_inspects_model_capability_request_links(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"
            init_code, init_stdout, init_stderr = self.run_cli(["init", "--home", str(app_home)])
            self.assertEqual(init_code, 0, init_stdout + init_stderr)
            model_event = append_model_invocation_event(app_home, terminal_state="completed")
            trace_event = append_capability_trace_event(app_home)
            record_code, record_stdout, record_stderr = self.run_cli(
                [
                    "conversations",
                    "record-model-capability-request",
                    "--home",
                    str(app_home),
                    "--plugin-source-root",
                    str(PROJECT_ROOT / "plugins"),
                    "--model-invocation-event-id",
                    model_event.id,
                    "--capability-invocation-trace-event-id",
                    trace_event.id,
                ]
            )
            self.assertEqual(record_code, 0, record_stdout + record_stderr)
            recorded = loads(record_stdout)

            model_code, model_stdout, model_stderr = self.run_cli(
                [
                    "conversations",
                    "causality",
                    "model-request",
                    model_event.id,
                    "--home",
                    str(app_home),
                ]
            )
            capability_code, capability_stdout, capability_stderr = self.run_cli(
                [
                    "conversations",
                    "causality",
                    "capability-request",
                    trace_event.id,
                    "--home",
                    str(app_home),
                ]
            )

        self.assertEqual(model_code, 0, model_stdout + model_stderr)
        self.assertEqual(capability_code, 0, capability_stdout + capability_stderr)
        self.assertEqual(model_stderr, "")
        self.assertEqual(capability_stderr, "")
        model_payload = loads(model_stdout)
        capability_payload = loads(capability_stdout)
        self.assertEqual(model_payload["database_error"], None)
        self.assertEqual(model_payload["model_invocation_event_id"], model_event.id)
        self.assertEqual(model_payload["model_invocation_event"]["terminal_state"], "completed")
        self.assertEqual(model_payload["relation_count"], 1)
        model_relation = model_payload["relations"][0]
        self.assertEqual(model_relation["relation_id"], recorded["relation_id"])
        self.assertEqual(
            model_relation["relation_type"],
            "core.model_invocation.requested_capability_invocation",
        )
        self.assertEqual(model_relation["model_invocation_event_id"], model_event.id)
        self.assertEqual(model_relation["capability_invocation_trace_event_id"], trace_event.id)
        self.assertEqual(model_relation["relation_error"], None)
        self.assertEqual(model_relation["trace_event"]["invocation_state"], "succeeded")
        self.assertEqual(capability_payload["database_error"], None)
        self.assertEqual(
            capability_payload["capability_invocation_trace_event_id"],
            trace_event.id,
        )
        self.assertEqual(capability_payload["trace_event"]["capability_name"], "fixture.search")
        self.assertEqual(capability_payload["relation_count"], 1)
        capability_relation = capability_payload["relations"][0]
        self.assertEqual(capability_relation["relation_id"], recorded["relation_id"])
        self.assertEqual(capability_relation["model_invocation_event_id"], model_event.id)
        self.assertEqual(
            capability_relation["capability_invocation_trace_event_id"],
            trace_event.id,
        )
        self.assertEqual(
            capability_relation["model_invocation_event"]["selected_model_id"],
            "deterministic.echo",
        )
        self.assertNotIn("private model output", model_stdout)
        self.assertNotIn("private capability result", model_stdout)
        self.assertNotIn("private model output", capability_stdout)
        self.assertNotIn("private capability result", capability_stdout)

    def test_conversations_turn_step_inspect_reports_existing_chain_metadata(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"
            init_code, init_stdout, init_stderr = self.run_cli(["init", "--home", str(app_home)])
            self.assertEqual(init_code, 0, init_stdout + init_stderr)
            model_event = append_model_invocation_event(app_home, terminal_state="completed")
            trace_event = append_capability_trace_event(app_home)
            record_code, record_stdout, record_stderr = self.run_cli(
                [
                    "conversations",
                    "record-model-capability-request",
                    "--home",
                    str(app_home),
                    "--plugin-source-root",
                    str(PROJECT_ROOT / "plugins"),
                    "--model-invocation-event-id",
                    model_event.id,
                    "--capability-invocation-trace-event-id",
                    trace_event.id,
                ]
            )
            self.assertEqual(record_code, 0, record_stdout + record_stderr)
            recorded = loads(record_stdout)
            create_code, create_stdout, create_stderr = self.run_cli(
                [
                    "conversations",
                    "create-text-message",
                    "--home",
                    str(app_home),
                    "--plugin-source-root",
                    str(PROJECT_ROOT / "plugins"),
                    "--text",
                    "seed",
                ]
            )
            self.assertEqual(create_code, 0, create_stdout + create_stderr)
            created = loads(create_stdout)
            result_code, result_stdout, result_stderr = self.run_cli(
                [
                    "conversations",
                    "append-capability-result-message",
                    created["conversation_id"],
                    "--home",
                    str(app_home),
                    "--plugin-source-root",
                    str(PROJECT_ROOT / "plugins"),
                    "--trace-event-id",
                    trace_event.id,
                    "--text",
                    "private capability result",
                ]
            )
            self.assertEqual(result_code, 0, result_stdout + result_stderr)
            result_message = loads(result_stdout)
            follow_up_event = append_model_invocation_event(
                app_home,
                terminal_state="completed",
            )
            input_relation_id = create_model_input_relation(
                app_home,
                message_id=result_message["message_id"],
                terminal_event_id=follow_up_event.id,
            )

            inspect_code, inspect_stdout, inspect_stderr = self.run_cli(
                [
                    "conversations",
                    "turn-step",
                    "inspect",
                    "--home",
                    str(app_home),
                    "--model-invocation-event-id",
                    model_event.id,
                    "--capability-invocation-trace-event-id",
                    trace_event.id,
                    "--capability-result-message-id",
                    result_message["message_id"],
                    "--follow-up-model-invocation-event-id",
                    follow_up_event.id,
                ]
            )

        self.assertEqual(inspect_code, 0, inspect_stdout + inspect_stderr)
        self.assertEqual(inspect_stderr, "")
        payload = loads(inspect_stdout)
        self.assertEqual(payload["database_error"], None)
        self.assertEqual(payload["model_invocation_event_id"], model_event.id)
        self.assertEqual(payload["capability_invocation_trace_event_id"], trace_event.id)
        self.assertEqual(payload["causality_relation_count"], 1)
        self.assertEqual(payload["causality_relations"][0]["relation_id"], recorded["relation_id"])
        self.assertEqual(payload["causality_diagnostic"], None)
        self.assertEqual(payload["capability_result_message_ids"], [result_message["message_id"]])
        self.assertEqual(payload["capability_result_message_selected"], True)
        self.assertEqual(payload["capability_result_message_diagnostic"], None)
        self.assertEqual(payload["follow_up_model_invocation_event_id"], follow_up_event.id)
        self.assertEqual(payload["follow_up_input_relation_ids"], [input_relation_id])
        self.assertEqual(payload["follow_up_input_message_ids"], [result_message["message_id"]])
        self.assertEqual(
            payload["follow_up_result_input_message_ids"],
            [result_message["message_id"]],
        )
        self.assertEqual(payload["follow_up_diagnostic"], None)
        self.assertNotIn("private capability result", inspect_stdout)

    def test_conversations_provenance_capability_result_message_reports_metadata_only(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"
            init_code, init_stdout, init_stderr = self.run_cli(["init", "--home", str(app_home)])
            self.assertEqual(init_code, 0, init_stdout + init_stderr)
            create_code, create_stdout, create_stderr = self.run_cli(
                [
                    "conversations",
                    "create-text-message",
                    "--home",
                    str(app_home),
                    "--plugin-source-root",
                    str(PROJECT_ROOT / "plugins"),
                    "--text",
                    "first cli message",
                ]
            )
            self.assertEqual(create_code, 0, create_stdout + create_stderr)
            created = loads(create_stdout)
            trace_event = append_cli_capability_trace_event(app_home)
            append_code, append_stdout, append_stderr = self.run_cli(
                [
                    "conversations",
                    "append-capability-result-message",
                    created["conversation_id"],
                    "--home",
                    str(app_home),
                    "--plugin-source-root",
                    str(PROJECT_ROOT / "plugins"),
                    "--trace-event-id",
                    trace_event.id,
                    "--text",
                    "private cli provenance result",
                ]
            )
            self.assertEqual(append_code, 0, append_stdout + append_stderr)
            appended = loads(append_stdout)

            code, stdout, stderr = self.run_cli(
                [
                    "conversations",
                    "provenance",
                    "capability-result-message",
                    appended["message_id"],
                    "--home",
                    str(app_home),
                ]
            )

        self.assertEqual(code, 0, stdout + stderr)
        self.assertEqual(stderr, "")
        payload = loads(stdout)
        self.assertEqual(payload["message_id"], appended["message_id"])
        self.assertEqual(payload["relation_count"], 1)
        self.assertEqual(
            payload["relations"][0]["relation_type"],
            "core.message.generated_by_capability_invocation",
        )
        self.assertEqual(payload["relations"][0]["trace_event_id"], trace_event.id)
        self.assertEqual(
            payload["relations"][0]["trace_event"]["invocation_id"],
            "cli-capability-invocation-1",
        )
        self.assertEqual(
            payload["relations"][0]["trace_event"]["selected_provider_plugin_id"],
            "ai.branespace.fixture.search",
        )
        self.assertNotIn("private cli provenance result", stdout)

    def test_conversations_provenance_capability_invocation_reports_linked_messages(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"
            init_code, init_stdout, init_stderr = self.run_cli(["init", "--home", str(app_home)])
            self.assertEqual(init_code, 0, init_stdout + init_stderr)
            create_code, create_stdout, create_stderr = self.run_cli(
                [
                    "conversations",
                    "create-text-message",
                    "--home",
                    str(app_home),
                    "--plugin-source-root",
                    str(PROJECT_ROOT / "plugins"),
                    "--text",
                    "first cli message",
                ]
            )
            self.assertEqual(create_code, 0, create_stdout + create_stderr)
            created = loads(create_stdout)
            trace_event = append_cli_capability_trace_event(app_home)
            append_code, append_stdout, append_stderr = self.run_cli(
                [
                    "conversations",
                    "append-capability-result-message",
                    created["conversation_id"],
                    "--home",
                    str(app_home),
                    "--plugin-source-root",
                    str(PROJECT_ROOT / "plugins"),
                    "--trace-event-id",
                    trace_event.id,
                    "--text",
                    "private linked cli result",
                ]
            )
            self.assertEqual(append_code, 0, append_stdout + append_stderr)
            appended = loads(append_stdout)

            code, stdout, stderr = self.run_cli(
                [
                    "conversations",
                    "provenance",
                    "capability-invocation",
                    trace_event.id,
                    "--home",
                    str(app_home),
                ]
            )

        self.assertEqual(code, 0, stdout + stderr)
        self.assertEqual(stderr, "")
        payload = loads(stdout)
        self.assertEqual(payload["trace_event_id"], trace_event.id)
        self.assertEqual(payload["trace_event"]["invocation_state"], "succeeded")
        self.assertEqual(payload["relation_count"], 1)
        self.assertEqual(payload["relations"][0]["message_id"], appended["message_id"])
        self.assertEqual(payload["relations"][0]["trace_event_id"], trace_event.id)
        self.assertNotIn("private linked cli result", stdout)

    def test_conversations_model_turn_reports_metadata_without_revealing_output_by_default(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home, plugin_source_root, _ = scoped_fixture(root)
            core_plugin_source_root = PROJECT_ROOT / "plugins"
            grant_scoped_model_infer(app_home, model_id="deterministic.echo")
            create_code, create_stdout, create_stderr = self.run_cli(
                [
                    "conversations",
                    "create-text-message",
                    "--home",
                    str(app_home),
                    "--plugin-source-root",
                    str(plugin_source_root),
                    "--plugin-source-root",
                    str(core_plugin_source_root),
                    "--text",
                    "seed cli message",
                ]
            )
            self.assertEqual(create_code, 0, create_stdout + create_stderr)
            created = loads(create_stdout)

            code, stdout, stderr = self.run_cli(
                [
                    "conversations",
                    "model-turn",
                    created["conversation_id"],
                    "--home",
                    str(app_home),
                    "--plugin-source-root",
                    str(plugin_source_root),
                    "--plugin-source-root",
                    str(core_plugin_source_root),
                    "--caller-plugin-id",
                    SCOPED_MODEL_CALLER_PLUGIN_ID,
                    "--provider-id",
                    SCOPED_MODEL_PROVIDER_ID,
                    "--model-id",
                    "deterministic.echo",
                    "--text",
                    "hello cli turn",
                ]
            )

            self.assertEqual(code, 0, stdout + stderr)
            self.assertEqual(stderr, "")
            payload = loads(stdout)
            self.assertEqual(
                set(payload),
                {
                    "app_home",
                    "command_name",
                    "command_origin",
                    "state",
                    "reason",
                    "conversation_id",
                    "user_message_id",
                    "user_content_object_id",
                    "model_invocation_id",
                    "selected_provider_id",
                    "selected_provider_plugin_id",
                    "selected_model_id",
                    "terminal_event_id",
                    "terminal_event_type",
                    "trace_state",
                    "trace_event_id",
                    "model_output_message_id",
                    "output_content_object_id",
                    "input_provenance_relation_id",
                    "output_provenance_relation_id",
                    "output_text_blocks",
                },
            )
            self.assertEqual(payload["state"], "succeeded")
            self.assertRegex(payload["user_message_id"], r"^[0-9a-f-]{36}$")
            self.assertRegex(payload["model_output_message_id"], r"^[0-9a-f-]{36}$")
            self.assertEqual(payload["output_text_blocks"], [])
            self.assertNotIn("hello cli turn", stdout)
            self.assertNotIn("scoped: hello cli turn", stdout)

    def test_conversations_model_turn_reveals_output_only_with_flag(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home, plugin_source_root, _ = scoped_fixture(root)
            core_plugin_source_root = PROJECT_ROOT / "plugins"
            grant_scoped_model_infer(app_home, model_id="deterministic.echo")
            create_code, create_stdout, create_stderr = self.run_cli(
                [
                    "conversations",
                    "create-text-message",
                    "--home",
                    str(app_home),
                    "--plugin-source-root",
                    str(plugin_source_root),
                    "--plugin-source-root",
                    str(core_plugin_source_root),
                    "--text",
                    "seed cli message",
                ]
            )
            self.assertEqual(create_code, 0, create_stdout + create_stderr)
            created = loads(create_stdout)

            code, stdout, stderr = self.run_cli(
                [
                    "conversations",
                    "model-turn",
                    created["conversation_id"],
                    "--home",
                    str(app_home),
                    "--plugin-source-root",
                    str(plugin_source_root),
                    "--plugin-source-root",
                    str(core_plugin_source_root),
                    "--caller-plugin-id",
                    SCOPED_MODEL_CALLER_PLUGIN_ID,
                    "--provider-id",
                    SCOPED_MODEL_PROVIDER_ID,
                    "--model-id",
                    "deterministic.echo",
                    "--text",
                    "hello reveal",
                    "--reveal-output",
                ]
            )

            self.assertEqual(code, 0, stdout + stderr)
            self.assertEqual(stderr, "")
            payload = loads(stdout)
            self.assertEqual(payload["state"], "succeeded")
            self.assertEqual(payload["output_text_blocks"], ["scoped: hello reveal"])

    def test_conversations_context_model_turn_reports_metadata_without_context_text(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home, plugin_source_root, _ = scoped_fixture(root)
            core_plugin_source_root = PROJECT_ROOT / "plugins"
            grant_scoped_model_infer(app_home, model_id="deterministic.echo")
            create_code, create_stdout, create_stderr = self.run_cli(
                [
                    "conversations",
                    "create-text-message",
                    "--home",
                    str(app_home),
                    "--plugin-source-root",
                    str(plugin_source_root),
                    "--plugin-source-root",
                    str(core_plugin_source_root),
                    "--text",
                    "cli prior context",
                ]
            )
            self.assertEqual(create_code, 0, create_stdout + create_stderr)
            created = loads(create_stdout)

            code, stdout, stderr = self.run_cli(
                [
                    "conversations",
                    "context-model-turn",
                    created["conversation_id"],
                    "--home",
                    str(app_home),
                    "--plugin-source-root",
                    str(plugin_source_root),
                    "--plugin-source-root",
                    str(core_plugin_source_root),
                    "--caller-plugin-id",
                    SCOPED_MODEL_CALLER_PLUGIN_ID,
                    "--provider-id",
                    SCOPED_MODEL_PROVIDER_ID,
                    "--model-id",
                    "deterministic.echo",
                    "--message-limit",
                    "5",
                    "--text-character-budget",
                    "200",
                    "--text",
                    "cli current",
                ]
            )

        self.assertEqual(code, 0, stdout + stderr)
        self.assertEqual(stderr, "")
        payload = loads(stdout)
        self.assertEqual(payload["command_name"], "kernel.conversations.context_model_turn")
        self.assertEqual(payload["state"], "succeeded")
        self.assertEqual(payload["context_included_count"], 1)
        self.assertEqual(len(payload["input_provenance_relation_ids"]), 2)
        self.assertEqual(payload["output_text_blocks"], [])
        self.assertNotIn("cli prior context", stdout)
        self.assertNotIn("cli current", stdout)
        self.assertNotIn("scoped:", stdout)

    def test_conversations_context_model_turn_reveals_output_only_with_flag(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home, plugin_source_root, _ = scoped_fixture(root)
            core_plugin_source_root = PROJECT_ROOT / "plugins"
            grant_scoped_model_infer(app_home, model_id="deterministic.echo")
            create_code, create_stdout, create_stderr = self.run_cli(
                [
                    "conversations",
                    "create-text-message",
                    "--home",
                    str(app_home),
                    "--plugin-source-root",
                    str(plugin_source_root),
                    "--plugin-source-root",
                    str(core_plugin_source_root),
                    "--text",
                    "visible only through output composition",
                ]
            )
            self.assertEqual(create_code, 0, create_stdout + create_stderr)
            created = loads(create_stdout)

            code, stdout, stderr = self.run_cli(
                [
                    "conversations",
                    "context-model-turn",
                    created["conversation_id"],
                    "--home",
                    str(app_home),
                    "--plugin-source-root",
                    str(plugin_source_root),
                    "--plugin-source-root",
                    str(core_plugin_source_root),
                    "--caller-plugin-id",
                    SCOPED_MODEL_CALLER_PLUGIN_ID,
                    "--provider-id",
                    SCOPED_MODEL_PROVIDER_ID,
                    "--model-id",
                    "deterministic.echo",
                    "--text",
                    "reveal current",
                    "--reveal-output",
                ]
            )

        self.assertEqual(code, 0, stdout + stderr)
        self.assertEqual(stderr, "")
        payload = loads(stdout)
        self.assertEqual(
            payload["output_text_blocks"],
            ["scoped: visible only through output composition reveal current"],
        )

    def test_conversations_context_model_turn_empty_context_returns_nonzero_without_append(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home, plugin_source_root, _ = scoped_fixture(root)
            core_plugin_source_root = PROJECT_ROOT / "plugins"
            grant_scoped_model_infer(app_home, model_id="deterministic.echo")
            create_code, create_stdout, create_stderr = self.run_cli(
                [
                    "conversations",
                    "create-text-message",
                    "--home",
                    str(app_home),
                    "--plugin-source-root",
                    str(plugin_source_root),
                    "--plugin-source-root",
                    str(core_plugin_source_root),
                    "--text",
                    "too large",
                ]
            )
            self.assertEqual(create_code, 0, create_stdout + create_stderr)
            created = loads(create_stdout)

            code, stdout, stderr = self.run_cli(
                [
                    "conversations",
                    "context-model-turn",
                    created["conversation_id"],
                    "--home",
                    str(app_home),
                    "--plugin-source-root",
                    str(plugin_source_root),
                    "--plugin-source-root",
                    str(core_plugin_source_root),
                    "--caller-plugin-id",
                    SCOPED_MODEL_CALLER_PLUGIN_ID,
                    "--provider-id",
                    SCOPED_MODEL_PROVIDER_ID,
                    "--model-id",
                    "deterministic.echo",
                    "--text-character-budget",
                    "1",
                    "--text",
                    "must not append",
                ]
            )

        self.assertEqual(code, 1)
        self.assertEqual(stderr, "")
        payload = loads(stdout)
        self.assertEqual(payload["state"], "failed")
        self.assertEqual(
            payload["reason"],
            "context-bound conversation model turn selected no prior context.",
        )
        self.assertIsNone(payload["submitted_message_id"])
        self.assertNotIn("must not append", stdout)

    def test_conversations_provenance_message_reports_metadata_only(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home, plugin_source_root, _ = scoped_fixture(root)
            core_plugin_source_root = PROJECT_ROOT / "plugins"
            grant_scoped_model_infer(app_home, model_id="deterministic.echo")
            create_code, create_stdout, create_stderr = self.run_cli(
                [
                    "conversations",
                    "create-text-message",
                    "--home",
                    str(app_home),
                    "--plugin-source-root",
                    str(plugin_source_root),
                    "--plugin-source-root",
                    str(core_plugin_source_root),
                    "--text",
                    "seed cli provenance",
                ]
            )
            self.assertEqual(create_code, 0, create_stdout + create_stderr)
            created = loads(create_stdout)
            turn_code, turn_stdout, turn_stderr = self.run_cli(
                [
                    "conversations",
                    "model-turn",
                    created["conversation_id"],
                    "--home",
                    str(app_home),
                    "--plugin-source-root",
                    str(plugin_source_root),
                    "--plugin-source-root",
                    str(core_plugin_source_root),
                    "--caller-plugin-id",
                    SCOPED_MODEL_CALLER_PLUGIN_ID,
                    "--provider-id",
                    SCOPED_MODEL_PROVIDER_ID,
                    "--model-id",
                    "deterministic.echo",
                    "--text",
                    "private cli provenance",
                ]
            )
            self.assertEqual(turn_code, 0, turn_stdout + turn_stderr)
            turn = loads(turn_stdout)

            code, stdout, stderr = self.run_cli(
                [
                    "conversations",
                    "provenance",
                    "message",
                    turn["user_message_id"],
                    "--home",
                    str(app_home),
                ]
            )

        self.assertEqual(code, 0, stdout + stderr)
        self.assertEqual(stderr, "")
        payload = loads(stdout)
        self.assertEqual(payload["message_id"], turn["user_message_id"])
        self.assertEqual(payload["relation_count"], 1)
        self.assertEqual(
            payload["relations"][0]["relation_type"],
            "core.message.used_as_model_invocation_input",
        )
        self.assertEqual(
            payload["relations"][0]["terminal_event"]["selected_provider_id"],
            SCOPED_MODEL_PROVIDER_ID,
        )
        self.assertNotIn("private cli provenance", stdout)
        self.assertNotIn("scoped: private cli provenance", stdout)

    def test_conversations_provenance_invocation_reports_linked_messages(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home, plugin_source_root, _ = scoped_fixture(root)
            core_plugin_source_root = PROJECT_ROOT / "plugins"
            grant_scoped_model_infer(app_home, model_id="deterministic.echo")
            create_code, create_stdout, create_stderr = self.run_cli(
                [
                    "conversations",
                    "create-text-message",
                    "--home",
                    str(app_home),
                    "--plugin-source-root",
                    str(plugin_source_root),
                    "--plugin-source-root",
                    str(core_plugin_source_root),
                    "--text",
                    "seed cli invocation",
                ]
            )
            self.assertEqual(create_code, 0, create_stdout + create_stderr)
            created = loads(create_stdout)
            turn_code, turn_stdout, turn_stderr = self.run_cli(
                [
                    "conversations",
                    "model-turn",
                    created["conversation_id"],
                    "--home",
                    str(app_home),
                    "--plugin-source-root",
                    str(plugin_source_root),
                    "--plugin-source-root",
                    str(core_plugin_source_root),
                    "--caller-plugin-id",
                    SCOPED_MODEL_CALLER_PLUGIN_ID,
                    "--provider-id",
                    SCOPED_MODEL_PROVIDER_ID,
                    "--model-id",
                    "deterministic.echo",
                    "--text",
                    "private cli invocation",
                ]
            )
            self.assertEqual(turn_code, 0, turn_stdout + turn_stderr)
            turn = loads(turn_stdout)

            code, stdout, stderr = self.run_cli(
                [
                    "conversations",
                    "provenance",
                    "invocation",
                    turn["terminal_event_id"],
                    "--home",
                    str(app_home),
                ]
            )

        self.assertEqual(code, 0, stdout + stderr)
        self.assertEqual(stderr, "")
        payload = loads(stdout)
        self.assertEqual(payload["terminal_event_id"], turn["terminal_event_id"])
        self.assertEqual(payload["relation_count"], 2)
        self.assertEqual(
            {relation["message_id"] for relation in payload["relations"]},
            {turn["user_message_id"], turn["model_output_message_id"]},
        )
        self.assertNotIn("private cli invocation", stdout)
        self.assertNotIn("scoped: private cli invocation", stdout)

    def test_conversations_model_turn_authority_denial_returns_nonzero_without_echoing_text(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home, plugin_source_root, _ = scoped_fixture(root)
            core_plugin_source_root = PROJECT_ROOT / "plugins"
            create_code, create_stdout, create_stderr = self.run_cli(
                [
                    "conversations",
                    "create-text-message",
                    "--home",
                    str(app_home),
                    "--plugin-source-root",
                    str(plugin_source_root),
                    "--plugin-source-root",
                    str(core_plugin_source_root),
                    "--text",
                    "seed cli message",
                ]
            )
            self.assertEqual(create_code, 0, create_stdout + create_stderr)
            created = loads(create_stdout)

            code, stdout, stderr = self.run_cli(
                [
                    "conversations",
                    "model-turn",
                    created["conversation_id"],
                    "--home",
                    str(app_home),
                    "--plugin-source-root",
                    str(plugin_source_root),
                    "--plugin-source-root",
                    str(core_plugin_source_root),
                    "--caller-plugin-id",
                    SCOPED_MODEL_CALLER_PLUGIN_ID,
                    "--provider-id",
                    SCOPED_MODEL_PROVIDER_ID,
                    "--model-id",
                    "deterministic.echo",
                    "--text",
                    "blocked secret text",
                ]
            )

            self.assertEqual(code, 1)
            self.assertEqual(stderr, "")
            payload = loads(stdout)
            self.assertEqual(payload["state"], "failed")
            self.assertIsNone(payload["user_message_id"])
            self.assertIsNone(payload["model_output_message_id"])
            self.assertNotIn("blocked secret text", stdout)
            self.assertNotIn("blocked secret text", stderr)

    def test_conversations_window_pages_without_content_by_default(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"
            self.assertEqual(self.run_cli(["init", "--home", str(app_home)])[0], 0)
            create_code, create_stdout, create_stderr = self.run_cli(
                [
                    "conversations",
                    "create-text-message",
                    "--home",
                    str(app_home),
                    "--plugin-source-root",
                    str(PROJECT_ROOT / "plugins"),
                    "--text",
                    "first cli message",
                ]
            )
            self.assertEqual(create_code, 0, create_stdout + create_stderr)
            created = loads(create_stdout)
            append_code, append_stdout, append_stderr = self.run_cli(
                [
                    "conversations",
                    "append-text-message",
                    created["conversation_id"],
                    "--home",
                    str(app_home),
                    "--plugin-source-root",
                    str(PROJECT_ROOT / "plugins"),
                    "--text",
                    "second cli message",
                ]
            )
            self.assertEqual(append_code, 0, append_stdout + append_stderr)

            code, stdout, stderr = self.run_cli(
                [
                    "conversations",
                    "window",
                    created["conversation_id"],
                    "--home",
                    str(app_home),
                    "--limit",
                    "1",
                ]
            )

        self.assertEqual(code, 0, stdout + stderr)
        self.assertEqual(stderr, "")
        payload = loads(stdout)
        self.assertEqual(payload["returned_count"], 1)
        self.assertTrue(payload["has_more"])
        self.assertNotIn("first cli message", stdout)
        self.assertNotIn("second cli message", stdout)

    def test_conversations_create_text_message_rejects_empty_text_before_home_creation(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"

            code, stdout, stderr = self.run_cli(
                [
                    "conversations",
                    "create-text-message",
                    "--home",
                    str(app_home),
                    "--plugin-source-root",
                    str(PROJECT_ROOT / "plugins"),
                    "--text",
                    "",
                ]
            )

            self.assertEqual(code, 1)
            self.assertEqual(stdout, "")
            self.assertIn("message content is invalid.", stderr)
            self.assertNotIn("block text", stderr)
            self.assertFalse(app_home.exists())

    def test_conversations_create_text_message_parse_errors_do_not_echo_text(
        self,
    ) -> None:
        code, stdout, stderr = self.run_cli(
            [
                "conversations",
                "create-text-message",
                "--text",
                "do not echo this message",
                "--unexpected",
                "do not echo this argument",
            ]
        )

        self.assertEqual(code, 2)
        self.assertEqual(stdout, "")
        self.assertIn("unrecognized arguments for sensitive command", stderr)
        self.assertNotIn("do not echo this message", stderr)
        self.assertNotIn("do not echo this argument", stderr)

    def test_conversations_list_reports_metadata_without_text(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"
            init_code, init_stdout, init_stderr = self.run_cli(["init", "--home", str(app_home)])
            self.assertEqual(init_code, 0, init_stdout + init_stderr)
            create_code, create_stdout, create_stderr = self.run_cli(
                [
                    "conversations",
                    "create-text-message",
                    "--home",
                    str(app_home),
                    "--plugin-source-root",
                    str(PROJECT_ROOT / "plugins"),
                    "--text",
                    "cli list hidden text",
                ]
            )
            self.assertEqual(create_code, 0, create_stdout + create_stderr)

            code, stdout, stderr = self.run_cli(["conversations", "list", "--home", str(app_home)])

        self.assertEqual(code, 0, stdout + stderr)
        self.assertEqual(stderr, "")
        payload = loads(stdout)
        self.assertEqual(payload["returned_count"], 1)
        self.assertEqual(payload["conversations"][0]["brane_type"], "core.conversation")
        self.assertNotIn("cli list hidden text", stdout)

    def test_conversations_list_limit_parse_errors_do_not_echo_values(self) -> None:
        code, stdout, stderr = self.run_cli(
            [
                "conversations",
                "list",
                "--limit",
                "do-not-echo-limit",
            ]
        )

        self.assertEqual(stdout, "")
        self.assertNotIn("do-not-echo-limit", stderr)
        self.assertEqual(code, 1)
        self.assertIn("limit must be an integer.", stderr)

    def test_conversations_inspect_reports_message_link_without_text(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"
            self.assertEqual(self.run_cli(["init", "--home", str(app_home)])[0], 0)
            create_code, create_stdout, create_stderr = self.run_cli(
                [
                    "conversations",
                    "create-text-message",
                    "--home",
                    str(app_home),
                    "--plugin-source-root",
                    str(PROJECT_ROOT / "plugins"),
                    "--text",
                    "cli inspect hidden text",
                ]
            )
            self.assertEqual(create_code, 0, create_stdout + create_stderr)
            created = loads(create_stdout)

            code, stdout, stderr = self.run_cli(
                [
                    "conversations",
                    "inspect",
                    created["conversation_id"],
                    "--home",
                    str(app_home),
                ]
            )

        self.assertEqual(code, 0, stdout + stderr)
        self.assertEqual(stderr, "")
        payload = loads(stdout)
        self.assertTrue(payload["found"])
        self.assertEqual(payload["conversation_id"], created["conversation_id"])
        self.assertEqual(payload["messages"][0]["message_id"], created["message_id"])
        self.assertNotIn("cli inspect hidden text", stdout)

    def test_conversations_message_inspect_requires_explicit_content_reveal(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"
            self.assertEqual(self.run_cli(["init", "--home", str(app_home)])[0], 0)
            create_code, create_stdout, create_stderr = self.run_cli(
                [
                    "conversations",
                    "create-text-message",
                    "--home",
                    str(app_home),
                    "--plugin-source-root",
                    str(PROJECT_ROOT / "plugins"),
                    "--text",
                    "cli reveal text",
                ]
            )
            self.assertEqual(create_code, 0, create_stdout + create_stderr)
            created = loads(create_stdout)

            metadata_code, metadata_stdout, metadata_stderr = self.run_cli(
                [
                    "conversations",
                    "messages",
                    "inspect",
                    created["message_id"],
                    "--home",
                    str(app_home),
                ]
            )
            reveal_code, reveal_stdout, reveal_stderr = self.run_cli(
                [
                    "conversations",
                    "messages",
                    "inspect",
                    created["message_id"],
                    "--home",
                    str(app_home),
                    "--include-content",
                ]
            )

        self.assertEqual(metadata_code, 0, metadata_stdout + metadata_stderr)
        self.assertEqual(metadata_stderr, "")
        self.assertNotIn("cli reveal text", metadata_stdout)
        metadata = loads(metadata_stdout)
        self.assertEqual(metadata["content_objects"][0]["content_state"], "available")
        self.assertEqual(metadata["content_objects"][0]["text_blocks"], [])

        self.assertEqual(reveal_code, 0, reveal_stdout + reveal_stderr)
        self.assertEqual(reveal_stderr, "")
        reveal = loads(reveal_stdout)
        self.assertEqual(reveal["content_objects"][0]["content_state"], "valid")
        self.assertEqual(reveal["content_objects"][0]["text_blocks"], ["cli reveal text"])

    def test_conversations_message_inspect_parse_errors_do_not_echo_values(self) -> None:
        code, stdout, stderr = self.run_cli(
            [
                "conversations",
                "messages",
                "inspect",
                "do-not-echo-message-id",
                "--include-content",
                "--unexpected",
                "do-not-echo-argument",
            ]
        )

        self.assertEqual(code, 2)
        self.assertEqual(stdout, "")
        self.assertIn("unrecognized arguments for sensitive command", stderr)
        self.assertNotIn("do-not-echo-message-id", stderr)
        self.assertNotIn("do-not-echo-argument", stderr)

    def test_conversations_print_text_message_creation_result_omits_text(self) -> None:
        result = TextMessageCreationResult(
            app_home=Path("/tmp/branespace-test-home"),
            command_name="kernel.conversations.create_text_message",
            command_origin="local.cli",
            content_schema_id="core.message.content.v1",
            conversation_id="11111111-1111-4111-8111-111111111111",
            message_id="22222222-2222-4222-8222-222222222222",
            content_object_id="a" * 64,
            content_size_bytes=91,
            conversation_message_relation_id="33333333-3333-4333-8333-333333333333",
            message_content_relation_id="44444444-4444-4444-8444-444444444444",
        )
        stdout = io.StringIO()

        with patch("sys.stdout", stdout):
            print_text_message_creation_result(result)

        output = stdout.getvalue()
        payload = loads(output)
        self.assertEqual(payload["content_schema_id"], "core.message.content.v1")
        self.assertEqual(payload["content_object_id"], "a" * 64)
        self.assertEqual(payload["app_home"], "/tmp/branespace-test-home")
        self.assertNotIn("text:", output)

    def test_model_inference_authority_grant_authorizes_matching_model_invoke(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home, plugin_source_root, call_log_path = scoped_fixture(root)

            grant_code, grant_stdout, grant_stderr = self.run_cli(
                [
                    "model-inference",
                    "authority",
                    "grant",
                    "--home",
                    str(app_home),
                    "--caller-plugin-id",
                    SCOPED_MODEL_CALLER_PLUGIN_ID,
                    "--provider-id",
                    SCOPED_MODEL_PROVIDER_ID,
                    "--model-id",
                    "deterministic.echo",
                    "--plugin-source-root",
                    str(plugin_source_root),
                    "--actor-id",
                    "local-user",
                ]
            )

            self.assertEqual(grant_code, 0, grant_stdout + grant_stderr)
            self.assertEqual(grant_stderr, "")
            self.assertEqual(grant_stdout.splitlines()[0], "Model authority grant: active")
            self.assertIn(f"app_home: {app_home}", grant_stdout)
            self.assertIn(f"caller_plugin_id: {SCOPED_MODEL_CALLER_PLUGIN_ID}", grant_stdout)
            self.assertIn(f"capability_name: {MODEL_INFER_CAPABILITY_NAME}", grant_stdout)
            self.assertIn("risk_class: high", grant_stdout)
            self.assertIn(f"provider_id: {SCOPED_MODEL_PROVIDER_ID}", grant_stdout)
            self.assertIn(
                f"provider_plugin_id: {SCOPED_MODEL_PROVIDER_PLUGIN_ID}",
                grant_stdout,
            )
            self.assertIn(f"provider_class: {SCOPED_MODEL_PROVIDER_CLASS}", grant_stdout)
            self.assertIn("model_id: deterministic.echo", grant_stdout)
            self.assertIn(
                f"data_egress_class: {SCOPED_MODEL_DATA_EGRESS_CLASS}",
                grant_stdout,
            )
            self.assertIn(
                f"connection_type_id: {SCOPED_MODEL_CONNECTION_TYPE_ID}",
                grant_stdout,
            )
            self.assertIn(
                "authority_scope_schema_id: model.infer.authority_scope.v1",
                grant_stdout,
            )
            self.assertRegex(
                grant_stdout,
                r"(?m)^authority_scope_digest: sha256:[0-9a-f]{64}$",
            )
            self.assertIn("already_granted: no", grant_stdout)
            self.assertIn("reactivated: no", grant_stdout)
            self.assertNotIn("grant_found:", grant_stdout)
            self.assertNotIn("already_revoked:", grant_stdout)
            self.assertFalse(call_log_path.exists())

            code, stdout, stderr = self.run_cli(
                [
                    "model-inference",
                    "invoke",
                    "--home",
                    str(app_home),
                    "--caller-plugin-id",
                    SCOPED_MODEL_CALLER_PLUGIN_ID,
                    "--provider-id",
                    SCOPED_MODEL_PROVIDER_ID,
                    "--model-id",
                    "deterministic.echo",
                    "--input-text",
                    "authorized by cli authority",
                    "--plugin-source-root",
                    str(plugin_source_root),
                ]
            )

            self.assertEqual(code, 0, stdout + stderr)
            self.assertEqual(stderr, "")
            self.assertIn("Model inference: succeeded", stdout)
            self.assertIn("scoped: authorized by cli authority", stdout)
            self.assertEqual(call_log_path.read_text(encoding="utf-8"), "called\n")

    def test_model_inference_authority_regrant_reports_already_granted(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home, plugin_source_root, _ = scoped_fixture(root)
            base_args = [
                "model-inference",
                "authority",
                "grant",
                "--home",
                str(app_home),
                "--caller-plugin-id",
                SCOPED_MODEL_CALLER_PLUGIN_ID,
                "--provider-id",
                SCOPED_MODEL_PROVIDER_ID,
                "--model-id",
                "deterministic.echo",
                "--plugin-source-root",
                str(plugin_source_root),
            ]

            first_code, first_stdout, first_stderr = self.run_cli(base_args)
            second_code, second_stdout, second_stderr = self.run_cli(base_args)

            self.assertEqual(first_code, 0, first_stdout + first_stderr)
            self.assertEqual(first_stderr, "")
            self.assertEqual(first_stdout.splitlines()[0], "Model authority grant: active")
            self.assertIn("already_granted: no", first_stdout)
            self.assertIn("reactivated: no", first_stdout)
            self.assertNotIn("grant_found:", first_stdout)
            self.assertNotIn("already_revoked:", first_stdout)
            self.assertEqual(second_code, 0, second_stdout + second_stderr)
            self.assertEqual(second_stderr, "")
            self.assertEqual(second_stdout.splitlines()[0], "Model authority grant: active")
            self.assertIn("already_granted: yes", second_stdout)
            self.assertIn("reactivated: no", second_stdout)
            self.assertNotIn("grant_found:", second_stdout)
            self.assertNotIn("already_revoked:", second_stdout)

    def test_model_inference_authority_revoke_blocks_future_invocation(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home, plugin_source_root, call_log_path = scoped_fixture(root)
            grant_code, grant_stdout, grant_stderr = self.run_cli(
                [
                    "model-inference",
                    "authority",
                    "grant",
                    "--home",
                    str(app_home),
                    "--caller-plugin-id",
                    SCOPED_MODEL_CALLER_PLUGIN_ID,
                    "--provider-id",
                    SCOPED_MODEL_PROVIDER_ID,
                    "--model-id",
                    "deterministic.echo",
                    "--plugin-source-root",
                    str(plugin_source_root),
                ]
            )
            self.assertEqual(grant_code, 0, grant_stdout + grant_stderr)
            self.assertEqual(grant_stderr, "")

            revoke_args = [
                "model-inference",
                "authority",
                "revoke",
                "--home",
                str(app_home),
                "--caller-plugin-id",
                SCOPED_MODEL_CALLER_PLUGIN_ID,
                "--provider-id",
                SCOPED_MODEL_PROVIDER_ID,
                "--model-id",
                "deterministic.echo",
                "--plugin-source-root",
                str(plugin_source_root),
                "--actor-id",
                "local-user",
            ]
            revoke_code, revoke_stdout, revoke_stderr = self.run_cli(revoke_args)
            second_revoke_code, second_revoke_stdout, second_revoke_stderr = self.run_cli(
                revoke_args
            )

            self.assertEqual(revoke_code, 0, revoke_stdout + revoke_stderr)
            self.assertEqual(revoke_stderr, "")
            self.assertEqual(revoke_stdout.splitlines()[0], "Model authority revoke: revoked")
            self.assertIn(f"app_home: {app_home}", revoke_stdout)
            self.assertIn(f"caller_plugin_id: {SCOPED_MODEL_CALLER_PLUGIN_ID}", revoke_stdout)
            self.assertIn(f"capability_name: {MODEL_INFER_CAPABILITY_NAME}", revoke_stdout)
            self.assertIn("risk_class: high", revoke_stdout)
            self.assertIn(f"provider_id: {SCOPED_MODEL_PROVIDER_ID}", revoke_stdout)
            self.assertIn(
                f"provider_plugin_id: {SCOPED_MODEL_PROVIDER_PLUGIN_ID}",
                revoke_stdout,
            )
            self.assertIn(f"provider_class: {SCOPED_MODEL_PROVIDER_CLASS}", revoke_stdout)
            self.assertIn("model_id: deterministic.echo", revoke_stdout)
            self.assertIn(
                f"data_egress_class: {SCOPED_MODEL_DATA_EGRESS_CLASS}",
                revoke_stdout,
            )
            self.assertIn(
                f"connection_type_id: {SCOPED_MODEL_CONNECTION_TYPE_ID}",
                revoke_stdout,
            )
            self.assertIn(
                "authority_scope_schema_id: model.infer.authority_scope.v1",
                revoke_stdout,
            )
            self.assertRegex(
                revoke_stdout,
                r"(?m)^authority_scope_digest: sha256:[0-9a-f]{64}$",
            )
            self.assertIn("grant_found: yes", revoke_stdout)
            self.assertIn("already_revoked: no", revoke_stdout)
            self.assertNotIn("already_granted:", revoke_stdout)
            self.assertNotIn("reactivated:", revoke_stdout)
            self.assertEqual(
                second_revoke_code,
                0,
                second_revoke_stdout + second_revoke_stderr,
            )
            self.assertEqual(second_revoke_stderr, "")
            self.assertEqual(
                second_revoke_stdout.splitlines()[0],
                "Model authority revoke: revoked",
            )
            self.assertIn("grant_found: yes", second_revoke_stdout)
            self.assertIn("already_revoked: yes", second_revoke_stdout)
            self.assertNotIn("already_granted:", second_revoke_stdout)
            self.assertNotIn("reactivated:", second_revoke_stdout)
            self.assertFalse(call_log_path.exists())

            code, stdout, stderr = self.run_cli(
                [
                    "model-inference",
                    "invoke",
                    "--home",
                    str(app_home),
                    "--caller-plugin-id",
                    SCOPED_MODEL_CALLER_PLUGIN_ID,
                    "--provider-id",
                    SCOPED_MODEL_PROVIDER_ID,
                    "--model-id",
                    "deterministic.echo",
                    "--input-text",
                    "blocked after revoke",
                    "--plugin-source-root",
                    str(plugin_source_root),
                ]
            )

            self.assertEqual(code, 1)
            self.assertEqual(stderr, "")
            self.assertIn("Model inference: admission_denied", stdout)
            self.assertIn("scoped model authority grant required", stdout)
            self.assertFalse(call_log_path.exists())

    def test_model_inference_authority_missing_caller_returns_sanitized_stderr(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home, plugin_source_root, _ = scoped_fixture(root)

            code, stdout, stderr = self.run_cli(
                [
                    "model-inference",
                    "authority",
                    "grant",
                    "--home",
                    str(app_home),
                    "--caller-plugin-id",
                    "ai.branespace.fixture.missing_caller",
                    "--provider-id",
                    SCOPED_MODEL_PROVIDER_ID,
                    "--model-id",
                    "deterministic.echo",
                    "--plugin-source-root",
                    str(plugin_source_root),
                ]
            )

            self.assertEqual(code, 1)
            self.assertEqual(stdout, "")
            self.assertIn("caller plugin is not active for model inference authority.", stderr)
            self.assertNotIn("authority_scope:", stderr)
            self.assertNotIn("secret", stderr.lower())
            self.assertNotIn("connection_id", stderr)

    def test_model_inference_authority_output_omits_raw_scope_and_secret_wording(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home, plugin_source_root, _ = scoped_fixture(root)

            code, stdout, stderr = self.run_cli(
                [
                    "model-inference",
                    "authority",
                    "grant",
                    "--home",
                    str(app_home),
                    "--caller-plugin-id",
                    SCOPED_MODEL_CALLER_PLUGIN_ID,
                    "--provider-id",
                    SCOPED_MODEL_PROVIDER_ID,
                    "--model-id",
                    "deterministic.echo",
                    "--plugin-source-root",
                    str(plugin_source_root),
                ]
            )

            self.assertEqual(code, 0, stdout + stderr)
            self.assertEqual(stderr, "")
            self.assertEqual(stdout.splitlines()[0], "Model authority grant: active")
            self.assertIn(
                "authority_scope_schema_id: model.infer.authority_scope.v1",
                stdout,
            )
            self.assertRegex(stdout, r"(?m)^authority_scope_digest: sha256:[0-9a-f]{64}$")
            self.assertNotIn("authority_scope:", stdout)
            self.assertNotIn("secret", stdout.lower())
            self.assertNotIn("connection_id", stdout)
            self.assertNotIn("prompt", stdout.lower())
            self.assertNotIn("output_text", stdout)
            self.assertNotIn("{", stdout)
            self.assertNotIn("grant_found:", stdout)
            self.assertNotIn("already_revoked:", stdout)

    def test_model_inference_authority_parser_errors_do_not_echo_forbidden_values(
        self,
    ) -> None:
        sensitive_values = (
            "{secret:x}",
            "do not print this prompt",
            "conn-secret-ish",
            "os:token",
        )
        for subcommand in ("grant", "revoke"):
            with self.subTest(subcommand=subcommand):
                code, stdout, stderr = self.run_cli(
                    [
                        "model-inference",
                        "authority",
                        subcommand,
                        "--caller-plugin-id",
                        SCOPED_MODEL_CALLER_PLUGIN_ID,
                        "--provider-id",
                        SCOPED_MODEL_PROVIDER_ID,
                        "--model-id",
                        "deterministic.echo",
                        "--authority-scope-json",
                        sensitive_values[0],
                        "--prompt-text",
                        sensitive_values[1],
                        "--connection-id",
                        sensitive_values[2],
                        "--secret-ref",
                        sensitive_values[3],
                    ]
                )

                self.assertEqual(code, 2)
                self.assertEqual(stdout, "")
                self.assertIn("unrecognized arguments", stderr)
                for value in sensitive_values:
                    self.assertNotIn(value, stderr)

    def test_model_inference_authority_subtree_parser_errors_do_not_echo_values(
        self,
    ) -> None:
        cases = (
            (
                "grant",
                [
                    "--secret-ref",
                    "os:token",
                    "--prompt-text",
                    "do not print",
                    "grant",
                ],
                ("os:token", "do not print"),
            ),
            (
                "revoke",
                [
                    "--authority-scope-json",
                    "{secret:x}",
                    "--connection-id",
                    "conn-secret-ish",
                    "revoke",
                ],
                ("{secret:x}", "conn-secret-ish"),
            ),
        )
        for name, prefix_args, sensitive_values in cases:
            with self.subTest(name=name):
                code, stdout, stderr = self.run_cli(
                    [
                        "model-inference",
                        "authority",
                        *prefix_args,
                        "--caller-plugin-id",
                        SCOPED_MODEL_CALLER_PLUGIN_ID,
                        "--provider-id",
                        SCOPED_MODEL_PROVIDER_ID,
                        "--model-id",
                        "deterministic.echo",
                    ]
                )

                self.assertEqual(code, 2)
                self.assertEqual(stdout, "")
                self.assertIn("unrecognized arguments", stderr)
                for value in sensitive_values:
                    self.assertNotIn(value, stderr)

    def test_model_inference_invoke_reports_success_text_output(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home, plugin_source_root, _ = scoped_fixture(root)
            grant_scoped_model_infer(app_home, model_id="deterministic.echo")

            code, stdout, stderr = self.run_cli(
                [
                    "model-inference",
                    "invoke",
                    "--home",
                    str(app_home),
                    "--caller-plugin-id",
                    SCOPED_MODEL_CALLER_PLUGIN_ID,
                    "--provider-id",
                    SCOPED_MODEL_PROVIDER_ID,
                    "--model-id",
                    "deterministic.echo",
                    "--input-text",
                    "hello cli",
                    "--plugin-source-root",
                    str(plugin_source_root),
                ]
            )

            self.assertEqual(code, 0, stdout + stderr)
            self.assertEqual(stderr, "")
            self.assertIn("Model inference: succeeded", stdout)
            self.assertIn(f"caller_plugin_id: {SCOPED_MODEL_CALLER_PLUGIN_ID}", stdout)
            self.assertIn(f"requested_provider_id: {SCOPED_MODEL_PROVIDER_ID}", stdout)
            self.assertIn(f"selected_provider_id: {SCOPED_MODEL_PROVIDER_ID}", stdout)
            self.assertIn("selected_model_id: deterministic.echo", stdout)
            self.assertIn("trace_state: recorded", stdout)
            self.assertRegex(stdout, r"(?m)^trace_event_sequence: [1-9][0-9]*$")
            self.assertIn("output_text:", stdout)
            self.assertIn("scoped: hello cli", stdout)
            self.assertNotIn("response_data_json:", stdout)

    def test_model_inference_invoke_reads_stdin_when_input_text_is_omitted(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home, plugin_source_root, _ = scoped_fixture(root)
            grant_scoped_model_infer(app_home, model_id="deterministic.echo")

            with patch("sys.stdin", io.StringIO("hello stdin")):
                code, stdout, stderr = self.run_cli(
                    [
                        "model-inference",
                        "invoke",
                        "--home",
                        str(app_home),
                        "--caller-plugin-id",
                        SCOPED_MODEL_CALLER_PLUGIN_ID,
                        "--provider-id",
                        SCOPED_MODEL_PROVIDER_ID,
                        "--model-id",
                        "deterministic.echo",
                        "--plugin-source-root",
                        str(plugin_source_root),
                    ]
                )

            self.assertEqual(code, 0, stdout + stderr)
            self.assertEqual(stderr, "")
            self.assertIn("Model inference: succeeded", stdout)
            self.assertIn("scoped: hello stdin", stdout)

    def test_model_inference_invoke_denial_returns_nonzero(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home, plugin_source_root, _ = scoped_fixture(root)

            code, stdout, stderr = self.run_cli(
                [
                    "model-inference",
                    "invoke",
                    "--home",
                    str(app_home),
                    "--caller-plugin-id",
                    SCOPED_MODEL_CALLER_PLUGIN_ID,
                    "--provider-id",
                    SCOPED_MODEL_PROVIDER_ID,
                    "--model-id",
                    "deterministic.echo",
                    "--input-text",
                    "blocked cli",
                    "--plugin-source-root",
                    str(plugin_source_root),
                ]
            )

            self.assertEqual(code, 1)
            self.assertEqual(stderr, "")
            self.assertIn("Model inference: admission_denied", stdout)
            self.assertIn("scoped model authority grant required", stdout)
            self.assertIn("trace_state: recorded", stdout)
            self.assertIn("output_text: none", stdout)

    def test_model_inference_invoke_rejects_empty_input_before_home_creation(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"

            code, stdout, stderr = self.run_cli(
                [
                    "model-inference",
                    "invoke",
                    "--home",
                    str(app_home),
                    "--caller-plugin-id",
                    SCOPED_MODEL_CALLER_PLUGIN_ID,
                    "--provider-id",
                    SCOPED_MODEL_PROVIDER_ID,
                    "--model-id",
                    "deterministic.echo",
                    "--input-text",
                    " ",
                ]
            )

            self.assertEqual(code, 1)
            self.assertEqual(stdout, "")
            self.assertIn("model input text must be non-empty.", stderr)
            self.assertFalse(app_home.exists())

    def test_model_inference_invoke_returns_nonzero_for_trace_failure(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"
            result = LocalModelInferenceInvocationResult(
                app_home=app_home,
                invocation_state="succeeded",
                invocation_reason="provider handler returned a JSON object.",
                command_name="kernel.capability_invocations.invoke",
                command_origin="local.cli",
                caller_plugin_id=SCOPED_MODEL_CALLER_PLUGIN_ID,
                requested_provider_id=SCOPED_MODEL_PROVIDER_ID,
                selected_provider_id=SCOPED_MODEL_PROVIDER_ID,
                selected_provider_plugin_id="ai.branespace.fixture.scoped_model_provider",
                selected_model_id="deterministic.echo",
                provider_error_type=None,
                provider_error_reason=None,
                response_error=None,
                trace_state="failed",
                trace_reason="trace event could not be recorded.",
                trace_event_id=None,
                trace_event_sequence=None,
                text_outputs=("scoped: trace failed",),
            )

            with patch("branespace.app.cli.main.invoke_local_model_inference") as invoke:
                invoke.return_value = result
                code, stdout, stderr = self.run_cli(
                    [
                        "model-inference",
                        "invoke",
                        "--home",
                        str(app_home),
                        "--caller-plugin-id",
                        SCOPED_MODEL_CALLER_PLUGIN_ID,
                        "--provider-id",
                        SCOPED_MODEL_PROVIDER_ID,
                        "--model-id",
                        "deterministic.echo",
                        "--input-text",
                        "trace failure",
                    ]
                )

            self.assertEqual(code, 1)
            self.assertEqual(stderr, "")
            self.assertIn("Model inference: succeeded", stdout)
            self.assertIn("trace_state: failed", stdout)
            self.assertIn("scoped: trace failed", stdout)

    def test_capability_invocations_invoke_reports_success_response(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"
            plugin_source_root = PROJECT_ROOT / "plugins"
            init_code, init_stdout, init_stderr = self.run_cli(["init", "--home", str(app_home)])
            self.assertEqual(init_code, 0, init_stdout + init_stderr)
            self.assertEqual(init_stderr, "")
            self.install_enable_activate(
                app_home,
                "ai.branespace.system.provider_probe",
                plugin_source_root,
            )
            self.install_enable_activate(
                app_home,
                "ai.branespace.system.caller_probe",
                plugin_source_root,
            )

            code, stdout, stderr = self.run_cli(
                [
                    "capability-invocations",
                    "invoke",
                    "--home",
                    str(app_home),
                    "--caller-plugin-id",
                    "ai.branespace.system.caller_probe",
                    "--capability-name",
                    "system.provider_probe.observe",
                    "--payload-json",
                    "{}",
                    "--plugin-source-root",
                    str(plugin_source_root),
                ]
            )

            self.assertEqual(code, 0)
            self.assertEqual(stderr, "")
            self.assertIn("Capability invocation: succeeded", stdout)
            self.assertIn("reason: provider handler returned a JSON object.", stdout)
            self.assertIn("command_origin: local.cli", stdout)
            self.assertIn(
                "selected_provider_id: ai.branespace.system.provider_probe.default",
                stdout,
            )
            self.assertIn("provider_error_type: none", stdout)
            self.assertIn("response_error: none", stdout)
            self.assertIn('response_data_json: {"probe":"system.provider_probe"}', stdout)
            self.assertIn("trace_state: recorded", stdout)
            self.assertIn("trace_reason: trace event recorded.", stdout)
            self.assertRegex(stdout, r"trace_event_id: [0-9a-f-]{36}")
            self.assertRegex(stdout, r"(?m)^trace_event_sequence: [1-9][0-9]*$")
            _, event_types = lifecycle_records_and_event_types(app_home)
            self.assertEqual(event_types[-1], CAPABILITY_INVOCATION_TRACED_EVENT_TYPE)

    def test_capability_invocations_invoke_model_infer_declared_authority_denies_generic_grant(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home, plugin_source_root, call_log_path = scoped_fixture(root)
            grant_code, grant_stdout, grant_stderr = self.run_cli(
                [
                    "permission-grants",
                    "grant",
                    "--home",
                    str(app_home),
                    "--caller-plugin-id",
                    SCOPED_MODEL_CALLER_PLUGIN_ID,
                    "--capability-name",
                    MODEL_INFER_CAPABILITY_NAME,
                    "--risk-class",
                    "high",
                ]
            )
            self.assertEqual(grant_code, 0, grant_stdout + grant_stderr)
            self.assertEqual(grant_stderr, "")

            code, stdout, stderr = self.run_cli(
                [
                    "capability-invocations",
                    "invoke",
                    "--home",
                    str(app_home),
                    "--caller-plugin-id",
                    SCOPED_MODEL_CALLER_PLUGIN_ID,
                    "--capability-name",
                    MODEL_INFER_CAPABILITY_NAME,
                    "--provider-id",
                    SCOPED_MODEL_PROVIDER_ID,
                    "--payload-json",
                    dumps(model_request("blocked cli")),
                    "--plugin-source-root",
                    str(plugin_source_root),
                ]
            )

            self.assertEqual(code, 0)
            self.assertEqual(stderr, "")
            self.assertIn("Capability invocation: admission_denied", stdout)
            self.assertIn("scoped model authority grant required", stdout)
            self.assertIn(f"selected_provider_id: {SCOPED_MODEL_PROVIDER_ID}", stdout)
            self.assertIn("trace_state: recorded", stdout)
            self.assertFalse(call_log_path.exists())

    def test_capability_invocations_invoke_permission_gate_denies_before_grant_with_trace(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"
            plugin_source_root = PROJECT_ROOT / "plugins"
            init_code, init_stdout, init_stderr = self.run_cli(["init", "--home", str(app_home)])
            self.assertEqual(init_code, 0, init_stdout + init_stderr)
            self.assertEqual(init_stderr, "")
            self.install_enable_activate_permission_gate_plugins(app_home, plugin_source_root)

            code, stdout, stderr = self.run_cli(
                [
                    "capability-invocations",
                    "invoke",
                    "--home",
                    str(app_home),
                    "--caller-plugin-id",
                    PERMISSION_GATE_CALLER_PLUGIN_ID,
                    "--capability-name",
                    PERMISSION_GATE_CAPABILITY_NAME,
                    "--provider-id",
                    PERMISSION_GATE_PROVIDER_ID,
                    "--payload-json",
                    "{}",
                    "--plugin-source-root",
                    str(plugin_source_root),
                ]
            )

            self.assertEqual(code, 0)
            self.assertEqual(stderr, "")
            self.assertIn("Capability invocation: admission_denied", stdout)
            self.assertIn(f"selected_provider_id: {PERMISSION_GATE_PROVIDER_ID}", stdout)
            self.assertIn("selected_risk_class: high", stdout)
            self.assertIn("risk class high requires an explicit grant.", stdout)
            self.assertIn("trace_state: recorded", stdout)
            _, event_types = lifecycle_records_and_event_types(app_home)
            self.assertIn(CAPABILITY_INVOCATION_TRACED_EVENT_TYPE, event_types)

    def test_capability_invocations_invoke_permission_gate_succeeds_after_cli_grant(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"
            plugin_source_root = PROJECT_ROOT / "plugins"
            init_code, init_stdout, init_stderr = self.run_cli(["init", "--home", str(app_home)])
            self.assertEqual(init_code, 0, init_stdout + init_stderr)
            self.assertEqual(init_stderr, "")
            self.install_enable_activate_permission_gate_plugins(app_home, plugin_source_root)

            grant_code, grant_stdout, grant_stderr = self.run_cli(
                [
                    "permission-grants",
                    "grant",
                    "--home",
                    str(app_home),
                    "--caller-plugin-id",
                    PERMISSION_GATE_CALLER_PLUGIN_ID,
                    "--capability-name",
                    PERMISSION_GATE_CAPABILITY_NAME,
                    "--risk-class",
                    "high",
                ]
            )
            self.assertEqual(grant_code, 0, grant_stdout + grant_stderr)
            self.assertEqual(grant_stderr, "")
            self.assertIn("Granted permission", grant_stdout)
            self.assertIn("already_granted: no", grant_stdout)

            code, stdout, stderr = self.run_cli(
                [
                    "capability-invocations",
                    "invoke",
                    "--home",
                    str(app_home),
                    "--caller-plugin-id",
                    PERMISSION_GATE_CALLER_PLUGIN_ID,
                    "--capability-name",
                    PERMISSION_GATE_CAPABILITY_NAME,
                    "--provider-id",
                    PERMISSION_GATE_PROVIDER_ID,
                    "--payload-json",
                    "{}",
                    "--plugin-source-root",
                    str(plugin_source_root),
                ]
            )

            self.assertEqual(code, 0)
            self.assertEqual(stderr, "")
            self.assertIn("Capability invocation: succeeded", stdout)
            self.assertIn("selected_risk_class: high", stdout)
            self.assertIn(f"selected_provider_id: {PERMISSION_GATE_PROVIDER_ID}", stdout)
            self.assertIn("response_data_json:", stdout)
            self.assertIn('"permission_gate":"granted"', stdout)
            self.assertIn('"probe":"system.permission_gate_probe"', stdout)
            self.assertIn("trace_state: recorded", stdout)
            _, event_types = lifecycle_records_and_event_types(app_home)
            self.assertIn(CAPABILITY_INVOCATION_TRACED_EVENT_TYPE, event_types)

    def test_capability_invocations_invoke_permission_gate_denies_after_revoke_with_trace(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"
            plugin_source_root = PROJECT_ROOT / "plugins"
            init_code, init_stdout, init_stderr = self.run_cli(["init", "--home", str(app_home)])
            self.assertEqual(init_code, 0, init_stdout + init_stderr)
            self.assertEqual(init_stderr, "")
            self.install_enable_activate_permission_gate_plugins(app_home, plugin_source_root)

            grant_code, grant_stdout, grant_stderr = self.run_cli(
                [
                    "permission-grants",
                    "grant",
                    "--home",
                    str(app_home),
                    "--caller-plugin-id",
                    PERMISSION_GATE_CALLER_PLUGIN_ID,
                    "--capability-name",
                    PERMISSION_GATE_CAPABILITY_NAME,
                    "--risk-class",
                    "high",
                ]
            )
            self.assertEqual(grant_code, 0, grant_stdout + grant_stderr)
            self.assertEqual(grant_stderr, "")

            revoke_code, revoke_stdout, revoke_stderr = self.run_cli(
                [
                    "permission-grants",
                    "revoke",
                    "--home",
                    str(app_home),
                    "--caller-plugin-id",
                    PERMISSION_GATE_CALLER_PLUGIN_ID,
                    "--capability-name",
                    PERMISSION_GATE_CAPABILITY_NAME,
                    "--risk-class",
                    "high",
                    "--actor-id",
                    "local-user",
                ]
            )
            self.assertEqual(revoke_code, 0, revoke_stdout + revoke_stderr)
            self.assertEqual(revoke_stderr, "")

            code, stdout, stderr = self.run_cli(
                [
                    "capability-invocations",
                    "invoke",
                    "--home",
                    str(app_home),
                    "--caller-plugin-id",
                    PERMISSION_GATE_CALLER_PLUGIN_ID,
                    "--capability-name",
                    PERMISSION_GATE_CAPABILITY_NAME,
                    "--provider-id",
                    PERMISSION_GATE_PROVIDER_ID,
                    "--payload-json",
                    "{}",
                    "--plugin-source-root",
                    str(plugin_source_root),
                ]
            )

            self.assertEqual(code, 0)
            self.assertEqual(stderr, "")
            self.assertIn("Capability invocation: admission_denied", stdout)
            self.assertIn("selected_risk_class: high", stdout)
            self.assertIn("trace_state: recorded", stdout)
            _, event_types = lifecycle_records_and_event_types(app_home)
            self.assertEqual(event_types.count("kernel.permission.revoked"), 1)
            self.assertIn(CAPABILITY_INVOCATION_TRACED_EVENT_TYPE, event_types)

    def test_capability_invocations_invoke_rejects_invalid_json_before_home_creation(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"

            code, stdout, stderr = self.run_cli(
                [
                    "capability-invocations",
                    "invoke",
                    "--home",
                    str(app_home),
                    "--caller-plugin-id",
                    "ai.branespace.system.caller_probe",
                    "--capability-name",
                    "system.provider_probe.observe",
                    "--payload-json",
                    "{invalid",
                ]
            )

            self.assertEqual(code, 1)
            self.assertEqual(stdout, "")
            self.assertIn("payload_json must be valid JSON.", stderr)
            self.assertFalse(app_home.exists())

    def test_capability_invocations_invoke_rejects_oversized_integer_before_home_creation(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"
            payload_json = '{"n":' + ("9" * 5_000) + "}"

            code, stdout, stderr = self.run_cli(
                [
                    "capability-invocations",
                    "invoke",
                    "--home",
                    str(app_home),
                    "--caller-plugin-id",
                    "ai.branespace.system.caller_probe",
                    "--capability-name",
                    "system.provider_probe.observe",
                    "--payload-json",
                    payload_json,
                ]
            )

            self.assertEqual(code, 1)
            self.assertEqual(stdout, "")
            self.assertIn("payload_json must be valid JSON.", stderr)
            self.assertNotIn("99999999999999999999", stderr)
            self.assertFalse(app_home.exists())

    def test_capability_invocations_invoke_rejects_duplicate_json_members(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"

            code, stdout, stderr = self.run_cli(
                [
                    "capability-invocations",
                    "invoke",
                    "--home",
                    str(app_home),
                    "--caller-plugin-id",
                    "ai.branespace.system.caller_probe",
                    "--capability-name",
                    "system.provider_probe.observe",
                    "--payload-json",
                    '{"api_key":"raw-secret","api_key":{"$secret_ref":"os:test"}}',
                ]
            )

            self.assertEqual(code, 1)
            self.assertEqual(stdout, "")
            self.assertIn("payload_json must be valid JSON.", stderr)
            self.assertNotIn("raw-secret", stderr)
            self.assertFalse(app_home.exists())

    def test_capability_invocations_invoke_rejects_non_object_json_before_home_creation(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"

            code, stdout, stderr = self.run_cli(
                [
                    "capability-invocations",
                    "invoke",
                    "--home",
                    str(app_home),
                    "--caller-plugin-id",
                    "ai.branespace.system.caller_probe",
                    "--capability-name",
                    "system.provider_probe.observe",
                    "--payload-json",
                    "[]",
                ]
            )

            self.assertEqual(code, 0)
            self.assertEqual(stderr, "")
            self.assertIn("Capability invocation: payload_invalid", stdout)
            self.assertIn("reason: payload must be a JSON object.", stdout)
            self.assertIn("response_data_json: none", stdout)
            self.assertIn("trace_state: skipped", stdout)
            self.assertIn("trace_reason: invocation was not trace-eligible.", stdout)
            self.assertIn("trace_event_id: none", stdout)
            self.assertIn("trace_event_sequence: none", stdout)
            self.assertFalse(app_home.exists())

    def test_capability_invocations_invoke_returns_nonzero_for_trace_failure(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"
            traced_result = CapabilityProviderTracedInvocationResult(
                invocation_result=CapabilityProviderInvocationResult(
                    app_home=app_home,
                    command_name="branespace capability-invocations invoke",
                    command_origin="local.cli",
                    command_allowed=True,
                    command_reason="command origin allowed.",
                    caller_plugin_id="ai.branespace.system.caller_probe",
                    capability_name="system.provider_probe.observe",
                    requested_provider_id=None,
                    invocation_state="succeeded",
                    invocation_reason="provider handler returned a JSON object.",
                    preparation=None,
                    request_envelope=CapabilityInvocationRequestEnvelope(
                        invocation_id="trace-failure-success",
                        command_name="branespace capability-invocations invoke",
                        command_origin="local.cli",
                        caller_plugin_id="ai.branespace.system.caller_probe",
                        capability_name="system.provider_probe.observe",
                        requested_provider_id=None,
                        selected_provider_id="ai.branespace.system.provider_probe.default",
                        selected_provider_plugin_id="ai.branespace.system.provider_probe",
                        selected_capability_name="system.provider_probe.observe",
                        selected_risk_class="low",
                        payload={},
                    ),
                    response_envelope=CapabilityInvocationResponseEnvelope(
                        invocation_id="trace-failure-success",
                        provider_id="ai.branespace.system.provider_probe.default",
                        provider_plugin_id="ai.branespace.system.provider_probe",
                        capability_name="system.provider_probe.observe",
                        data={"probe": "system.provider_probe"},
                    ),
                    provider_error_type=None,
                    provider_error_reason=None,
                    response_error=None,
                ),
                trace_state="failed",
                trace_reason="trace event could not be recorded.",
                trace_event_id=None,
                trace_event_sequence=None,
            )

            with patch(
                "branespace.app.cli.main.invoke_capability_provider_with_trace",
                return_value=traced_result,
            ):
                code, stdout, stderr = self.run_cli(
                    [
                        "capability-invocations",
                        "invoke",
                        "--home",
                        str(app_home),
                        "--caller-plugin-id",
                        "ai.branespace.system.caller_probe",
                        "--capability-name",
                        "system.provider_probe.observe",
                        "--payload-json",
                        "{}",
                    ]
                )

            self.assertEqual(code, 1)
            self.assertEqual(stderr, "")
            self.assertIn("Capability invocation: succeeded", stdout)
            self.assertIn("reason: provider handler returned a JSON object.", stdout)
            self.assertIn("provider_error_type: none", stdout)
            self.assertIn("provider_error_reason: none", stdout)
            self.assertIn("response_error: none", stdout)
            self.assertIn('response_data_json: {"probe":"system.provider_probe"}', stdout)
            self.assertIn("trace_state: failed", stdout)
            self.assertIn("trace_reason: trace event could not be recorded.", stdout)
            self.assertIn("trace_event_id: none", stdout)
            self.assertIn("trace_event_sequence: none", stdout)

    def test_capability_invocations_invoke_does_not_accept_command_origin(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"

            code, stdout, stderr = self.run_cli(
                [
                    "capability-invocations",
                    "invoke",
                    "--home",
                    str(app_home),
                    "--caller-plugin-id",
                    "ai.branespace.system.caller_probe",
                    "--capability-name",
                    "system.provider_probe.observe",
                    "--payload-json",
                    "{}",
                    "--command-origin",
                    "local.http",
                ]
            )

            self.assertEqual(code, 2)
            self.assertEqual(stdout, "")
            self.assertIn("unrecognized arguments: --command-origin local.http", stderr)
            self.assertFalse(app_home.exists())

    def test_capability_invocations_traces_lists_typed_trace_without_payload_data(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"
            plugin_source_root = PROJECT_ROOT / "plugins"
            init_code, init_stdout, init_stderr = self.run_cli(["init", "--home", str(app_home)])
            self.assertEqual(init_code, 0, init_stdout + init_stderr)
            self.assertEqual(init_stderr, "")
            self.install_enable_activate(
                app_home,
                "ai.branespace.system.provider_probe",
                plugin_source_root,
            )
            self.install_enable_activate(
                app_home,
                "ai.branespace.system.caller_probe",
                plugin_source_root,
            )
            invoke_code, invoke_stdout, invoke_stderr = self.run_cli(
                [
                    "capability-invocations",
                    "invoke",
                    "--home",
                    str(app_home),
                    "--plugin-source-root",
                    str(plugin_source_root),
                    "--caller-plugin-id",
                    "ai.branespace.system.caller_probe",
                    "--capability-name",
                    "system.provider_probe.observe",
                    "--payload-json",
                    '{"message":"secret payload should not print"}',
                ]
            )
            self.assertEqual(invoke_code, 0, invoke_stdout + invoke_stderr)

            code, stdout, stderr = self.run_cli(
                [
                    "capability-invocations",
                    "traces",
                    "--home",
                    str(app_home),
                ]
            )

        self.assertEqual(code, 0, stdout + stderr)
        self.assertEqual(stderr, "")
        self.assertIn("Capability invocation traces: 1", stdout)
        self.assertIn("database_error: none", stdout)
        self.assertIn("caller_plugin_id: ai.branespace.system.caller_probe", stdout)
        self.assertIn("capability: system.provider_probe.observe", stdout)
        self.assertIn(
            "selected_provider_id: ai.branespace.system.provider_probe.default",
            stdout,
        )
        self.assertIn("payload_persisted: no", stdout)
        self.assertIn("response_data_persisted: no", stdout)
        self.assertIn("invalid_traces: none", stdout)
        self.assertNotIn("secret payload should not print", stdout)
        self.assertNotIn("response_data_json", stdout)

    def test_capability_invocations_traces_missing_database_exits_zero_without_creating_database(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"

            code, stdout, stderr = self.run_cli(
                [
                    "capability-invocations",
                    "traces",
                    "--home",
                    str(app_home),
                ]
            )

            self.assertEqual(code, 0, stdout + stderr)
            self.assertEqual(stderr, "")
            self.assertIn("Capability invocation traces: 0", stdout)
            self.assertIn("database_error: database does not exist.", stdout)
            self.assertFalse(database_path(app_home).exists())

    def test_capability_invocations_traces_rejects_invalid_limit_and_plugin_source_root(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"
            init_code, init_stdout, init_stderr = self.run_cli(["init", "--home", str(app_home)])
            self.assertEqual(init_code, 0, init_stdout + init_stderr)
            self.assertEqual(init_stderr, "")

            code, stdout, stderr = self.run_cli(
                [
                    "capability-invocations",
                    "traces",
                    "--home",
                    str(app_home),
                    "--limit",
                    "0",
                ]
            )
            self.assertEqual(code, 1, stdout + stderr)
            self.assertEqual(stdout, "")
            self.assertIn("limit must be between 1 and 100", stderr)

            code, stdout, stderr = self.run_cli(
                [
                    "capability-invocations",
                    "traces",
                    "--home",
                    str(app_home),
                    "--plugin-source-root",
                    str(PROJECT_ROOT / "plugins"),
                ]
            )
            self.assertEqual(code, 2, stdout + stderr)
            self.assertEqual(stdout, "")
            self.assertIn("unrecognized arguments: --plugin-source-root", stderr)

    def test_capability_invocations_traces_prints_invalid_trace_without_raw_payload(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"
            init_code, init_stdout, init_stderr = self.run_cli(["init", "--home", str(app_home)])
            self.assertEqual(init_code, 0, init_stdout + init_stderr)
            self.assertEqual(init_stderr, "")
            with closing(connect_database(database_path(app_home))) as connection:
                SQLiteEventStore(connection).append(
                    event_type=CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,
                    actor_id="ai.branespace.system.caller_probe",
                    source=CAPABILITY_INVOCATION_TRACE_EVENT_SOURCE,
                    payload={"schema_version": 1, "unexpected_field": "never-print-this"},
                )

            code, stdout, stderr = self.run_cli(
                [
                    "capability-invocations",
                    "traces",
                    "--home",
                    str(app_home),
                ]
            )

        self.assertEqual(code, 0, stdout + stderr)
        self.assertEqual(stderr, "")
        self.assertIn("Capability invocation traces: 0", stdout)
        self.assertIn("invalid_trace_count: 1", stdout)
        self.assertIn("invalid_traces:", stdout)
        self.assertIn("error: trace payload fields do not match schema.", stdout)
        self.assertNotIn("never-print-this", stdout)
        self.assertNotIn("raw_secret", stdout)

    def test_capability_invocations_traces_prints_row_level_invalid_trace_without_raw_payload(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"
            init_code, init_stdout, init_stderr = self.run_cli(["init", "--home", str(app_home)])
            self.assertEqual(init_code, 0, init_stdout + init_stderr)
            self.assertEqual(init_stderr, "")
            event_id = "row-level-invalid-trace-event"
            raw_payload_json = (
                '{"token":"never-print-this","response":"provider-response-should-not-print"}'
            )
            with closing(connect_database(database_path(app_home))) as connection:
                connection.execute(
                    """
                    INSERT INTO events (id, event_type, actor_id, source, payload_json)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    (
                        event_id,
                        CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,
                        "ai.branespace.system.caller_probe",
                        CAPABILITY_INVOCATION_TRACE_EVENT_SOURCE,
                        raw_payload_json,
                    ),
                )
                row = connection.execute(
                    """
                    SELECT sequence, created_at
                    FROM events
                    WHERE id = ?
                    """,
                    (event_id,),
                ).fetchone()

            code, stdout, stderr = self.run_cli(
                [
                    "capability-invocations",
                    "traces",
                    "--home",
                    str(app_home),
                ]
            )

        self.assertEqual(code, 0, stdout + stderr)
        self.assertEqual(stderr, "")
        self.assertIn("Capability invocation traces: 0", stdout)
        self.assertIn("returned_count: 1", stdout)
        self.assertIn("invalid_trace_count: 1", stdout)
        self.assertIn(f"  - sequence: {row['sequence']}", stdout)
        self.assertIn(f"    event_id: {event_id}", stdout)
        self.assertIn(f"    created_at: {row['created_at']}", stdout)
        self.assertIn("error: payload must not contain raw secret values.", stdout)
        self.assertNotIn("Traceback", stdout)
        self.assertNotIn("Traceback", stderr)
        self.assertNotIn("never-print-this", stdout)
        self.assertNotIn("provider-response-should-not-print", stdout)
        self.assertNotIn("token", stdout)
        self.assertNotIn(raw_payload_json, stdout)

    def test_capability_bindings_inspect_reports_explicit_provider_binding(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = root / ".branespace"
            plugin_source_root = root / "plugins"
            write_cli_binding_provider_fixture(plugin_source_root)
            init_code, init_stdout, init_stderr = self.run_cli(["init", "--home", str(app_home)])
            self.assertEqual(init_code, 0, init_stdout + init_stderr)
            self.assertEqual(init_stderr, "")
            self.install_enable_activate(
                app_home,
                CLI_BINDING_PROVIDER_PLUGIN_ID,
                plugin_source_root,
            )

            code, stdout, stderr = self.run_cli(
                [
                    "capability-bindings",
                    "inspect",
                    "--home",
                    str(app_home),
                    "--capability-name",
                    CLI_BINDING_CAPABILITY_NAME,
                    "--provider-id",
                    CLI_BINDING_PROVIDER_ID,
                    "--plugin-source-root",
                    str(plugin_source_root),
                ]
            )

            self.assertEqual(code, 0)
            self.assertEqual(stderr, "")
            self.assertIn("Capability binding plan: ready", stdout)
            self.assertIn("reason: all required capability roles are bound.", stdout)
            self.assertIn("binding_count: 1", stdout)
            self.assertIn(f"  capability: {CLI_BINDING_CAPABILITY_NAME}", stdout)
            self.assertIn("    required: yes", stdout)
            self.assertIn("    binding_state: selected", stdout)
            self.assertIn("    reason: explicit provider matched capability.", stdout)
            self.assertIn(f"    requested_provider_id: {CLI_BINDING_PROVIDER_ID}", stdout)
            self.assertIn(f"    selected_provider_id: {CLI_BINDING_PROVIDER_ID}", stdout)
            self.assertIn(
                f"    selected_provider_plugin_id: {CLI_BINDING_PROVIDER_PLUGIN_ID}",
                stdout,
            )
            self.assertIn("    selected_risk_class: low", stdout)
            self.assertIn("source_error_count: 0", stdout)
            self.assertIn("runtime_failed_import_count: 0", stdout)

    def test_capability_bindings_inspect_blocks_unbound_required_provider(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = root / ".branespace"
            plugin_source_root = root / "plugins"
            write_cli_binding_provider_fixture(plugin_source_root)
            init_code, init_stdout, init_stderr = self.run_cli(["init", "--home", str(app_home)])
            self.assertEqual(init_code, 0, init_stdout + init_stderr)
            self.assertEqual(init_stderr, "")
            self.install_enable_activate(
                app_home,
                CLI_BINDING_PROVIDER_PLUGIN_ID,
                plugin_source_root,
            )

            code, stdout, stderr = self.run_cli(
                [
                    "capability-bindings",
                    "inspect",
                    "--home",
                    str(app_home),
                    "--capability-name",
                    CLI_BINDING_CAPABILITY_NAME,
                    "--plugin-source-root",
                    str(plugin_source_root),
                ]
            )

            self.assertEqual(code, 0)
            self.assertEqual(stderr, "")
            self.assertIn("Capability binding plan: blocked", stdout)
            self.assertIn("reason: one or more capability roles could not be bound.", stdout)
            self.assertIn("    binding_state: unbound_required", stdout)
            self.assertIn(
                "    reason: required capability role has available providers but no binding.",
                stdout,
            )
            self.assertIn("    selected_provider_id: none", stdout)

    def test_capability_bindings_inspect_accepts_multi_role_requirements_json(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = root / ".branespace"
            plugin_source_root = root / "plugins"
            write_cli_binding_provider_fixture(plugin_source_root)
            init_code, init_stdout, init_stderr = self.run_cli(["init", "--home", str(app_home)])
            self.assertEqual(init_code, 0, init_stdout + init_stderr)
            self.assertEqual(init_stderr, "")
            self.install_enable_activate(
                app_home,
                CLI_BINDING_PROVIDER_PLUGIN_ID,
                plugin_source_root,
            )
            requirements_json = dumps(
                [
                    {
                        "capability_name": CLI_BINDING_CAPABILITY_NAME,
                        "provider_id": CLI_BINDING_PROVIDER_ID,
                    },
                    {
                        "capability_name": CLI_BINDING_AUDITOR_CAPABILITY_NAME,
                        "required": False,
                    },
                ]
            )

            code, stdout, stderr = self.run_cli(
                [
                    "capability-bindings",
                    "inspect",
                    "--home",
                    str(app_home),
                    "--requirements-json",
                    requirements_json,
                    "--plugin-source-root",
                    str(plugin_source_root),
                ]
            )

            self.assertEqual(code, 0)
            self.assertEqual(stderr, "")
            self.assertIn("Capability binding plan: ready", stdout)
            self.assertIn("binding_count: 2", stdout)
            self.assertIn(f"  capability: {CLI_BINDING_CAPABILITY_NAME}", stdout)
            self.assertIn("    binding_state: selected", stdout)
            self.assertIn(f"    selected_provider_id: {CLI_BINDING_PROVIDER_ID}", stdout)
            self.assertIn(f"  capability: {CLI_BINDING_AUDITOR_CAPABILITY_NAME}", stdout)
            self.assertIn("    required: no", stdout)
            self.assertIn("    binding_state: omitted", stdout)
            self.assertIn("    reason: optional capability role was not explicitly bound.", stdout)

    def test_capability_bindings_inspect_reports_missing_database_unavailable(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")
            plugin_source_root = PROJECT_ROOT / "plugins"

            code, stdout, stderr = self.run_cli(
                [
                    "capability-bindings",
                    "inspect",
                    "--home",
                    str(app_home),
                    "--capability-name",
                    CLI_BINDING_CAPABILITY_NAME,
                    "--provider-id",
                    CLI_BINDING_PROVIDER_ID,
                    "--plugin-source-root",
                    str(plugin_source_root),
                ]
            )

            self.assertEqual(code, 0)
            self.assertEqual(stderr, "")
            self.assertIn("Capability binding plan: unavailable", stdout)
            self.assertIn("reason: database unavailable (database missing)", stdout)
            self.assertIn("binding_count: 0", stdout)
            self.assertFalse(database_path(app_home).exists())

    def test_capability_bindings_inspect_rejects_invalid_input(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"

            code, stdout, stderr = self.run_cli(
                [
                    "capability-bindings",
                    "inspect",
                    "--home",
                    str(app_home),
                    "--capability-name",
                    " padded ",
                ]
            )

            self.assertEqual(code, 1)
            self.assertEqual(stdout, "")
            self.assertIn("capability_name must not be empty or padded.", stderr)
            self.assertFalse(app_home.exists())

    def test_capability_bindings_inspect_rejects_invalid_requirements_json(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"

            invalid_values = (
                "{}",
                dumps([{"capability_name": CLI_BINDING_CAPABILITY_NAME, "extra": True}]),
                dumps([{"capability_name": CLI_BINDING_CAPABILITY_NAME, "required": "yes"}]),
            )
            for requirements_json in invalid_values:
                with self.subTest(requirements_json=requirements_json):
                    code, stdout, stderr = self.run_cli(
                        [
                            "capability-bindings",
                            "inspect",
                            "--home",
                            str(app_home),
                            "--requirements-json",
                            requirements_json,
                        ]
                    )

                    self.assertEqual(code, 1)
                    self.assertEqual(stdout, "")
                    self.assertIn("requirements-json", stderr)
                    self.assertFalse(app_home.exists())

    def test_capability_bindings_inspect_rejects_ambiguous_requirement_sources(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"

            code, stdout, stderr = self.run_cli(
                [
                    "capability-bindings",
                    "inspect",
                    "--home",
                    str(app_home),
                    "--capability-name",
                    CLI_BINDING_CAPABILITY_NAME,
                    "--requirements-json",
                    "[]",
                ]
            )

            self.assertEqual(code, 1)
            self.assertEqual(stdout, "")
            self.assertIn(
                "provide either --capability-name or --requirements-json, not both.",
                stderr,
            )
            self.assertFalse(app_home.exists())

    def test_capability_bindings_help_describes_read_only_inspection(self) -> None:
        code, stdout, stderr = self.run_cli(["capability-bindings", "--help"])

        self.assertEqual(code, 0)
        self.assertEqual(stderr, "")
        self.assertIn("Inspect deterministic capability role bindings.", stdout)
        self.assertIn("inspect", stdout)

    def test_capability_routes_inspect_reports_selected_probe_provider(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"
            plugin_source_root = PROJECT_ROOT / "plugins"
            init_code, init_stdout, init_stderr = self.run_cli(["init", "--home", str(app_home)])
            self.assertEqual(init_code, 0, init_stdout + init_stderr)
            self.assertEqual(init_stderr, "")
            self.install_enable_activate(
                app_home,
                "ai.branespace.system.provider_probe",
                plugin_source_root,
            )

            code, stdout, stderr = self.run_cli(
                [
                    "capability-routes",
                    "inspect",
                    "--home",
                    str(app_home),
                    "--capability-name",
                    "system.provider_probe.observe",
                    "--plugin-source-root",
                    str(plugin_source_root),
                ]
            )

            self.assertEqual(code, 0)
            self.assertEqual(stderr, "")
            self.assertIn("Capability route: selected", stdout)
            self.assertIn("reason: exactly one provider matched capability.", stdout)
            self.assertIn(
                "selected_provider_id: ai.branespace.system.provider_probe.default",
                stdout,
            )
            self.assertIn("selected_risk_class: low", stdout)
            self.assertIn("provider_omitted_count: 0", stdout)

    def test_capability_routes_inspect_reports_source_discovery_unavailable(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = root / ".branespace"
            plugin_source_root = root / "plugin-sources"
            manifest_path = plugin_source_root / "broken" / "plugin.json"
            manifest_path.parent.mkdir(parents=True, exist_ok=True)
            manifest_path.write_text("[]\n", encoding="utf-8")
            init_code, init_stdout, init_stderr = self.run_cli(["init", "--home", str(app_home)])
            self.assertEqual(init_code, 0, init_stdout + init_stderr)
            self.assertEqual(init_stderr, "")

            code, stdout, stderr = self.run_cli(
                [
                    "capability-routes",
                    "inspect",
                    "--home",
                    str(app_home),
                    "--capability-name",
                    "system.provider_probe.observe",
                    "--plugin-source-root",
                    str(plugin_source_root),
                ]
            )

            self.assertEqual(code, 0)
            self.assertEqual(stderr, "")
            self.assertIn("Capability route: unavailable", stdout)
            self.assertIn(
                "reason: source discovery unavailable "
                "(source_error_count=1, source_conflict_count=0)",
                stdout,
            )
            self.assertIn("source_error_count: 1", stdout)
            self.assertIn("source_conflict_count: 0", stdout)

    def test_capability_routes_inspect_reports_unavailable_missing_database(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = ensure_home(Path(tmpdir) / ".branespace")
            plugin_source_root = PROJECT_ROOT / "plugins"

            code, stdout, stderr = self.run_cli(
                [
                    "capability-routes",
                    "inspect",
                    "--home",
                    str(app_home),
                    "--capability-name",
                    "system.provider_probe.observe",
                    "--plugin-source-root",
                    str(plugin_source_root),
                ]
            )

            self.assertEqual(code, 0)
            self.assertEqual(stderr, "")
            self.assertIn("Capability route: unavailable", stdout)
            self.assertIn("reason: database unavailable (database missing)", stdout)
            self.assertFalse(database_path(app_home).exists())

    def test_capability_routes_inspect_rejects_invalid_input(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"

            code, stdout, stderr = self.run_cli(
                [
                    "capability-routes",
                    "inspect",
                    "--home",
                    str(app_home),
                    "--capability-name",
                    " padded ",
                ]
            )

            self.assertEqual(code, 1)
            self.assertEqual(stdout, "")
            self.assertIn("capability_name must not be empty or padded.", stderr)
            self.assertFalse(app_home.exists())

    def test_plugins_install_persists_lifecycle_record_and_event(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = root / ".branespace"
            plugin_source_root = root / "plugin-sources"
            manifest_path = plugin_source_root / "fixture.provider" / "plugin.json"
            write_manifest(
                manifest_path,
                plugin_id="ai.branespace.fixture.provider",
                name="Fixture Provider",
            )
            self.run_cli(["init", "--home", str(app_home)])

            code, stdout, stderr = self.run_cli(
                [
                    "plugins",
                    "install",
                    "ai.branespace.fixture.provider",
                    "--home",
                    str(app_home),
                    "--plugin-source-root",
                    str(plugin_source_root),
                ]
            )

            self.assertEqual(code, 0)
            self.assertEqual(stderr, "")
            self.assertIn("Installed plugin: ai.branespace.fixture.provider", stdout)
            self.assertIn("state: installed", stdout)
            self.assertIn("enabled: no", stdout)
            self.assertIn("activated: no", stdout)
            self.assertIn("runtime_loaded: no", stdout)
            records, event_types = lifecycle_records_and_event_types(app_home)
            self.assertEqual(len(records), 1)
            self.assertEqual(records[0].plugin_id, "ai.branespace.fixture.provider")
            self.assertEqual(records[0].name, "Fixture Provider")
            self.assertEqual(records[0].state, PluginLifecycleState.INSTALLED)
            self.assertEqual(records[0].source_root, str(plugin_source_root))
            self.assertEqual(records[0].manifest_path, str(manifest_path))
            self.assertEqual(event_types, ("kernel.plugin.installed",))

    def test_plugins_install_is_idempotent_without_duplicate_event(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = root / ".branespace"
            plugin_source_root = root / "plugin-sources"
            write_manifest(
                plugin_source_root / "fixture.provider" / "plugin.json",
                plugin_id="ai.branespace.fixture.provider",
                name="Fixture Provider",
            )
            self.run_cli(["init", "--home", str(app_home)])

            first_code, _, first_stderr = self.run_cli(
                [
                    "plugins",
                    "install",
                    "ai.branespace.fixture.provider",
                    "--home",
                    str(app_home),
                    "--plugin-source-root",
                    str(plugin_source_root),
                ]
            )
            second_code, second_stdout, second_stderr = self.run_cli(
                [
                    "plugins",
                    "install",
                    "ai.branespace.fixture.provider",
                    "--home",
                    str(app_home),
                    "--plugin-source-root",
                    str(plugin_source_root),
                ]
            )

            self.assertEqual(first_code, 0)
            self.assertEqual(first_stderr, "")
            self.assertEqual(second_code, 0)
            self.assertEqual(second_stderr, "")
            self.assertIn(
                "Plugin already installed: ai.branespace.fixture.provider",
                second_stdout,
            )
            records, event_types = lifecycle_records_and_event_types(app_home)
            self.assertEqual(len(records), 1)
            self.assertEqual(event_types, ("kernel.plugin.installed",))

    def test_plugins_install_replaces_changed_release_and_reports_new_state(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = root / ".branespace"
            plugin_source_root = root / "plugin-sources"
            manifest_path = plugin_source_root / "fixture.provider" / "plugin.json"
            write_manifest(
                manifest_path,
                plugin_id="ai.branespace.fixture.provider",
                name="Fixture Provider",
                version="0.1.0",
            )
            self.run_cli(["init", "--home", str(app_home)])
            first_code, _, first_stderr = self.run_cli(
                [
                    "plugins",
                    "install",
                    "ai.branespace.fixture.provider",
                    "--home",
                    str(app_home),
                    "--plugin-source-root",
                    str(plugin_source_root),
                ]
            )
            enable_code, _, enable_stderr = self.run_cli(
                [
                    "plugins",
                    "enable",
                    "ai.branespace.fixture.provider",
                    "--home",
                    str(app_home),
                ]
            )
            write_manifest(
                manifest_path,
                plugin_id="ai.branespace.fixture.provider",
                name="Fixture Provider",
                version="0.1.1",
            )

            replace_code, replace_stdout, replace_stderr = self.run_cli(
                [
                    "plugins",
                    "install",
                    "ai.branespace.fixture.provider",
                    "--home",
                    str(app_home),
                    "--plugin-source-root",
                    str(plugin_source_root),
                ]
            )

            self.assertEqual(first_code, 0)
            self.assertEqual(first_stderr, "")
            self.assertEqual(enable_code, 0)
            self.assertEqual(enable_stderr, "")
            self.assertEqual(replace_code, 0)
            self.assertEqual(replace_stderr, "")
            self.assertIn(
                "Replaced plugin release: ai.branespace.fixture.provider",
                replace_stdout,
            )
            self.assertIn("version: 0.1.1", replace_stdout)
            self.assertIn("state: installed", replace_stdout)
            self.assertIn("enabled: no", replace_stdout)
            self.assertIn("activated: no", replace_stdout)
            records, event_types = lifecycle_records_and_event_types(app_home)
            self.assertEqual(len(records), 1)
            self.assertEqual(records[0].version, "0.1.1")
            self.assertEqual(records[0].state, PluginLifecycleState.INSTALLED)
            self.assertEqual(
                event_types,
                (
                    "kernel.plugin.installed",
                    "kernel.plugin.enabled",
                    "kernel.plugin.release.replaced",
                ),
            )

    def test_plugins_install_requires_initialized_database_without_creating_home(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = root / ".branespace"
            plugin_source_root = root / "plugin-sources"
            write_manifest(
                plugin_source_root / "fixture.provider" / "plugin.json",
                plugin_id="ai.branespace.fixture.provider",
            )

            code, stdout, stderr = self.run_cli(
                [
                    "plugins",
                    "install",
                    "ai.branespace.fixture.provider",
                    "--home",
                    str(app_home),
                    "--plugin-source-root",
                    str(plugin_source_root),
                ]
            )

            self.assertEqual(code, 1)
            self.assertEqual(stdout, "")
            self.assertIn("Branespace home is not initialized", stderr)
            self.assertFalse(app_home.exists())

    def test_plugins_install_rejects_unclean_source_catalog_without_writing(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = root / ".branespace"
            plugin_source_root = root / "plugin-sources"
            invalid_manifest_path = plugin_source_root / "broken" / "plugin.json"
            invalid_manifest_path.parent.mkdir(parents=True)
            invalid_manifest_path.write_text("[]", encoding="utf-8")
            self.run_cli(["init", "--home", str(app_home)])

            code, stdout, stderr = self.run_cli(
                [
                    "plugins",
                    "install",
                    "ai.branespace.fixture.provider",
                    "--home",
                    str(app_home),
                    "--plugin-source-root",
                    str(plugin_source_root),
                ]
            )

            self.assertEqual(code, 1)
            self.assertEqual(stdout, "")
            self.assertIn("source catalog has errors", stderr)
            records, event_types = lifecycle_records_and_event_types(app_home)
            self.assertEqual(records, ())
            self.assertEqual(event_types, ())

    def test_plugins_install_rejects_missing_source_plugin_without_writing(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = root / ".branespace"
            plugin_source_root = root / "plugin-sources"
            write_manifest(
                plugin_source_root / "fixture.available" / "plugin.json",
                plugin_id="ai.branespace.fixture.available",
            )
            self.run_cli(["init", "--home", str(app_home)])

            code, stdout, stderr = self.run_cli(
                [
                    "plugins",
                    "install",
                    "ai.branespace.fixture.missing",
                    "--home",
                    str(app_home),
                    "--plugin-source-root",
                    str(plugin_source_root),
                ]
            )

            self.assertEqual(code, 1)
            self.assertEqual(stdout, "")
            self.assertIn("source plugin not found: ai.branespace.fixture.missing", stderr)
            records, event_types = lifecycle_records_and_event_types(app_home)
            self.assertEqual(records, ())
            self.assertEqual(event_types, ())

    def test_plugins_enable_persists_enabled_state_and_event(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = root / ".branespace"
            self.run_cli(["init", "--home", str(app_home)])
            install_lifecycle_record(app_home, plugin_id="ai.branespace.fixture.provider")

            code, stdout, stderr = self.run_cli(
                [
                    "plugins",
                    "enable",
                    "ai.branespace.fixture.provider",
                    "--home",
                    str(app_home),
                ]
            )

            self.assertEqual(code, 0)
            self.assertEqual(stderr, "")
            self.assertIn("Enabled plugin: ai.branespace.fixture.provider", stdout)
            self.assertIn("state: enabled", stdout)
            self.assertIn("enabled: yes", stdout)
            self.assertIn("activated: no", stdout)
            self.assertIn("runtime_loaded: no", stdout)
            records, event_types = lifecycle_records_and_event_types(app_home)
            self.assertEqual(len(records), 1)
            self.assertEqual(records[0].state, PluginLifecycleState.ENABLED)
            self.assertEqual(event_types, ("kernel.plugin.enabled",))

    def test_plugins_enable_is_idempotent_without_duplicate_event(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = root / ".branespace"
            self.run_cli(["init", "--home", str(app_home)])
            install_lifecycle_record(
                app_home,
                plugin_id="ai.branespace.fixture.provider",
                state=PluginLifecycleState.ENABLED,
            )

            code, stdout, stderr = self.run_cli(
                [
                    "plugins",
                    "enable",
                    "ai.branespace.fixture.provider",
                    "--home",
                    str(app_home),
                ]
            )

            self.assertEqual(code, 0)
            self.assertEqual(stderr, "")
            self.assertIn("Plugin already enabled: ai.branespace.fixture.provider", stdout)
            records, event_types = lifecycle_records_and_event_types(app_home)
            self.assertEqual(len(records), 1)
            self.assertEqual(records[0].state, PluginLifecycleState.ENABLED)
            self.assertEqual(event_types, ())

    def test_plugins_disable_persists_disabled_state_and_event(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = root / ".branespace"
            self.run_cli(["init", "--home", str(app_home)])
            install_lifecycle_record(
                app_home,
                plugin_id="ai.branespace.fixture.provider",
                state=PluginLifecycleState.ENABLED,
            )

            code, stdout, stderr = self.run_cli(
                [
                    "plugins",
                    "disable",
                    "ai.branespace.fixture.provider",
                    "--home",
                    str(app_home),
                ]
            )

            self.assertEqual(code, 0)
            self.assertEqual(stderr, "")
            self.assertIn("Disabled plugin: ai.branespace.fixture.provider", stdout)
            self.assertIn("state: disabled", stdout)
            self.assertIn("enabled: no", stdout)
            self.assertIn("activated: no", stdout)
            self.assertIn("runtime_loaded: no", stdout)
            records, event_types = lifecycle_records_and_event_types(app_home)
            self.assertEqual(len(records), 1)
            self.assertEqual(records[0].state, PluginLifecycleState.DISABLED)
            self.assertEqual(event_types, ("kernel.plugin.disabled",))

    def test_plugins_disable_installed_plugin_is_idempotent_without_event(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = root / ".branespace"
            self.run_cli(["init", "--home", str(app_home)])
            install_lifecycle_record(app_home, plugin_id="ai.branespace.fixture.provider")

            code, stdout, stderr = self.run_cli(
                [
                    "plugins",
                    "disable",
                    "ai.branespace.fixture.provider",
                    "--home",
                    str(app_home),
                ]
            )

            self.assertEqual(code, 0)
            self.assertEqual(stderr, "")
            self.assertIn("Plugin already disabled: ai.branespace.fixture.provider", stdout)
            records, event_types = lifecycle_records_and_event_types(app_home)
            self.assertEqual(len(records), 1)
            self.assertEqual(records[0].state, PluginLifecycleState.INSTALLED)
            self.assertEqual(event_types, ())

    def test_plugins_enable_missing_plugin_fails_without_event(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = root / ".branespace"
            self.run_cli(["init", "--home", str(app_home)])

            code, stdout, stderr = self.run_cli(
                [
                    "plugins",
                    "enable",
                    "ai.branespace.fixture.missing",
                    "--home",
                    str(app_home),
                ]
            )

            self.assertEqual(code, 1)
            self.assertEqual(stdout, "")
            self.assertIn("plugin is not installed: ai.branespace.fixture.missing", stderr)
            records, event_types = lifecycle_records_and_event_types(app_home)
            self.assertEqual(records, ())
            self.assertEqual(event_types, ())

    def test_plugins_enable_requires_initialized_database_without_creating_home(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = root / ".branespace"

            code, stdout, stderr = self.run_cli(
                [
                    "plugins",
                    "enable",
                    "ai.branespace.fixture.provider",
                    "--home",
                    str(app_home),
                ]
            )

            self.assertEqual(code, 1)
            self.assertEqual(stdout, "")
            self.assertIn("Branespace home is not initialized", stderr)
            self.assertFalse(app_home.exists())

    def test_plugins_preflight_reports_eligible_and_skipped_durable_plugins(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = root / ".branespace"
            plugin_source_root = root / "plugin-sources"
            enabled_manifest = plugin_source_root / "fixture.enabled" / "plugin.json"
            installed_manifest = plugin_source_root / "fixture.installed" / "plugin.json"
            write_manifest(
                enabled_manifest,
                plugin_id="ai.branespace.fixture.enabled",
                name="Enabled Plugin",
                entrypoints={"python": "fixture_runtime:Plugin"},
            )
            write_manifest(
                installed_manifest,
                plugin_id="ai.branespace.fixture.installed",
                name="Installed Plugin",
                entrypoints={"python": "fixture_runtime:Plugin"},
            )
            self.run_cli(["init", "--home", str(app_home)])
            install_lifecycle_record(
                app_home,
                plugin_id="ai.branespace.fixture.enabled",
                name="Enabled Plugin",
                state=PluginLifecycleState.ENABLED,
                source_root=str(plugin_source_root),
                manifest_path=str(enabled_manifest),
            )
            install_lifecycle_record(
                app_home,
                plugin_id="ai.branespace.fixture.installed",
                name="Installed Plugin",
                source_root=str(plugin_source_root),
                manifest_path=str(installed_manifest),
            )

            code, stdout, stderr = self.run_cli(
                [
                    "plugins",
                    "preflight",
                    "--home",
                    str(app_home),
                    "--plugin-source-root",
                    str(plugin_source_root),
                ]
            )

            self.assertEqual(code, 0)
            self.assertEqual(stderr, "")
            self.assertIn("Source manifests: 2 discovered, 0 invalid, 0 conflicts", stdout)
            self.assertIn("Lifecycle registry: 2 durable records", stdout)
            self.assertIn("Activation preflight: 1 eligible, 0 blocked, 1 skipped", stdout)
            self.assertIn("ai.branespace.fixture.enabled", stdout)
            self.assertIn("  name: Enabled Plugin", stdout)
            self.assertIn("  lifecycle_state: enabled", stdout)
            self.assertIn("  preflight: eligible", stdout)
            self.assertIn("  manifest_version: 0.1.0", stdout)
            self.assertIn(f"  manifest: {enabled_manifest}", stdout)
            self.assertIn("ai.branespace.fixture.installed", stdout)
            self.assertIn("  name: Installed Plugin", stdout)
            self.assertIn("  lifecycle_state: installed", stdout)
            self.assertIn("  preflight: skipped", stdout)

    def test_plugins_preflight_reports_blocked_enabled_plugin(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = root / ".branespace"
            plugin_source_root = root / "plugin-sources"
            manifest_path = plugin_source_root / "fixture.blocked" / "plugin.json"
            write_manifest(
                manifest_path,
                plugin_id="ai.branespace.fixture.blocked",
                name="Blocked Plugin",
                entrypoints={},
            )
            self.run_cli(["init", "--home", str(app_home)])
            install_lifecycle_record(
                app_home,
                plugin_id="ai.branespace.fixture.blocked",
                name="Blocked Plugin",
                state=PluginLifecycleState.ENABLED,
                source_root=str(plugin_source_root),
                manifest_path=str(manifest_path),
            )

            code, stdout, stderr = self.run_cli(
                [
                    "plugins",
                    "preflight",
                    "--home",
                    str(app_home),
                    "--plugin-source-root",
                    str(plugin_source_root),
                ]
            )

            self.assertEqual(code, 0)
            self.assertEqual(stderr, "")
            self.assertIn("Activation preflight: 0 eligible, 1 blocked, 0 skipped", stdout)
            self.assertIn("ai.branespace.fixture.blocked", stdout)
            self.assertIn("  lifecycle_state: enabled", stdout)
            self.assertIn("  preflight: blocked", stdout)
            self.assertIn(f"  manifest: {manifest_path}", stdout)
            self.assertIn("  blockers:", stdout)
            self.assertIn(
                "    - activation_manifest_invalid: entrypoints must not be empty.", stdout
            )

    def test_plugins_preflight_reports_source_conflict_blocker(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = root / ".branespace"
            plugin_source_root = root / "plugin-sources"
            plugin_id = "ai.branespace.fixture.conflicted"
            first_manifest = plugin_source_root / "fixture.conflicted-a" / "plugin.json"
            second_manifest = plugin_source_root / "fixture.conflicted-b" / "plugin.json"
            write_manifest(
                first_manifest,
                plugin_id=plugin_id,
                name="Conflicted Plugin",
                entrypoints={"python": "fixture_runtime:Plugin"},
            )
            write_manifest(
                second_manifest,
                plugin_id=plugin_id,
                name="Conflicted Plugin",
                entrypoints={"python": "fixture_runtime:Plugin"},
            )
            self.run_cli(["init", "--home", str(app_home)])
            install_lifecycle_record(
                app_home,
                plugin_id=plugin_id,
                name="Conflicted Plugin",
                state=PluginLifecycleState.ENABLED,
                source_root=str(plugin_source_root),
                manifest_path=str(first_manifest),
            )

            code, stdout, stderr = self.run_cli(
                [
                    "plugins",
                    "preflight",
                    "--home",
                    str(app_home),
                    "--plugin-source-root",
                    str(plugin_source_root),
                ]
            )

            self.assertEqual(code, 0)
            self.assertEqual(stderr, "")
            self.assertIn("Source manifests: 0 discovered, 0 invalid, 1 conflicts", stdout)
            self.assertIn(f"  conflict: {plugin_id}", stdout)
            self.assertIn(f"    - {first_manifest}", stdout)
            self.assertIn(f"    - {second_manifest}", stdout)
            self.assertIn("Activation preflight: 0 eligible, 1 blocked, 0 skipped", stdout)
            self.assertIn("  preflight: blocked", stdout)
            self.assertIn("    - source_manifest_conflict:", stdout)

    def test_plugins_preflight_reports_missing_database_without_initializing_home(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = root / ".branespace"
            plugin_source_root = root / "plugin-sources"
            write_manifest(
                plugin_source_root / "fixture.provider" / "plugin.json",
                plugin_id="ai.branespace.fixture.provider",
            )

            code, stdout, stderr = self.run_cli(
                [
                    "plugins",
                    "preflight",
                    "--home",
                    str(app_home),
                    "--plugin-source-root",
                    str(plugin_source_root),
                ]
            )

            self.assertEqual(code, 0)
            self.assertEqual(stderr, "")
            self.assertIn("Source manifests: 1 discovered, 0 invalid, 0 conflicts", stdout)
            self.assertIn("Lifecycle registry: unavailable (database missing)", stdout)
            self.assertIn("Activation preflight: unavailable (database missing)", stdout)
            self.assertFalse(app_home.exists())

    def test_plugins_activate_appends_success_event_without_runtime_loading(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = root / ".branespace"
            plugin_source_root = root / "plugin-sources"
            manifest_path = plugin_source_root / "fixture.provider" / "plugin.json"
            write_manifest(
                manifest_path,
                plugin_id="ai.branespace.fixture.provider",
                name="Fixture Provider",
                entrypoints={"python": "fixture_runtime:Plugin"},
            )
            self.run_cli(["init", "--home", str(app_home)])
            install_lifecycle_record(
                app_home,
                plugin_id="ai.branespace.fixture.provider",
                name="Fixture Provider",
                state=PluginLifecycleState.ENABLED,
                source_root=str(plugin_source_root),
                manifest_path=str(manifest_path),
            )

            code, stdout, stderr = self.run_cli(
                [
                    "plugins",
                    "activate",
                    "ai.branespace.fixture.provider",
                    "--home",
                    str(app_home),
                    "--plugin-source-root",
                    str(plugin_source_root),
                ]
            )

            self.assertEqual(code, 0)
            self.assertEqual(stderr, "")
            self.assertIn("Activated plugin: ai.branespace.fixture.provider", stdout)
            self.assertIn("runtime_loaded: no", stdout)
            self.assertFalse((app_home / "data" / "plugins").exists())
            _, event_types = lifecycle_records_and_event_types(app_home)
            self.assertEqual(event_types, ("kernel.plugin.activation.succeeded",))

    def test_plugins_activate_applies_declared_plugin_migrations_before_success(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = root / ".branespace"
            plugin_source_root = root / "plugin-sources"
            manifest_path = plugin_source_root / "fixture.provider" / "plugin.json"
            migration_path = manifest_path.parent / "migrations" / "0001_init.sql"
            write_manifest(
                manifest_path,
                plugin_id="ai.branespace.fixture.provider",
                name="Fixture Provider",
                entrypoints={"python": "fixture_runtime:Plugin"},
                migrations=("migrations/0001_init.sql",),
            )
            migration_path.parent.mkdir(parents=True)
            migration_path.write_text(
                """
                CREATE TABLE plugin_notes (
                    id TEXT PRIMARY KEY,
                    body TEXT NOT NULL
                );
                """,
                encoding="utf-8",
            )
            self.run_cli(["init", "--home", str(app_home)])
            install_lifecycle_record(
                app_home,
                plugin_id="ai.branespace.fixture.provider",
                name="Fixture Provider",
                state=PluginLifecycleState.ENABLED,
                source_root=str(plugin_source_root),
                manifest_path=str(manifest_path),
            )

            code, stdout, stderr = self.run_cli(
                [
                    "plugins",
                    "activate",
                    "ai.branespace.fixture.provider",
                    "--home",
                    str(app_home),
                    "--plugin-source-root",
                    str(plugin_source_root),
                ]
            )

            self.assertEqual(code, 0)
            self.assertEqual(stderr, "")
            self.assertIn("Activated plugin: ai.branespace.fixture.provider", stdout)
            plugin_db_path = plugin_database_path(
                app_home,
                plugin_id="ai.branespace.fixture.provider",
            )
            with closing(connect_plugin_database(plugin_db_path)) as connection:
                tables = sqlite_tables(connection)
                migrations = applied_plugin_migrations(connection)
            self.assertEqual(tables, {PLUGIN_MIGRATION_TABLE, "plugin_notes"})
            self.assertEqual(len(migrations), 1)
            self.assertEqual(migrations[0].migration_path, "migrations/0001_init.sql")
            _, event_types = lifecycle_records_and_event_types(app_home)
            self.assertEqual(
                event_types,
                (
                    "kernel.plugin.migration.succeeded",
                    "kernel.plugin.activation.succeeded",
                ),
            )

            second_code, second_stdout, second_stderr = self.run_cli(
                [
                    "plugins",
                    "activate",
                    "ai.branespace.fixture.provider",
                    "--home",
                    str(app_home),
                    "--plugin-source-root",
                    str(plugin_source_root),
                ]
            )

            self.assertEqual(second_code, 0)
            self.assertEqual(second_stderr, "")
            self.assertIn(
                "Plugin already activated: ai.branespace.fixture.provider",
                second_stdout,
            )
            with closing(connect_plugin_database(plugin_db_path)) as connection:
                self.assertEqual(len(applied_plugin_migrations(connection)), 1)
            _, event_types = lifecycle_records_and_event_types(app_home)
            self.assertEqual(
                event_types,
                (
                    "kernel.plugin.migration.succeeded",
                    "kernel.plugin.activation.succeeded",
                ),
            )

            plugin_db_path.unlink()
            repair_code, repair_stdout, repair_stderr = self.run_cli(
                [
                    "plugins",
                    "activate",
                    "ai.branespace.fixture.provider",
                    "--home",
                    str(app_home),
                    "--plugin-source-root",
                    str(plugin_source_root),
                ]
            )

            self.assertEqual(repair_code, 0)
            self.assertEqual(repair_stderr, "")
            self.assertIn(
                "Plugin already activated: ai.branespace.fixture.provider",
                repair_stdout,
            )
            with closing(connect_plugin_database(plugin_db_path)) as connection:
                self.assertEqual(
                    sqlite_tables(connection),
                    {PLUGIN_MIGRATION_TABLE, "plugin_notes"},
                )
                self.assertEqual(len(applied_plugin_migrations(connection)), 1)
            _, event_types = lifecycle_records_and_event_types(app_home)
            self.assertEqual(
                event_types,
                (
                    "kernel.plugin.migration.succeeded",
                    "kernel.plugin.activation.succeeded",
                    "kernel.plugin.migration.succeeded",
                ),
            )

    def test_plugins_activate_recovers_missing_success_fact_after_private_commit(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = root / ".branespace"
            plugin_source_root = root / "plugin-sources"
            manifest_path = plugin_source_root / "fixture.provider" / "plugin.json"
            migration_path = manifest_path.parent / "migrations" / "0001_init.sql"
            migration_sql = "CREATE TABLE plugin_notes (id TEXT PRIMARY KEY);"
            write_manifest(
                manifest_path,
                plugin_id="ai.branespace.fixture.provider",
                name="Fixture Provider",
                entrypoints={"python": "fixture_runtime:Plugin"},
                migrations=("migrations/0001_init.sql",),
            )
            migration_path.parent.mkdir(parents=True)
            migration_path.write_text(migration_sql, encoding="utf-8")
            self.run_cli(["init", "--home", str(app_home)])
            install_lifecycle_record(
                app_home,
                plugin_id="ai.branespace.fixture.provider",
                name="Fixture Provider",
                state=PluginLifecycleState.ENABLED,
                source_root=str(plugin_source_root),
                manifest_path=str(manifest_path),
            )
            plugin_db_path = plugin_database_path(
                app_home,
                plugin_id="ai.branespace.fixture.provider",
            )
            with closing(connect_plugin_database(plugin_db_path)) as connection:
                applied_count = run_plugin_migrations(
                    connection,
                    plugin_id="ai.branespace.fixture.provider",
                    plugin_version="0.0.9",
                    manifest_digest="sha256:pre-event-crash",
                    migrations=(
                        PluginMigration(
                            migration_path="migrations/0001_init.sql",
                            sql=migration_sql,
                        ),
                    ),
                )
            self.assertEqual(applied_count, 1)
            _, event_types = lifecycle_records_and_event_types(app_home)
            self.assertEqual(event_types, ())

            code, stdout, stderr = self.run_cli(
                [
                    "plugins",
                    "activate",
                    "ai.branespace.fixture.provider",
                    "--home",
                    str(app_home),
                    "--plugin-source-root",
                    str(plugin_source_root),
                ]
            )

            self.assertEqual(code, 0)
            self.assertEqual(stderr, "")
            self.assertIn("Activated plugin: ai.branespace.fixture.provider", stdout)
            with closing(connect_database(database_path(app_home))) as connection:
                events = SQLiteEventStore(connection).list_events()
            self.assertEqual(
                tuple(event.event_type for event in events),
                (
                    "kernel.plugin.migration.succeeded",
                    "kernel.plugin.activation.succeeded",
                ),
            )
            self.assertEqual(events[0].payload["applied_count"], 0)

            second_code, second_stdout, second_stderr = self.run_cli(
                [
                    "plugins",
                    "activate",
                    "ai.branespace.fixture.provider",
                    "--home",
                    str(app_home),
                    "--plugin-source-root",
                    str(plugin_source_root),
                ]
            )
            self.assertEqual(second_code, 0)
            self.assertEqual(second_stderr, "")
            self.assertIn("Plugin already activated", second_stdout)
            _, event_types = lifecycle_records_and_event_types(app_home)
            self.assertEqual(
                event_types,
                (
                    "kernel.plugin.migration.succeeded",
                    "kernel.plugin.activation.succeeded",
                ),
            )

    def test_plugins_activate_rejects_cross_plugin_private_database_symlink(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = root / ".branespace"
            plugin_source_root = root / "plugin-sources"
            manifest_path = plugin_source_root / "fixture.provider" / "plugin.json"
            migration_path = manifest_path.parent / "migrations" / "0001_init.sql"
            write_manifest(
                manifest_path,
                plugin_id="ai.branespace.fixture.provider",
                name="Fixture Provider",
                entrypoints={"python": "fixture_runtime:Plugin"},
                migrations=("migrations/0001_init.sql",),
            )
            migration_path.parent.mkdir(parents=True)
            migration_path.write_text(
                "CREATE TABLE plugin_notes (id TEXT PRIMARY KEY);",
                encoding="utf-8",
            )
            self.run_cli(["init", "--home", str(app_home)])
            install_lifecycle_record(
                app_home,
                plugin_id="ai.branespace.fixture.provider",
                name="Fixture Provider",
                state=PluginLifecycleState.ENABLED,
                source_root=str(plugin_source_root),
                manifest_path=str(manifest_path),
            )
            selected_path = plugin_database_path(
                app_home,
                plugin_id="ai.branespace.fixture.provider",
            )
            other_path = plugin_database_path(
                app_home,
                plugin_id="ai.branespace.fixture.other",
            )
            with closing(connect_plugin_database(other_path)):
                pass
            selected_path.parent.mkdir(parents=True)
            selected_path.symlink_to(other_path)

            code, stdout, stderr = self.run_cli(
                [
                    "plugins",
                    "activate",
                    "ai.branespace.fixture.provider",
                    "--home",
                    str(app_home),
                    "--plugin-source-root",
                    str(plugin_source_root),
                ]
            )

            self.assertEqual(code, 1)
            self.assertEqual(stderr, "")
            self.assertIn("failure_code: activation_migration_phase_failed", stdout)
            self.assertIn("symbolic link", stdout)
            with closing(connect_plugin_database(other_path)) as connection:
                self.assertEqual(sqlite_tables(connection), set())
            _, event_types = lifecycle_records_and_event_types(app_home)
            self.assertEqual(
                event_types,
                (
                    "kernel.plugin.migration.failed",
                    "kernel.plugin.activation.failed",
                ),
            )

    def test_plugins_activate_rejects_runtime_drift_before_missing_database_repair(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = root / ".branespace"
            plugin_source_root = root / "plugin-sources"
            manifest_path = plugin_source_root / "fixture.provider" / "plugin.json"
            migration_path = manifest_path.parent / "migrations" / "0001_init.sql"
            runtime_path = manifest_path.parent / "fixture_runtime.py"
            write_manifest(
                manifest_path,
                plugin_id="ai.branespace.fixture.provider",
                name="Fixture Provider",
                entrypoints={"python": "fixture_runtime:Plugin"},
                migrations=("migrations/0001_init.sql",),
            )
            manifest_value = loads(manifest_path.read_text(encoding="utf-8"))
            manifest_value["runtime_artifacts"] = ["fixture_runtime.py"]
            manifest_path.write_text(dumps(manifest_value), encoding="utf-8")
            migration_path.parent.mkdir(parents=True)
            migration_path.write_text(
                "CREATE TABLE plugin_notes (id TEXT PRIMARY KEY);",
                encoding="utf-8",
            )
            runtime_path.write_text("RUNTIME_REVISION = 'first'\n", encoding="utf-8")
            self.run_cli(["init", "--home", str(app_home)])
            install_lifecycle_record(
                app_home,
                plugin_id="ai.branespace.fixture.provider",
                name="Fixture Provider",
                state=PluginLifecycleState.ENABLED,
                source_root=str(plugin_source_root),
                manifest_path=str(manifest_path),
            )
            first_code, _, first_stderr = self.run_cli(
                [
                    "plugins",
                    "activate",
                    "ai.branespace.fixture.provider",
                    "--home",
                    str(app_home),
                    "--plugin-source-root",
                    str(plugin_source_root),
                ]
            )
            self.assertEqual(first_code, 0)
            self.assertEqual(first_stderr, "")

            plugin_db_path = plugin_database_path(
                app_home,
                plugin_id="ai.branespace.fixture.provider",
            )
            plugin_db_path.unlink()
            runtime_path.write_text("RUNTIME_REVISION = 'drifted'\n", encoding="utf-8")

            code, stdout, stderr = self.run_cli(
                [
                    "plugins",
                    "activate",
                    "ai.branespace.fixture.provider",
                    "--home",
                    str(app_home),
                    "--plugin-source-root",
                    str(plugin_source_root),
                ]
            )

            self.assertEqual(code, 1)
            self.assertEqual(stderr, "")
            self.assertIn("failure_code: activation_runtime_artifact_drift", stdout)
            self.assertFalse(plugin_db_path.exists())
            _, event_types = lifecycle_records_and_event_types(app_home)
            self.assertEqual(
                event_types,
                (
                    "kernel.plugin.migration.succeeded",
                    "kernel.plugin.activation.succeeded",
                    "kernel.plugin.activation.failed",
                ),
            )

    def test_plugins_activate_revalidates_current_migration_ledger_and_denies_drift(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = root / ".branespace"
            plugin_source_root = root / "plugin-sources"
            manifest_path = plugin_source_root / "fixture.provider" / "plugin.json"
            migration_path = manifest_path.parent / "migrations" / "0001_init.sql"
            write_manifest(
                manifest_path,
                plugin_id="ai.branespace.fixture.provider",
                name="Fixture Provider",
                entrypoints={"python": "fixture_runtime:Plugin"},
                migrations=("migrations/0001_init.sql",),
            )
            migration_path.parent.mkdir(parents=True)
            migration_path.write_text(
                "CREATE TABLE plugin_notes (id TEXT PRIMARY KEY);",
                encoding="utf-8",
            )
            self.run_cli(["init", "--home", str(app_home)])
            install_lifecycle_record(
                app_home,
                plugin_id="ai.branespace.fixture.provider",
                name="Fixture Provider",
                state=PluginLifecycleState.ENABLED,
                source_root=str(plugin_source_root),
                manifest_path=str(manifest_path),
            )
            first_code, _, first_stderr = self.run_cli(
                [
                    "plugins",
                    "activate",
                    "ai.branespace.fixture.provider",
                    "--home",
                    str(app_home),
                    "--plugin-source-root",
                    str(plugin_source_root),
                ]
            )
            self.assertEqual(first_code, 0)
            self.assertEqual(first_stderr, "")

            plugin_db_path = plugin_database_path(
                app_home,
                plugin_id="ai.branespace.fixture.provider",
            )
            with closing(connect_plugin_database(plugin_db_path)) as connection:
                connection.execute(
                    f"UPDATE {PLUGIN_MIGRATION_TABLE} SET checksum = ? WHERE migration_path = ?",
                    ("tampered", "migrations/0001_init.sql"),
                )

            code, stdout, stderr = self.run_cli(
                [
                    "plugins",
                    "activate",
                    "ai.branespace.fixture.provider",
                    "--home",
                    str(app_home),
                    "--plugin-source-root",
                    str(plugin_source_root),
                ]
            )

            self.assertEqual(code, 1)
            self.assertEqual(stderr, "")
            self.assertIn("Plugin activation failed: ai.branespace.fixture.provider", stdout)
            self.assertIn("failure_code: activation_migration_phase_failed", stdout)
            self.assertIn("checksum mismatch", stdout)
            with closing(connect_plugin_database(plugin_db_path)) as connection:
                migrations = applied_plugin_migrations(connection)
            self.assertEqual(len(migrations), 1)
            self.assertEqual(migrations[0].checksum, "tampered")
            _, event_types = lifecycle_records_and_event_types(app_home)
            self.assertEqual(
                event_types,
                (
                    "kernel.plugin.migration.succeeded",
                    "kernel.plugin.activation.succeeded",
                    "kernel.plugin.migration.failed",
                    "kernel.plugin.activation.failed",
                ),
            )

            expected_checksum = PluginMigration(
                migration_path="migrations/0001_init.sql",
                sql="CREATE TABLE plugin_notes (id TEXT PRIMARY KEY);",
            ).checksum
            with closing(connect_plugin_database(plugin_db_path)) as connection:
                connection.execute(
                    f"UPDATE {PLUGIN_MIGRATION_TABLE} SET checksum = ? WHERE migration_path = ?",
                    (expected_checksum, "migrations/0001_init.sql"),
                )

            reconcile_code, reconcile_stdout, reconcile_stderr = self.run_cli(
                [
                    "plugins",
                    "activate",
                    "ai.branespace.fixture.provider",
                    "--home",
                    str(app_home),
                    "--plugin-source-root",
                    str(plugin_source_root),
                ]
            )

            self.assertEqual(reconcile_code, 0)
            self.assertEqual(reconcile_stderr, "")
            self.assertIn("Activated plugin: ai.branespace.fixture.provider", reconcile_stdout)
            with closing(connect_database(database_path(app_home))) as connection:
                events = SQLiteEventStore(connection).list_events()
            self.assertEqual(
                tuple(event.event_type for event in events),
                (
                    "kernel.plugin.migration.succeeded",
                    "kernel.plugin.activation.succeeded",
                    "kernel.plugin.migration.failed",
                    "kernel.plugin.activation.failed",
                    "kernel.plugin.migration.succeeded",
                    "kernel.plugin.activation.succeeded",
                ),
            )
            self.assertEqual(events[-2].payload["applied_count"], 0)

    def test_plugins_activate_failed_plugin_migration_rolls_back_and_records_failures(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = root / ".branespace"
            plugin_source_root = root / "plugin-sources"
            manifest_path = plugin_source_root / "fixture.provider" / "plugin.json"
            migration_path = manifest_path.parent / "migrations" / "0001_init.sql"
            write_manifest(
                manifest_path,
                plugin_id="ai.branespace.fixture.provider",
                name="Fixture Provider",
                entrypoints={"python": "fixture_runtime:Plugin"},
                migrations=("migrations/0001_init.sql",),
            )
            migration_path.parent.mkdir(parents=True)
            migration_path.write_text(
                """
                CREATE TABLE plugin_partial (id TEXT PRIMARY KEY);
                INSERT INTO missing_table (id) VALUES ('x');
                """,
                encoding="utf-8",
            )
            self.run_cli(["init", "--home", str(app_home)])
            install_lifecycle_record(
                app_home,
                plugin_id="ai.branespace.fixture.provider",
                name="Fixture Provider",
                state=PluginLifecycleState.ENABLED,
                source_root=str(plugin_source_root),
                manifest_path=str(manifest_path),
            )

            code, stdout, stderr = self.run_cli(
                [
                    "plugins",
                    "activate",
                    "ai.branespace.fixture.provider",
                    "--home",
                    str(app_home),
                    "--plugin-source-root",
                    str(plugin_source_root),
                ]
            )

            self.assertEqual(code, 1)
            self.assertEqual(stderr, "")
            self.assertIn("Plugin activation failed: ai.branespace.fixture.provider", stdout)
            self.assertIn("failure_code: activation_migration_phase_failed", stdout)
            plugin_db_path = plugin_database_path(
                app_home,
                plugin_id="ai.branespace.fixture.provider",
            )
            with closing(connect_plugin_database(plugin_db_path)) as connection:
                self.assertEqual(sqlite_tables(connection), {PLUGIN_MIGRATION_TABLE})
                self.assertEqual(applied_plugin_migrations(connection), ())
            _, event_types = lifecycle_records_and_event_types(app_home)
            self.assertEqual(
                event_types,
                (
                    "kernel.plugin.migration.failed",
                    "kernel.plugin.activation.failed",
                ),
            )

    def test_plugins_activate_is_idempotent_for_same_manifest_digest(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = root / ".branespace"
            plugin_source_root = root / "plugin-sources"
            manifest_path = plugin_source_root / "fixture.provider" / "plugin.json"
            write_manifest(
                manifest_path,
                plugin_id="ai.branespace.fixture.provider",
                name="Fixture Provider",
                entrypoints={"python": "fixture_runtime:Plugin"},
            )
            self.run_cli(["init", "--home", str(app_home)])
            install_lifecycle_record(
                app_home,
                plugin_id="ai.branespace.fixture.provider",
                name="Fixture Provider",
                state=PluginLifecycleState.ENABLED,
                source_root=str(plugin_source_root),
                manifest_path=str(manifest_path),
            )

            first_code, _, first_stderr = self.run_cli(
                [
                    "plugins",
                    "activate",
                    "ai.branespace.fixture.provider",
                    "--home",
                    str(app_home),
                    "--plugin-source-root",
                    str(plugin_source_root),
                ]
            )
            second_code, second_stdout, second_stderr = self.run_cli(
                [
                    "plugins",
                    "activate",
                    "ai.branespace.fixture.provider",
                    "--home",
                    str(app_home),
                    "--plugin-source-root",
                    str(plugin_source_root),
                ]
            )

            self.assertEqual(first_code, 0)
            self.assertEqual(first_stderr, "")
            self.assertEqual(second_code, 0)
            self.assertEqual(second_stderr, "")
            self.assertIn(
                "Plugin already activated: ai.branespace.fixture.provider",
                second_stdout,
            )
            _, event_types = lifecycle_records_and_event_types(app_home)
            self.assertEqual(event_types, ("kernel.plugin.activation.succeeded",))

    def test_plugins_activate_blocked_enabled_plugin_appends_failed_event(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = root / ".branespace"
            plugin_source_root = root / "plugin-sources"
            manifest_path = plugin_source_root / "fixture.blocked" / "plugin.json"
            write_manifest(
                manifest_path,
                plugin_id="ai.branespace.fixture.blocked",
                name="Blocked Plugin",
                entrypoints={},
            )
            self.run_cli(["init", "--home", str(app_home)])
            install_lifecycle_record(
                app_home,
                plugin_id="ai.branespace.fixture.blocked",
                name="Blocked Plugin",
                state=PluginLifecycleState.ENABLED,
                source_root=str(plugin_source_root),
                manifest_path=str(manifest_path),
            )

            code, stdout, stderr = self.run_cli(
                [
                    "plugins",
                    "activate",
                    "ai.branespace.fixture.blocked",
                    "--home",
                    str(app_home),
                    "--plugin-source-root",
                    str(plugin_source_root),
                ]
            )

            self.assertEqual(code, 1)
            self.assertEqual(stderr, "")
            self.assertIn("Plugin activation failed: ai.branespace.fixture.blocked", stdout)
            self.assertIn("failure_code: activation_manifest_invalid", stdout)
            _, event_types = lifecycle_records_and_event_types(app_home)
            self.assertEqual(event_types, ("kernel.plugin.activation.failed",))

    def test_connections_create_list_inspect_and_default_set(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"
            plugin_source_root = PROJECT_ROOT / "plugins"
            connection_type_id = "ai.branespace.provider.openai.connection.account"
            init_code, init_stdout, init_stderr = self.run_cli(["init", "--home", str(app_home)])
            self.assertEqual(init_code, 0, init_stdout + init_stderr)
            self.assertEqual(init_stderr, "")
            self.install_enable_activate(
                app_home,
                "ai.branespace.provider.openai",
                plugin_source_root,
            )

            create_code, create_stdout, create_stderr = self.run_cli(
                [
                    "connections",
                    "create",
                    "--home",
                    str(app_home),
                    "--plugin-source-root",
                    str(plugin_source_root),
                    "--connection-type-id",
                    connection_type_id,
                    "--display-name",
                    "OpenAI personal",
                    "--settings-json",
                    '{"organization_id":"org_123"}',
                    "--secret-refs-json",
                    '{"api_key":"os:openai.personal"}',
                    "--actor-id",
                    "user",
                ]
            )

            self.assertEqual(create_code, 0, create_stdout + create_stderr)
            self.assertEqual(create_stderr, "")
            self.assertIn("Created connection", create_stdout)
            connection_id_line = next(
                line for line in create_stdout.splitlines() if line.startswith("connection_id: ")
            )
            connection_id = connection_id_line.removeprefix("connection_id: ")
            self.assertTrue(connection_id.startswith("conn_"))

            list_code, list_stdout, list_stderr = self.run_cli(
                ["connections", "list", "--home", str(app_home)]
            )
            inspect_code, inspect_stdout, inspect_stderr = self.run_cli(
                ["connections", "inspect", connection_id, "--home", str(app_home)]
            )
            default_code, default_stdout, default_stderr = self.run_cli(
                [
                    "connections",
                    "default-set",
                    "--home",
                    str(app_home),
                    "--connection-type-id",
                    connection_type_id,
                    "--connection-id",
                    connection_id,
                    "--actor-id",
                    "user",
                ]
            )

        self.assertEqual(list_code, 0, list_stdout + list_stderr)
        self.assertEqual(list_stderr, "")
        self.assertIn(connection_id, list_stdout)
        self.assertEqual(inspect_code, 0, inspect_stdout + inspect_stderr)
        self.assertEqual(inspect_stderr, "")
        self.assertIn(connection_id, inspect_stdout)
        self.assertIn("secret_refs:", inspect_stdout)
        self.assertIn('  "api_key": "os:openai.personal"', inspect_stdout)
        self.assertEqual(default_code, 0, default_stdout + default_stderr)
        self.assertEqual(default_stderr, "")
        self.assertIn(connection_id, default_stdout)

    def test_connections_onboard_reads_secret_values_from_stdin_and_does_not_echo_them(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"
            plugin_source_root = PROJECT_ROOT / "plugins"
            connection_type_id = "ai.branespace.provider.openai.connection.account"
            vault = RecordingSecretVault()
            init_code, init_stdout, init_stderr = self.run_cli(["init", "--home", str(app_home)])
            self.assertEqual(init_code, 0, init_stdout + init_stderr)
            self.assertEqual(init_stderr, "")
            self.install_enable_activate(
                app_home,
                "ai.branespace.provider.openai",
                plugin_source_root,
            )

            with (
                patch(
                    "branespace.app.services.connections.onboarding.default_secret_vault_registry",
                    return_value=vault,
                ),
                patch("sys.stdin", io.StringIO('{"api_key":"sk-test"}')),
            ):
                code, stdout, stderr = self.run_cli(
                    [
                        "connections",
                        "onboard",
                        "--home",
                        str(app_home),
                        "--plugin-source-root",
                        str(plugin_source_root),
                        "--connection-type-id",
                        connection_type_id,
                        "--display-name",
                        "OpenAI personal",
                        "--settings-json",
                        "{}",
                        "--secret-values-json-stdin",
                    ]
                )

        self.assertEqual(code, 0, stdout + stderr)
        self.assertEqual(stderr, "")
        self.assertIn("Created connection", stdout)
        self.assertIn("os:conn_", stdout)
        self.assertNotIn("sk-test", stdout + stderr)
        connection_id_line = next(
            line for line in stdout.splitlines() if line.startswith("connection_id: ")
        )
        connection_id = connection_id_line.removeprefix("connection_id: ")
        self.assertEqual(
            vault.revealed_calls(),
            (("store", f"os:{connection_id}.api_key", "sk-test"),),
        )

    def test_connections_onboard_parser_errors_do_not_echo_mistaken_secret_argv(
        self,
    ) -> None:
        raw_token = "sk-parser-raw-token"
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"
            code, stdout, stderr = self.run_cli(
                [
                    "connections",
                    "onboard",
                    "--home",
                    str(app_home),
                    "--plugin-source-root",
                    str(PROJECT_ROOT / "plugins"),
                    "--connection-type-id",
                    "ai.branespace.provider.openai.connection.account",
                    "--display-name",
                    "OpenAI personal",
                    "--settings-json",
                    "{}",
                    "--secret-values-json-stdin",
                    raw_token,
                ]
            )

        self.assertNotEqual(code, 0)
        self.assertEqual(stdout, "")
        self.assertNotIn(raw_token, stdout + stderr)

    def test_connections_onboard_inline_stdin_flag_value_does_not_echo_secret(
        self,
    ) -> None:
        raw_token = "sk-inline-raw-token"
        stdin_flags = (
            f"--secret-values-json-stdin={raw_token}",
            f"--secret-values-json={raw_token}",
        )
        for stdin_flag in stdin_flags:
            with self.subTest(stdin_flag=stdin_flag), tempfile.TemporaryDirectory() as tmpdir:
                app_home = Path(tmpdir) / ".branespace"
                code, stdout, stderr = self.run_cli(
                    [
                        "connections",
                        "onboard",
                        "--home",
                        str(app_home),
                        "--plugin-source-root",
                        str(PROJECT_ROOT / "plugins"),
                        "--connection-type-id",
                        "ai.branespace.provider.openai.connection.account",
                        "--display-name",
                        "OpenAI personal",
                        "--settings-json",
                        "{}",
                        stdin_flag,
                    ]
                )

                self.assertNotEqual(code, 0)
                self.assertEqual(stdout, "")
                self.assertNotIn(raw_token, stdout + stderr)

    def test_secrets_store_update_delete_read_values_from_stdin_without_echoing_them(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"
            secret_ref = "os:cli.api_key"
            vault = RecordingSecretVault()
            init_code, init_stdout, init_stderr = self.run_cli(["init", "--home", str(app_home)])
            self.assertEqual(init_code, 0, init_stdout + init_stderr)
            self.assertEqual(init_stderr, "")

            with patch(
                "branespace.app.services.secrets.commands.default_secret_vault_registry",
                return_value=vault,
            ):
                with patch("sys.stdin", io.StringIO("sk-store")):
                    store_code, store_stdout, store_stderr = self.run_cli(
                        [
                            "secrets",
                            "store",
                            "--home",
                            str(app_home),
                            "--secret-ref",
                            secret_ref,
                            "--secret-value-stdin",
                        ]
                    )
                with patch("sys.stdin", io.StringIO("sk-update")):
                    update_code, update_stdout, update_stderr = self.run_cli(
                        [
                            "secrets",
                            "update",
                            "--home",
                            str(app_home),
                            "--secret-ref",
                            secret_ref,
                            "--secret-value-stdin",
                        ]
                    )
                delete_code, delete_stdout, delete_stderr = self.run_cli(
                    [
                        "secrets",
                        "delete",
                        "--home",
                        str(app_home),
                        "--secret-ref",
                        secret_ref,
                    ]
                )

        self.assertEqual(store_code, 0, store_stdout + store_stderr)
        self.assertEqual(store_stderr, "")
        self.assertIn("Stored secret", store_stdout)
        self.assertIn(f"secret_ref: {secret_ref}", store_stdout)
        self.assertIn("namespace: os", store_stdout)
        self.assertIn("event_type: kernel.secret.stored", store_stdout)
        self.assertNotIn("sk-store", store_stdout + store_stderr)

        self.assertEqual(update_code, 0, update_stdout + update_stderr)
        self.assertEqual(update_stderr, "")
        self.assertIn("Updated secret", update_stdout)
        self.assertIn(f"secret_ref: {secret_ref}", update_stdout)
        self.assertIn("namespace: os", update_stdout)
        self.assertIn("event_type: kernel.secret.updated", update_stdout)
        self.assertNotIn("sk-update", update_stdout + update_stderr)

        self.assertEqual(delete_code, 0, delete_stdout + delete_stderr)
        self.assertEqual(delete_stderr, "")
        self.assertIn("Deleted secret", delete_stdout)
        self.assertIn(f"secret_ref: {secret_ref}", delete_stdout)
        self.assertIn("namespace: os", delete_stdout)
        self.assertIn("event_type: kernel.secret.deleted", delete_stdout)
        self.assertNotIn("sk-store", delete_stdout + delete_stderr)
        self.assertNotIn("sk-update", delete_stdout + delete_stderr)
        self.assertEqual(
            vault.revealed_calls(),
            (
                ("store", secret_ref, "sk-store"),
                ("update", secret_ref, "sk-update"),
                ("delete", secret_ref, None),
            ),
        )

    def test_secrets_parser_errors_do_not_echo_mistaken_secret_argv(self) -> None:
        raw_token = "sk-parser-raw-token"
        code, stdout, stderr = self.run_cli(
            [
                "secrets",
                "store",
                "--secret-ref",
                "os:cli.api_key",
                "--secret-value-stdin",
                raw_token,
            ]
        )

        self.assertNotEqual(code, 0)
        self.assertEqual(stdout, "")
        self.assertNotIn(raw_token, stdout + stderr)

    def test_secrets_inline_stdin_flag_values_do_not_echo_secret(self) -> None:
        raw_token = "sk-inline-raw-token"
        cases = (
            ("store", f"--secret-value-stdin={raw_token}"),
            ("store", f"--secret-value={raw_token}"),
            ("update", f"--secret-value-stdin={raw_token}"),
            ("update", f"--secret-value={raw_token}"),
        )
        for subcommand, stdin_flag in cases:
            with self.subTest(subcommand=subcommand):
                code, stdout, stderr = self.run_cli(
                    [
                        "secrets",
                        subcommand,
                        "--secret-ref",
                        "os:cli.api_key",
                        stdin_flag,
                    ]
                )

                self.assertNotEqual(code, 0)
                self.assertEqual(stdout, "")
                self.assertNotIn(raw_token, stdout + stderr)

    def test_connections_update_disable_delete_lifecycle_escapes_strings(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"
            plugin_source_root = PROJECT_ROOT / "plugins"
            connection_type_id = "ai.branespace.provider.openai.connection.account"
            init_code, init_stdout, init_stderr = self.run_cli(["init", "--home", str(app_home)])
            self.assertEqual(init_code, 0, init_stdout + init_stderr)
            self.assertEqual(init_stderr, "")
            self.install_enable_activate(
                app_home,
                "ai.branespace.provider.openai",
                plugin_source_root,
            )
            create_code, create_stdout, create_stderr = self.run_cli(
                [
                    "connections",
                    "create",
                    "--home",
                    str(app_home),
                    "--plugin-source-root",
                    str(plugin_source_root),
                    "--connection-type-id",
                    connection_type_id,
                    "--display-name",
                    "OpenAI personal",
                    "--settings-json",
                    "{}",
                    "--secret-refs-json",
                    '{"api_key":"os:openai.personal"}',
                ]
            )
            self.assertEqual(create_code, 0, create_stdout + create_stderr)
            self.assertEqual(create_stderr, "")
            connection_id_line = next(
                line for line in create_stdout.splitlines() if line.startswith("connection_id: ")
            )
            connection_id = connection_id_line.removeprefix("connection_id: ")

            update_code, update_stdout, update_stderr = self.run_cli(
                [
                    "connections",
                    "update",
                    connection_id,
                    "--home",
                    str(app_home),
                    "--plugin-source-root",
                    str(plugin_source_root),
                    "--display-name",
                    "OpenAI\nteam",
                    "--settings-json",
                    '{"organization_id":"org_456\\nadmin"}',
                    "--secret-refs-json",
                    '{"api_key":"os:openai.team"}',
                ]
            )
            disable_code, disable_stdout, disable_stderr = self.run_cli(
                ["connections", "disable", connection_id, "--home", str(app_home)]
            )
            delete_code, delete_stdout, delete_stderr = self.run_cli(
                ["connections", "delete", connection_id, "--home", str(app_home)]
            )
            inspect_code, inspect_stdout, inspect_stderr = self.run_cli(
                ["connections", "inspect", connection_id, "--home", str(app_home)]
            )

        self.assertEqual(update_code, 0, update_stdout + update_stderr)
        self.assertEqual(update_stderr, "")
        self.assertIn('Updated connection: "OpenAI\\nteam"', update_stdout)
        self.assertIn('display_name: "OpenAI\\nteam"', update_stdout)
        self.assertIn("status: active", update_stdout)
        self.assertIn('  "organization_id": "org_456\\nadmin"', update_stdout)
        self.assertIn('  "api_key": "os:openai.team"', update_stdout)
        self.assertNotIn("\nteam", update_stdout)
        self.assertNotIn("\nadmin", update_stdout)

        self.assertEqual(disable_code, 0, disable_stdout + disable_stderr)
        self.assertEqual(disable_stderr, "")
        self.assertIn("Disabled connection", disable_stdout)
        self.assertIn("status: disabled", disable_stdout)
        self.assertIn('display_name: "OpenAI\\nteam"', disable_stdout)

        self.assertEqual(delete_code, 0, delete_stdout + delete_stderr)
        self.assertEqual(delete_stderr, "")
        self.assertIn("Deleted connection", delete_stdout)
        self.assertIn("status: deleted", delete_stdout)
        self.assertIn('display_name: "OpenAI\\nteam"', delete_stdout)

        self.assertEqual(inspect_code, 0, inspect_stdout + inspect_stderr)
        self.assertEqual(inspect_stderr, "")
        self.assertIn(connection_id, inspect_stdout)
        self.assertIn("status: deleted", inspect_stdout)
        self.assertIn('display_name: "OpenAI\\nteam"', inspect_stdout)

    def test_connection_json_map_output_escapes_keys_and_values(self) -> None:
        stdout = io.StringIO()

        with patch("sys.stdout", stdout):
            print_json_map("settings", {"organization\nid": "org_456\nadmin"})

        output = stdout.getvalue()
        self.assertIn('  "organization\\nid": "org_456\\nadmin"', output)
        self.assertNotIn("\nid", output)
        self.assertNotIn("\nadmin", output)

    def test_connections_create_rejects_invalid_json(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"
            init_code, init_stdout, init_stderr = self.run_cli(["init", "--home", str(app_home)])
            self.assertEqual(init_code, 0, init_stdout + init_stderr)
            self.assertEqual(init_stderr, "")

            code, stdout, stderr = self.run_cli(
                [
                    "connections",
                    "create",
                    "--home",
                    str(app_home),
                    "--connection-type-id",
                    "ai.branespace.provider.openai.connection.account",
                    "--display-name",
                    "OpenAI personal",
                    "--settings-json",
                    "{",
                    "--secret-refs-json",
                    "{}",
                ]
            )

        self.assertEqual(code, 1)
        self.assertEqual(stdout, "")
        self.assertIn("settings-json must be a JSON object", stderr)

    def install_enable_activate(
        self,
        app_home: Path,
        plugin_id: str,
        plugin_source_root: Path,
    ) -> None:
        install_code, install_stdout, install_stderr = self.run_cli(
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
        self.assertEqual(install_code, 0, install_stdout + install_stderr)
        self.assertEqual(install_stderr, "")

        enable_code, enable_stdout, enable_stderr = self.run_cli(
            [
                "plugins",
                "enable",
                plugin_id,
                "--home",
                str(app_home),
            ]
        )
        self.assertEqual(enable_code, 0, enable_stdout + enable_stderr)
        self.assertEqual(enable_stderr, "")

        activate_code, activate_stdout, activate_stderr = self.run_cli(
            [
                "plugins",
                "activate",
                plugin_id,
                "--home",
                str(app_home),
                "--plugin-source-root",
                str(plugin_source_root),
            ]
        )
        self.assertEqual(activate_code, 0, activate_stdout + activate_stderr)
        self.assertEqual(activate_stderr, "")

    def install_enable_activate_permission_gate_plugins(
        self,
        app_home: Path,
        plugin_source_root: Path,
    ) -> None:
        self.install_enable_activate(
            app_home,
            PERMISSION_GATE_PROVIDER_PLUGIN_ID,
            plugin_source_root,
        )
        self.install_enable_activate(
            app_home,
            PERMISSION_GATE_CALLER_PLUGIN_ID,
            plugin_source_root,
        )

    def run_cli(self, args: list[str]) -> tuple[int, str, str]:
        stdout = io.StringIO()
        stderr = io.StringIO()

        with patch("sys.stdout", stdout), patch("sys.stderr", stderr):
            try:
                code = main(args)
            except SystemExit as exc:
                code = int(exc.code)

        return code, stdout.getvalue(), stderr.getvalue()


def lifecycle_records_and_event_types(
    app_home: Path,
) -> tuple[tuple[PluginLifecycleRecord, ...], tuple[str, ...]]:
    with closing(connect_database(database_path(app_home))) as connection:
        records = SQLitePluginLifecycleStore(connection).list_records()
        event_types = tuple(
            event.event_type for event in SQLiteEventStore(connection).list_events()
        )
    return records, event_types


def permission_grants_and_event_types(
    app_home: Path,
) -> tuple[tuple[PermissionGrantRecord, ...], tuple[str, ...]]:
    with closing(connect_database(database_path(app_home))) as connection:
        grants = SQLitePermissionGrantStore(connection).list_grants()
        event_types = tuple(
            event.event_type for event in SQLiteEventStore(connection).list_events()
        )
    return grants, event_types


def write_cli_low_risk_handlerless_fixture(source_root: Path) -> tuple[str, str, str, str]:
    provider_plugin_id = "ai.branespace.fixture.cli_handlerless_provider"
    caller_plugin_id = "ai.branespace.fixture.cli_handlerless_caller"
    capability_name = "fixture.cli_handlerless.observe"
    provider_id = "ai.branespace.fixture.cli_handlerless_provider.default"

    provider_dir = source_root / "cli-handlerless-provider"
    write_manifest(
        provider_dir / "plugin.json",
        plugin_id=provider_plugin_id,
        name="CLI Handlerless Provider",
        provides=(capability_name,),
        entrypoints={"python": "provider_runtime:register"},
    )
    (provider_dir / "provider_runtime.py").write_text(
        "\n".join(
            (
                "from __future__ import annotations",
                "",
                "",
                "def register(context):",
                "    context.provide_capability(",
                f"        provider_id={provider_id!r},",
                f"        capability_name={capability_name!r},",
                "        risk_class='low',",
                "    )",
                "",
            )
        ),
        encoding="utf-8",
    )

    caller_dir = source_root / "cli-handlerless-caller"
    write_manifest(
        caller_dir / "plugin.json",
        plugin_id=caller_plugin_id,
        name="CLI Handlerless Caller",
        requires=(capability_name,),
        entrypoints={"python": "caller_runtime:register"},
    )
    (caller_dir / "caller_runtime.py").write_text(
        "\n".join(
            (
                "from __future__ import annotations",
                "",
                "",
                "def register(context):",
                "    return None",
                "",
            )
        ),
        encoding="utf-8",
    )

    return provider_plugin_id, caller_plugin_id, capability_name, provider_id


def write_cli_binding_provider_fixture(source_root: Path) -> Path:
    provider_dir = source_root / "cli-context-composer"
    write_manifest(
        provider_dir / "plugin.json",
        plugin_id=CLI_BINDING_PROVIDER_PLUGIN_ID,
        name="CLI Context Composer",
        provides=(CLI_BINDING_CAPABILITY_NAME,),
        entrypoints={"python": "composer_runtime:register"},
    )
    (provider_dir / "composer_runtime.py").write_text(
        "\n".join(
            (
                "from __future__ import annotations",
                "",
                "",
                "def register(context):",
                "    context.provide_capability(",
                f"        provider_id={CLI_BINDING_PROVIDER_ID!r},",
                f"        capability_name={CLI_BINDING_CAPABILITY_NAME!r},",
                "        risk_class='low',",
                "    )",
                "",
            )
        ),
        encoding="utf-8",
    )
    return provider_dir / "plugin.json"


def append_malformed_activation_event(app_home: Path, *, plugin_id: str) -> None:
    with closing(connect_database(database_path(app_home))) as connection:
        SQLiteEventStore(connection).append(
            event_type="kernel.plugin.activation.succeeded",
            actor_id=None,
            source="kernel.plugins",
            payload={"plugin_id": plugin_id},
        )


def install_lifecycle_record(
    app_home: Path,
    *,
    plugin_id: str,
    name: str = "Fixture Provider",
    state: PluginLifecycleState = PluginLifecycleState.INSTALLED,
    source_root: str = "/fixture/plugins",
    manifest_path: str = "/fixture/plugins/fixture.provider/plugin.json",
) -> None:
    with closing(connect_database(database_path(app_home))) as connection:
        store = SQLitePluginLifecycleStore(connection)
        store.install(
            plugin_id=plugin_id,
            name=name,
            version="0.1.0",
            source_root=source_root,
            manifest_path=manifest_path,
        )
        if state is not PluginLifecycleState.INSTALLED:
            store.update_state(plugin_id=plugin_id, state=state)


def grant_permission(
    app_home: Path,
    *,
    caller_plugin_id: str,
    capability_name: str,
    risk_class: RiskClass,
) -> PermissionGrantRecord:
    with closing(connect_database(database_path(app_home))) as connection:
        return PermissionGrantService(
            grants=SQLitePermissionGrantStore(connection),
            events=SQLiteEventStore(connection),
            transactions=SQLiteUnitOfWork(connection),
        ).grant(
            caller_plugin_id=caller_plugin_id,
            capability_name=capability_name,
            risk_class=risk_class,
            actor_id="system",
        )


def append_cli_capability_trace_event(app_home: Path):
    with closing(connect_database(database_path(app_home))) as connection:
        return SQLiteEventStore(connection).append(
            event_type=CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,
            actor_id="test",
            source=CAPABILITY_INVOCATION_TRACE_EVENT_SOURCE,
            payload=capability_invocation_trace_payload(
                invocation_id="cli-capability-invocation-1",
                command_name="kernel.capability_invocations.invoke",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                caller_plugin_id="ai.branespace.fixture.caller",
                capability_name="fixture.search",
                requested_provider_id="fixture.search.default",
                selected_provider_id="fixture.search.default",
                selected_provider_plugin_id="ai.branespace.fixture.search",
                selected_capability_name="fixture.search",
                selected_risk_class="low",
                invocation_state="succeeded",
                invocation_reason="provider handler returned a JSON object.",
                provider_error_type=None,
                provider_error_reason=None,
                response_error=None,
            ),
        )


class RecordingSecretVault:
    def __init__(self) -> None:
        self.calls: list[tuple[str, SecretRef, SecretValue | None]] = []

    def has_secret(self, secret_ref: SecretRef) -> bool:
        return any(call_secret_ref == secret_ref for _, call_secret_ref, _ in self.calls)

    def store_secret(self, secret_ref: SecretRef, secret_value: SecretValue) -> None:
        self.calls.append(("store", secret_ref, secret_value))

    def update_secret(self, secret_ref: SecretRef, secret_value: SecretValue) -> None:
        self.calls.append(("update", secret_ref, secret_value))

    def delete_secret(self, secret_ref: SecretRef) -> None:
        self.calls.append(("delete", secret_ref, None))

    def revealed_calls(self) -> tuple[tuple[str, str, str | None], ...]:
        return tuple(
            (
                operation,
                str(secret_ref),
                secret_value.reveal() if secret_value is not None else None,
            )
            for operation, secret_ref, secret_value in self.calls
        )


def write_manifest(
    path: Path,
    *,
    plugin_id: str,
    name: str | None = None,
    version: str = "0.1.0",
    provides: tuple[str, ...] = (),
    requires: tuple[str, ...] = (),
    brane_types: tuple[str, ...] = (),
    relation_types: tuple[str, ...] = (),
    event_types: tuple[str, ...] = (),
    projections: tuple[str, ...] = (),
    streams: tuple[str, ...] = (),
    entrypoints: dict[str, str] | None = None,
    settings_schema: dict[str, object] | None = None,
    migrations: tuple[str, ...] = (),
) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        dumps(
            {
                "id": plugin_id,
                "name": name or plugin_id,
                "version": version,
                "type": "feature",
                "entrypoints": entrypoints or {},
                "capabilities": {
                    "provides": [
                        {
                            "name": name,
                            "risk_class": "low",
                        }
                        for name in provides
                    ],
                    "requires": list(requires),
                },
                "brane_types": list(brane_types),
                "relation_types": list(relation_types),
                "event_types": list(event_types),
                "projections": list(projections),
                "streams": list(streams),
                "migrations": list(migrations),
                "settings_schema": settings_schema if settings_schema is not None else {},
            }
        ),
        encoding="utf-8",
    )


def sqlite_tables(connection) -> set[str]:
    return {
        row["name"]
        for row in connection.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
    }


if __name__ == "__main__":
    unittest.main()
