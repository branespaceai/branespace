"""A runner created on a blank node must see the foundations onboarding mounts."""

from __future__ import annotations

import tempfile
import unittest
from contextlib import ExitStack, closing
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from fastapi.testclient import TestClient

from branespace.app.runtime.storage.selection import initialize_selected_core as initialize_database
from branespace.app.server.application.main import create_server_app
from branespace.app.services.agents.runs.sequential.execution.foreground.artifact_handoff import (
    SequentialGeneratedArtifactHandoff,
)
from branespace.app.services.agents.runs.sequential.preparation.initial.surface import (
    _local_http_surface,
    _resolve_presenter_session,
)
from branespace.app.services.agents.sessions.runtime.sequential_runtime import (
    AgentSessionSequentialContextUnavailable,
    ProductionAgentSessionSequentialRunner,
)
from branespace.app.services.extensions.runtime.computer.computer_mounts import (
    mount_computer_resources,
)
from branespace.app.services.extensions.runtime.mounted.scopes import (
    PluginRuntimeOperationScopeRegistry,
)
from branespace.app.services.governance.local_access.web_shell_presenter import (
    InMemoryWebShellPresenterRegistry,
    WebShellPresenterBootstrap,
)
from branespace.bootstrap.home.paths import ensure_home
from branespace.data_layer.sqlite.agents.sequential_presets.store import (
    SQLiteSequentialAgentRunCompositionPresetStore,
)
from branespace.data_layer.sqlite.database.manager import (
    connect_database,
    database_path,
)
from branespace.data_layer.sqlite.governance.permissions.scoped_store import (
    SQLiteScopedPermissionGrantStore,
)
from tests.integration.onboarding.test_first_run_runtime_expansion import (
    AUTHORIZATION,
    MODEL_ID,
    OLLAMA_INFERENCE_PROVIDER_ID,
    OLLAMA_PLUGIN_ID,
    default_sequential_preset,
    ollama_fixture,
    stage_first_run_bundle_catalogs,
)

AGENT_PLUGIN_ID = "ai.branespace.core.agentic_engine"
AUTHORITY_PATH = "/api/v1/agent-runs/model-authority"


