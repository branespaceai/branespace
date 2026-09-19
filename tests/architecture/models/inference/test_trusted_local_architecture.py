from __future__ import annotations

import json
import tokenize
import unittest
from io import StringIO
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
    source_without_governed_model_projection_symbols,
)
from tests.support.plugins.catalog import CONFORMANCE_PLUGIN_SOURCE_ROOT

_CONVERSATION_IDENTITY_TERMS = frozenset(("conversation_id", "message_id"))
_SPATIAL_PROVIDER_AND_MESSAGE_TERMS = frozenset(("default_provider_id", "message_id"))
_GOVERNED_MODEL_INFERENCE_SCAN_BOUNDARIES = (
    (
        ("branespace", "app", "server", "features", "agents", "agent_sessions"),
        _CONVERSATION_IDENTITY_TERMS,
    ),
    (
        ("branespace", "app", "server", "features", "agents", "agent_runs"),
        _CONVERSATION_IDENTITY_TERMS,
    ),
    (
        (
            "branespace",
            "app",
            "services",
            "agents",
            "runs",
        ),
        _CONVERSATION_IDENTITY_TERMS,
    ),
    (
        (
            "branespace",
            "app",
            "services",
            "agents",
            "sessions",
        ),
        _CONVERSATION_IDENTITY_TERMS,
    ),
    (
        (
            "branespace",
            "app",
            "services",
            "agents",
            "conversations",
        ),
        _CONVERSATION_IDENTITY_TERMS,
    ),
    (
        (
            "branespace",
            "app",
            "services",
            "governance",
            "local_access",
            "http_agent_runs",
        ),
        _CONVERSATION_IDENTITY_TERMS,
    ),
    (
        (
            "branespace",
            "data_layer",
            "sqlite",
            "agents",
            "conversation_turns",
        ),
        _CONVERSATION_IDENTITY_TERMS,
    ),
    (
        ("branespace", "kernel", "domain", "agents", "sessions", "session_turns.py"),
        _CONVERSATION_IDENTITY_TERMS,
    ),
    (
        (
            "branespace",
            "surfaces",
            "http",
            "features",
            "agents",
            "agent_sessions",
        ),
        _CONVERSATION_IDENTITY_TERMS,
    ),
    (
        (
            "branespace",
            "surfaces",
            "http",
            "features",
            "agents",
            "agent_runs",
        ),
        _CONVERSATION_IDENTITY_TERMS,
    ),
    (
        (
            "branespace",
            "app",
            "services",
            "relevance",
            "spatial_neighborhoods",
        ),
        _SPATIAL_PROVIDER_AND_MESSAGE_TERMS,
    ),
    (
        (
            "branespace",
            "data_layer",
            "sqlite",
            "relevance",
            "spatial_neighborhoods",
        ),
        _CONVERSATION_IDENTITY_TERMS,
    ),
    (
        ("branespace", "kernel", "domain", "spatial"),
        _SPATIAL_PROVIDER_AND_MESSAGE_TERMS,
    ),
    (
        ("branespace", "plugin_api", "contracts", "spatial"),
        _SPATIAL_PROVIDER_AND_MESSAGE_TERMS,
    ),
    (
        ("plugins", "core.spatial_semantics", "plugin.json"),
        frozenset(("message_id",)),
    ),
)

