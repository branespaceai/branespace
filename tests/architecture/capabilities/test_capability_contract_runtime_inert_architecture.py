from __future__ import annotations

import ast
import importlib
import unittest

from tools.repository.repository_paths import REPOSITORY_ROOT

PACKAGE_ROOT = REPOSITORY_ROOT / "branespace"


class CapabilityContractRuntimeInertArchitectureTests(unittest.TestCase):
    def test_host_consumed_plugin_contracts_alias_their_canonical_owners(self) -> None:
        modules = (
            ("contracts.connection_authorization_oauth_v1", "services.connections.oauth"),
            ("runtime.connection_authorization_v1", "services.connections.oauth_context"),
            (
                "runtime.remote_connection_context_v1",
                "ports.external_authorizations.remote_connection",
            ),
            (
                "runtime.agent_tool_execution_context_v1.unified",
                "domain.tools.agent.execution.unified",
            ),
            ("contracts.relevance.projection_storage_v1", "ports.relevance.projection_storage"),
            ("memory.corpus_v1", "ports.memory.corpus_context"),
            ("infrastructure.backup_v1", "ports.infrastructure.backup"),
            ("infrastructure.core_storage_v1", "ports.infrastructure.core_storage"),
            ("infrastructure.maintenance_v1", "ports.infrastructure.maintenance"),
            ("infrastructure.managed_storage_v1", "ports.infrastructure.managed_storage"),
            ("infrastructure.setup_fields_v1", "ports.infrastructure.setup_fields"),
        )
        for leaf, canonical in modules:
            with self.subTest(leaf=leaf):
                public = importlib.import_module("branespace.plugin_api." + leaf)
                owner = importlib.import_module("branespace.kernel." + canonical)
                self.assertTrue(public.__all__)
                if hasattr(owner, "__all__"):
                    self.assertEqual(public.__all__, owner.__all__)
                for name in public.__all__:
                    self.assertFalse(name.startswith("_"))
                    self.assertIs(getattr(public, name), getattr(owner, name))

    def test_contract_schema_digest_and_catalog_modules_are_runtime_inert(self) -> None:
        paths = (
            PACKAGE_ROOT / "kernel" / "domain" / "capabilities" / "contract_declarations.py",
            PACKAGE_ROOT / "kernel" / "domain" / "capabilities" / "contract_encoding.py",
            PACKAGE_ROOT / "kernel" / "domain" / "capabilities" / "contract_instances.py",
            PACKAGE_ROOT / "kernel" / "domain" / "capabilities" / "contract_manifests.py",
            PACKAGE_ROOT / "kernel" / "domain" / "capabilities" / "contract_primitives.py",
            PACKAGE_ROOT / "kernel" / "domain" / "capabilities" / "contract_schema.py",
            PACKAGE_ROOT / "kernel" / "domain" / "capabilities" / "contract_validation.py",
            PACKAGE_ROOT
            / "kernel"
            / "domain"
            / "computer"
            / "executions"
            / "execution_fact_primitives.py",
            PACKAGE_ROOT
            / "kernel"
            / "domain"
            / "computer"
            / "executions"
            / "execution_intent_facts.py",
            PACKAGE_ROOT
            / "kernel"
            / "domain"
            / "computer"
            / "executions"
            / "execution_terminal_facts.py",
            PACKAGE_ROOT
            / "kernel"
            / "domain"
            / "computer"
            / "executions"
            / "execution_operations.py",
            PACKAGE_ROOT / "kernel" / "domain" / "computer" / "executions" / "execution_results.py",
            PACKAGE_ROOT
            / "kernel"
            / "domain"
            / "computer"
            / "executions"
            / "supervised_challenges.py",
            PACKAGE_ROOT / "kernel" / "domain" / "computer" / "executions" / "supervision_plans.py",
            PACKAGE_ROOT
            / "kernel"
            / "domain"
            / "computer"
            / "executions"
            / "supervision_primitives.py",
            PACKAGE_ROOT / "kernel" / "domain" / "computer" / "resources" / "execution_bindings.py",
            PACKAGE_ROOT
            / "kernel"
            / "domain"
            / "computer"
            / "resources"
            / "execution_limits_policies.py",
            PACKAGE_ROOT
            / "kernel"
            / "domain"
            / "computer"
            / "resources"
            / "resource_declarations.py",
            PACKAGE_ROOT
            / "kernel"
            / "domain"
            / "computer"
            / "resources"
            / "resource_descriptors.py",
            PACKAGE_ROOT
            / "kernel"
            / "domain"
            / "computer"
            / "resources"
            / "resource_primitives.py",
            PACKAGE_ROOT / "kernel" / "domain" / "computer" / "resources" / "resource_sealing.py",
            PACKAGE_ROOT / "kernel" / "domain" / "computer" / "resources" / "computer_resources.py",
            PACKAGE_ROOT / "kernel" / "domain" / "models" / "model_embedding.py",
            PACKAGE_ROOT / "kernel" / "domain" / "models" / "model_embedding_multimodal.py",
            PACKAGE_ROOT
            / "kernel"
            / "domain"
            / "models"
            / "_model_embedding_multimodal_authority_primitives.py",
            PACKAGE_ROOT
            / "kernel"
            / "domain"
            / "models"
            / "model_embedding_multimodal_authority.py",
            PACKAGE_ROOT / "kernel" / "domain" / "domain_records" / "plugin_local_authority.py",
            PACKAGE_ROOT / "kernel" / "domain" / "memory" / "memory_operations.py",
            PACKAGE_ROOT / "kernel" / "domain" / "relevance" / "_query_v1_authority.py",
            PACKAGE_ROOT / "kernel" / "domain" / "relevance" / "_query_v1_primitives.py",
            PACKAGE_ROOT / "kernel" / "domain" / "relevance" / "_query_v1_request.py",
            PACKAGE_ROOT / "kernel" / "domain" / "relevance" / "_query_v1_response.py",
            PACKAGE_ROOT / "kernel" / "domain" / "relevance" / "query_v1.py",
            PACKAGE_ROOT / "kernel" / "domain" / "tools" / "capabilities" / "_image_validation.py",
            PACKAGE_ROOT / "kernel" / "domain" / "tools" / "capabilities" / "image_generation.py",
            PACKAGE_ROOT
            / "kernel"
            / "domain"
            / "tools"
            / "capabilities"
            / "image_generation_v2.py",
            PACKAGE_ROOT / "kernel" / "domain" / "tools" / "capabilities" / "web_search.py",
            PACKAGE_ROOT
            / "kernel"
            / "services"
            / "extensions"
            / "plugins"
            / "capability_contract_catalog.py",
        )
        forbidden_import_prefixes = (
            "branespace.app",
            "branespace.bootstrap",
            "branespace.data_layer",
            "branespace.kernel.services.capabilities.registry",
            "branespace.kernel.services.permissions",
            "branespace.kernel.services.substrate.settings",
            "branespace.kernel.services.secrets",
            "branespace.surfaces",
            "importlib",
            "runpy",
            "sqlite3",
            "subprocess",
        )
        forbidden_symbols = (
            "ActiveCapabilityRegistry",
            "PermissionBroker",
            "SecretVault",
            "SettingService",
            "register_provider",
        )
        forbidden_builtin_calls = {"__import__", "compile", "eval", "exec"}
        offenders = []

        for path in paths:
            source = path.read_text(encoding="utf-8")
            tree = ast.parse(source)
            imported_names = []
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    imported_names.extend(alias.name for alias in node.names)
                elif isinstance(node, ast.ImportFrom) and node.module is not None:
                    imported_names.append(node.module)
            for imported_name in imported_names:
                if any(
                    imported_name == prefix or imported_name.startswith(prefix + ".")
                    for prefix in forbidden_import_prefixes
                ):
                    offenders.append(f"{path.name} imports {imported_name}")
            for node in ast.walk(tree):
                if (
                    isinstance(node, ast.Call)
                    and isinstance(node.func, ast.Name)
                    and node.func.id in forbidden_builtin_calls
                ):
                    offenders.append(f"{path.name} calls {node.func.id}")
            for symbol in forbidden_symbols:
                if symbol in source:
                    offenders.append(f"{path.name} references {symbol}")

        self.assertEqual(offenders, [])


if __name__ == "__main__":
    unittest.main()
