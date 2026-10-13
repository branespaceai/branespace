from __future__ import annotations

import base64
import json
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

from fastapi.testclient import TestClient

from branespace.app.runtime.storage.selection import initialize_selected_core
from branespace.app.server.features.extensions.plugin_management.composition import (
    AppPluginLifecycleCommand,
)
from branespace.app.server.features.extensions.plugin_management.skills import (
    AppSkillManagementEndpoint,
)
from branespace.app.services.extensions.management.skills.catalog import installed_skills
from branespace.app.services.extensions.management.skills.invocation import resolve_explicit_skills
from branespace.app.services.extensions.management.skills.packages import new_skill_document
from branespace.app.services.extensions.management.skills.provenance import (
    skill_provenance_recorder,
)
from branespace.app.services.extensions.management.skills.run_resources import RunSkillResources
from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.sqlite.agents.conversation_turns.composition import (
    SQLiteConversationStorageProvider,
)
from branespace.data_layer.sqlite.database.manager import (
    database_path,
)
from branespace.surfaces.http.application.asgi import create_asgi_app
from tests.integration.extensions.lifecycle.test_http_plugin_lifecycle import (
    AUTHORIZATION,
    lifecycle_http_services,
)


class PluginSkillsIntegrationTests(unittest.TestCase):
    def test_http_install_update_disable_and_run_revision_custody(self):
        with tempfile.TemporaryDirectory() as temporary:
            home = ensure_home(Path(temporary).resolve() / "home")
            initialize_selected_core(home)
            roots = (home / "plugins",)
            provider = SQLiteConversationStorageProvider(database_path(home))
            endpoint = AppSkillManagementEndpoint(home=home, roots=roots, storage_provider=provider)
            command = AppPluginLifecycleCommand(
                storage_provider=SQLiteConversationStorageProvider(database_path(home)),
                app_home=home,
                plugin_source_roots=roots,
            )
            services = replace(
                lifecycle_http_services(command=command, requester=lambda: True),
                skill_management_endpoint=endpoint,
            )
            with TestClient(create_asgi_app(services=services)) as client:
                self.assertEqual(client.get("/api/v1/skills").status_code, 401)
                document = new_skill_document(
                    name="review", description="Review code", instructions="PRIVATE_SKILL_V1"
                )
                files = {
                    "review/SKILL.md": base64.b64encode(document).decode(),
                    "review/references/detail.md": base64.b64encode(b"DETAIL").decode(),
                    "review/scripts/check.py": base64.b64encode(b"raise SystemExit(99)").decode(),
                }
                response = client.post(
                    "/api/v1/skills", json={"files": files}, headers=AUTHORIZATION
                )
                self.assertEqual(response.status_code, 200, response.text)
                identity = response.json()
                catalog = client.get("/api/v1/skills", headers=AUTHORIZATION).json()["skills"]
                self.assertEqual(len(catalog), 1)
                skill_id = catalog[0]["id"]
                skill = installed_skills(home, roots, storage_provider=provider)[0]
                self.assertEqual(resolve_explicit_skills("Use $review", (skill,)), (skill_id,))
                inputs = home / "workspace" / "inputs"
                inputs.mkdir(parents=True)
                with provider.session() as storage:
                    with storage.read_snapshot():
                        history = storage.history.current()
                    resources = RunSkillResources(
                        storage_provider=provider,
                        home=home,
                        roots=roots,
                        goal=("$review check this",),
                        workspace=SimpleNamespace(inputs=inputs),
                        record=skill_provenance_recorder(
                            storage=storage,
                            expected_history=history,
                            run_id="11111111-1111-4111-8111-111111111111",
                            actor_id="test.agent",
                        ),
                    )
                    self.assertEqual(resources.catalog({})["explicit"], [skill_id])
                    first = resources.read({"skill_id": skill_id, "path": "SKILL.md"})
                    self.assertIn("PRIVATE_SKILL_V1", first["text"])
                    self.assertEqual(
                        (Path(first["workspace_path"]) / "references/detail.md").read_bytes(),
                        b"DETAIL",
                    )
                    for path in ("../SKILL.md", "/etc/passwd", "references/missing.md"):
                        with self.subTest(path=path), self.assertRaises(ValueError):
                            resources.read({"skill_id": skill_id, "path": path})
                    package = client.get(
                        f"/api/v1/skills/{skill_id}/package", headers=AUTHORIZATION
                    ).json()
                    package["files"]["review/SKILL.md"] = base64.b64encode(
                        document.replace(b"V1", b"V2")
                    ).decode()
                    updated = client.post(
                        "/api/v1/skills",
                        headers=AUTHORIZATION,
                        json={
                            "files": package["files"],
                            "plugin_id": identity["plugin_id"],
                            "expected_manifest_digest": identity["manifest_digest"],
                        },
                    )
                    self.assertEqual(updated.status_code, 200, updated.text)
                    self.assertNotEqual(
                        updated.json()["runtime_artifact_revision"], first["revision"]
                    )
                    self.assertIn(
                        "PRIVATE_SKILL_V1",
                        resources.read({"skill_id": skill_id, "path": "SKILL.md"})["text"],
                    )
                    current = updated.json()
                    disabled = client.post(
                        f"/api/v1/plugins/{identity['plugin_id']}/disable",
                        headers=AUTHORIZATION,
                        json={
                            "expected_source_version": current["version"],
                            "expected_source_manifest_digest": current["manifest_digest"],
                            "expected_lifecycle_version": current["version"],
                            "expected_lifecycle_state": "enabled",
                        },
                    )
                    self.assertEqual(disabled.status_code, 200, disabled.text)
                    self.assertEqual(disabled.json()["runtime_reconciliation"], "not_required")
                    self.assertEqual(
                        client.get("/api/v1/skills", headers=AUTHORIZATION).json()["skills"], []
                    )
                    self.assertIn(
                        "PRIVATE_SKILL_V1",
                        resources.read({"skill_id": skill_id, "path": "SKILL.md"})["text"],
                    )
                    with self.assertRaisesRegex(ValueError, "unavailable"):
                        RunSkillResources(
                            home=home,
                            roots=roots,
                            goal=("$review",),
                            record=lambda *_: None,
                            storage_provider=provider,
                        )
                    with storage.read_snapshot():
                        events = storage.events.list_events()
                    evidence = [
                        event for event in events if event.event_type.startswith("agent_run.skill_")
                    ]
                    self.assertEqual(len(evidence), 4)
                    self.assertNotIn("PRIVATE_SKILL", repr(evidence))
                    self.assertNotIn("DETAIL", repr(evidence))
                    self.assertTrue(all(event.payload["brane_id"] for event in evidence))
                    self.assertEqual(
                        json.loads(
                            (home / "plugins" / identity["plugin_id"] / "plugin.json").read_text()
                        )["entrypoints"],
                        {},
                    )
