from __future__ import annotations

import io
import json
import tempfile
import unittest
import urllib.error
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from branespace.app.cli.main import main
from branespace.app.server.application.main import create_server_app
from branespace.app.services.connections import (
    create_connection,
    set_global_default_connection,
)
from branespace.app.services.models.provider_options import (
    MODEL_PROVIDER_OPTION_INSPECTION_REJECTED,
    MODEL_PROVIDER_OPTION_INSPECTION_UNAVAILABLE,
    inspect_model_provider_option,
)
from branespace.app.services.plugin_management.lifecycle import disable_plugin
from branespace.app.services.plugin_management.settings import (
    PluginSettingsCommandValidationError,
    get_plugin_settings,
    list_plugin_settings,
    replace_plugin_settings,
)
from branespace.app.services.plugin_runtime import load_plugin_runtime_providers
from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    database_path,
    initialize_database,
)
from branespace.kernel.domain.extensions.plugin_settings import (
    PLUGIN_SETTINGS_REPLACED_EVENT_TYPE,
)
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from tests.support.memory.plugin import (
    MEMORY_SETTINGS_PLUGIN_ID,
    install_enable_activate,
    write_memory_settings_fixture,
)
from tests.support.models.ollama_inference_runtime import (
    patched_snapshot_ollama_transport,
)
from tests.support.models.ollama_runtime import (
    DIGEST_A,
    OLLAMA_CONNECTION_TYPE_ID,
    OLLAMA_EMBEDDING_DIMENSIONS,
    OLLAMA_EMBEDDING_MODEL_ID,
    OLLAMA_EMBEDDING_PROVIDER_ID,
    OLLAMA_PLUGIN_ID,
    RouteOllamaHTTP,
    show_model,
    tag_model,
)
from tools.repository_paths import REPOSITORY_ROOT as PROJECT_ROOT

REPOSITORY_PLUGIN_ROOT = PROJECT_ROOT / "plugins"
OPENAI_PLUGIN_ID = "ai.branespace.provider.openai"
OPENAI_INFERENCE_PROVIDER_ID = "ai.branespace.provider.openai.default"
OPENAI_EMBEDDING_PROVIDER_ID = "ai.branespace.provider.openai.embedding"

PLUGIN_SETTINGS_PATH = f"/api/v1/plugin-settings/{MEMORY_SETTINGS_PLUGIN_ID}"
AUTHORIZATION = {"Authorization": "Bearer local-secret"}

