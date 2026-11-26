from __future__ import annotations

import json
import tokenize
import unittest
from io import StringIO
from pathlib import Path

from branespace.app.services.extensions.runtime.loading.dtos import PluginRuntimeLoadState
from branespace.app.services.extensions.runtime.loading.runtime_loading import (
    active_plugin_descriptor_from_activated_manifest,
    load_runtime_contribution,
)
from branespace.kernel.services.extensions.plugins.activated_contracts import (
    ActivatedPluginManifest,
)
from branespace.kernel.services.extensions.plugins.activation import manifest_contract_digest
from branespace.kernel.services.extensions.plugins.manifest_loader import validate_plugin_manifest
from tests.support.architecture.http_routes import (
    registered_http_mutating_route_path_methods,
    registered_http_route_path_methods,
)
from tests.support.architecture.paths import (
    HTTP_SURFACE_ROOT,
    PACKAGE_ROOT,
    PROJECT_ROOT,
)
from tests.support.architecture.python_ast import (
    required_parser_options,
    source_without_trusted_local_conversation_cli_blocks,
)
from tests.support.architecture.web_shell import (
    shell_web_source_map,
    source_without_governed_model_projection_symbols,
    source_without_managed_recipient_scope,
)
from tests.support.plugins.catalog import CONFORMANCE_PLUGIN_SOURCE_ROOT

_CONVERSATION_IDENTITY_TERMS = frozenset(("conversation_id", "message_id"))
# ADR-071 §8 keeps generic model invocation independent of conversation custody.
# ADR-095/134/171/174/175 admit canonical identities in their consuming owners.
# Check the generic boundary, including future files under it, instead of making
# every conversation consumer opt out of a repository-wide vocabulary ban.
_GENERIC_MODEL_BOUNDARIES = tuple(
    Path(root)
    for root in (
        "branespace/app/services/models/inference",
        "branespace/kernel/domain/models",
        "branespace/plugin_api/contracts/models",
        "branespace/plugin_api/contracts/model_infer_tools_v1",
        "plugins/core.models",
    )
)
# Existing ADR-151/155 spatial-provider metadata is distinct from a default LLM.
_SPATIAL_PROVIDER_METADATA_BOUNDARIES = tuple(
    Path(root)
    for root in (
        "branespace/app/services/relevance/spatial_neighborhoods",
        "branespace/kernel/domain/spatial",
        "branespace/plugin_api/contracts/spatial",
    )
)

_SPATIAL_RANK_PROVIDER_CONSTANTS = {
    Path("branespace/app/services/relevance/record_neighborhoods/queries.py"): (
        "SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_DEFAULT_PROVIDER_ID"
    ),
    Path("branespace/app/services/relevance/record_neighborhoods/provider_v2.py"): (
        "SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_V2_DEFAULT_PROVIDER_ID"
    ),
    Path("branespace/app/services/relevance/record_neighborhoods/page_projection_v2.py"): (
        "SPATIAL_SEMANTIC_RECORD_NEIGHBORHOOD_RANK_V2_DEFAULT_PROVIDER_ID"
    ),
}


def _forbidden_model_inference_terms(
    relative: Path, source: str, forbidden_terms: tuple[str, ...]
) -> tuple[str, ...]:
    if (constant := _SPATIAL_RANK_PROVIDER_CONSTANTS.get(relative)) is not None:
        # The ADR-151/155 ranking provider is not a global model default. Keep
        # arbitrary default_provider_id references in these same files forbidden.
        source = tokenize.untokenize(
            (
                token.type,
                "RANK_PROVIDER"
                if token.type == tokenize.NAME and token.string == constant
                else token.string,
            )
            for token in tokenize.generate_tokens(StringIO(source).readline)
        )
    text = source.casefold()
    return tuple(
        term
        for term in forbidden_terms
        if term in text
        and (
            term not in _CONVERSATION_IDENTITY_TERMS
            or any(relative.is_relative_to(root) for root in _GENERIC_MODEL_BOUNDARIES)
        )
        and not (
            term == "default_provider_id"
            and any(relative.is_relative_to(root) for root in _SPATIAL_PROVIDER_METADATA_BOUNDARIES)
        )
    )


