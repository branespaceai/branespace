"""Assembled local Core with explicit native-store admission for R&D."""

import base64
import os
import unittest
from contextlib import closing, contextmanager, nullcontext
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient

from branespace.app.runtime.computer.platforms import resolve_local_computer_platform
from branespace.app.runtime.storage import selection
from branespace.app.server.application import local_storage
from branespace.app.services.agents.runs.function_tools.execution.persistence import RunStorage
from branespace.app.services.extensions.management.skills.catalog import (
    installed_skills,
    installed_skills_in_session,
)
from branespace.app.services.extensions.management.skills.packages import new_skill_document
from branespace.app.services.extensions.management.skills.provenance import (
    skill_provenance_recorder,
)
from branespace.app.services.extensions.management.skills.run_resources import RunSkillResources
from branespace.bootstrap.home.paths import ensure_home
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageError
from tests.integration.extensions.lifecycle import test_http_plugin_lifecycle as lifecycle
from tests.integration.onboarding import test_first_run_runtime_expansion as foundation
from tests.integration.substrate.events.test_native_stats import observation
from tests.integration.substrate.status import test_selected_notifications as native
from tests.support.http.local_server import create_server_app_with_local_secret


def _server_storage(case):
    if not hasattr(case, "destination"):
        return nullcontext()  # SQLite uses ordinary production selection.
    # The disposable PostgreSQL fixture owns its connections across server restarts.
    binding = SimpleNamespace(
        profile=selection.FULL_CORE_PROFILE, provider_id=selection.BUNDLED_POSTGRESQL_PROVIDER
    )
    services = SimpleNamespace(
        conversations=case.provider,
        configuration=case.provider,
        statistics=case.statistics(),
        native_vector_layouts=None,
        memory_native_vector_layouts=None,
        close=lambda: None,
    )
    owner = selection.SelectedCoreStorage(case.home, binding, None, services, "postgresql")
    return patch.object(local_storage, "select_core_storage", return_value=owner)


