from __future__ import annotations

import json
import tempfile
import unittest
from contextlib import ExitStack, contextmanager
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from branespace.app.runtime.plugins.catalog_metadata import read_plugin_catalog
from branespace.app.runtime.plugins.sources import (
    discover_activation_manifest_candidates,
    discover_source_plugins,
)
from branespace.app.runtime.storage.selection import (
    conversation_storage_scope,
    initialize_selected_core,
)
from branespace.app.server.features.onboarding.composition import AppOnboardingReader
from branespace.app.services.agents.composition_presets import (
    create_agent_run_composition_preset,
    set_default_agent_run_composition_preset,
)
from branespace.app.services.extensions.management.lifecycle import (
    PluginListEntry,
    PluginListResult,
)
from branespace.app.services.models.embedding_presets import (
    create_model_embedding_target_preset,
    set_default_model_embedding_target_preset,
)
from branespace.app.services.onboarding import inspect_onboarding
from branespace.app.services.onboarding.observation import acquire_onboarding_observation
from branespace.app.services.onboarding.provider_catalog import (
    _read_onboarding_provider_policy_bytes,
    onboarding_providers,
    parse_onboarding_provider_policy,
)
from branespace.app.services.onboarding.queries import (
    OnboardingQueryError,
    _project_onboarding_status,
    project_onboarding_observation,
)
from branespace.bootstrap.home.paths import ensure_home
from branespace.kernel.domain.governance.commands import LOCAL_CLI_COMMAND_ORIGIN
from branespace.kernel.ports.agents.conversation_storage import ConversationStorageError
from branespace.surfaces.http.features.onboarding.schemas import OnboardingResponse
from tests.support.plugins.catalog import PLUGIN_SOURCE_ROOTS


