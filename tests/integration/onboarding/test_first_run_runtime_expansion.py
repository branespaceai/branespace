from __future__ import annotations

import asyncio
import json
import os
import shutil
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from branespace.app.runtime.computer.platforms import resolve_local_computer_platform
from branespace.app.runtime.storage.selection import initialize_selected_core as initialize_database
from branespace.app.server.application.main import create_server_app
from branespace.app.services.extensions.management.lifecycle.commands import (
    activate_plugin,
    enable_plugin,
    install_plugin,
)
from branespace.app.services.extensions.runtime import (
    expand_mounted_onboarding_runtime,
    load_and_mount_plugin_runtime,
)
from branespace.bootstrap.home.paths import ensure_home
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from tests.support.secrets.local_http import RecordingSecretVault

AUTHORIZATION = {"Authorization": "Bearer local-secret"}
OLLAMA_PLUGIN_ID = "ai.branespace.provider.ollama"
OLLAMA_INFERENCE_PROVIDER_ID = "ai.branespace.provider.ollama.local"
OLLAMA_EMBEDDING_PROVIDER_ID = "ai.branespace.provider.ollama.embedding"
OPENAI_PLUGIN_ID = "ai.branespace.provider.openai"
OPENAI_INFERENCE_PROVIDER_ID = "ai.branespace.provider.openai.default"
LOCAL_RELEVANCE_PLUGIN_ID = "ai.branespace.relevance.local_vector"
LOCAL_MEMORY_PLUGIN_ID = "ai.branespace.memory.local_vector"
COMPACTION_PLUGIN_ID = "ai.branespace.context.compaction"
COMPACTION_PROVIDER_ID = "ai.branespace.context.compaction.default"
TOOLS_STEWARD_PLUGIN_ID = "ai.branespace.core.tools"
BRAVE_PLUGIN_ID = "ai.branespace.search.brave"
BRAVE_PROVIDER_ID = "ai.branespace.search.brave.web_search"
BRAVE_TARGET_ID = "brave-llm-context-v1"
BRAVE_CONNECTION_TYPE_ID = "ai.branespace.search.brave.connection.account"
MODEL_ID = "granite3.2:latest"
MODEL_DIGEST = "d" * 64
REPOSITORY_ROOT = Path(__file__).resolve().parents[3]
CORE_PLUGIN_SOURCE_ROOT = REPOSITORY_ROOT / "plugins"
EXTERNAL_PLUGIN_SOURCE_ROOT = Path(
    os.environ.get("BRANESPACE_TEST_ENGINE_ROOT", REPOSITORY_ROOT.parent / "branespace_plugins")
).resolve()