class TrustedLocalModelInvocationArchitectureTests(unittest.TestCase):
    def test_canonical_consumers_do_not_admit_model_defaults_or_stores(self) -> None:
        model_terms = (
            "default_provider_id",
            "default_model_id",
            "provider_default",
            "model_catalog",
            "prompt_store",
            "output_store",
        )
        identity_terms = tuple(sorted(_CONVERSATION_IDENTITY_TERMS))
        # Representative independent owners, including the new routing consumer
        # and native storage adapters. Their identifiers confer no model authority.
        for path in (
            "branespace/app/services/models/context/journal.py",
            "branespace/app/services/agents/routing/context.py",
            "branespace/app/runtime/managed/client.py",
            "branespace/data_layer/mysql/agents/conversations/personal.py",
            "branespace/kernel/domain/agents/sessions/history.py",
        ):
            relative = Path(path)
            source = "conversation_id = message_id"
            with self.subTest(canonical_consumer=relative):
                self.assertEqual(
                    _forbidden_model_inference_terms(relative, source, identity_terms), ()
                )
                self.assertEqual(
                    _forbidden_model_inference_terms(
                        relative,
                        source + "\n" + "\n".join(f"{term} = None" for term in model_terms),
                        model_terms,
                    ),
                    model_terms,
                )

        for root in _GENERIC_MODEL_BOUNDARIES:
            self.assertTrue((PROJECT_ROOT / root).is_dir(), root)
            for name in ("unadmitted.py", "new_package/unadmitted.py", "plugin.json"):
                relative = root / name
                with self.subTest(generic_model_path=relative):
                    self.assertEqual(
                        _forbidden_model_inference_terms(
                            relative, "conversation_id = message_id", identity_terms
                        ),
                        identity_terms,
                    )

        for relative, constant in _SPATIAL_RANK_PROVIDER_CONSTANTS.items():
            with self.subTest(spatial_path=relative):
                self.assertEqual(
                    _forbidden_model_inference_terms(
                        relative, f"provider_id = {constant}", model_terms
                    ),
                    (),
                )
                for source in (f'provider_id = "{constant}"', f"provider_id = {constant}_OTHER"):
                    self.assertEqual(
                        _forbidden_model_inference_terms(relative, source, model_terms),
                        ("default_provider_id",),
                    )

    def test_model_inference_cli_does_not_accept_raw_payload_or_defaults(self) -> None:
        cli_path = PACKAGE_ROOT / "app" / "cli" / "commands" / "agentic" / "agents.py"
        source = cli_path.read_text(encoding="utf-8")
        command_start = source.index(
            'model_inference_parser = subcommands.add_parser(\n        "model-inference",'
        )
        command_end = source.index(
            "\ndef run_agent_runs_invoke(",
            command_start,
        )
        command_block = source[command_start:command_end]
        forbidden_terms = (
            "--payload-json",
            "--provider-default",
            "--model-default",
            "--model-alias",
            "--connection-id",
        )

        offenders = [term for term in forbidden_terms if term in command_block]

        self.assertEqual(offenders, [])
        self.assertIn("--caller-plugin-id", command_block)
        self.assertIn("--provider-id", command_block)
        self.assertIn("--model-id", command_block)

    def test_trusted_local_model_invocation_adds_no_assistant_or_synthetic_caller(
        self,
    ) -> None:
        forbidden_terms = (
            "ai.branespace.core.local_assistant",
            "ai.branespace.core.assistant",
            "ai.branespace.host.local_cli",
            "synthetic_model_caller",
        )
        checked_roots = (
            PACKAGE_ROOT,
            PROJECT_ROOT / "plugins",
        )
        offenders = []

        for root in checked_roots:
            if not root.exists():
                continue
            for path in sorted(root.rglob("*")):
                if not path.is_file() or "__pycache__" in path.parts:
                    continue
                if path.suffix not in {".py", ".json", ".js", ".ts", ".tsx", ".md"}:
                    continue
                if "generated" in path.parts:
                    continue
                text = path.read_text(encoding="utf-8", errors="ignore")
                for term in forbidden_terms:
                    if term in text:
                        offenders.append(f"{path.relative_to(PROJECT_ROOT)} contains {term}")

        for relative_path, source in shell_web_source_map(include_tests=False).items():
            if "generated" in Path(relative_path).parts:
                continue
            for term in forbidden_terms:
                if term in source:
                    offenders.append(
                        f"{Path('shell') / 'web' / 'src' / relative_path} contains {term}"
                    )

        self.assertEqual(offenders, [])

    def test_trusted_local_model_invocation_adds_no_model_specific_http_or_web_shell_route(
        self,
    ) -> None:
        route_terms = (
            "model-inference",
            "model_inference",
            "model/inference",
            "model-infer",
            "model_infer",
            "model/infer",
        )
        web_shell_terms = (
            *route_terms,
            "invokeModelInference",
            "ModelInference",
            "modelInference",
        )
        offenders = []

        http_root = HTTP_SURFACE_ROOT
        if http_root.exists():
            for path in sorted(http_root.rglob("*.py")):
                if "__pycache__" in path.parts:
                    continue
                for route_path, method in sorted(registered_http_route_path_methods(path)):
                    normalized_route_path = route_path.casefold()
                    if any(term in normalized_route_path for term in route_terms):
                        offenders.append(
                            f"{path.relative_to(PROJECT_ROOT)} registers {method} {route_path}"
                        )

        for relative_path, source in shell_web_source_map(include_tests=False).items():
            if "generated" in Path(relative_path).parts:
                continue
            source = source_without_governed_model_projection_symbols(relative_path, source)
            normalized_source = source.casefold()
            if any(term.casefold() in normalized_source for term in web_shell_terms):
                offenders.append(str(Path("shell") / "web" / "src" / relative_path))

        self.assertEqual(offenders, [])

    def test_trusted_local_model_invocation_adds_no_model_catalog_defaults_or_content_store(
        self,
    ) -> None:
        forbidden_terms = (
            "model_catalog",
            "model catalog",
            "default_model_id",
            "default provider",
            "default_provider_id",
            "provider_default",
            "prompt_store",
            "output_store",
            "conversation_id",
            "message_id",
        )
        checked_roots = ((PACKAGE_ROOT, {".py"}), (PROJECT_ROOT / "plugins", {".py", ".json"}))
        offenders = []
        for root, suffixes in checked_roots:
            if not root.exists():
                continue
            for path in sorted(root.rglob("*")):
                if not path.is_file() or path.suffix not in suffixes:
                    continue
                if "__pycache__" in path.parts:
                    continue
                if "generated" in path.parts:
                    continue
                relative = path.relative_to(PROJECT_ROOT)
                source = path.read_text(encoding="utf-8", errors="ignore")
                if relative.parts[:3] == ("branespace", "app", "cli"):
                    source = source_without_trusted_local_conversation_cli_blocks(source)
                if relative.parts[:5] == (
                    "branespace",
                    "app",
                    "services",
                    "models",
                    "provider_account_catalog",
                ):
                    # ADR-131 admits only this explicitly named transient catalog.
                    source = source.replace("MODEL_CATALOG", "ACCOUNT_LISTING")
                    source = source.replace("model_catalog", "account_listing")
                    source = source.replace("model catalog", "account listing")
                if relative == Path("branespace/app/cli/commands/agentic/agents.py"):
                    source = source.replace(
                        "Perform one bounded provider-account model catalog read.",
                        "Perform one bounded provider-account listing read.",
                    )
                for term in _forbidden_model_inference_terms(relative, source, forbidden_terms):
                    offenders.append(f"{relative} contains {term}")

        self.assertEqual(offenders, [])


