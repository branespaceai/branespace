from __future__ import annotations

import io
import json
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from branespace.app.cli.main import main
from branespace.app.runtime.storage.selection import initialize_selected_core
from branespace.app.server.application.main import create_server_app
from branespace.app.services.extensions.management.lifecycle import disable_plugin
from branespace.app.services.extensions.management.settings import (
    PluginSettingsCommandValidationError,
    get_plugin_settings,
    list_plugin_settings,
    replace_plugin_settings,
)
from branespace.app.services.extensions.runtime import load_plugin_runtime_providers
from branespace.app.services.governance.connections import (
    create_connection,
    set_global_default_connection,
)
from branespace.app.services.models.provider_options import (
    MODEL_PROVIDER_OPTION_INSPECTION_REJECTED,
    MODEL_PROVIDER_OPTION_INSPECTION_UNAVAILABLE,
    inspect_model_provider_option,
)
from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    database_path,
)
from branespace.kernel.domain.extensions.plugin_settings import (
    PLUGIN_SETTINGS_REPLACED_EVENT_TYPE,
)
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from tests.support.memory.providers.plugin import (
    MEMORY_SETTINGS_PLUGIN_ID,
    install_enable_activate,
    write_memory_settings_fixture,
)
from tests.support.models.settings_options_provider import (
    SETTINGS_CONNECTION_TYPE_ID,
    SETTINGS_EMBEDDING_MODEL_ID,
    SETTINGS_EMBEDDING_PROVIDER_ID,
    SETTINGS_PROVIDER_PLUGIN_ID,
    write_settings_model_provider_fixture,
)
from tests.support.substrate.home import pinned_sqlite_provider, sqlite_storage_provider
from tools.repository.repository_paths import REPOSITORY_ROOT as PROJECT_ROOT

REPOSITORY_PLUGIN_ROOT = PROJECT_ROOT / "plugins"
PLUGIN_SETTINGS_PATH = f"/api/v1/plugin-settings/{MEMORY_SETTINGS_PLUGIN_ID}"
AUTHORIZATION = {"Authorization": "Bearer local-secret"}

PROVIDER_NEUTRAL_SETTINGS = {
    "retention_target": {
        "provider_id": "ai.branespace.fixture.manual.inference",
        "model_id": "manual-inference-model",
    },
    "embedding_target": {
        "provider_id": SETTINGS_EMBEDDING_PROVIDER_ID,
        "model_id": SETTINGS_EMBEDDING_MODEL_ID,
    },
}

NO_EFFECT_TABLES = (
    "permission_grants",
    "scoped_permission_grants",
    "jobs",
    "runs",
    "moves",
    "command_idempotency",
)


