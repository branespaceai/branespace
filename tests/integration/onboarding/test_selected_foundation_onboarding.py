"""Full foundation configuration through an explicitly selected R&D store."""

import asyncio
import os
import shutil
import unittest
from contextlib import contextmanager
from dataclasses import fields, replace
from datetime import UTC, datetime
from unittest.mock import patch

from branespace.app.services.agents.sequential_presets import (
    get_sequential_agent_run_composition_preset,
    list_sequential_agent_run_composition_presets,
)
from branespace.kernel.domain.agents.presets.sequential_composition_presets import (
    SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_FAMILY_V5,
    SequentialAgentRunFunctionToolPresetDocument,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_requirements import (
    CONTEXTUAL_FUNCTION_TOOLS_PROFILE,
)
from branespace.kernel.domain.tools.agent.declarations.bindings import SavedToolBindingSet
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageError
from branespace.kernel.services.composition_presets.sequential_agent_run import (
    SequentialAgentRunCompositionPresetService,
)
from tests.integration.onboarding import test_selected_provider_preparation as preparation

fixture = preparation.fixture


class SelectedFoundationContract:
    arrange = preparation.SelectedProviderPreparationContract.arrange
    client = preparation.SelectedProviderPreparationContract.client
    snapshot = preparation.SelectedProviderPreparationContract.snapshot

    def test_missing_artifact_contract_rejects_setup_before_mutation(self):
        self.assert_missing_foundation_rejects_setup("ai.branespace.core.artifacts")

    def test_missing_compaction_rejects_setup_before_mutation(self):
        self.assert_missing_foundation_rejects_setup(fixture.COMPACTION_PLUGIN_ID)

    def assert_missing_foundation_rejects_setup(self, plugin_id):
        self.arrange()
        directory = plugin_id.removeprefix("ai.branespace.")
        shutil.rmtree(next(root / directory for root in self.roots if (root / directory).exists()))
        with self.client() as client:
            before = self.snapshot()
            status = client.get("/api/v1/onboarding", headers=fixture.AUTHORIZATION)
            self.assertEqual(status.status_code, 200, status.text)
            foundation = next(
                item for item in status.json()["foundations"] if item["plugin_id"] == plugin_id
            )
            self.assertFalse(foundation["source_discovered"])
            selection = {
                "provider_key": "ollama",
                "model_id": fixture.MODEL_ID,
                "settings": {},
                "secret_values": {},
            }
            response = client.post(
                "/api/v1/onboarding/apply",
                headers=fixture.AUTHORIZATION,
                json={"inference": selection, "embedding": selection},
            )
            self.assertEqual(response.status_code, 422, response.text)
            self.assertEqual(response.json()["failure_code"], "plugin_source_unavailable")
            self.assertEqual(response.json()["repair_plugin_ids"], [plugin_id])
            self.assertEqual(response.json()["completed_steps"], [])
            self.assertEqual(self.snapshot(), before)

    def test_apply_creates_selected_standard_agent_and_preserves_it_after_reopen(self):
        self.arrange()
        with fixture.ollama_fixture() as url, self.client() as client:
            selection = {
                "provider_key": "ollama",
                "model_id": fixture.MODEL_ID,
                "settings": {"base_url": url},
                "secret_values": {},
            }
            response = client.post(
                "/api/v1/onboarding/apply",
                headers=fixture.AUTHORIZATION,
                json={"inference": selection, "embedding": selection},
            )
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(response.json()["state"], "configured")
            self.assertFalse(response.json()["restart_required"], response.text)
            listing = list_sequential_agent_run_composition_presets(
                home=self.home, storage_provider=self.provider
            )
            self.assertIsNotNone(listing.default)
            preset = get_sequential_agent_run_composition_preset(
                home=self.home,
                storage_provider=self.reopen(),
                preset_id=listing.default.preset_id,
            )
            self.assertEqual(preset.family, SEQUENTIAL_AGENT_RUN_COMPOSITION_PRESET_FAMILY_V5)
            self.assertEqual(preset.memory_mode, "bound")
            self.assertEqual(preset.model_id, fixture.MODEL_ID)
            self.assertEqual(
                preset.compaction_provider_id, "ai.branespace.context.compaction.default"
            )
            self.assertEqual(preset.revision, listing.default.preset_revision)
            self.assertIsNotNone(preset.computer_selection_id)
            status = client.get("/api/v1/onboarding", headers=fixture.AUTHORIZATION)
            self.assertEqual(status.status_code, 200, status.text)
            self.assertEqual(status.json()["state"], "configured")
            from branespace.app.services.onboarding.queries import (
                inspect_onboarding,
            )

            inputs = dict(
                home=self.home,
                plugin_source_roots=self.roots,
                storage_provider=self.provider,
                executable_lookup=lambda _: None,
            )
            self.assertEqual(inspect_onboarding(**inputs).state, "configured")
            from branespace.app.runtime.plugins.sources import (
                discover_activation_manifest_candidates,
                discover_source_plugins,
            )
            from branespace.app.services.onboarding.observation import (
                acquire_onboarding_observation,
            )
            from branespace.app.services.onboarding.queries import (
                current_onboarding_runtime_plugin_ids,
                project_onboarding_observation,
            )

            observation = acquire_onboarding_observation(self.provider)
            discovery = discover_source_plugins(self.roots)
            source_facts = dict(
                home=self.home,
                roots=self.roots,
                discovery=discovery,
                activation_candidates=discover_activation_manifest_candidates(discovery),
                runtime_loaded_plugin_ids=frozenset(
                    current_onboarding_runtime_plugin_ids(
                        home=self.home,
                        plugin_source_roots=self.roots,
                        mounted_runtime=self.mounted,
                    )
                ),
                executable_lookup=lambda _: None,
            )
            for settings, code in (
                (None, "plugin_settings_missing"),
                (
                    replace(observation.memory_settings, plugin_version="99.0.0"),
                    "plugin_settings_release_stale",
                ),
            ):
                with self.subTest(memory_settings=code):
                    projected = project_onboarding_observation(
                        observation=replace(observation, memory_settings=settings),
                        **source_facts,
                    )
                    self.assertIn(code, {item.code for item in projected.readiness_blockers})
            before = self.snapshot()
            selection["settings"] = {}
            repeated = client.post(
                "/api/v1/onboarding/apply",
                headers=fixture.AUTHORIZATION,
                json={"inference": selection, "embedding": selection},
            )
            self.assertEqual(repeated.status_code, 200, repeated.text)
            self.assertEqual(self.snapshot(), before)

    def test_reapply_preserves_explicit_tool_customization_at_the_managed_identity(self):
        self.arrange()
        with fixture.ollama_fixture() as url, self.client() as client:
            selection = {
                "provider_key": "ollama",
                "model_id": fixture.MODEL_ID,
                "settings": {"base_url": url},
                "secret_values": {},
            }
            response = client.post(
                "/api/v1/onboarding/apply",
                headers=fixture.AUTHORIZATION,
                json={"inference": selection, "embedding": selection},
            )
            self.assertEqual(response.status_code, 200, response.text)
            with self.provider.session() as session:
                current = session.agent_profile_presets.get_default()
                record = session.agent_profile_presets.get(current.preset_id)
                document = SequentialAgentRunFunctionToolPresetDocument(
                    **{
                        field.name: getattr(record.document, field.name)
                        for field in fields(record.document)
                    },
                    function_tool_bindings=SavedToolBindingSet(()),
                    execution_profile=CONTEXTUAL_FUNCTION_TOOLS_PROFILE,
                )
                # Canonical configuration fixture; this neither prepares a Run
                # nor claims the selected Agent can execute this customization.
                customized = (
                    SequentialAgentRunCompositionPresetService(
                        presets=session.agent_profile_presets,
                        revision_use=session.sequential_revision_use,
                        events=session.events,
                        transactions=session,
                    )
                    .replace_family(
                        preset_id=record.preset_id,
                        expected_revision=record.revision,
                        document=document,
                        timestamp=datetime.now(UTC)
                        .isoformat(timespec="milliseconds")
                        .replace("+00:00", "Z"),
                        command_origin="local.http",
                        actor_id="local.node.operator",
                    )
                    .record
                )
            before = self.snapshot()
            selection["settings"] = {}
            repeated = client.post(
                "/api/v1/onboarding/apply",
                headers=fixture.AUTHORIZATION,
                json={"inference": selection, "embedding": selection},
            )
            self.assertEqual(repeated.status_code, 422, repeated.text)
            self.assertEqual(
                repeated.json()["failure_code"], "managed_sequential_preset_unavailable"
            )
            self.assertEqual(self.snapshot(), before)
            with self.reopen().session(readonly=True) as session, session.read_snapshot():
                self.assertEqual(session.agent_profile_presets.get(record.preset_id), customized)
                self.assertEqual(
                    session.agent_profile_presets.get_default().preset_revision, customized.revision
                )

    def test_profile_read_failure_retains_completed_setup_and_explicit_retry_recovers(self):
        self.arrange()
        provider = self.provider

        class UnavailableProfileReader:
            def __getattr__(self, name):
                return getattr(provider, name)

            @contextmanager
            def session(self, **kwargs):
                with (
                    provider.session(**kwargs) as session,
                    patch.object(
                        session.agent_profile_presets,
                        "get",
                        side_effect=ConversationStorageError("synthetic private native detail"),
                    ),
                ):
                    yield session

        with fixture.ollama_fixture() as url:
            selection = {
                "provider_key": "ollama",
                "model_id": fixture.MODEL_ID,
                "settings": {"base_url": url},
                "secret_values": {},
            }
            with self.client(provider=UnavailableProfileReader()) as client:
                response = client.post(
                    "/api/v1/onboarding/apply",
                    headers=fixture.AUTHORIZATION,
                    json={"inference": selection, "embedding": selection},
                )
            self.assertEqual(response.status_code, 422, response.text)
            self.assertEqual(
                response.json()["failure_code"], "managed_sequential_preset_unavailable"
            )
            self.assertNotIn("synthetic private native detail", response.text)
            self.assertTrue(
                any(
                    step.startswith("memory_settings:")
                    for step in response.json()["completed_steps"]
                )
            )
            with self.reopen().session(readonly=True) as session, session.read_snapshot():
                self.assertIsNone(session.agent_profile_presets.get_default())
            connections = self.snapshot()[1]
            self.assertEqual(len(connections), 1)
            selection["settings"] = {}
            with self.client() as client:
                retry = client.post(
                    "/api/v1/onboarding/apply",
                    headers=fixture.AUTHORIZATION,
                    json={"inference": selection, "embedding": selection},
                )
            self.assertEqual(retry.status_code, 200, retry.text)
            self.assertEqual(self.snapshot()[1], connections)
            with self.reopen().session(readonly=True) as session, session.read_snapshot():
                self.assertIsNotNone(session.agent_profile_presets.get_default())

    def test_reapply_switches_between_models_and_back_to_existing_managed_profile(self):
        self.arrange()
        asyncio.run(self.mounted.stop())
        openai_root = self.home / "openai-catalog"
        fixture.stage_manifest_plugin(
            fixture.EXTERNAL_PLUGIN_SOURCE_ROOT / "provider.openai",
            openai_root / "provider.openai",
        )
        self.roots = (*self.roots, openai_root)
        self.mounted = preparation.load_and_mount_plugin_runtime(
            home=self.home, plugin_source_roots=self.roots, storage_provider=self.provider
        )
        vault = preparation.RecordingReadWriteVault()
        with (
            patch(
                "branespace.app.services.governance.connections.lifecycle.onboarding.default_secret_vault_registry",
                return_value=vault,
            ),
            patch(
                "branespace.app.services.governance.connections.execution.credentials.default_secret_vault_registry",
                return_value=vault,
            ),
            self.client() as client,
        ):
            first = client.post(
                "/api/v1/onboarding/apply",
                headers=fixture.AUTHORIZATION,
                json={
                    "inference": {
                        "provider_key": "openai",
                        "model_id": "gpt-6.2-astra",
                        "settings": {"web_search_action_budget": 8, "reasoning_effort": "default"},
                        "secret_values": {"api_key": "sk-test-roundtrip"},
                    },
                    "embedding": {
                        "provider_key": "openai",
                        "model_id": "text-embedding-3-small",
                        "settings": {},
                        "secret_values": {},
                    },
                },
            )
            self.assertEqual(first.status_code, 200, first.text)
            second = client.post(
                "/api/v1/onboarding/apply",
                headers=fixture.AUTHORIZATION,
                json={
                    "inference": {
                        "provider_key": "openai",
                        "model_id": "gpt-5.6-sol",
                        "settings": {},
                        "secret_values": {},
                    },
                    "embedding": {
                        "provider_key": "openai",
                        "model_id": "text-embedding-3-small",
                        "settings": {},
                        "secret_values": {},
                    },
                },
            )
            self.assertEqual(second.status_code, 200, second.text)
            third = client.post(
                "/api/v1/onboarding/apply",
                headers=fixture.AUTHORIZATION,
                json={
                    "inference": {
                        "provider_key": "openai",
                        "model_id": "gpt-6.2-astra",
                        "settings": {},
                        "secret_values": {},
                    },
                    "embedding": {
                        "provider_key": "openai",
                        "model_id": "text-embedding-3-small",
                        "settings": {},
                        "secret_values": {},
                    },
                },
            )
            self.assertEqual(third.status_code, 200, third.text)
            status = client.get("/api/v1/onboarding", headers=fixture.AUTHORIZATION).json()
            self.assertEqual(status["readiness_state"], "ready")
            self.assertEqual(status["default_inference"]["model_id"], "gpt-6.2-astra")
            listing = list_sequential_agent_run_composition_presets(
                home=self.home, storage_provider=self.provider, limit=10
            )
            default_seq = get_sequential_agent_run_composition_preset(
                home=self.home,
                storage_provider=self.provider,
                preset_id=listing.default.preset_id,
            )
            self.assertEqual(default_seq.model_id, "gpt-6.2-astra")


class SQLiteFoundationTests(SelectedFoundationContract, unittest.TestCase):
    setUp = preparation.SQLiteProviderPreparationTests.setUp
    initialize = preparation.SQLiteProviderPreparationTests.initialize
    reopen = preparation.SQLiteProviderPreparationTests.reopen


@unittest.skipUnless(
    os.environ.get("BRANESPACE_TEST_POSTGRES_ENV"), "disposable PostgreSQL required"
)
class PostgreSQLFoundationTests(SelectedFoundationContract, unittest.TestCase):
    setUp = preparation.PostgreSQLProviderPreparationTests.setUp
    initialize = preparation.PostgreSQLProviderPreparationTests.initialize
    reopen = preparation.PostgreSQLProviderPreparationTests.reopen