class ConversationRuntimeExpansionTests(unittest.TestCase):
    def setUp(self) -> None:
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        root = Path(self.stack.enter_context(tempfile.TemporaryDirectory()))
        self.home = ensure_home(root / ".branespace")
        initialize_database(self.home)
        source_roots = stage_first_run_bundle_catalogs(root / "plugins")
        ollama_url = self.stack.enter_context(ollama_fixture())
        with patch(
            "branespace.app.server.application.main._generate_http_command_authority_secret",
            return_value="local-secret",
        ):
            app = create_server_app(app_home=self.home, plugin_source_roots=source_roots)
        mounted = app.state.plugin_runtime
        self.mounted = mounted
        self.presenter = InMemoryWebShellPresenterRegistry(
            host_generation_id=mounted.computer_resources.host_generation_id,
            shell_origin="http://127.0.0.1:5173",
            actor_id="local.node.operator",
            authority_scope=f"app_home:{self.home}",
        )
        self.stack.callback(self.presenter.close)
        self.presenter_session = self.presenter.redeem(
            bootstrap=WebShellPresenterBootstrap(handoff_code=self.presenter.issue_handoff()),
            shell_origin="http://127.0.0.1:5173",
            actor_id="local.node.operator",
            authority_scope=f"app_home:{self.home}",
            host_generation_id=mounted.computer_resources.host_generation_id,
        )
        self.runner = ProductionAgentSessionSequentialRunner(
            app_home=self.home,
            authority_scope="local.node",
            host_generation_id=mounted.computer_resources.host_generation_id,
            shell_origin="http://127.0.0.1:5173",
            presenter_registry=object(),  # Only authority/resource inspection is exercised.
            runtime_snapshot=mounted.loading_result,
            computer_resources=mounted.computer_resources,
            challenge_custody=object(),
            command_coordinator=object(),
            generated_artifact_handoff=SequentialGeneratedArtifactHandoff(),
            mounted_runtime=mounted,
            plugin_source_roots=source_roots,
        )
        self.client = self.stack.enter_context(TestClient(app))
        applied = self.client.post(
            "/api/v1/onboarding/apply",
            headers=AUTHORIZATION,
            json={
                role: {
                    "provider_key": "ollama",
                    "model_id": MODEL_ID,
                    "settings": {"base_url": ollama_url},
                    "secret_values": {},
                }
                for role in ("inference", "embedding")
            },
        )
        self.assertEqual(applied.status_code, 200, applied.text)
        self.assertFalse(applied.json()["restart_required"])
        self.selection = {
            "agent_provider_id": f"{AGENT_PLUGIN_ID}.agent_run",
            "expected_agent_provider_plugin_id": AGENT_PLUGIN_ID,
            "model_provider_id": OLLAMA_INFERENCE_PROVIDER_ID,
            "expected_model_provider_plugin_id": OLLAMA_PLUGIN_ID,
            "model_id": MODEL_ID,
            "execution_profile": "agent.run.single_move.conversation_history.model_only.v1",
        }
        self.claimed = SimpleNamespace(
            attachments=(),
            conversation_authority_agent_provider_id=self.selection["agent_provider_id"],
            conversation_authority_agent_provider_plugin_id=AGENT_PLUGIN_ID,
            selection=SimpleNamespace(
                model_provider_id=OLLAMA_INFERENCE_PROVIDER_ID,
                model_provider_plugin_id=OLLAMA_PLUGIN_ID,
                model_id=MODEL_ID,
            ),
        )

    def revalidate(self) -> None:
        with closing(connect_database(database_path(self.home))) as connection:
            self.runner.revalidate_conversation_history_authority(
                claimed=self.claimed,
                grants=SQLiteScopedPermissionGrantStore(connection),
            )

    def test_post_onboarding_authority_is_live_and_revocation_is_still_enforced(self) -> None:
        with self.assertRaises(AgentSessionSequentialContextUnavailable):
            self.revalidate()
        granted = self.client.put(AUTHORITY_PATH, headers=AUTHORIZATION, json=self.selection)
        self.assertEqual(granted.status_code, 200, granted.text)
        self.assertTrue(granted.json()["conjunction_active"])
        self.revalidate()
        revoked = self.client.request(
            "DELETE", AUTHORITY_PATH, headers=AUTHORIZATION, json=self.selection
        )
        self.assertEqual(revoked.status_code, 200, revoked.text)
        with self.assertRaises(AgentSessionSequentialContextUnavailable):
            self.revalidate()

    def test_post_onboarding_computer_selection_uses_the_published_catalog(self) -> None:
        current = default_sequential_preset(self.client)
        with closing(connect_database(database_path(self.home))) as connection:
            preset = SQLiteSequentialAgentRunCompositionPresetStore(connection).get(
                current["preset_id"]
            )
        self.assertIsNotNone(preset)
        reference = (
            self.mounted.computer_resources.resolve_current_resource_reference_for_selection(
                selection_id=preset.document.computer_selection_id,
                durable_quarantined_physical_resource_lock_ids=(),
            )
        )
        self.assertTrue(reference)
        resources = self.client.get("/api/v1/computer-resources", headers=AUTHORIZATION)
        self.assertEqual(resources.status_code, 200, resources.text)
        self.assertIn(
            reference,
            {item["descriptor"]["resource_reference"] for item in resources.json()},
        )

    def test_pre_onboarding_presenter_remains_valid_only_in_the_same_host_lifetime(self) -> None:
        surface = _local_http_surface(
            verified_authority_scope=f"app_home:{self.home}",
            shell_origin="http://127.0.0.1:5173",
            presenter_registry=self.presenter,
            presenter_session_id=self.presenter_session.presenter_session_id,
            computer_predicates=[
                {
                    "schema_id": "computer.execute.predicate.run_delegated.v1",
                    "schema_version": 1,
                    "predicate_ordinal": 1,
                    "approval_requirement": "per_operation",
                    "predicate_kind": "exact_executable",
                    "executable": "/usr/bin/env",
                }
            ],
        )

        def resolve(mounted):
            return _resolve_presenter_session(
                surface,
                mounted_runtime=mounted,
                challenge_expires=datetime.now(UTC) + timedelta(seconds=300),
                delegation_lifetime_seconds=1800,
            )

        binding = resolve(self.mounted)
        self.assertEqual(binding.presenter_session_id, self.presenter_session.presenter_session_id)
        other_host = mount_computer_resources(
            app_home=self.home,
            facets=(),
            operation_scope_registry=PluginRuntimeOperationScopeRegistry(),
        )
        try:
            with self.assertRaisesRegex(ValueError, "Web presenter session is unavailable"):
                resolve(SimpleNamespace(computer_resources=other_host))
        finally:
            other_host.stop()


if __name__ == "__main__":
    unittest.main()