class LocalModelCallerArchitectureTests(unittest.TestCase):
    def test_local_model_caller_manifest_remains_source_only(self) -> None:
        plugin_dir = CONFORMANCE_PLUGIN_SOURCE_ROOT / "core.local_model_caller"
        manifest_path = plugin_dir / "plugin.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))

        self.assertEqual(sorted(path.name for path in plugin_dir.iterdir()), ["plugin.json"])
        self.assertEqual(manifest["id"], "ai.branespace.core.local_model_caller")
        self.assertEqual(manifest["entrypoints"], {})
        self.assertEqual(manifest["capabilities"]["provides"], [])
        self.assertEqual(manifest["capabilities"]["requires"], ["model.infer"])
        self.assertNotIn("connection_types", manifest)
        self.assertEqual(manifest["settings_schema"], {})
        self.assertEqual(manifest["migrations"], [])
        self.assertEqual(manifest["brane_types"], [])
        self.assertEqual(manifest["relation_types"], [])
        self.assertEqual(manifest["event_types"], [])
        self.assertEqual(manifest["projections"], [])
        self.assertEqual(manifest["streams"], [])

    def test_local_model_caller_identity_stays_out_of_kernel_data_http_shell_and_providers(
        self,
    ) -> None:
        forbidden_roots = (
            PACKAGE_ROOT / "kernel",
            PACKAGE_ROOT / "data_layer",
            HTTP_SURFACE_ROOT,
            PROJECT_ROOT / "shell" / "web",
            *sorted(CONFORMANCE_PLUGIN_SOURCE_ROOT.glob("provider.*")),
        )
        forbidden_terms = (
            "ai.branespace.core.local_model_caller",
            "core.local_model_caller",
            "LOCAL_MODEL_CALLER_PLUGIN_ID",
        )
        offenders = []

        for root in forbidden_roots:
            if not root.exists():
                continue
            for path in sorted(root.rglob("*")):
                if not path.is_file() or "__pycache__" in path.parts:
                    continue
                if path.suffix not in {".py", ".json", ".ts", ".tsx", ".js", ".jsx", ".css"}:
                    continue
                source = path.read_text(encoding="utf-8", errors="ignore")
                for term in forbidden_terms:
                    if term in source:
                        offenders.append(f"{path.relative_to(PROJECT_ROOT)} contains {term}")

        self.assertEqual(offenders, [])

    def test_runtime_loading_keeps_source_only_callers_separate_from_runtime_outputs(
        self,
    ) -> None:
        source = (
            PACKAGE_ROOT / "app/services/extensions/runtime/loading/runtime_loading.py"
        ).read_text(encoding="utf-8")

        manifest_path = CONFORMANCE_PLUGIN_SOURCE_ROOT / "core.local_model_caller/plugin.json"
        manifest = validate_plugin_manifest(json.loads(manifest_path.read_text(encoding="utf-8")))
        activated = ActivatedPluginManifest(
            plugin_id=manifest.id,
            name=manifest.name,
            version=manifest.version,
            manifest_path=str(manifest_path),
            manifest_digest=manifest_contract_digest(manifest),
            manifest=manifest,
        )
        caller = active_plugin_descriptor_from_activated_manifest(activated)
        self.assertEqual(caller.plugin_id, manifest.id)
        self.assertEqual(caller.required_capabilities, ("model.infer",))

        result, runtime_descriptor, *contributions = load_runtime_contribution(activated)
        self.assertEqual(result.plugin_id, manifest.id)
        self.assertIs(result.state, PluginRuntimeLoadState.SKIPPED_NO_RUNTIME_ENTRYPOINT)
        self.assertIsNone(runtime_descriptor)
        self.assertTrue(all(contribution == () for contribution in contributions))
        self.assertNotIn("core.local_model_caller", source)
        self.assertNotIn("ai.branespace.core.local_model_caller", source)

    def test_model_commands_still_require_explicit_caller_id(self) -> None:
        source = (PACKAGE_ROOT / "app" / "cli" / "commands" / "agentic" / "agents.py").read_text(
            encoding="utf-8"
        )
        model_start = source.index(
            'model_inference_parser = subcommands.add_parser(\n        "model-inference",'
        )
        model_end = source.index(
            "\ndef run_agent_runs_invoke(",
            model_start,
        )
        model_block = source[model_start:model_end]
        forbidden_terms = (
            "default_caller",
            "local_model_caller_default",
            "ai.branespace.core.local_model_caller",
            "core.local_model_caller",
        )

        self.assertEqual([term for term in forbidden_terms if term in model_block], [])
        parser_names = (
            "model_inference_invoke_parser",
            "model_inference_authority_grant_parser",
            "model_inference_authority_revoke_parser",
        )
        missing_required_caller_id = [
            parser_name
            for parser_name in parser_names
            if "--caller-plugin-id"
            not in required_parser_options(model_block, parser_name=parser_name)
        ]

        self.assertEqual(missing_required_caller_id, [])


