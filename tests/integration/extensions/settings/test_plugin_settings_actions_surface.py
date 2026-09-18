from __future__ import annotations

import io
import json
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

from fastapi.testclient import TestClient

from branespace.app.cli.main import main
from tools.repository.repository_paths import REPOSITORY_ROOT as PROJECT_ROOT

MEMORY_PLUGIN_ID = "ai.branespace.fixture.memory"
MEMORY_REVECTORIZE_CONTRACT_DIGEST = (
    "sha256:10a230850fc18d55f2ffb085134d9ab51ffb21d8e0de3ed01b110a7fa92dbbb9"
)
MEMORY_REVECTORIZE_HOST_COMMAND = "kernel.memory_revectorizations.start"


class PluginSettingsActionsSurfaceTests(unittest.TestCase):
    def test_cli_and_http_project_the_same_inert_settings_action(self) -> None:
        from branespace.app.server.application.main import create_server_app

        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            app_home = root / ".branespace"
            source_root = root / "plugin-sources"
            copy_memory_contract_steward_manifest(source_root)
            write_memory_provider_manifest(source_root)

            code, stdout, stderr = run_cli(
                [
                    "plugin-settings",
                    "schemas",
                    "--plugin-source-root",
                    str(source_root),
                ]
            )
            response = TestClient(
                create_server_app(
                    app_home=app_home,
                    plugin_source_roots=(source_root,),
                )
            ).get("/api/v1/plugin-settings-schemas")

            self.assertEqual(code, 0)
            self.assertEqual(stderr, "")
            self.assertEqual(response.status_code, 200)
            self.assertEqual(json.loads(stdout), response.json())
            self.assertEqual(
                response.json()["settings_actions"],
                [
                    {
                        "schema_id": "plugin.settings.action.v1",
                        "plugin_id": MEMORY_PLUGIN_ID,
                        "id": "revectorize",
                        "label": "Revectorize memories",
                        "description": "Rebuild memories using the configured embedding target.",
                        "placement": "plugin.settings",
                        "operation_contract_reference": {
                            "steward_plugin_id": "ai.branespace.core.memory",
                            "contract_id": "memory.revectorize.v1",
                            "contract_digest": MEMORY_REVECTORIZE_CONTRACT_DIGEST,
                        },
                        "host_command_name": MEMORY_REVECTORIZE_HOST_COMMAND,
                    }
                ],
            )
            self.assertEqual(response.json()["settings_action_count"], 1)
            self.assertFalse(app_home.exists())

    def test_settings_action_discovery_adds_no_generic_execution_surface(self) -> None:
        from branespace.app.server.application.main import create_server_app

        code, stdout, stderr = run_cli(["plugin-settings", "--help"])
        with tempfile.TemporaryDirectory() as tmpdir:
            openapi = (
                TestClient(create_server_app(app_home=Path(tmpdir) / ".branespace"))
                .get("/openapi.json")
                .json()
            )

        self.assertEqual(code, 0)
        self.assertEqual(stderr, "")
        self.assertIn("schemas", stdout)
        self.assertNotIn("execute", stdout)
        self.assertNotIn("invoke", stdout)
        self.assertEqual(
            set(openapi["paths"]["/api/v1/plugin-settings-schemas"]),
            {"get"},
        )
        forbidden_action_segments = {
            "action",
            "actions",
            "plugin-action",
            "plugin-actions",
            "settings-action",
            "settings-actions",
        }
        for path in openapi["paths"]:
            path_segments = {segment for segment in path.lower().split("/") if segment}
            self.assertTrue(path_segments.isdisjoint(forbidden_action_segments), path)


def run_cli(argv: list[str]) -> tuple[int, str, str]:
    stdout = io.StringIO()
    stderr = io.StringIO()
    with redirect_stdout(stdout), redirect_stderr(stderr):
        try:
            code = main(argv)
        except SystemExit as exc:
            code = int(exc.code)
    return code, stdout.getvalue(), stderr.getvalue()


def copy_memory_contract_steward_manifest(source_root: Path) -> None:
    target = source_root / "core.memory" / "plugin.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(
        (PROJECT_ROOT / "plugins" / "core.memory" / "plugin.json").read_text(encoding="utf-8"),
        encoding="utf-8",
    )


def write_memory_provider_manifest(source_root: Path) -> None:
    path = source_root / "fixture.memory" / "plugin.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(
            {
                "id": MEMORY_PLUGIN_ID,
                "name": "Fixture Memory",
                "version": "0.1.0",
                "type": "memory",
                "entrypoints": {},
                "capabilities": {
                    "provides": [],
                    "requires": [],
                },
                "brane_types": [],
                "relation_types": [],
                "event_types": [],
                "projections": [],
                "streams": [],
                "migrations": [],
                "settings_schema": {
                    "type": "object",
                    "properties": {
                        "embedding_target": {"type": "object"},
                    },
                },
                "settings_actions": [
                    {
                        "id": "revectorize",
                        "label": "Revectorize memories",
                        "description": ("Rebuild memories using the configured embedding target."),
                        "placement": "plugin.settings",
                        "operation_contract_reference": {
                            "steward_plugin_id": "ai.branespace.core.memory",
                            "contract_id": "memory.revectorize.v1",
                            "contract_digest": MEMORY_REVECTORIZE_CONTRACT_DIGEST,
                        },
                    }
                ],
            },
            sort_keys=True,
        ),
        encoding="utf-8",
    )


if __name__ == "__main__":
    unittest.main()
