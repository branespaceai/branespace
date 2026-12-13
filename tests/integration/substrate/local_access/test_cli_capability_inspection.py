from __future__ import annotations

import tempfile
import unittest
from contextlib import closing
from json import dumps
from pathlib import Path

from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.sqlite.database.manager import connect_database, database_path
from branespace.data_layer.sqlite.substrate.events.store import SQLiteEventStore
from branespace.kernel.domain.agents.runs.capability_invocation_traces import (
    CAPABILITY_INVOCATION_TRACE_EVENT_SOURCE,
    CAPABILITY_INVOCATION_TRACED_EVENT_TYPE,
)
from tests.support.plugins.catalog import CONFORMANCE_PLUGIN_SOURCE_ROOT
from tests.support.substrate.cli import (
    CLI_BINDING_AUDITOR_CAPABILITY_NAME,
    CLI_BINDING_CAPABILITY_NAME,
    CLI_BINDING_PROVIDER_ID,
    CLI_BINDING_PROVIDER_PLUGIN_ID,
    LocalCliTestCase,
    write_cli_binding_provider_fixture,
)
from tools.repository.repository_paths import REPOSITORY_ROOT as PROJECT_ROOT


class BranespaceCliTests(LocalCliTestCase):
    def test_capability_invocations_traces_lists_typed_trace_without_payload_data(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            app_home = Path(tmpdir) / ".branespace"
            plugin_source_root = CONFORMANCE_PLUGIN_SOURCE_ROOT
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

    def test_capability_invocations_traces_missing_home_requires_recovery_without_creating_home(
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

            self.assertEqual(code, 1, stdout + stderr)
            self.assertEqual(stdout, "")
            self.assertIn("Branespace storage recovery required:", stderr)
            self.assertIn("Core storage binding has not been initialized.", stderr)
            self.assertFalse(app_home.exists())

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
                connection.commit()
                row = connection.execute(
                    """
                    SELECT sequence, created_at
                    FROM events
                    WHERE id = ?
                    """,
                    (event_id,),
                ).fetchone()

            corrupt_code, corrupt_stdout, corrupt_stderr = self.run_cli(
                [
                    "capability-invocations",
                    "traces",
                    "--home",
                    str(app_home),
                ]
            )
            self.assertEqual(corrupt_code, 1, corrupt_stdout + corrupt_stderr)
            self.assertEqual(corrupt_stdout, "")
            self.assertIn("Current storage admission is unavailable or changed.", corrupt_stderr)
            self.assertNotIn("never-print-this", corrupt_stderr)
            self.assertNotIn("token", corrupt_stderr)

            with closing(connect_database(database_path(app_home))) as connection:
                SQLiteEventStore(connection).append(
                    event_type="fixture.head.settled",
                    actor_id="ai.branespace.system.caller_probe",
                    source="fixture.head",
                    payload={},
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

    def test_capability_bindings_inspect_requires_initialized_core(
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

            self.assertEqual(code, 1)
            self.assertEqual(stdout, "")
            self.assertIn("Branespace storage recovery required:", stderr)
            self.assertIn("Core storage binding has not been initialized.", stderr)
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
            plugin_source_root = CONFORMANCE_PLUGIN_SOURCE_ROOT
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

            self.assertEqual(code, 1, stdout + stderr)
            self.assertEqual(stdout, "")
            self.assertIn("Branespace storage recovery required:", stderr)
            self.assertIn("Core storage binding has not been initialized.", stderr)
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


if __name__ == "__main__":
    unittest.main()