class SelectedServerContract:
    @contextmanager
    def client(self, *, roots=()):
        ensure_home(self.home)
        with _server_storage(self):
            app = create_server_app_with_local_secret(
                app_home=self.home,
                plugin_source_roots=roots,
                reconcile_standard_agentic_foundation_on_start=True,
            )
            with TestClient(app, headers=foundation.AUTHORIZATION) as client:
                yield client

    def test_shell_inspection_routes_share_selected_identity_and_configuration(self):
        with self.provider.session(readonly=True) as storage, storage.read_snapshot():
            identity = storage.local_identity.read()
        with self.client() as client:
            response = client.get("/api/v1/identity/local")
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(response.json()["principal_id"], identity.principal_id)
            self.assertEqual(response.json()["private_space_id"], identity.private_space_id)
            for path in (
                "/status",
                "/branes",
                f"/relations?target_type=brane&target_id={identity.principal_id}",
                "/jobs",
                "/runs?job_id=uncreated-job",
                "/settings?scope_type=core&scope_id=core",
                "/permission-grants",
                "/permission-grants/audit",
                "/agent-run-policy",
                "/computer-delegation-policy",
                "/plugin-settings",
                "/plugin-registries",
                "/plugins",
                "/plugins/preflight",
                "/operational-status",
                "/notifications",
                "/background-work",
                "/onboarding",
                "/model-token-usage",
                "/skills",
            ):
                with self.subTest(path=path):
                    response = client.get("/api/v1" + path)
                    self.assertEqual(response.status_code, 200, response.text)
                    for name in ("database_error", "lifecycle_error", "activation_error"):
                        self.assertIsNone(response.json().get(name), response.text)

    def test_full_server_onboarding_reopens_the_saved_foundation(self):
        roots = foundation.stage_first_run_bundle_catalogs(self.home / "catalogs")
        with foundation.ollama_fixture() as url:
            with self.client(roots=roots) as client:
                selection = {
                    "provider_key": "ollama",
                    "model_id": foundation.MODEL_ID,
                    "settings": {"base_url": url},
                    "secret_values": {},
                }
                response = client.post(
                    "/api/v1/onboarding/apply",
                    json={"inference": selection, "embedding": selection},
                )
                self.assertEqual(response.status_code, 200, response.text)
                self.assertEqual(response.json()["state"], "configured")
            self.provider = self.reopen()
            with self.client(roots=roots) as client:
                response = client.get("/api/v1/onboarding")
                self.assertEqual(response.status_code, 200, response.text)
                self.assertEqual(response.json()["state"], "configured")
                response = client.get("/api/v1/plugins")
                self.assertEqual(response.status_code, 200, response.text)
                self.assertIsNone(response.json()["lifecycle_error"], response.text)
                self.assertIsNone(response.json()["activation_error"], response.text)
                entries = {entry["plugin_id"]: entry for entry in response.json()["entries"]}
                for plugin_id in (
                    foundation.OLLAMA_PLUGIN_ID,
                    foundation.LOCAL_MEMORY_PLUGIN_ID,
                    foundation.LOCAL_RELEVANCE_PLUGIN_ID,
                    resolve_local_computer_platform().plugin_id,
                ):
                    with self.subTest(plugin_id=plugin_id):
                        self.assertTrue(entries[plugin_id]["activated"])
                        self.assertTrue(entries[plugin_id]["runtime_loaded"])
                        self.assertFalse(entries[plugin_id]["runtime_reconciliation_required"])

    def test_startup_preserves_saved_policy_and_response_preferences(self):
        requests = {
            "/api/v1/computer-delegation-policy": {
                "expected_revision": None,
                "policy": {
                    "maximum_computer_allowance": 3,
                    "maximum_delegation_lifetime_seconds": 120,
                },
            },
            "/api/v1/response-construction-selection": {
                "expected_revision": None,
                "operator_provider_ids": ["example.second", "example.first", "example.second"],
            },
        }
        saved = {}
        with self.client() as client:
            for path, body in requests.items():
                response = client.put(path, json=body)
                self.assertEqual(response.status_code, 200, response.text)
                saved[path] = response.json()
        with self.provider.session(readonly=True) as storage, storage.read_snapshot():
            before = storage.events.list_events_by_type(event_types=("kernel.setting.set",))
        self.provider = self.reopen()
        with self.client() as client:
            for path, expected in saved.items():
                with self.subTest(path=path):
                    response = client.get(path)
                    self.assertEqual(response.status_code, 200, response.text)
                    self.assertEqual(response.json(), expected)
        with self.provider.session(readonly=True) as storage, storage.read_snapshot():
            after = storage.events.list_events_by_type(event_types=("kernel.setting.set",))
        self.assertEqual(after, before)

    def test_unavailable_storage_cannot_disclose_identity_or_leak_adapter_diagnostics(self):
        with self.client() as client:
            with self.reopen().session(readonly=True) as storage, storage.read_snapshot():
                events = storage.events.list_events()
            # Inject the provider's public failure at the consumed interface.
            # Both engines retain their own real initialized store beneath it.
            with patch.object(
                type(self.provider),
                "session",
                side_effect=ConversationStorageError("private-storage-sentinel"),
            ):
                denied = client.get(
                    "/api/v1/identity/local", headers={"Authorization": "Bearer invalid"}
                )
                self.assertEqual(denied.status_code, 401, denied.text)
                unavailable = client.get("/api/v1/identity/local")
                self.assertEqual(unavailable.status_code, 503, unavailable.text)
                self.assertEqual(unavailable.headers["cache-control"], "no-store")
                self.assertNotIn("private-storage-sentinel", unavailable.text)
                catalog = client.get("/api/v1/plugins")
                self.assertEqual(catalog.status_code, 200, catalog.text)
                self.assertEqual(
                    catalog.json()["lifecycle_error"],
                    "plugin configuration storage unavailable",
                )
                self.assertNotIn("private-storage-sentinel", catalog.text)
                for path in ("/api/v1/skills", "/api/v1/skills/absent/package"):
                    skill_response = client.get(path)
                    self.assertEqual(skill_response.status_code, 422, skill_response.text)
                    self.assertNotIn("private-storage-sentinel", skill_response.text)
            recovered = client.get("/api/v1/identity/local")
            self.assertEqual(recovered.status_code, 200, recovered.text)
            with self.reopen().session(readonly=True) as storage, storage.read_snapshot():
                self.assertEqual(storage.events.list_events(), events)

    def test_token_usage_reads_native_observations_after_reopen(self):
        self.statistics().record(observation())
        self.provider = self.reopen()
        with self.client() as client:
            response = client.get("/api/v1/model-token-usage")
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(response.json()["total_tokens"], 125)
            self.assertEqual(response.json()["reported_calls"], 1)
            self.assertEqual(response.headers["cache-control"], "no-store")

    def test_unavailable_statistics_leave_core_running_without_an_empty_usage_chart(self):
        self.statistics().record(observation())
        with (
            patch.object(
                selection.SelectedCoreStorage,
                "native_statistics_repository",
                side_effect=RuntimeError("private-statistics-sentinel"),
            ),
            self.client() as client,
        ):
            response = client.get("/api/v1/model-token-usage")
            self.assertEqual(response.status_code, 503, response.text)
            self.assertNotIn("private-statistics-sentinel", response.text)
            self.assertEqual(client.get("/api/v1/identity/local").status_code, 200)

    def test_skill_http_lifecycle_preserves_captured_revision_and_selected_provenance(self):
        roots = (self.home / "plugins",)
        document = new_skill_document(
            name="review", description="Review code", instructions="PRIVATE_SKILL_V1"
        )
        files = {"review/SKILL.md": base64.b64encode(document).decode()}
        with self.client(roots=roots) as client:
            saved = client.post("/api/v1/skills", json={"files": files})
            self.assertEqual(saved.status_code, 200, saved.text)
            identity = saved.json()
            skills = client.get("/api/v1/skills").json()["skills"]
            self.assertEqual(len(skills), 1)
            skill_id = skills[0]["id"]
            with self.provider.session() as storage:
                with storage.transaction():
                    admitted = installed_skills_in_session(self.home, roots, storage=storage)
                    self.assertEqual([skill.id for skill in admitted], [skill_id])
                with storage.read_snapshot():
                    history = storage.history.current()
            with closing(RunStorage(self.provider, history)) as run_storage:
                resources = RunSkillResources(
                    home=self.home,
                    skills=installed_skills(self.home, roots, storage_provider=self.provider),
                    goal=("$review",),
                    record=skill_provenance_recorder(
                        storage=run_storage,
                        expected_history=history,
                        run_id=str(uuid4()),
                        actor_id="test.agent",
                    ),
                )
                self.assertEqual(resources.catalog({})["explicit"], [skill_id])
                first = resources.read({"skill_id": skill_id, "path": "SKILL.md"})
                self.assertIn("PRIVATE_SKILL_V1", first["text"])
                package = client.get(f"/api/v1/skills/{skill_id}/package")
                self.assertEqual(package.status_code, 200, package.text)
                files["review/SKILL.md"] = base64.b64encode(document.replace(b"V1", b"V2")).decode()
                updated = client.post(
                    "/api/v1/skills",
                    json={
                        "files": files,
                        "plugin_id": identity["plugin_id"],
                        "expected_manifest_digest": identity["manifest_digest"],
                    },
                )
                self.assertEqual(updated.status_code, 200, updated.text)
                self.assertNotEqual(updated.json()["runtime_artifact_revision"], first["revision"])
                exported = client.get(f"/api/v1/skills/{skill_id}/package")
                self.assertEqual(exported.status_code, 200, exported.text)
                self.assertIn(
                    b"PRIVATE_SKILL_V2",
                    base64.b64decode(exported.json()["files"]["review/SKILL.md"]),
                )
                source = self.home / "plugins" / identity["plugin_id"] / "plugin.json"
                source_before = source.read_bytes()
                with self.provider.session(readonly=True) as storage, storage.read_snapshot():
                    before_stale_edit = storage.events.list_events()
                stale = client.post(
                    "/api/v1/skills",
                    json={
                        "files": files,
                        "plugin_id": identity["plugin_id"],
                        "expected_manifest_digest": identity["manifest_digest"],
                    },
                )
                self.assertEqual(stale.status_code, 422, stale.text)
                self.assertEqual(source.read_bytes(), source_before)
                with self.provider.session(readonly=True) as storage, storage.read_snapshot():
                    self.assertEqual(storage.events.list_events(), before_stale_edit)
                self.assertIn(
                    "PRIVATE_SKILL_V1",
                    resources.read({"skill_id": skill_id, "path": "SKILL.md"})["text"],
                )
                entry = next(
                    e
                    for e in client.get("/api/v1/plugins").json()["entries"]
                    if e["plugin_id"] == identity["plugin_id"]
                )
                self.assertIs(entry["runtime_reconciliation_required"], False)
                disabled = client.post(
                    f"/api/v1/plugins/{identity['plugin_id']}/disable",
                    json=lifecycle.identity_body(entry),
                )
                self.assertEqual(disabled.status_code, 200, disabled.text)

                def assert_skill_receipt(receipt):
                    self.assertEqual(receipt.status_code, 200, receipt.text)
                    self.assertEqual(receipt.json()["runtime_reconciliation"], "not_required")
                    self.assertEqual(
                        receipt.json()["managed_skill_manifest_digest"],
                        updated.json()["manifest_digest"],
                    )

                assert_skill_receipt(disabled)
                self.assertEqual(client.get("/api/v1/skills").json()["skills"], [])
                self.assertIn(
                    "PRIVATE_SKILL_V1",
                    resources.read({"skill_id": skill_id, "path": "SKILL.md"})["text"],
                )
                with self.provider.session(readonly=True) as storage, storage.read_snapshot():
                    evidence = [
                        e
                        for e in storage.events.list_events()
                        if e.event_type.startswith("agent_run.skill_")
                    ]
                self.assertEqual(len(evidence), 4)
                self.assertNotIn("PRIVATE_SKILL", repr(evidence))

                def transition(operation):
                    current = next(
                        item
                        for item in client.get("/api/v1/plugins").json()["entries"]
                        if item["plugin_id"] == identity["plugin_id"]
                    )
                    response = client.post(
                        f"/api/v1/plugins/{identity['plugin_id']}/{operation}",
                        json=lifecycle.identity_body(current),
                    )
                    self.assertEqual(response.status_code, 200, response.text)
                    self.assertEqual(response.json()["runtime_reconciliation"], "not_required")
                    return response

                assert_skill_receipt(transition("enable"))
                self.assertNotIn("managed_skill_manifest_digest", transition("enable").json())
                self.assertTrue(transition("activate").json()["already_activated"])
                assert_skill_receipt(transition("uninstall"))
                self.assertEqual(client.get("/api/v1/skills").json()["skills"], [])
                transition("install")
                assert_skill_receipt(transition("enable"))
                reactivated = transition("activate")
                self.assertTrue(reactivated.json()["event_appended"])
                assert_skill_receipt(reactivated)
                self.assertEqual(len(client.get("/api/v1/skills").json()["skills"]), 1)
                assert_skill_receipt(transition("uninstall"))
        self.provider = self.reopen()
        with self.client(roots=roots) as client:
            response = client.get("/api/v1/skills")
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(response.json()["skills"], [])


class SQLiteSelectedServerTests(SelectedServerContract, unittest.TestCase):
    setUp = native.SQLiteInboxTests.setUp
    initialize = native.SelectedInboxContract.initialize
    reopen = native.SQLiteInboxTests.reopen

    def statistics(self):
        selected = self.enterContext(selection.select_core_storage(self.home))
        return selected.native_statistics_repository()


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"), "disposable PostgreSQL required"
)
class PostgreSQLSelectedServerTests(SelectedServerContract, unittest.TestCase):
    setUp = native.PostgreSQLInboxTests.setUp
    initialize = native.SelectedInboxContract.initialize
    reopen = native.PostgreSQLInboxTests.reopen

    def statistics(self):
        from branespace.data_layer.postgresql.substrate.statistics import (
            PostgreSQLNativeStatsRepository,
        )

        with self.provider.session(readonly=True) as storage, storage.read_snapshot():
            identity = storage.history.current().identity
        return PostgreSQLNativeStatsRepository(self.destination, expected_identity=identity)