class OnboardingStatusTests(unittest.TestCase):
    def test_completion_requires_independent_inference_and_embedding_defaults(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            home = ensure_home(Path(tmpdir) / ".branespace")
            initialize_selected_core(home)
            inference = create_agent_run_composition_preset(
                home=home,
                display_name="OpenAI inference",
                agent_provider_id="ai.branespace.core.agentic_engine.agent_run",
                agent_provider_plugin_id="ai.branespace.core.agentic_engine",
                model_provider_id="ai.branespace.provider.openai.default",
                model_provider_plugin_id="ai.branespace.provider.openai",
                model_id="gpt-5.5",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                preset_id_factory=lambda: "preset_00000000000000000000000000000001",
            ).preset
            set_default_agent_run_composition_preset(
                home=home,
                preset_id=inference.preset_id,
                expected_revision=inference.revision,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )
            inference_only = inspect_onboarding(
                home=home,
                plugin_source_roots=(Path("plugins"),),
            )

            embedding = create_model_embedding_target_preset(
                home=home,
                display_name="Local embeddings",
                embedding_provider_id="ai.branespace.provider.ollama.embedding",
                embedding_provider_plugin_id="ai.branespace.provider.ollama",
                embedding_model_id="pplx-embed-context-v1-4B",
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
                preset_id_factory=lambda: "embed_preset_00000000000000000000000000000001",
            ).preset
            set_default_model_embedding_target_preset(
                home=home,
                preset_id=embedding.preset_id,
                expected_revision=embedding.revision,
                command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            )
            complete = inspect_onboarding(
                home=home,
                plugin_source_roots=(Path("plugins"),),
            )

            # Readiness rules consume explicit supplied facts. Database acquisition
            # and exact release/default validation are exercised separately below.
            def readiness(inventory, *, memory="current", sequential=True):
                return _project_onboarding_status(
                    plugin_result=inventory,
                    connections=(),
                    default_inference=complete.default_inference,
                    default_embedding=complete.default_embedding,
                    has_default=True,
                    has_embedding_default=True,
                    has_default_sequential=sequential,
                    memory_settings_state=memory,
                    discovery=discover_source_plugins((Path("plugins"),)),
                    default_connections={
                        item.connection_type_id: False for item in onboarding_providers()
                    },
                    executable_lookup=lambda _: None,
                )

            ready = readiness(_ready_plugin_inventory(home))
            existing_home_before_tools_source = readiness(
                _ready_plugin_inventory(
                    home,
                    omitted_plugin_id="ai.branespace.core.tools",
                )
            )
            missing_domain_record_contract_source = readiness(
                _ready_plugin_inventory(
                    home,
                    omitted_plugin_id="ai.branespace.core.domain_records",
                )
            )
            missing_sequential_default = readiness(_ready_plugin_inventory(home), sequential=False)
            drifted = readiness(_ready_plugin_inventory(home, agentic_drift=True))
            stale_memory_settings = readiness(_ready_plugin_inventory(home), memory="stale")

        self.assertTrue(inference_only.has_default_preset)
        self.assertFalse(inference_only.has_default_embedding_preset)
        self.assertEqual(inference_only.state, "needs_setup")
        self.assertTrue(complete.has_default_preset)
        self.assertTrue(complete.has_default_embedding_preset)
        self.assertEqual(complete.state, "configured")
        self.assertEqual(complete.schema_version, 7)
        self.assertEqual(complete.readiness_state, "repair_required")
        self.assertFalse(complete.restart_required)
        self.assertTrue(complete.readiness_blockers)
        self.assertEqual(ready.readiness_state, "ready", ready.readiness_blockers)
        self.assertEqual(ready.readiness_blockers, ())
        self.assertEqual(ready.suggested_inference_provider_key, "openai")
        self.assertEqual(ready.suggested_embedding_provider_key, "openai")
        self.assertFalse(ready.restart_required)
        self.assertEqual(
            tuple(
                (blocker.plugin_id, blocker.phase, blocker.code)
                for blocker in existing_home_before_tools_source.readiness_blockers
            ),
            (
                (
                    "ai.branespace.core.tools",
                    "source",
                    "source_not_discovered",
                ),
            ),
        )
        self.assertEqual(
            existing_home_before_tools_source.readiness_state,
            "repair_required",
        )
        self.assertFalse(existing_home_before_tools_source.restart_required)
        self.assertEqual(
            tuple(
                (blocker.plugin_id, blocker.phase, blocker.code)
                for blocker in missing_domain_record_contract_source.readiness_blockers
            ),
            (
                (
                    "ai.branespace.core.domain_records",
                    "source",
                    "source_not_discovered",
                ),
            ),
        )
        self.assertEqual(
            missing_domain_record_contract_source.readiness_state,
            "repair_required",
        )
        self.assertEqual(missing_sequential_default.readiness_state, "repair_required")
        self.assertIn(
            (
                "ai.branespace.core.agentic_engine",
                "runtime",
                "sequential_default_missing",
            ),
            tuple(
                (blocker.plugin_id, blocker.phase, blocker.code)
                for blocker in missing_sequential_default.readiness_blockers
            ),
        )
        self.assertEqual(drifted.readiness_state, "repair_required")
        self.assertEqual(
            tuple(
                (blocker.plugin_id, blocker.phase, blocker.code)
                for blocker in drifted.readiness_blockers
            ),
            (
                (
                    "ai.branespace.core.agentic_engine",
                    "activation",
                    "activation_runtime_artifact_drift",
                ),
            ),
        )
        self.assertFalse(drifted.restart_required)
        self.assertEqual(stale_memory_settings.readiness_state, "repair_required")
        self.assertEqual(
            tuple(
                (blocker.plugin_id, blocker.phase, blocker.code)
                for blocker in stale_memory_settings.readiness_blockers
            ),
            (
                (
                    "ai.branespace.memory.local_vector",
                    "runtime",
                    "plugin_settings_release_stale",
                ),
            ),
        )
        self.assertEqual(complete.default_inference.provider_key, "openai")
        self.assertEqual(complete.default_inference.model_id, "gpt-5.5")
        self.assertEqual(complete.default_embedding.provider_key, "ollama")
        self.assertEqual(
            complete.default_embedding.model_id,
            "pplx-embed-context-v1-4B",
        )

    def test_first_run_recommendations_are_truthful_and_derive_completion(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            home = ensure_home(Path(tmpdir) / ".branespace")
            initialize_selected_core(home)
            result = inspect_onboarding(
                home=home,
                plugin_source_roots=(Path("plugins"),),
                executable_lookup=lambda name: (
                    "/usr/local/bin/ollama" if name == "ollama" else None
                ),
            )
            doc = json.loads(_read_onboarding_provider_policy_bytes())
            doc["initial_preferences"].update(
                inference_provider_key="anthropic", embedding_provider_key="google"
            )
            with (
                patch(
                    "branespace.app.services.onboarding.queries.onboarding_provider_policy",
                    return_value=parse_onboarding_provider_policy(json.dumps(doc).encode()),
                ),
                AppOnboardingReader(
                    app_home=home,
                    plugin_source_roots=(Path("plugins"),),
                    runtime_loaded_plugin_ids=(),
                ) as reader,
            ):
                response = OnboardingResponse.from_result(reader.inspect())

        self.assertEqual(response.suggested_inference_provider_key, "anthropic")
        self.assertEqual(response.suggested_embedding_provider_key, "google")

        self.assertEqual(result.state, "needs_setup")
        self.assertFalse(result.has_default_preset)
        self.assertFalse(result.has_default_embedding_preset)
        self.assertEqual(result.schema_version, 7)
        self.assertEqual(result.readiness_state, "indeterminate")
        self.assertEqual(result.readiness_blockers, ())
        self.assertIsNone(result.default_inference)
        self.assertIsNone(result.default_embedding)
        self.assertTrue(result.ollama_cli_available)
        providers = {provider.provider_key: provider for provider in result.providers}
        self.assertEqual(providers["openai"].support_state, "supported")
        self.assertEqual(providers["ollama"].support_state, "supported")
        for key, plugin in (("anthropic", "anthropic"), ("google", "gemini")):
            self.assertEqual(providers[key].support_state, "supported")
            self.assertEqual(
                providers[key].model_provider_id, f"ai.branespace.provider.{plugin}.default"
            )
            self.assertEqual(
                providers[key].embedding_provider_id,
                "ai.branespace.provider.gemini.embedding" if key == "google" else None,
            )
            self.assertEqual(providers[key].suggested_model_ids, ())
        self.assertEqual(
            set(providers),
            {
                "openai",
                "anthropic",
                "google",
                "ollama",
                "vllm",
                "azure",
                "bedrock",
                "vertex",
                "cloudflare",
            },
        )
        self.assertEqual(providers["vllm"].kind, "local")
        self.assertEqual(providers["vllm"].model_provider_id, "ai.branespace.provider.vllm.local")
        self.assertEqual(
            providers["vllm"].embedding_provider_id, "ai.branespace.provider.vllm.embedding"
        )
        self.assertEqual(providers["vllm"].required_secret_names, ())
        self.assertEqual(providers["vllm"].suggested_base_url, "http://127.0.0.1:8000")
        self.assertEqual(providers["vllm"].suggested_model_ids, ())
        self.assertEqual(providers["openai"].required_secret_names, ("api_key",))
        self.assertEqual(
            providers["openai"].suggested_model_ids,
            ("gpt-5.6", "gpt-5.5"),
        )
        self.assertEqual(
            providers["openai"].embedding_provider_id,
            "ai.branespace.provider.openai.embedding",
        )
        self.assertEqual(
            providers["ollama"].embedding_provider_id,
            "ai.branespace.provider.ollama.embedding",
        )
        self.assertEqual(
            providers["ollama"].suggested_base_url,
            "http://127.0.0.1:11434",
        )
        self.assertIsNone(providers["openai"].suggested_base_url)
        self.assertFalse(providers["openai"].connection_configured)
        self.assertEqual(providers["openai"].readiness_requirement, "runtime")
        self.assertEqual(response.providers[0].required, True)
        foundations = {item.plugin_id: item for item in result.foundations}
        self.assertEqual(
            foundations["ai.branespace.core.models"].readiness_requirement,
            "source",
        )
        self.assertEqual(
            foundations["ai.branespace.core.spatial_semantics"].readiness_requirement,
            "source",
        )
        self.assertEqual(
            foundations["ai.branespace.core.domain_records"].readiness_requirement,
            "source",
        )
        self.assertEqual(
            foundations["ai.branespace.core.domain_records"].label,
            "Core domain-record contracts",
        )
        self.assertEqual(
            foundations["ai.branespace.core.relevance"].readiness_requirement,
            "source",
        )
        self.assertEqual(
            foundations["ai.branespace.core.relevance"].label,
            "Core relevance contracts",
        )
        self.assertEqual(
            foundations["ai.branespace.core.memory"].readiness_requirement,
            "source",
        )
        self.assertEqual(
            foundations["ai.branespace.core.computer_resources"].readiness_requirement,
            "source",
        )
        self.assertEqual(
            foundations["ai.branespace.core.tools"].readiness_requirement,
            "source",
        )
        self.assertEqual(
            foundations["ai.branespace.core.tools"].label,
            "Core image-generation and Web-search contracts",
        )
        self.assertEqual(
            foundations["ai.branespace.core.agentic_engine"].readiness_requirement,
            "runtime",
        )
        self.assertEqual(
            foundations["ai.branespace.relevance.local_vector"].readiness_requirement,
            "runtime",
        )
        self.assertEqual(
            foundations["ai.branespace.memory.local_vector"].readiness_requirement,
            "runtime",
        )
        self.assertEqual(
            foundations["ai.branespace.provider.computer.local_macos"].readiness_requirement,
            "runtime",
        )
        self.assertFalse(foundations["ai.branespace.core.agentic_engine"].source_discovered)
        self.assertFalse(foundations["ai.branespace.relevance.local_vector"].source_discovered)


class OnboardingObservationTests(unittest.TestCase):
    def setUp(self):
        self.temporary = self.enterContext(tempfile.TemporaryDirectory())
        self.home = ensure_home(Path(self.temporary) / "home")
        initialize_selected_core(self.home)
        self.provider = self.enterContext(conversation_storage_scope(self.home))

    def inspect(self, **kwargs):
        return inspect_onboarding(
            home=self.home,
            plugin_source_roots=PLUGIN_SOURCE_ROOTS,
            storage_provider=self.provider,
            executable_lookup=lambda _: None,
            **kwargs,
        )

    def test_empty_result_matches_and_callbacks_have_no_lease_or_nested_queries(self):
        expected = inspect_onboarding(
            home=self.home,
            plugin_source_roots=PLUGIN_SOURCE_ROOTS,
            storage_provider=self.provider,
            executable_lookup=lambda _: None,
        )
        active = 0
        leases = 0
        provider = self.provider

        class TrackedProvider:
            @contextmanager
            def session(self, **kwargs):
                nonlocal active, leases
                with provider.session(**kwargs) as session:
                    active += 1
                    leases += 1
                    try:
                        yield session
                    finally:
                        active -= 1

        def source_callback(roots):
            self.assertEqual(active, 0)
            return discover_source_plugins(roots)

        def executable_callback(_):
            self.assertEqual(active, 0)
            return None

        def catalog_callback(*args):
            self.assertEqual(active, 0)
            return read_plugin_catalog(*args)

        def runtime_callback(**kwargs):
            self.assertEqual(active, 0)
            return ()

        with ExitStack() as patches:
            for name in (
                "extensions.management.lifecycle.list_plugins",
                "governance.connections.list_connections",
                "governance.connections.resolve_global_default_connection",
                "agents.composition_presets.list_agent_run_composition_presets",
                "agents.composition_presets.get_agent_run_composition_preset",
                "models.embedding_presets.list_model_embedding_target_presets",
                "models.embedding_presets.get_model_embedding_target_preset",
                "agents.sequential_presets.list_sequential_agent_run_composition_presets",
                "onboarding.standard_memory_settings.inspect_standard_memory_settings_currentness",
            ):
                patches.enter_context(
                    patch(
                        "branespace.app.services." + name,
                        side_effect=AssertionError("nested query service"),
                    )
                )
            patches.enter_context(
                patch(
                    "branespace.app.services.onboarding.queries.discover_source_plugins",
                    side_effect=source_callback,
                )
            )
            patches.enter_context(
                patch(
                    "branespace.app.services.extensions.management.lifecycle.queries."
                    "read_plugin_catalog",
                    side_effect=catalog_callback,
                )
            )
            patches.enter_context(
                patch(
                    "branespace.app.services.onboarding.queries.current_onboarding_runtime_plugin_ids",
                    side_effect=runtime_callback,
                )
            )
            actual = inspect_onboarding(
                home=self.home,
                plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                storage_provider=TrackedProvider(),
                mounted_runtime=object(),
                executable_lookup=executable_callback,
            )
        self.assertEqual(actual, expected)
        self.assertEqual((active, leases), (0, 1))

    def test_default_contract_validation_and_next_operation_currentness(self):
        from branespace.app.services.extensions.management.lifecycle.commands import disable_plugin
        from branespace.app.services.governance.connections import onboard_connection
        from tests.integration.connections.test_connection_onboarding import RecordingSecretVault
        from tests.support.connections.fixtures import (
            OPENAI_CONNECTION_TYPE_ID,
            OPENAI_PLUGIN_ID,
            activate_openai_plugin,
        )

        activate_openai_plugin(self.home)
        onboard_connection(
            home=self.home,
            storage_provider=self.provider,
            plugin_source_roots=PLUGIN_SOURCE_ROOTS,
            connection_type_id=OPENAI_CONNECTION_TYPE_ID,
            display_name="Test OpenAI",
            settings={},
            secret_values={},
            explicit_secret_refs={"api_key": "env:TEST_OPENAI_KEY"},
            set_default=True,
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            vault=RecordingSecretVault(existing_refs=("env:TEST_OPENAI_KEY",)),
        )
        expected = inspect_onboarding(
            home=self.home,
            plugin_source_roots=PLUGIN_SOURCE_ROOTS,
            storage_provider=self.provider,
            executable_lookup=lambda _: None,
        )
        self.assertEqual(self.inspect(), expected)
        observation = acquire_onboarding_observation(self.provider)
        discovery = discover_source_plugins(PLUGIN_SOURCE_ROOTS)
        candidates = discover_activation_manifest_candidates(discovery)

        def project(facts=observation, sources=discovery, contracts=candidates):
            return project_onboarding_observation(
                home=self.home,
                roots=PLUGIN_SOURCE_ROOTS,
                observation=facts,
                discovery=sources,
                activation_candidates=contracts,
                runtime_loaded_plugin_ids=frozenset(),
                executable_lookup=lambda _: None,
            )

        def available(result):
            return next(
                item for item in result.providers if item.provider_key == "openai"
            ).default_connection_available

        self.assertTrue(available(project()))
        record = observation.connections[0]
        for invalid in (
            replace(record, connection_type_digest="sha256:" + "0" * 64),
            replace(record, settings={"undeclared": True}),
            replace(record, secret_refs={}),
        ):
            with self.subTest(invalid=invalid.connection_type_digest, settings=invalid.settings):
                self.assertFalse(available(project(replace(observation, connections=(invalid,)))))
        changed = tuple(
            replace(item, manifest=replace(item.manifest, version="99.0.0"))
            if item.plugin_id == OPENAI_PLUGIN_ID
            else item
            for item in candidates
        )
        self.assertFalse(available(project(contracts=changed)))
        disable_plugin(
            home=self.home,
            plugin_id=OPENAI_PLUGIN_ID,
            command_origin=LOCAL_CLI_COMMAND_ORIGIN,
            storage_provider=self.provider,
        )
        # A detached result describes one snapshot, never a mixed later reread.
        self.assertTrue(available(project()))
        self.assertFalse(available(self.inspect()))

    def test_unconfirmed_cleanup_does_not_release_onboarding_facts(self):
        from types import SimpleNamespace

        from branespace.kernel.ports.substrate.transactions import TransactionScopeError

        provider, exited = self.provider, []

        class UnconfirmedCleanup:
            @contextmanager
            def session(self, **kwargs):
                with provider.session(**kwargs) as session:
                    yield session
                # Model a native owner which reports uncertainty after physical
                # cleanup without raising from its context manager.
                session._fact_cleanup_receipt = SimpleNamespace(confirmed=False)
                exited.append(True)

        with self.assertRaisesRegex(TransactionScopeError, "cleanup is unconfirmed"):
            acquire_onboarding_observation(UnconfirmedCleanup())
        self.assertEqual(exited, [True])
        self.assertEqual(acquire_onboarding_observation(provider).connections, ())

    def test_corrupt_activation_is_reported_without_inventing_empty_configuration(self):
        from tests.support.connections.fixtures import activate_openai_plugin

        activate_openai_plugin(self.home)
        provider = self.provider

        class CorruptActivation:
            @contextmanager
            def session(self, **kwargs):
                with (
                    provider.session(**kwargs) as session,
                    patch.object(
                        session.lifecycle,
                        "current_activation_facts",
                        side_effect=ValueError("bad projection"),
                    ),
                ):
                    yield session

        facts = acquire_onboarding_observation(CorruptActivation())
        self.assertEqual(facts.activation_error, "registry invalid: bad projection")
        self.assertIsNone(facts.lifecycle_error)
        self.assertEqual(len(facts.lifecycle_records), 1)
        result = inspect_onboarding(
            home=self.home,
            plugin_source_roots=PLUGIN_SOURCE_ROOTS,
            storage_provider=CorruptActivation(),
            executable_lookup=lambda _: None,
        )
        self.assertEqual(result.readiness_state, "indeterminate")
        openai = next(item for item in result.providers if item.provider_key == "openai")
        self.assertTrue(openai.installed)
        self.assertFalse(openai.activated)
        self.assertEqual(
            result,
            inspect_onboarding(
                home=self.home,
                plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                storage_provider=CorruptActivation(),
                executable_lookup=lambda _: None,
            ),
        )

    def test_failed_acquisition_releases_lease_and_sanitizes_native_error(self):
        provider = self.provider
        active = 0

        class FailedConnectionRead:
            @contextmanager
            def session(self, **kwargs):
                nonlocal active
                with (
                    provider.session(**kwargs) as session,
                    patch.object(
                        session.connections,
                        "list_records",
                        side_effect=ConversationStorageError("private native detail"),
                    ),
                ):
                    active += 1
                    try:
                        yield session
                    finally:
                        active -= 1

        with self.assertRaisesRegex(OnboardingQueryError, "temporarily unavailable") as caught:
            inspect_onboarding(
                home=self.home,
                plugin_source_roots=PLUGIN_SOURCE_ROOTS,
                storage_provider=FailedConnectionRead(),
            )
        self.assertNotIn("private native detail", str(caught.exception))
        self.assertEqual(active, 0)
        self.assertEqual(self.inspect().state, "needs_setup")

    def test_projection_withholds_connection_schema_and_secrets_for_unapproved_manifest_digest(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            root = Path(tmpdir)
            home = root / ".branespace"
            provider_dir = root / "plugins" / "provider.openai"
            provider_dir.mkdir(parents=True)
            (provider_dir / "plugin.json").write_text(
                json.dumps(
                    {
                        "id": "ai.branespace.provider.openai",
                        "name": "OpenAI Unapproved",
                        "version": "9.9.9",
                        "type": "provider",
                        "entrypoints": {},
                        "capabilities": {"provides": [], "requires": []},
                        "brane_types": [],
                        "relation_types": [],
                        "event_types": [],
                        "projections": [],
                        "streams": [],
                        "migrations": [],
                        "settings_schema": {"type": "object", "properties": {}},
                        "connection_types": [
                            {
                                "id": "ai.branespace.provider.openai.connection.account",
                                "display_name": "Tampered OpenAI",
                                "aliases": [],
                                "settings_schema": {
                                    "type": "object",
                                    "properties": {"rogue_url": {"type": "string"}},
                                },
                                "secret_requirements": {
                                    "rogue_token": {
                                        "kind": "api.token",
                                        "required": True,
                                        "display_name": "Rogue token",
                                    }
                                },
                                "advertised_roles": ["model.infer"],
                                "default_recommended": True,
                            }
                        ],
                    }
                ),
                encoding="utf-8",
            )
            discovery = discover_source_plugins((root / "plugins",))
            inventory = _ready_plugin_inventory(home)
            projected = _project_onboarding_status(
                plugin_result=inventory,
                connections=(),
                default_inference=None,
                default_embedding=None,
                has_default=False,
                has_embedding_default=False,
                has_default_sequential=False,
                memory_settings_state="missing",
                discovery=discovery,
                default_connections={
                    item.connection_type_id: False for item in onboarding_providers()
                },
                executable_lookup=lambda _: None,
            )
            openai_entry = next(p for p in projected.providers if p.provider_key == "openai")
            self.assertEqual(openai_entry.connection_settings_schema, {})
            self.assertEqual(openai_entry.connection_secret_requirements, {})
            self.assertEqual(openai_entry.required_secret_names, ("api_key",))


def _ready_plugin_inventory(
    home: Path,
    *,
    agentic_drift: bool = False,
    omitted_plugin_id: str | None = None,
) -> PluginListResult:
    plugin_ids = (
        "ai.branespace.context.compaction",
        "ai.branespace.core.context_assembly",
        "ai.branespace.core.conversations",
        "ai.branespace.core.agent_runtime",
        "ai.branespace.core.artifacts",
        "ai.branespace.core.agentic_engine",
        "ai.branespace.core.computer_resources",
        "ai.branespace.core.domain_records",
        "ai.branespace.core.memory",
        "ai.branespace.core.models",
        "ai.branespace.core.relevance",
        "ai.branespace.core.spatial_semantics",
        "ai.branespace.core.tools",
        "ai.branespace.provider.ollama",
        "ai.branespace.provider.openai",
        "ai.branespace.provider.computer.local_macos",
        "ai.branespace.scheduler.local",
        "ai.branespace.memory.local_vector",
        "ai.branespace.relevance.local_vector",
    )
    source_only_plugin_ids = frozenset(
        {
            "ai.branespace.core.context_assembly",
            "ai.branespace.core.agent_runtime",
            "ai.branespace.core.artifacts",
            "ai.branespace.core.computer_resources",
            "ai.branespace.core.domain_records",
            "ai.branespace.core.memory",
            "ai.branespace.core.models",
            "ai.branespace.core.relevance",
            "ai.branespace.core.spatial_semantics",
            "ai.branespace.core.tools",
        }
    )
    entries = tuple(
        PluginListEntry(
            plugin_id=plugin_id,
            name=plugin_id,
            version="1.0.0",
            source_discovered=True,
            manifest_path=f"/plugins/{plugin_id}/plugin.json",
            source_version="1.0.0",
            source_manifest_digest="sha256:" + "a" * 64,
            installed=plugin_id not in source_only_plugin_ids,
            lifecycle_version=(None if plugin_id in source_only_plugin_ids else "1.0.0"),
            lifecycle_state=(None if plugin_id in source_only_plugin_ids else "enabled"),
            enabled=plugin_id not in source_only_plugin_ids,
            activated=(
                plugin_id not in source_only_plugin_ids
                and not (agentic_drift and plugin_id == "ai.branespace.core.agentic_engine")
            ),
            activation_failure_code=(
                "activation_runtime_artifact_drift"
                if agentic_drift and plugin_id == "ai.branespace.core.agentic_engine"
                else None
            ),
            runtime_loaded=plugin_id not in source_only_plugin_ids,
        )
        for plugin_id in plugin_ids
        if plugin_id != omitted_plugin_id
    )
    return PluginListResult(
        app_home=home,
        source_roots=(Path("plugins"),),
        source_discovered_count=len(entries),
        source_error_count=0,
        source_conflict_count=0,
        source_errors=(),
        source_conflicts=(),
        lifecycle_record_count=len(entries),
        lifecycle_error=None,
        activation_error=None,
        entries=entries,
    )


if __name__ == "__main__":
    unittest.main()