class TrustedLocalModelAuthorityArchitectureTests(unittest.TestCase):
    def test_recipient_metadata_does_not_hide_authority_routes_or_other_symbols(self) -> None:
        field = "readonly model_authority_scope: Scope; recipient.model_authority_scope;"
        schema = (
            'record(value, ["conversation_id", "preset_id", "preset_revision", '
            '"model_authority_scope", "recipient_digest"])'
        )
        projections = (
            "bridge/onboarding/managedQueueCodec.ts",
            "contracts/onboarding/managedQueue.ts",
            "host/workspace/managed/ManagedAttachmentComposer.tsx",
            "host/workspace/managed/managedFixtures.tsx",
        )
        forbidden = (
            'fetch("/api/v1/agent-runs/model-authority", {method: "PUT"})',
            'fetch("/api/v1/model_authority_scope", {method: "DELETE"})',
            'fetch("model_authority_scope")',
            "fetch(`/api/v1/model_authority_scope`)",
            "const model_authority_scope_grant = true;",
            "const grant_model_authority_scope = true;",
            "const model_authority_scope = grant();",
            "function model_authority_scope() { grant(); }",
            "client.model_authority_scope();",
            "// authority/grant is deliberately still scanned",
        )
        for path in projections:
            with self.subTest(projection=path):
                self.assertNotIn(
                    "model_authority", source_without_managed_recipient_scope(path, field)
                )
                for mutation in forbidden:
                    with self.subTest(mutation=mutation):
                        filtered = source_without_managed_recipient_scope(path, field + mutation)
                        self.assertIn(mutation, filtered)
                filtered = source_without_managed_recipient_scope(path, schema)
                if path == "bridge/onboarding/managedQueueCodec.ts":
                    self.assertNotIn("model_authority", filtered)
                else:
                    self.assertEqual(filtered, schema)

        for path in ("bridge/onboarding/unadmitted.ts", "host/workspace/managed/unadmitted.tsx"):
            with self.subTest(unadmitted_projection=path):
                self.assertEqual(
                    source_without_managed_recipient_scope(path, field + schema), field + schema
                )

    def test_model_authority_command_does_not_accept_raw_scope_or_derived_fields(
        self,
    ) -> None:
        cli_path = PACKAGE_ROOT / "app" / "cli" / "commands" / "agentic" / "agents.py"
        source = cli_path.read_text(encoding="utf-8")
        authority_start = source.index(
            "model_inference_authority_parser = model_inference_subcommands.add_parser("
        )
        authority_end = source.index(
            "\ndef run_agent_runs_invoke(",
            authority_start,
        )
        authority_block = source[authority_start:authority_end]
        grant_start = source.index(
            "model_inference_authority_grant_parser =",
            authority_start,
        )
        revoke_start = source.index(
            "model_inference_authority_revoke_parser =",
            grant_start,
        )
        grant_block = source[grant_start:revoke_start]
        revoke_block = source[revoke_start:authority_end]
        forbidden_authority_terms = (
            "grant-scoped",
            "authority-scope-json",
            "authority_scope_json",
            "authority-scope-digest",
            "authority_scope_digest_argument",
            "--authority-json",
            "--scope-json",
            "--scope-digest",
            "--provider-plugin-id",
            "--provider-class",
            "--data-egress-class",
            "--connection-type-id",
            "--risk-class",
            "--connection-id",
            "--secret-ref",
            "--prompt-text",
            "--prompt-json",
            "--payload",
            "--payload-json",
            "--input",
            "--input-json",
            "--input-text",
            "--input-file",
            "--model-input",
            "--model-input-json",
        )
        required_options = frozenset(("--caller-plugin-id", "--provider-id", "--model-id"))

        authority_offenders = [
            term for term in forbidden_authority_terms if term in authority_block
        ]
        grant_required_options = required_parser_options(
            grant_block,
            parser_name="model_inference_authority_grant_parser",
        )
        revoke_required_options = required_parser_options(
            revoke_block,
            parser_name="model_inference_authority_revoke_parser",
        )

        self.assertEqual(authority_offenders, [])
        self.assertEqual(required_options - grant_required_options, frozenset())
        self.assertEqual(required_options - revoke_required_options, frozenset())

    def test_model_authority_service_does_not_execute_providers_or_resolve_secrets(
        self,
    ) -> None:
        service_path = (
            PACKAGE_ROOT / "app" / "services" / "models" / "inference" / "authority_commands.py"
        )
        source = service_path.read_text(encoding="utf-8")
        forbidden_terms = (
            "invoke_model_inference",
            "invoke_local_model_inference",
            "invoke_capability_provider",
            "invoke_prepared_model_inference_provider",
            "_invoke_untyped_prepared_capability_provider",
            "_prepare_untyped_capability_provider_invocation",
            "ProviderInvocationContext",
            "ProviderRuntimeConnectionContext",
            "runtime_connection_context",
            "resolve_global_default_connection",
            "require_default_connection",
            "require_secret",
            ".reveal(",
            "SecretValue",
            "SecretVault",
            "vault",
            "handler(",
        )

        offenders = [term for term in forbidden_terms if term in source]

        self.assertEqual(offenders, [])

    def test_model_authority_http_surface_is_fixed_to_exact_agent_run_composition(
        self,
    ) -> None:
        route_terms = (
            "model-inference-authority",
            "model_authority",
            "model-authority",
            "authority/grant",
            "authority/revoke",
            "grant-model-authority",
            "revoke-model-authority",
        )
        observed_routes = []

        for path in sorted(HTTP_SURFACE_ROOT.rglob("*.py")):
            if "__pycache__" in path.parts:
                continue
            for route_path, method in sorted(registered_http_mutating_route_path_methods(path)):
                normalized_route_path = route_path.casefold()
                if any(term in normalized_route_path for term in route_terms):
                    observed_routes.append(
                        f"{path.relative_to(PROJECT_ROOT)} registers {method} {route_path}"
                    )

        observed_shell_files = []
        for relative_path, source in shell_web_source_map(include_tests=False).items():
            if "generated" in Path(relative_path).parts:
                continue
            normalized_source = source_without_managed_recipient_scope(
                relative_path, source
            ).casefold()
            if any(term in normalized_source for term in route_terms):
                observed_shell_files.append(str(Path("shell") / "web" / "src" / relative_path))

        self.assertEqual(
            observed_routes,
            [
                "branespace/surfaces/http/features/agents/agent_runs/model_profiles/model_only_routes.py "
                "registers delete /api/v1/agent-runs/model-authority",
                "branespace/surfaces/http/features/agents/agent_runs/model_profiles/model_only_routes.py "
                "registers put /api/v1/agent-runs/model-authority",
            ],
        )
        self.assertEqual(
            observed_shell_files,
            [
                "shell/web/src/bridge/agents/agenticClient.ts",
                "shell/web/src/bridge/agents/agenticProfileProjections.ts",
            ],
        )
        request_schema = (
            HTTP_SURFACE_ROOT / "features/agents/agent_runs/model_profiles/schemas.py"
        ).read_text(encoding="utf-8")
        request_start = request_schema.index("class AgentRunModelAuthorityRequest")
        request_end = request_schema.index(
            "class AgentRunModelAuthorityGrantResponse",
            request_start,
        )
        request_block = request_schema[request_start:request_end]
        self.assertEqual(
            [
                term
                for term in (
                    "caller_plugin_id",
                    "risk_class",
                    "provider_class",
                    "data_egress_class",
                    "connection_type_id",
                    "authority_scope",
                    "authority_scope_digest",
                    "command_origin",
                    "actor_id",
                )
                if term in request_block
            ],
            [],
        )

    def test_model_authority_adds_no_assistant_defaults_catalogs_or_prompt_output_store(
        self,
    ) -> None:
        forbidden_terms = (
            "assistant_caller",
            "assistant caller",
            "default_caller",
            "default_provider_id",
            "provider_default",
            "default_model_id",
            "model_catalog",
            "model catalog",
            "prompt_store",
            "output_store",
            "conversation_id",
            "message_id",
        )
        checked_roots = ((PACKAGE_ROOT, {".py"}), (PROJECT_ROOT / "plugins", {".py", ".json"}))
        offenders = []
        for root, suffixes in checked_roots:
            if not root.exists():
                continue
            for path in sorted(root.rglob("*")):
                if not path.is_file() or path.suffix not in suffixes:
                    continue
                if "__pycache__" in path.parts:
                    continue
                if "generated" in path.parts:
                    continue
                relative = path.relative_to(PROJECT_ROOT)
                source = path.read_text(encoding="utf-8", errors="ignore")
                if relative.parts[:3] == ("branespace", "app", "cli"):
                    source = source_without_trusted_local_conversation_cli_blocks(source)
                if relative.parts[:5] == (
                    "branespace",
                    "app",
                    "services",
                    "models",
                    "provider_account_catalog",
                ):
                    # ADR-131 admits only this explicitly named transient catalog.
                    source = source.replace("MODEL_CATALOG", "ACCOUNT_LISTING")
                    source = source.replace("model_catalog", "account_listing")
                    source = source.replace("model catalog", "account listing")
                if relative == Path("branespace/app/cli/commands/agentic/agents.py"):
                    source = source.replace(
                        "Perform one bounded provider-account model catalog read.",
                        "Perform one bounded provider-account listing read.",
                    )
                for term in _forbidden_model_inference_terms(relative, source, forbidden_terms):
                    offenders.append(f"{relative} contains {term}")

        self.assertEqual(offenders, [])
