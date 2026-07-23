from __future__ import annotations

import ast
import unittest
from dataclasses import fields
from pathlib import Path

from branespace.kernel.services.capabilities.registry import (
    ActiveCapabilityProviderDescriptor,
)

PROJECT_ROOT = Path(__file__).resolve().parents[1]
PACKAGE_ROOT = PROJECT_ROOT / "branespace"


class CapabilityContractArchitectureTests(unittest.TestCase):
    def test_contract_schema_digest_and_catalog_modules_are_runtime_inert(self) -> None:
        paths = (
            PACKAGE_ROOT / "kernel" / "domain" / "capability_contracts.py",
            PACKAGE_ROOT / "kernel" / "domain" / "computer_execution_facts.py",
            PACKAGE_ROOT / "kernel" / "domain" / "computer_execution_supervision.py",
            PACKAGE_ROOT / "kernel" / "domain" / "computer_resource_bindings.py",
            PACKAGE_ROOT / "kernel" / "domain" / "computer_resources.py",
            PACKAGE_ROOT / "kernel" / "domain" / "model_embedding.py",
            PACKAGE_ROOT / "kernel" / "domain" / "memory_operations.py",
            PACKAGE_ROOT / "kernel" / "services" / "plugins" / "capability_contract_catalog.py",
        )
        forbidden_import_prefixes = (
            "branespace.app",
            "branespace.bootstrap",
            "branespace.data_layer",
            "branespace.kernel.services.capabilities.registry",
            "branespace.kernel.services.permissions",
            "branespace.kernel.services.settings",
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

    def test_active_provider_descriptor_remains_exactly_four_fields(self) -> None:
        self.assertEqual(
            tuple(field.name for field in fields(ActiveCapabilityProviderDescriptor)),
            (
                "provider_id",
                "provider_plugin_id",
                "capability_name",
                "risk_class",
            ),
        )

    def test_core_models_steward_contains_no_runtime_source(self) -> None:
        plugin_dir = PROJECT_ROOT / "plugins" / "core.models"
        files = tuple(
            sorted(
                str(path.relative_to(plugin_dir))
                for path in plugin_dir.rglob("*")
                if path.is_file() and "__pycache__" not in path.parts
            )
        )

        self.assertEqual(files, ("plugin.json",))

    def test_core_memory_steward_contains_no_runtime_source(self) -> None:
        plugin_dir = PROJECT_ROOT / "plugins" / "core.memory"
        files = tuple(
            sorted(
                str(path.relative_to(plugin_dir))
                for path in plugin_dir.rglob("*")
                if path.is_file() and "__pycache__" not in path.parts
            )
        )

        self.assertEqual(files, ("plugin.json",))

    def test_core_computer_resources_steward_contains_no_runtime_source(self) -> None:
        plugin_dir = PROJECT_ROOT / "plugins" / "core.computer_resources"
        files = tuple(
            sorted(
                str(path.relative_to(plugin_dir))
                for path in plugin_dir.rglob("*")
                if path.is_file() and "__pycache__" not in path.parts
            )
        )

        self.assertEqual(files, ("plugin.json",))


if __name__ == "__main__":
    unittest.main()