class PluginSettingsAcceptanceTests(unittest.TestCase):
    def setUp(self) -> None:
        self._temporary_directory = tempfile.TemporaryDirectory()
        self.addCleanup(self._temporary_directory.cleanup)
        root = Path(self._temporary_directory.name)
        self.app_home = ensure_home(root / ".branespace")
        initialize_selected_core(self.app_home)
        self.source_root = root / "plugins"
        self.query_log_path = root / "settings-options-queries.jsonl"
        self.handler_log_path = root / "settings-provider-handlers.log"
        write_memory_settings_fixture(self.source_root)
        write_settings_model_provider_fixture(
            self.source_root,
            query_log_path=self.query_log_path,
            handler_log_path=self.handler_log_path,
        )
        self.source_roots = (self.source_root, REPOSITORY_PLUGIN_ROOT)
        install_enable_activate(
            self.app_home,
            plugin_id=MEMORY_SETTINGS_PLUGIN_ID,
            source_roots=self.source_roots,
        )

    def test_exact_provider_neutral_save_is_metadata_only_and_mutates_only_settings_truth(
        self,
    ) -> None:
        self._activate(SETTINGS_PROVIDER_PLUGIN_ID)
        self._configure_settings_connection(unavailable=False)
        before_counts = self._table_counts(("events", "settings", *NO_EFFECT_TABLES))
        before_event_count = len(self._event_types())
        saved = self._replace(PROVIDER_NEUTRAL_SETTINGS)

        self.assertEqual(dict(saved.settings), PROVIDER_NEUTRAL_SETTINGS)
        self.assertEqual(
            self._option_queries(),
            [
                {
                    "max_options": 1,
                    "requested_model_id": SETTINGS_EMBEDDING_MODEL_ID,
                    "unavailable": False,
                }
            ],
        )
        self.assertFalse(self.handler_log_path.exists())

        after_counts = self._table_counts(("events", "settings", *NO_EFFECT_TABLES))
        self.assertEqual(after_counts["events"], before_counts["events"] + 1)
        self.assertEqual(after_counts["settings"], before_counts["settings"] + 1)
        for table in NO_EFFECT_TABLES:
            with self.subTest(table=table):
                self.assertEqual(before_counts[table], 0)
                self.assertEqual(after_counts[table], 0)
        self.assertEqual(
            self._event_types()[before_event_count:],
            (PLUGIN_SETTINGS_REPLACED_EVENT_TYPE,),
        )

    def test_saved_targets_remain_exact_after_provider_disablement(self) -> None:
        self._activate(SETTINGS_PROVIDER_PLUGIN_ID)
        self._configure_settings_connection(unavailable=False)
        saved = self._replace(PROVIDER_NEUTRAL_SETTINGS)
        settings_event_count = self._event_types().count(PLUGIN_SETTINGS_REPLACED_EVENT_TYPE)

        disabled = disable_plugin(
            home=self.app_home,
            plugin_id=SETTINGS_PROVIDER_PLUGIN_ID,
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        )
        inspected = get_plugin_settings(
            storage_provider=sqlite_storage_provider(self.app_home),
            home=self.app_home,
            plugin_id=MEMORY_SETTINGS_PLUGIN_ID,
        ).snapshot
        listed = list_plugin_settings(
            storage_provider=sqlite_storage_provider(self.app_home), home=self.app_home
        ).snapshots

        self.assertEqual(disabled.state, "disabled")
        self.assertFalse(disabled.enabled)
        self.assertEqual(inspected.revision, saved.revision)
        self.assertEqual(dict(inspected.settings), PROVIDER_NEUTRAL_SETTINGS)
        self.assertEqual(listed, (inspected,))
        self.assertEqual(
            self._event_types().count(PLUGIN_SETTINGS_REPLACED_EVENT_TYPE),
            settings_event_count,
        )

    def test_trusted_explicit_unavailable_model_is_rejected_without_write(
        self,
    ) -> None:
        self._activate(SETTINGS_PROVIDER_PLUGIN_ID)
        self._configure_settings_connection(unavailable=False)
        unsupported = {
            **PROVIDER_NEUTRAL_SETTINGS,
            "embedding_target": {
                "provider_id": SETTINGS_EMBEDDING_PROVIDER_ID,
                "model_id": "unsupported-fixture-embedding-model",
            },
        }
        runtime_snapshot = load_plugin_runtime_providers(
            home=self.app_home,
            plugin_source_roots=self.source_roots,
        )

        inspection = inspect_model_provider_option(
            home=self.app_home,
            plugin_source_roots=self.source_roots,
            runtime_snapshot=runtime_snapshot,
            provider_id=SETTINGS_EMBEDDING_PROVIDER_ID,
            model_id="unsupported-fixture-embedding-model",
            capability_name="model.embed",
        )
        with self.assertRaises(PluginSettingsCommandValidationError):
            self._replace(unsupported, runtime_snapshot=runtime_snapshot)

        self.assertEqual(inspection.state, MODEL_PROVIDER_OPTION_INSPECTION_REJECTED)
        self.assertEqual(
            list_plugin_settings(
                storage_provider=sqlite_storage_provider(self.app_home), home=self.app_home
            ).snapshots,
            (),
        )
        self.assertNotIn(PLUGIN_SETTINGS_REPLACED_EVENT_TYPE, self._event_types())

    def test_unavailable_provider_metadata_preserves_manual_exact_save(
        self,
    ) -> None:
        self._activate(SETTINGS_PROVIDER_PLUGIN_ID)
        self._configure_settings_connection(unavailable=True)
        runtime_snapshot = load_plugin_runtime_providers(
            home=self.app_home,
            plugin_source_roots=self.source_roots,
        )
        inspection = inspect_model_provider_option(
            home=self.app_home,
            plugin_source_roots=self.source_roots,
            runtime_snapshot=runtime_snapshot,
            provider_id=SETTINGS_EMBEDDING_PROVIDER_ID,
            model_id=SETTINGS_EMBEDDING_MODEL_ID,
            capability_name="model.embed",
        )
        saved = self._replace(
            PROVIDER_NEUTRAL_SETTINGS,
            runtime_snapshot=runtime_snapshot,
        )

        self.assertEqual(inspection.state, MODEL_PROVIDER_OPTION_INSPECTION_UNAVAILABLE)
        self.assertEqual(dict(saved.settings), PROVIDER_NEUTRAL_SETTINGS)
        self.assertEqual(len(self._option_queries()), 2)
        self.assertTrue(all(query["unavailable"] for query in self._option_queries()))
        self.assertFalse(self.handler_log_path.exists())

    def test_cli_and_http_are_coequal_adapters_over_one_snapshot(self) -> None:
        initial = {**PROVIDER_NEUTRAL_SETTINGS, "label": "from-cli"}
        cli_code, cli_stdout, cli_stderr = self._run_cli(
            [
                "plugin-settings",
                "replace",
                MEMORY_SETTINGS_PLUGIN_ID,
                "--home",
                str(self.app_home),
                "--plugin-source-root",
                str(self.source_root),
                "--settings-json-stdin",
                "--expect-absent",
            ],
            stdin=json.dumps(initial),
        )
        self.assertEqual(cli_code, 0, cli_stdout + cli_stderr)
        self.assertEqual(cli_stderr, "")
        cli_saved = json.loads(cli_stdout)

        with patch(
            "branespace.app.server.application.main._generate_http_command_authority_secret",
            return_value="local-secret",
        ):
            app = create_server_app(
                app_home=self.app_home,
                plugin_source_roots=self.source_roots,
            )
        client = TestClient(app)

        http_read = client.get(PLUGIN_SETTINGS_PATH, headers=AUTHORIZATION)
        self.assertEqual(http_read.status_code, 200, http_read.text)
        self.assertEqual(http_read.json(), cli_saved)

        replacement = {**PROVIDER_NEUTRAL_SETTINGS, "label": "from-http"}
        http_replaced = client.put(
            PLUGIN_SETTINGS_PATH,
            headers=AUTHORIZATION,
            json={
                "expected_revision": cli_saved["revision"],
                "settings": replacement,
            },
        )
        self.assertEqual(http_replaced.status_code, 200, http_replaced.text)

        read_code, read_stdout, read_stderr = self._run_cli(
            [
                "plugin-settings",
                "read",
                MEMORY_SETTINGS_PLUGIN_ID,
                "--home",
                str(self.app_home),
            ]
        )
        self.assertEqual(read_code, 0, read_stdout + read_stderr)
        self.assertEqual(read_stderr, "")
        self.assertEqual(json.loads(read_stdout), http_replaced.json())

    def _activate(self, plugin_id: str) -> None:
        install_enable_activate(
            self.app_home,
            plugin_id=plugin_id,
            source_roots=self.source_roots,
        )

    def _configure_settings_connection(self, *, unavailable: bool) -> None:
        connection = create_connection(
            storage_provider=sqlite_storage_provider(self.app_home),
            home=self.app_home,
            plugin_source_roots=self.source_roots,
            connection_type_id=SETTINGS_CONNECTION_TYPE_ID,
            display_name="Settings metadata fixture",
            settings={"unavailable": unavailable},
            secret_refs={},
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        )
        set_global_default_connection(
            storage_provider=sqlite_storage_provider(self.app_home),
            home=self.app_home,
            connection_type_id=SETTINGS_CONNECTION_TYPE_ID,
            connection_id=connection.connection_id,
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        )

    def _option_queries(self) -> list[dict[str, object]]:
        if not self.query_log_path.exists():
            return []
        return [
            json.loads(line)
            for line in self.query_log_path.read_text(encoding="utf-8").splitlines()
        ]

    def _replace(self, settings, *, runtime_snapshot=None):
        return replace_plugin_settings(
            storage_provider=pinned_sqlite_provider(self.app_home),
            home=self.app_home,
            plugin_source_roots=self.source_roots,
            plugin_id=MEMORY_SETTINGS_PLUGIN_ID,
            settings=settings,
            expected_revision=None,
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            runtime_snapshot=runtime_snapshot,
        )

    def _event_types(self) -> tuple[str, ...]:
        with closing(connect_database(database_path(self.app_home))) as connection:
            rows = connection.execute("SELECT event_type FROM events ORDER BY sequence").fetchall()
        return tuple(row["event_type"] for row in rows)

    def _table_counts(self, tables: tuple[str, ...]) -> dict[str, int]:
        with closing(connect_database(database_path(self.app_home))) as connection:
            return {
                table: connection.execute(f"SELECT count(*) AS count FROM {table}").fetchone()[
                    "count"
                ]
                for table in tables
            }

    def _run_cli(
        self,
        args: list[str],
        *,
        stdin: str = "",
    ) -> tuple[int, str, str]:
        stdout = io.StringIO()
        stderr = io.StringIO()
        with (
            patch("sys.stdin", io.StringIO(stdin)),
            patch("sys.stdout", stdout),
            patch("sys.stderr", stderr),
        ):
            try:
                code = main(args)
            except SystemExit as exc:
                code = int(exc.code)
        return code, stdout.getvalue(), stderr.getvalue()


if __name__ == "__main__":
    unittest.main()