class FirstRunRuntimeExpansionTests(unittest.TestCase):
    def test_general_profile_migration_runs_when_managed_reconciliation_is_disabled(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as directory:
            home = ensure_home(Path(directory) / ".branespace")
            initialize_database(home)
            with (
                patch(
                    "branespace.app.server.application.main."
                    "_generate_http_command_authority_secret",
                    return_value="local-secret",
                ),
                patch(
                    "branespace.app.services.onboarding.runtime_reconciliation."
                    "reconcile_sequential_preset_computer_selections",
                ) as migrate_profiles,
                patch(
                    "branespace.app.services.onboarding.runtime_reconciliation."
                    "reconcile_standard_sequential_preset_resource",
                ) as reconcile_standard,
            ):
                app = create_server_app(
                    app_home=home,
                    plugin_source_roots=(),
                    reconcile_standard_agentic_foundation_on_start=False,
                )
                with TestClient(app):
                    pass

        migrate_profiles.assert_called_once()
        self.assertEqual(migrate_profiles.call_args.kwargs["home"], home)
        self.assertIsNotNone(migrate_profiles.call_args.kwargs["mounted_runtime"])
        reconcile_standard.assert_not_called()

    def test_memory_already_mounted_generation_mounts_new_computer_foundation(self) -> None:
        computer_plugin_id = resolve_local_computer_platform().plugin_id
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            home = ensure_home(root / ".branespace")
            initialize_database(home)
            source_roots = stage_first_run_bundle_catalogs(root / "verified-release-bundle")

            def admit(plugin_id: str) -> None:
                install_plugin(
                    home=home,
                    plugin_id=plugin_id,
                    plugin_source_roots=source_roots,
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                )
                enable_plugin(
                    home=home,
                    plugin_id=plugin_id,
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                )
                activation = activate_plugin(
                    home=home,
                    plugin_id=plugin_id,
                    plugin_source_roots=source_roots,
                    command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                )
                self.assertTrue(activation.activated, activation.failure_detail)

            admit(OLLAMA_PLUGIN_ID)
            admit(LOCAL_MEMORY_PLUGIN_ID)
            mounted = load_and_mount_plugin_runtime(
                home=home,
                plugin_source_roots=source_roots,
            )
            try:
                current = mounted.loading_result
                self.assertTrue(current.memory_active_generation_pin_resolvers)
                self.assertFalse(current.computer_provider_runtime_facets)
                self.assertEqual(
                    mounted.computer_resources.inspection_records(
                        durable_quarantined_physical_resource_lock_ids=()
                    ),
                    (),
                )

                admit(computer_plugin_id)
                expanded = expand_mounted_onboarding_runtime(
                    home=home,
                    plugin_source_roots=source_roots,
                    mounted_runtime=mounted,
                    required_plugin_ids=(computer_plugin_id,),
                )

                self.assertTrue(expanded.changed)
                self.assertEqual(
                    expanded.expanded_plugin_ids,
                    (computer_plugin_id,),
                )
                self.assertTrue(mounted.loading_result.memory_active_generation_pin_resolvers)
                self.assertEqual(
                    len(mounted.loading_result.computer_provider_runtime_facets),
                    1,
                )
                resources = mounted.computer_resources.inspection_records(
                    durable_quarantined_physical_resource_lock_ids=()
                )
                self.assertEqual(len(resources), 1)
                self.assertTrue(resources[0].execution_ready)
            finally:
                asyncio.run(mounted.stop())

    def test_preloaded_brave_route_survives_ollama_onboarding_and_restart(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as directory, ollama_fixture() as ollama_url:
            root = Path(directory)
            home = ensure_home(root / ".branespace")
            initialize_database(home)
            bundle_root = root / "verified-release-bundle"
            source_roots = (
                *stage_first_run_bundle_catalogs(bundle_root),
                stage_brave_search_catalog(bundle_root),
            )
            install_plugin(
                home=home,
                plugin_id=BRAVE_PLUGIN_ID,
                plugin_source_roots=source_roots,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )
            enable_plugin(
                home=home,
                plugin_id=BRAVE_PLUGIN_ID,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )
            activation = activate_plugin(
                home=home,
                plugin_id=BRAVE_PLUGIN_ID,
                plugin_source_roots=source_roots,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )
            self.assertTrue(activation.activated, activation.failure_detail)
            vault = RecordingSecretVault()

            with (
                patch(
                    "branespace.app.server.application.main."
                    "_generate_http_command_authority_secret",
                    return_value="local-secret",
                ),
                patch(
                    "branespace.app.server.application.main.default_secret_vault_registry",
                    return_value=vault,
                ),
                patch(
                    "branespace.app.server.features.governance.secrets.composition."
                    "default_secret_vault_registry",
                    return_value=vault,
                ),
                patch(
                    "branespace.app.services.agents.tools.native.provider_options."
                    "default_secret_vault_registry",
                    return_value=vault,
                ),
            ):
                app = create_server_app(
                    app_home=home,
                    plugin_source_roots=source_roots,
                    reconcile_standard_agentic_foundation_on_start=True,
                )
                with TestClient(app) as client:
                    before = runtime_document(client)
                    self.assertEqual(loaded_plugin_ids(before), {BRAVE_PLUGIN_ID})
                    brave_identity = activated_runtime_identity(before, BRAVE_PLUGIN_ID)

                    configured = client.put(
                        "/api/v1/connections/default-credential",
                        headers={
                            **AUTHORIZATION,
                            "Idempotency-Key": "brave-first-run-credential-1",
                        },
                        json={
                            "connection_type_id": BRAVE_CONNECTION_TYPE_ID,
                            "requirement_name": "api_key",
                            "secret_value": "brave-first-run-test-key",
                        },
                    )
                    self.assertEqual(configured.status_code, 200, configured.text)
                    self.assertTrue(configured.json()["configured"])
                    self.assertNotIn("brave-first-run-test-key", configured.text)

                    prepared = client.post(
                        "/api/v1/onboarding/prepare-provider",
                        headers=AUTHORIZATION,
                        json={
                            "provider_key": "ollama",
                            "settings": {"base_url": ollama_url},
                            "secret_values": {},
                        },
                    )
                    self.assertEqual(prepared.status_code, 200, prepared.text)
                    self.assertFalse(prepared.json()["restart_required"])

                    expanded = runtime_document(client)
                    self.assertEqual(
                        loaded_plugin_ids(expanded),
                        {BRAVE_PLUGIN_ID, OLLAMA_PLUGIN_ID},
                    )
                    self.assertEqual(
                        activated_runtime_identity(expanded, BRAVE_PLUGIN_ID),
                        brave_identity,
                    )

                    applied = client.post(
                        "/api/v1/onboarding/apply",
                        headers=AUTHORIZATION,
                        json={
                            "inference": {
                                "provider_key": "ollama",
                                "model_id": MODEL_ID,
                                "settings": {},
                                "secret_values": {},
                            },
                            "embedding": {
                                "provider_key": "ollama",
                                "model_id": MODEL_ID,
                                "settings": {},
                                "secret_values": {},
                            },
                        },
                    )
                    self.assertEqual(applied.status_code, 200, applied.text)
                    self.assertFalse(applied.json()["restart_required"])

                    default_before_restart = default_sequential_preset(client)
                    assert_independent_brave_ollama_composition(
                        self,
                        default_before_restart,
                    )

                restarted_app = create_server_app(
                    app_home=home,
                    plugin_source_roots=source_roots,
                    reconcile_standard_agentic_foundation_on_start=True,
                )
                with TestClient(restarted_app) as client:
                    restarted_runtime = runtime_document(client)
                    self.assertIn(BRAVE_PLUGIN_ID, loaded_plugin_ids(restarted_runtime))
                    self.assertEqual(
                        activated_runtime_identity(restarted_runtime, BRAVE_PLUGIN_ID),
                        brave_identity,
                    )
                    default_after_restart = default_sequential_preset(client)
                    assert_independent_brave_ollama_composition(
                        self,
                        default_after_restart,
                    )
                    self.assertEqual(
                        default_after_restart["preset_id"],
                        default_before_restart["preset_id"],
                    )
                    self.assertEqual(
                        default_after_restart["revision"],
                        default_before_restart["revision"],
                    )
                    self.assertEqual(
                        default_after_restart["computer_selection_id"],
                        default_before_restart["computer_selection_id"],
                    )

    def test_stopped_cli_apply_completes_standard_configuration_before_restart(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as directory, ollama_fixture() as ollama_url:
            root = Path(directory)
            home = ensure_home(root / ".branespace")
            initialize_database(home)
            source_roots = stage_first_run_bundle_catalogs(root / "verified-release-bundle")

            import io
            from contextlib import redirect_stderr, redirect_stdout

            from branespace.app.cli.main import main

            output, error = io.StringIO(), io.StringIO()
            arguments = ["onboarding", "apply", "--home", str(home)]
            for source in source_roots:
                arguments.extend(("--plugin-source-root", str(source)))
            for role in ("inference", "embedding"):
                arguments.extend(
                    (
                        f"--{role}-provider",
                        "ollama",
                        f"--{role}-model",
                        MODEL_ID,
                        f"--{role}-setting",
                        f"base_url={json.dumps(ollama_url)}",
                    )
                )
            with redirect_stdout(output), redirect_stderr(error):
                code = main(arguments)
            self.assertEqual(code, 0, output.getvalue() + error.getvalue())
            self.assertEqual(error.getvalue(), "")
            self.assertIn("restart_required: yes", output.getvalue())
            self.assertIn("memory_settings:", output.getvalue())
            self.assertIn("sequential_preset:", output.getvalue())

            with patch(
                "branespace.app.server.application.main._generate_http_command_authority_secret",
                return_value="local-secret",
            ):
                restarted_app = create_server_app(
                    app_home=home,
                    plugin_source_roots=source_roots,
                )
            with TestClient(restarted_app) as client:
                status = client.get("/api/v1/onboarding", headers=AUTHORIZATION)
                self.assertEqual(status.status_code, 200, status.text)
                self.assertEqual(status.json()["readiness_state"], "ready")
                assert_compaction_foundation(self, client)

    def test_blank_http_node_prepares_openai_and_lists_models_without_restart(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as directory:
            home = ensure_home(Path(directory) / ".branespace")
            initialize_database(home)
            source_roots = (CORE_PLUGIN_SOURCE_ROOT, EXTERNAL_PLUGIN_SOURCE_ROOT)
            with patch(
                "branespace.app.server.application.main._generate_http_command_authority_secret",
                return_value="local-secret",
            ):
                app = create_server_app(
                    app_home=home,
                    plugin_source_roots=source_roots,
                )

            vault = RecordingSecretVault()
            with (
                patch(
                    "branespace.app.services.governance.connections.lifecycle.onboarding.default_secret_vault_registry",
                    return_value=vault,
                ),
                TestClient(app) as client,
            ):
                prepared = client.post(
                    "/api/v1/onboarding/prepare-provider",
                    headers=AUTHORIZATION,
                    json={
                        "provider_key": "openai",
                        "settings": {},
                        "secret_values": {"api_key": "test-only-secret"},
                    },
                )
                self.assertEqual(prepared.status_code, 200, prepared.text)
                self.assertFalse(prepared.json()["restart_required"])
                self.assertIn(
                    f"runtime:{OPENAI_PLUGIN_ID}:loaded",
                    prepared.json()["completed_steps"],
                )
                self.assertNotIn("test-only-secret", prepared.text)

                onboarding = client.get("/api/v1/onboarding", headers=AUTHORIZATION)
                self.assertEqual(onboarding.status_code, 200, onboarding.text)
                openai = provider(onboarding.json(), "openai")
                self.assertTrue(openai["runtime_loaded"])
                self.assertEqual(openai["suggested_model_ids"][0], "gpt-5.6")

                models = client.get(
                    f"/api/v1/model-provider-options/{OPENAI_INFERENCE_PROVIDER_ID}",
                    headers=AUTHORIZATION,
                )
                self.assertEqual(models.status_code, 200, models.text)
                cards = json.loads(
                    (
                        EXTERNAL_PLUGIN_SOURCE_ROOT
                        / "provider.openai/openai_provider/model_cards.json"
                    ).read_bytes()
                )
                expected_ids = {
                    name
                    for model_id, card in cards.items()
                    if card["responses"] and "text" in card["inputs"] and "text" in card["outputs"]
                    for name in (model_id, *card["aliases"])
                }
                self.assertIn(openai["suggested_model_ids"][0], expected_ids)
                self.assertEqual(
                    [option["model_id"] for option in models.json()["options"]],
                    sorted(expected_ids),
                )
                self.assertNotIn("test-only-secret", models.text)

    def test_blank_http_node_prepares_ollama_and_discovers_models_without_restart(
        self,
    ) -> None:
        computer_plugin_id = resolve_local_computer_platform().plugin_id
        with tempfile.TemporaryDirectory() as directory, ollama_fixture() as ollama_url:
            root = Path(directory)
            home = ensure_home(root / ".branespace")
            initialize_database(home)
            bundle_root = root / "verified-release-bundle"
            source_roots = stage_first_run_bundle_catalogs(bundle_root)
            self.assertTrue(all(bundle_root in source_root.parents for source_root in source_roots))
            with patch(
                "branespace.app.server.application.main._generate_http_command_authority_secret",
                return_value="local-secret",
            ):
                app = create_server_app(
                    app_home=home,
                    plugin_source_roots=source_roots,
                )

            with TestClient(app) as client:
                before = client.get("/api/v1/onboarding", headers=AUTHORIZATION)
                self.assertEqual(before.status_code, 200, before.text)
                self.assertFalse(provider(before.json(), "ollama")["runtime_loaded"])
                compaction = next(
                    item
                    for item in before.json()["foundations"]
                    if item["plugin_id"] == COMPACTION_PLUGIN_ID
                )
                self.assertTrue(compaction["source_discovered"])
                self.assertEqual(compaction["readiness_requirement"], "runtime")
                self.assertFalse(compaction["installed"])
                self.assertFalse(compaction["runtime_loaded"])

                prepared = client.post(
                    "/api/v1/onboarding/prepare-provider",
                    headers=AUTHORIZATION,
                    json={
                        "provider_key": "ollama",
                        "settings": {"base_url": ollama_url},
                        "secret_values": {},
                    },
                )
                self.assertEqual(prepared.status_code, 200, prepared.text)
                self.assertFalse(prepared.json()["restart_required"])
                self.assertIn(
                    f"runtime:{OLLAMA_PLUGIN_ID}:loaded",
                    prepared.json()["completed_steps"],
                )

                after = client.get("/api/v1/onboarding", headers=AUTHORIZATION)
                self.assertEqual(after.status_code, 200, after.text)
                self.assertTrue(provider(after.json(), "ollama")["runtime_loaded"])

                inference = client.get(
                    f"/api/v1/model-provider-options/{OLLAMA_INFERENCE_PROVIDER_ID}",
                    headers=AUTHORIZATION,
                )
                self.assertEqual(inference.status_code, 200, inference.text)
                options = inference.json()["options"]
                self.assertEqual(len(options), 1)
                facts = options[0].pop("context_facts")
                self.assertRegex(facts.pop("revision"), r"^[0-9a-f]{64}$")
                self.assertEqual(
                    facts,
                    {
                        "model_revision": MODEL_DIGEST,
                        "context_window_tokens": 8192,
                        "input_token_limit": None,
                        "output_token_limit": None,
                        "requires_runtime_allocation": True,
                        "runtime_context_tokens": None,
                    },
                )
                self.assertEqual(
                    options,
                    [
                        {
                            "model_id": MODEL_ID,
                            "availability": "available",
                            "vector_space_digest": None,
                            "vector_space": None,
                        }
                    ],
                )

                embedding = client.get(
                    f"/api/v1/model-provider-options/{OLLAMA_EMBEDDING_PROVIDER_ID}",
                    headers=AUTHORIZATION,
                )
                self.assertEqual(embedding.status_code, 200, embedding.text)
                self.assertEqual(embedding.json()["options"][0]["model_id"], MODEL_ID)
                self.assertEqual(
                    embedding.json()["options"][0]["vector_space"]["dimensions"],
                    768,
                )

                applied = client.post(
                    "/api/v1/onboarding/apply",
                    headers=AUTHORIZATION,
                    json={
                        "inference": {
                            "provider_key": "ollama",
                            "model_id": MODEL_ID,
                            "settings": {},
                            "secret_values": {},
                        },
                        "embedding": {
                            "provider_key": "ollama",
                            "model_id": MODEL_ID,
                            "settings": {},
                            "secret_values": {},
                        },
                    },
                )
                self.assertEqual(applied.status_code, 200, applied.text)
                self.assertFalse(applied.json()["restart_required"])
                self.assertIn(
                    "runtime:ai.branespace.core.agentic_engine:loaded",
                    applied.json()["completed_steps"],
                )
                self.assertIn(
                    f"runtime:{LOCAL_RELEVANCE_PLUGIN_ID}:loaded",
                    applied.json()["completed_steps"],
                )
                self.assertIn(
                    f"runtime:{LOCAL_MEMORY_PLUGIN_ID}:loaded",
                    applied.json()["completed_steps"],
                )
                self.assertIn(
                    f"runtime:{computer_plugin_id}:loaded",
                    applied.json()["completed_steps"],
                )

                presets = client.get(
                    "/api/v1/agent-run-composition-presets?limit=100",
                    headers=AUTHORIZATION,
                )
                self.assertEqual(presets.status_code, 200, presets.text)
                self.assertEqual(presets.json()["presets"][0]["model_id"], MODEL_ID)
                self.assertEqual(presets.json()["presets"][0]["availability"], "available")
                assert_compaction_foundation(self, client)

                runtime = client.get("/api/v1/plugins/runtime", headers=AUTHORIZATION)
                self.assertEqual(runtime.status_code, 200, runtime.text)
                loaded = {
                    item["plugin_id"]
                    for item in runtime.json()["plugin_results"]
                    if item["state"] == "loaded"
                }
                self.assertEqual(
                    loaded,
                    {
                        OLLAMA_PLUGIN_ID,
                        "ai.branespace.core.agentic_engine",
                        LOCAL_RELEVANCE_PLUGIN_ID,
                        LOCAL_MEMORY_PLUGIN_ID,
                        COMPACTION_PLUGIN_ID,
                        computer_plugin_id,
                        "ai.branespace.scheduler.local",
                    },
                )

                catalog = client.get("/api/v1/plugins", headers=AUTHORIZATION)
                self.assertEqual(catalog.status_code, 200, catalog.text)
                tools_steward = next(
                    entry
                    for entry in catalog.json()["entries"]
                    if entry["plugin_id"] == TOOLS_STEWARD_PLUGIN_ID
                )
                self.assertTrue(tools_steward["source_discovered"])
                self.assertFalse(tools_steward["installed"])
                self.assertFalse(tools_steward["enabled"])
                self.assertFalse(tools_steward["activated"])
                self.assertFalse(tools_steward["runtime_loaded"])
                spatial = next(
                    entry
                    for entry in catalog.json()["entries"]
                    if entry["plugin_id"] == LOCAL_RELEVANCE_PLUGIN_ID
                )
                self.assertTrue(spatial["installed"])
                self.assertTrue(spatial["enabled"])
                self.assertTrue(spatial["activated"])
                self.assertTrue(spatial["runtime_loaded"])
                self.assertEqual(
                    Path(spatial["manifest_path"]).resolve(),
                    (
                        bundle_root
                        / "catalogs/relevance_local_vector/relevance.local_vector/plugin.json"
                    ).resolve(),
                )

            with patch(
                "branespace.app.server.application.main._generate_http_command_authority_secret",
                return_value="local-secret",
            ):
                restarted_app = create_server_app(
                    app_home=home,
                    plugin_source_roots=source_roots,
                )
            with TestClient(restarted_app) as client:
                before_reapply = client.get("/api/v1/onboarding", headers=AUTHORIZATION)
                self.assertEqual(before_reapply.status_code, 200, before_reapply.text)
                self.assertEqual(
                    before_reapply.json()["readiness_state"],
                    "ready",
                )
                assert_compaction_foundation(self, client)

                reapplied = client.post(
                    "/api/v1/onboarding/apply",
                    headers=AUTHORIZATION,
                    json={
                        "inference": {
                            "provider_key": "ollama",
                            "model_id": MODEL_ID,
                            "settings": {},
                            "secret_values": {},
                        },
                        "embedding": {
                            "provider_key": "ollama",
                            "model_id": MODEL_ID,
                            "settings": {},
                            "secret_values": {},
                        },
                    },
                )
                self.assertEqual(reapplied.status_code, 200, reapplied.text)
                self.assertFalse(reapplied.json()["restart_required"])
                self.assertTrue(
                    any(
                        step.startswith("memory_settings:")
                        for step in reapplied.json()["completed_steps"]
                    )
                )
                self.assertTrue(
                    any(
                        step.startswith("sequential_preset:")
                        for step in reapplied.json()["completed_steps"]
                    )
                )

                after_repair = client.get("/api/v1/onboarding", headers=AUTHORIZATION)
                self.assertEqual(after_repair.status_code, 200, after_repair.text)
                self.assertEqual(after_repair.json()["readiness_state"], "ready")

                sequential = client.get(
                    "/api/v1/agent-run-sequential-composition-presets?limit=100",
                    headers=AUTHORIZATION,
                )
                self.assertEqual(sequential.status_code, 200, sequential.text)
                self.assertIsNotNone(sequential.json()["default"])
                default_id = sequential.json()["default"]["preset_id"]
                default = next(
                    preset
                    for preset in sequential.json()["presets"]
                    if preset["preset_id"] == default_id
                )
                self.assertEqual(default["memory_mode"], "bound")
                self.assertEqual(default["memory_scope_id"], "default")


def stage_first_run_bundle_catalogs(bundle_root: Path) -> tuple[Path, ...]:
    """Stage the exact catalog topology consumed from a verified operator bundle."""

    catalogs = bundle_root / "catalogs"
    core = catalogs / "core"
    computer = f"provider.computer.local_{resolve_local_computer_platform().platform_family}"
    for directory in (
        "core.conversations",
        "core.artifacts",
        "core.domain_records",
        "core.models",
        "core.context_assembly",
        "core.agent_runtime",
        "core.memory",
        "core.computer_resources",
        "core.tools",
        "core.relevance",
        "core.spatial_semantics",
    ):
        stage_manifest_plugin(CORE_PLUGIN_SOURCE_ROOT / directory, core / directory)
    external = (
        (
            EXTERNAL_PLUGIN_SOURCE_ROOT / "context.compaction",
            catalogs / "compaction/context.compaction",
        ),
        (EXTERNAL_PLUGIN_SOURCE_ROOT / "scheduler.local", catalogs / "scheduler/scheduler.local"),
        (
            EXTERNAL_PLUGIN_SOURCE_ROOT / "provider.ollama",
            catalogs / "ollama_provider/provider.ollama",
        ),
        (
            EXTERNAL_PLUGIN_SOURCE_ROOT / "agentic_engine",
            catalogs / "agentic_engine/agentic_engine",
        ),
        (
            EXTERNAL_PLUGIN_SOURCE_ROOT / "relevance.local_vector",
            catalogs / "relevance_local_vector/relevance.local_vector",
        ),
        (
            EXTERNAL_PLUGIN_SOURCE_ROOT / "memory",
            catalogs / "memory/memory",
        ),
        (
            EXTERNAL_PLUGIN_SOURCE_ROOT / "agentic_computer_resource_local/plugins" / computer,
            catalogs / "computer" / computer,
        ),
    )
    for source, destination in external:
        stage_manifest_plugin(source, destination)
    return (
        core,
        catalogs / "ollama_provider",
        catalogs / "agentic_engine",
        catalogs / "relevance_local_vector",
        catalogs / "memory",
        catalogs / "computer",
        catalogs / "scheduler",
        catalogs / "compaction",
    )


def stage_brave_search_catalog(bundle_root: Path) -> Path:
    source_root = bundle_root / "catalogs/brave_search"
    stage_manifest_plugin(
        EXTERNAL_PLUGIN_SOURCE_ROOT / "search.brave",
        source_root / "search.brave",
    )
    return source_root


def stage_manifest_plugin(source: Path, destination: Path) -> None:
    manifest = json.loads((source / "plugin.json").read_text(encoding="utf-8"))
    destination.mkdir(mode=0o700, parents=True, exist_ok=False)
    for relative in (
        "plugin.json",
        *manifest.get("runtime_artifacts", []),
        *manifest.get("migrations", []),
    ):
        source_path = source / relative
        destination_path = destination / relative
        destination_path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        shutil.copyfile(source_path, destination_path)


def runtime_document(client: TestClient) -> dict[str, object]:
    response = client.get("/api/v1/plugins/runtime", headers=AUTHORIZATION)
    if response.status_code != 200:
        raise AssertionError(response.text)
    document = response.json()
    if type(document) is not dict:
        raise AssertionError("runtime projection is not an object")
    return document


def loaded_plugin_ids(document: dict[str, object]) -> set[str]:
    results = document.get("plugin_results")
    if type(results) is not list:
        raise AssertionError("runtime projection has no plugin results")
    return {
        item["plugin_id"]
        for item in results
        if type(item) is dict and item.get("state") == "loaded"
    }


def activated_runtime_identity(
    document: dict[str, object],
    plugin_id: str,
) -> dict[str, object]:
    identities = document.get("activated_plugins")
    if type(identities) is not list:
        raise AssertionError("runtime projection has no activated identities")
    matches = [
        item for item in identities if type(item) is dict and item.get("plugin_id") == plugin_id
    ]
    if len(matches) != 1:
        raise AssertionError("runtime projection has no exact activated identity")
    return matches[0]


def assert_compaction_foundation(test_case: unittest.TestCase, client: TestClient) -> None:
    catalog = client.get("/api/v1/plugins", headers=AUTHORIZATION)
    test_case.assertEqual(catalog.status_code, 200, catalog.text)
    compaction = next(
        entry for entry in catalog.json()["entries"] if entry["plugin_id"] == COMPACTION_PLUGIN_ID
    )
    for state in ("installed", "enabled", "activated", "runtime_loaded"):
        test_case.assertTrue(compaction[state], state)
    inference = client.get("/api/v1/agent-run-composition-presets?limit=100", headers=AUTHORIZATION)
    test_case.assertEqual(inference.status_code, 200, inference.text)
    document = inference.json()
    default = next(
        preset
        for preset in document["presets"]
        if preset["preset_id"] == document["default"]["preset_id"]
    )
    for preset in (default, default_sequential_preset(client)):
        test_case.assertEqual(preset["compaction_provider_plugin_id"], COMPACTION_PLUGIN_ID)
        test_case.assertEqual(preset["compaction_provider_id"], COMPACTION_PROVIDER_ID)
        selection = {
            "agent_provider_id": preset["agent_provider_id"],
            "expected_agent_provider_plugin_id": preset["agent_provider_plugin_id"],
            "model_provider_id": preset["model_provider_id"],
            "expected_model_provider_plugin_id": preset["model_provider_plugin_id"],
            "model_id": preset["model_id"],
            "preset_id": preset["preset_id"],
            "expected_preset_revision": preset["revision"],
            "execution_profile": "agent.run.single_move.conversation_history.model_only.v1",
        }
        if preset is not default:
            selection.update(
                execution_profile="agent.run.sequential.conversation_tools_trusted_host.v4",
                conversation_authority_agent_provider_id=default["agent_provider_id"],
                expected_conversation_authority_agent_provider_plugin_id=default[
                    "agent_provider_plugin_id"
                ],
                **{
                    key: value
                    for key, value in preset.items()
                    if value is not None
                    and key.startswith(("memory_", "image_generation_", "web_search_"))
                },
            )
        authority = client.get(
            "/api/v1/agent-runs/model-authority", headers=AUTHORIZATION, params=selection
        )
        test_case.assertEqual(authority.status_code, 200, authority.text)
        test_case.assertEqual(authority.json()["state"], "missing")
        grants = {grant["kind"]: grant for grant in authority.json()["required_grants"]}
        test_case.assertEqual(grants["context_compaction"]["state"], "missing")
        test_case.assertEqual(grants["compaction_summary"]["state"], "missing")
        if preset is not default:
            test_case.assertEqual(
                grants["context_compaction"]["capability_name"], "context.compact"
            )
            test_case.assertEqual(grants["compaction_summary"]["capability_name"], "model.infer")


def default_sequential_preset(client: TestClient) -> dict[str, object]:
    response = client.get(
        "/api/v1/agent-run-sequential-composition-presets?limit=100",
        headers=AUTHORIZATION,
    )
    if response.status_code != 200:
        raise AssertionError(response.text)
    document = response.json()
    default = document.get("default")
    presets = document.get("presets")
    if type(default) is not dict or type(presets) is not list:
        raise AssertionError("sequential preset projection is incomplete")
    matches = [
        item
        for item in presets
        if type(item) is dict and item.get("preset_id") == default.get("preset_id")
    ]
    if len(matches) != 1:
        raise AssertionError("sequential default is unavailable")
    return matches[0]


def assert_independent_brave_ollama_composition(
    test_case: unittest.TestCase,
    preset: dict[str, object],
) -> None:
    test_case.assertEqual(preset["model_provider_plugin_id"], OLLAMA_PLUGIN_ID)
    test_case.assertEqual(preset["model_provider_id"], OLLAMA_INFERENCE_PROVIDER_ID)
    test_case.assertEqual(preset["model_id"], MODEL_ID)
    test_case.assertEqual(preset["web_search_provider_plugin_id"], BRAVE_PLUGIN_ID)
    test_case.assertEqual(preset["web_search_provider_id"], BRAVE_PROVIDER_ID)
    test_case.assertEqual(preset["web_search_model_id"], BRAVE_TARGET_ID)


def provider(document: dict[str, object], provider_key: str) -> dict[str, object]:
    providers = document["providers"]
    if type(providers) is not list:
        raise TypeError
    matches = [
        item
        for item in providers
        if type(item) is dict and item.get("provider_key") == provider_key
    ]
    if len(matches) != 1:
        raise AssertionError
    return matches[0]


class _OllamaHandler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        if self.path == "/api/ps":
            self._send_json({"models": []})
            return
        if self.path != "/api/tags":
            self.send_error(404)
            return
        self._send_json(
            {
                "models": [
                    {
                        "name": MODEL_ID,
                        "model": MODEL_ID,
                        "digest": MODEL_DIGEST,
                    }
                ]
            }
        )

    def do_POST(self) -> None:
        if self.path != "/api/show":
            self.send_error(404)
            return
        content_length = int(self.headers.get("Content-Length", "0"))
        request = json.loads(self.rfile.read(content_length))
        if request != {"model": MODEL_ID}:
            self.send_error(400)
            return
        self._send_json(
            {
                "capabilities": ["completion", "embedding"],
                "model_info": {
                    "general.architecture": "granite",
                    "granite.embedding_length": 768,
                    "granite.context_length": getattr(self.server, "context_window_tokens", 8192),
                },
            }
        )

    def _send_json(self, document: object) -> None:
        body = json.dumps(document, separators=(",", ":")).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, _format: str, *_args: object) -> None:
        return


class ollama_fixture:
    def __enter__(self) -> str:
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), _OllamaHandler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        return f"http://127.0.0.1:{self.server.server_port}"

    def __exit__(self, *_exc_info: object) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)


if __name__ == "__main__":
    unittest.main()
