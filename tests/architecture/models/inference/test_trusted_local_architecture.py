from __future__ import annotations

import json
import unittest
from pathlib import Path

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
)


class TrustedLocalModelInvocationArchitectureTests(unittest.TestCase):
    def test_model_inference_cli_does_not_accept_raw_payload_or_defaults(self) -> None:
        cli_path = PACKAGE_ROOT / "app" / "cli" / "agents.py"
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
                text = source.casefold()
                for term in forbidden_terms:
                    if term in {"conversation_id", "message_id"} and (
                        relative.parts[:4]
                        == (
                            "branespace",
                            "app",
                            "services",
                            "conversations",
                        )
                    ):
                        continue
                    if term in text:
                        offenders.append(f"{relative} contains {term}")

        self.assertEqual(offenders, [])


class LocalModelCallerArchitectureTests(unittest.TestCase):
    def test_local_model_caller_manifest_remains_source_only(self) -> None:
        plugin_dir = PROJECT_ROOT / "plugins" / "core.local_model_caller"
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
            *sorted((PROJECT_ROOT / "plugins").glob("provider.*")),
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
        source = (PACKAGE_ROOT / "app/services/plugin_runtime/runtime_loading.py").read_text(
            encoding="utf-8"
        )

        self.assertIn("active_plugin_descriptor_from_activated_manifest", source)
        self.assertIn("activated.manifest.capabilities.requires", source)
        self.assertIn("PluginRuntimeLoadState.SKIPPED_NO_RUNTIME_ENTRYPOINT", source)
        self.assertNotIn("core.local_model_caller", source)
        self.assertNotIn("ai.branespace.core.local_model_caller", source)

    def test_model_commands_still_require_explicit_caller_id(self) -> None:
        source = (PACKAGE_ROOT / "app" / "cli" / "agents.py").read_text(encoding="utf-8")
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

    def test_openai_smoke_path_uses_real_local_model_caller_not_fixture_runtime(
        self,
    ) -> None:
        source = (
            PROJECT_ROOT / "tests/integration/models/providers/test_openai_provider_invocation.py"
        ).read_text(encoding="utf-8")
        smoke_start = source.index(
            "def test_local_model_caller_openai_smoke_path_uses_connections_authority_and_events"
        )
        smoke_end = source.index(
            "def test_openai_runtime_records_started_before_http_and_completed_after_success",
            smoke_start,
        )
        smoke_block = source[smoke_start:smoke_end]

        required_terms = (
            "LOCAL_MODEL_CALLER_PLUGIN_ID",
            "activate_local_model_caller(app_home)",
            "onboard_connection(",
            "grant_model_inference_authority(",
            "invoke_local_model_inference(",
        )
        forbidden_terms = (
            "OPENAI_CALLER_PLUGIN_ID",
            "write_openai_caller_fixture",
            "activate_openai_caller_fixture",
            "invoke_model_inference_with_trace(",
        )

        self.assertEqual([term for term in required_terms if term not in smoke_block], [])
        self.assertEqual([term for term in forbidden_terms if term in smoke_block], [])


class TrustedLocalModelAuthorityArchitectureTests(unittest.TestCase):
    def test_model_authority_command_does_not_accept_raw_scope_or_derived_fields(
        self,
    ) -> None:
        cli_path = PACKAGE_ROOT / "app" / "cli" / "agents.py"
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

    def test_model_authority_adds_no_http_or_web_shell_mutation_surface(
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
        offenders = []

        for path in sorted(HTTP_SURFACE_ROOT.rglob("*.py")):
            if "__pycache__" in path.parts:
                continue
            for route_path, method in sorted(registered_http_mutating_route_path_methods(path)):
                normalized_route_path = route_path.casefold()
                if any(term in normalized_route_path for term in route_terms):
                    offenders.append(
                        f"{path.relative_to(PROJECT_ROOT)} registers {method} {route_path}"
                    )

        for relative_path, source in shell_web_source_map(include_tests=False).items():
            if "generated" in Path(relative_path).parts:
                continue
            normalized_source = source.casefold()
            if any(term in normalized_source for term in route_terms):
                offenders.append(str(Path("shell") / "web" / "src" / relative_path))

        self.assertEqual(offenders, [])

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
                text = source.casefold()
                for term in forbidden_terms:
                    if term in {"conversation_id", "message_id"} and (
                        relative.parts[:4]
                        == (
                            "branespace",
                            "app",
                            "services",
                            "conversations",
                        )
                    ):
                        continue
                    if term in text:
                        offenders.append(f"{relative} contains {term}")

        self.assertEqual(offenders, [])