# These later Accepted owners use canonical conversation identities, not model
# invocation storage. Admission is exact by file and term; sibling modules and
# every model default/catalog/content-store term remain subject to this guard.
_GOVERNED_MODEL_INFERENCE_SCAN_FILES = {
    # ADR-159: accepted turns, exact Run consent, and remembered operation consent.
    Path("branespace/app/cli/sequential/function_tool_run.py"): {"conversation_id"},
    Path("branespace/app/services/agents/tools/authority/operation_approval.py"): {
        "conversation_id"
    },
    Path("branespace/app/services/agents/tools/authority/remembered_consent.py"): {
        "conversation_id"
    },
    Path("branespace/app/services/agents/tools/authority/consent_management.py"): {
        "conversation_id"
    },
    Path("branespace/data_layer/sqlite/agents/delegations/function_tool_inspection.py"): {
        "conversation_id"
    },
    Path("branespace/data_layer/sqlite/agents/delegations/remembered_approvals.py"): {
        "conversation_id"
    },
    Path("branespace/kernel/domain/tools/agent/authority/initial_consent.py"): {"conversation_id"},
    Path("branespace/kernel/domain/tools/agent/authority/remembered_approvals.py"): {
        "conversation_id"
    },
    Path("plugins/core.agent_runtime/plugin.json"): {"conversation_id"},
    # ADR-147: conversation-specific initiation and immutable accepted limits.
    Path(
        "branespace/kernel/domain/agents/sequential/admission/sequential_run_challenge_primitives.py"
    ): {"conversation_id"},
    Path(
        "branespace/kernel/domain/agents/sessions/session_run_limits.py"
    ): _CONVERSATION_IDENTITY_TERMS,
    # ADR-143: canonical conversation deletion and shared-content custody.
    Path("branespace/data_layer/sqlite/agents/conversation_deletions/store.py"): (
        _CONVERSATION_IDENTITY_TERMS
    ),
    # ADR-156/161/166: canonical message relevance, source validation, and feedback.
    Path("branespace/app/server/features/spatial_semantic_neighborhoods/relevance.py"): (
        _CONVERSATION_IDENTITY_TERMS
    ),
    Path("branespace/app/services/feedback/commands.py"): _CONVERSATION_IDENTITY_TERMS,
    Path("branespace/app/services/relevance/sources/canonical.py"): {"conversation_id"},
    Path("branespace/app/services/relevance/query/focus.py"): {"conversation_id"},
    Path("branespace/app/services/relevance/sources/query_access.py"): {"message_id"},
    Path("branespace/data_layer/sqlite/relevance/projections/message_source.py"): (
        _CONVERSATION_IDENTITY_TERMS
    ),
    # ADR-151/155: bounded record ranking against exact conversation messages.
    Path("branespace/app/services/relevance/record_neighborhoods/queries.py"): {"message_id"},
    Path("branespace/app/services/relevance/record_neighborhoods/queries_v2.py"): {"message_id"},
    Path("branespace/app/services/relevance/record_neighborhoods/page_projection_v2.py"): {
        "message_id"
    },
}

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


def _is_governed_model_inference_scan_reference(relative: Path, term: str) -> bool:
    return term in _GOVERNED_MODEL_INFERENCE_SCAN_FILES.get(relative, ()) or any(
        term in admitted_terms and relative.parts[: len(prefix)] == prefix
        for prefix, admitted_terms in _GOVERNED_MODEL_INFERENCE_SCAN_BOUNDARIES
    )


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
        if term in text and not _is_governed_model_inference_scan_reference(relative, term)
    )


class TrustedLocalModelInvocationArchitectureTests(unittest.TestCase):
    def test_governed_identity_references_do_not_admit_model_defaults_or_stores(self) -> None:
        model_terms = (
            "default_provider_id",
            "default_model_id",
            "provider_default",
            "model_catalog",
            "prompt_store",
            "output_store",
        )
        identity_terms = tuple(sorted(_CONVERSATION_IDENTITY_TERMS))
        for relative, admitted_terms in _GOVERNED_MODEL_INFERENCE_SCAN_FILES.items():
            with self.subTest(path=relative):
                source = "\n".join(f"{term} = None" for term in admitted_terms)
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

        for relative in (
            Path("branespace/app/services/models/inference/commands.py"),
            Path("branespace/app/services/agents/tools/unadmitted.py"),
            Path("branespace/app/cli/sequential/unadmitted.py"),
        ):
            with self.subTest(unadmitted_path=relative):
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

        self.assertIn("active_plugin_descriptor_from_activated_manifest", source)
        self.assertIn("activated.manifest.capabilities.requires", source)
        self.assertIn("PluginRuntimeLoadState.SKIPPED_NO_RUNTIME_ENTRYPOINT", source)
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
            normalized_source = source.casefold()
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