OPENAI_SETTINGS = {
    "retention_target": {
        "provider_id": OPENAI_INFERENCE_PROVIDER_ID,
        "model_id": "gpt-5.5",
    },
    "embedding_target": {
        "provider_id": OPENAI_EMBEDDING_PROVIDER_ID,
        "model_id": "text-embedding-3-small",
    },
}
OLLAMA_SETTINGS = {
    "retention_target": OPENAI_SETTINGS["retention_target"],
    "embedding_target": {
        "provider_id": OLLAMA_EMBEDDING_PROVIDER_ID,
        "model_id": OLLAMA_EMBEDDING_MODEL_ID,
    },
}
MANUAL_RETENTION_OLLAMA_SETTINGS = {
    "retention_target": {
        "provider_id": "ai.branespace.provider.manual.inference",
        "model_id": "manual-inference-model",
    },
    "embedding_target": OLLAMA_SETTINGS["embedding_target"],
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
        initialize_database(self.app_home)
        self.source_root = root / "plugins"
        write_memory_settings_fixture(self.source_root)
        self.source_roots = (self.source_root, REPOSITORY_PLUGIN_ROOT)
        install_enable_activate(
            self.app_home,
            plugin_id=MEMORY_SETTINGS_PLUGIN_ID,
            source_roots=self.source_roots,
        )

    def test_exact_ollama_save_is_metadata_only_and_mutates_only_settings_truth(
        self,
    ) -> None:
        self._activate(OPENAI_PLUGIN_ID)
        self._activate(OLLAMA_PLUGIN_ID)
        self._configure_ollama_connection()
        before_counts = self._table_counts(("events", "settings", *NO_EFFECT_TABLES))
        before_event_count = len(self._event_types())
        route_http = RouteOllamaHTTP(
            tags_response={"models": [tag_model(OLLAMA_EMBEDDING_MODEL_ID, DIGEST_A)]},
            show_responses={
                OLLAMA_EMBEDDING_MODEL_ID: show_model(
                    capabilities=["embedding"],
                    dimensions=OLLAMA_EMBEDDING_DIMENSIONS,
                )
            },
        )

        with patched_snapshot_ollama_transport(route_http.open):
            saved = self._replace(OLLAMA_SETTINGS)

        self.assertEqual(dict(saved.settings), OLLAMA_SETTINGS)
        self.assertEqual(
            [(call["method"], call["url"].rsplit("/", 1)[-1]) for call in route_http.calls],
            [("GET", "tags"), ("POST", "show"), ("GET", "tags")],
        )
        self.assertEqual(route_http.calls[1]["body"], {"model": OLLAMA_EMBEDDING_MODEL_ID})
        self.assertFalse(
            any(call["url"].endswith(("/embed", "/generate")) for call in route_http.calls)
        )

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

    def test_saved_openai_targets_remain_exact_after_provider_disablement(self) -> None:
        self._activate(OPENAI_PLUGIN_ID)
        with patch(
            "urllib.request.build_opener",
            side_effect=AssertionError("OpenAI settings options must be metadata-only"),
        ):
            saved = self._replace(OPENAI_SETTINGS)
        settings_event_count = self._event_types().count(PLUGIN_SETTINGS_REPLACED_EVENT_TYPE)

        disabled = disable_plugin(
            home=self.app_home,
            plugin_id=OPENAI_PLUGIN_ID,
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        )
        inspected = get_plugin_settings(
            home=self.app_home,
            plugin_id=MEMORY_SETTINGS_PLUGIN_ID,
        ).snapshot
        listed = list_plugin_settings(home=self.app_home).snapshots

        self.assertEqual(disabled.state, "disabled")
        self.assertFalse(disabled.enabled)
        self.assertEqual(inspected.revision, saved.revision)
        self.assertEqual(dict(inspected.settings), OPENAI_SETTINGS)
        self.assertEqual(listed, (inspected,))
        self.assertEqual(
            self._event_types().count(PLUGIN_SETTINGS_REPLACED_EVENT_TYPE),
            settings_event_count,
        )

    def test_trusted_explicit_unavailable_openai_model_is_rejected_without_write(
        self,
    ) -> None:
        self._activate(OPENAI_PLUGIN_ID)
        unsupported = {
            **OPENAI_SETTINGS,
            "embedding_target": {
                "provider_id": OPENAI_EMBEDDING_PROVIDER_ID,
                "model_id": "unsupported-openai-embedding-model",
            },
        }
        runtime_snapshot = load_plugin_runtime_providers(
            home=self.app_home,
            plugin_source_roots=self.source_roots,
        )

        with patch(
            "urllib.request.build_opener",
            side_effect=AssertionError("OpenAI options must not perform provider HTTP"),
        ):
            inspection = inspect_model_provider_option(
                home=self.app_home,
                plugin_source_roots=self.source_roots,
                runtime_snapshot=runtime_snapshot,
                provider_id=OPENAI_EMBEDDING_PROVIDER_ID,
                model_id="unsupported-openai-embedding-model",
                capability_name="model.embed",
            )
            with self.assertRaises(PluginSettingsCommandValidationError):
                self._replace(unsupported, runtime_snapshot=runtime_snapshot)

        self.assertEqual(inspection.state, MODEL_PROVIDER_OPTION_INSPECTION_REJECTED)
        self.assertEqual(list_plugin_settings(home=self.app_home).snapshots, ())
        self.assertNotIn(PLUGIN_SETTINGS_REPLACED_EVENT_TYPE, self._event_types())

    def test_transport_unavailable_ollama_metadata_preserves_manual_exact_save(
        self,
    ) -> None:
        self._activate(OLLAMA_PLUGIN_ID)
        self._configure_ollama_connection()
        opener = RaisingMetadataOpener()

        with patched_snapshot_ollama_transport(opener.open):
            runtime_snapshot = load_plugin_runtime_providers(
                home=self.app_home,
                plugin_source_roots=self.source_roots,
            )
            inspection = inspect_model_provider_option(
                home=self.app_home,
                plugin_source_roots=self.source_roots,
                runtime_snapshot=runtime_snapshot,
                provider_id=OLLAMA_EMBEDDING_PROVIDER_ID,
                model_id=OLLAMA_EMBEDDING_MODEL_ID,
                capability_name="model.embed",
            )
            saved = self._replace(
                MANUAL_RETENTION_OLLAMA_SETTINGS,
                runtime_snapshot=runtime_snapshot,
            )

        self.assertEqual(inspection.state, MODEL_PROVIDER_OPTION_INSPECTION_UNAVAILABLE)
        self.assertEqual(dict(saved.settings), MANUAL_RETENTION_OLLAMA_SETTINGS)
        self.assertEqual(len(opener.urls), 2)
        self.assertTrue(all(url.endswith("/tags") for url in opener.urls))

    def test_cli_and_http_are_coequal_adapters_over_one_snapshot(self) -> None:
        initial = {**MANUAL_RETENTION_OLLAMA_SETTINGS, "label": "from-cli"}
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
            "branespace.app.server.application.main.generate_local_http_command_authority_token",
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

        replacement = {**MANUAL_RETENTION_OLLAMA_SETTINGS, "label": "from-http"}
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

    def _configure_ollama_connection(self) -> None:
        connection = create_connection(
            home=self.app_home,
            plugin_source_roots=self.source_roots,
            connection_type_id=OLLAMA_CONNECTION_TYPE_ID,
            display_name="Task 5 metadata-only Ollama",
            settings={},
            secret_refs={},
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        )
        set_global_default_connection(
            home=self.app_home,
            connection_type_id=OLLAMA_CONNECTION_TYPE_ID,
            connection_id=connection.connection_id,
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
        )

    def _replace(self, settings, *, runtime_snapshot=None):
        return replace_plugin_settings(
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


class RaisingMetadataOpener:
    def __init__(self) -> None:
        self.urls: list[str] = []

    def open(self, request, *, timeout: int):
        del timeout
        self.urls.append(request.full_url)
        raise urllib.error.URLError("hermetic metadata transport unavailable")


if __name__ == "__main__":
    unittest.main()
