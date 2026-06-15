from __future__ import annotations

import ast
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
PACKAGE_ROOT = PROJECT_ROOT / "branespace"


class ArchitectureBoundaryTests(unittest.TestCase):
    def test_sqlite_code_lives_only_in_data_layer(self) -> None:
        offenders = []
        for path in python_source_files():
            relative_path = path.relative_to(PACKAGE_ROOT)
            if relative_path.parts[:1] == ("data_layer",):
                continue
            text = path.read_text(encoding="utf-8")
            if "import sqlite3" in text or "from sqlite3" in text:
                offenders.append(str(relative_path))

        self.assertEqual(offenders, [])

    def test_kernel_does_not_import_concrete_layers(self) -> None:
        forbidden_prefixes = (
            "branespace.app",
            "branespace.bootstrap",
            "branespace.data_layer",
            "branespace.surfaces",
        )
        offenders = []
        for path in (PACKAGE_ROOT / "kernel").rglob("*.py"):
            for imported_name in imported_module_names(path):
                if imported_name.startswith(forbidden_prefixes):
                    offenders.append(f"{path.relative_to(PACKAGE_ROOT)} imports {imported_name}")

        self.assertEqual(offenders, [])

    def test_data_layer_does_not_import_app_or_bootstrap(self) -> None:
        forbidden_prefixes = ("branespace.app", "branespace.bootstrap")
        offenders = []
        for path in (PACKAGE_ROOT / "data_layer").rglob("*.py"):
            for imported_name in imported_module_names(path):
                if imported_name.startswith(forbidden_prefixes):
                    offenders.append(f"{path.relative_to(PACKAGE_ROOT)} imports {imported_name}")

        self.assertEqual(offenders, [])

    def test_bootstrap_does_not_import_app_or_data_layer(self) -> None:
        forbidden_prefixes = ("branespace.app", "branespace.data_layer")
        offenders = []
        for path in (PACKAGE_ROOT / "bootstrap").rglob("*.py"):
            for imported_name in imported_module_names(path):
                if imported_name.startswith(forbidden_prefixes):
                    offenders.append(f"{path.relative_to(PACKAGE_ROOT)} imports {imported_name}")

        self.assertEqual(offenders, [])

    def test_top_level_adapters_package_is_not_used_for_bootstrap(self) -> None:
        adapters_path = PACKAGE_ROOT / "adapters"
        self.assertEqual(tuple(adapters_path.rglob("*.py")), ())

    def test_app_bootstrap_package_is_not_used(self) -> None:
        app_bootstrap_path = PACKAGE_ROOT / "app" / "bootstrap"
        self.assertEqual(tuple(app_bootstrap_path.rglob("*.py")), ())

    def test_infrastructure_package_is_not_used_for_persistence(self) -> None:
        infrastructure_path = PACKAGE_ROOT / "infrastructure"
        self.assertEqual(tuple(infrastructure_path.rglob("*.py")), ())

        offenders = []
        for path in python_source_files():
            for imported_name in imported_module_names(path):
                if imported_name.startswith("branespace.infrastructure"):
                    offenders.append(f"{path.relative_to(PACKAGE_ROOT)} imports {imported_name}")

        self.assertEqual(offenders, [])

    def test_http_surface_does_not_import_concrete_layers(self) -> None:
        http_surface_path = PACKAGE_ROOT / "surfaces" / "http"
        self.assertTrue(http_surface_path.is_dir())

        forbidden_prefixes = (
            "plugins",
            "branespace.app",
            "branespace.bootstrap",
            "branespace.data_layer",
            "branespace.plugins",
        )
        offenders = []
        for path in http_surface_path.rglob("*.py"):
            for imported_name in imported_module_names(path):
                if imports_forbidden_prefix(imported_name, forbidden_prefixes):
                    offenders.append(f"{path.relative_to(PACKAGE_ROOT)} imports {imported_name}")

        self.assertEqual(offenders, [])

    def test_top_level_plugins_is_source_catalog_not_python_package(self) -> None:
        plugins_path = PROJECT_ROOT / "plugins"
        self.assertTrue(plugins_path.is_dir())
        self.assertFalse((plugins_path / "__init__.py").exists())

    def test_branespace_source_does_not_import_top_level_plugins(self) -> None:
        offenders = []
        for path in python_source_files():
            for imported_name in imported_module_names(path):
                if imported_name == "plugins" or imported_name.startswith("plugins."):
                    offenders.append(f"{path.relative_to(PACKAGE_ROOT)} imports {imported_name}")

        self.assertEqual(offenders, [])

    def test_cli_does_not_compose_plugin_lifecycle_install_dependencies(self) -> None:
        cli_path = PACKAGE_ROOT / "app" / "cli" / "main.py"
        forbidden_symbols = (
            "SQLiteEventStore",
            "SQLitePluginLifecycleStore",
            "SQLiteUnitOfWork",
            "PluginLifecycleService",
        )

        offenders = [
            imported_symbol
            for imported_symbol in imported_symbol_names(cli_path)
            if imported_symbol in forbidden_symbols
        ]

        self.assertEqual(offenders, [])

    def test_cli_does_not_compose_plugin_lifecycle_change_dependencies(self) -> None:
        cli_path = PACKAGE_ROOT / "app" / "cli" / "main.py"
        forbidden_symbols = (
            "SQLiteEventStore",
            "SQLitePluginLifecycleStore",
            "SQLiteUnitOfWork",
            "PluginLifecycleService",
            "PluginLifecycleValidationError",
        )

        offenders = [
            imported_symbol
            for imported_symbol in imported_symbol_names(cli_path)
            if imported_symbol in forbidden_symbols
        ]

        self.assertEqual(offenders, [])

    def test_cli_does_not_compose_plugin_list_dependencies(self) -> None:
        cli_path = PACKAGE_ROOT / "app" / "cli" / "main.py"
        forbidden_symbols = (
            "discover_source_plugins",
            "PluginLifecycleReadError",
            "read_plugin_lifecycle_records",
            "PluginLifecycleRecord",
            "PluginLifecycleState",
            "SourcePluginRecord",
        )

        offenders = [
            imported_symbol
            for imported_symbol in imported_symbol_names(cli_path)
            if imported_symbol in forbidden_symbols
        ]

        self.assertEqual(offenders, [])

    def test_cli_does_not_compose_plugin_preflight_dependencies(self) -> None:
        cli_path = PACKAGE_ROOT / "app" / "cli" / "main.py"
        forbidden_symbols = (
            "build_activation_preflight_report",
            "discover_activation_manifest_candidates",
            "discover_source_plugins",
            "read_plugin_lifecycle_records",
            "ActivationManifestCandidate",
            "PluginActivationPreflightReport",
            "PluginActivationPreflightRecord",
            "PluginLifecycleReadError",
        )

        offenders = [
            imported_symbol
            for imported_symbol in imported_symbol_names(cli_path)
            if imported_symbol in forbidden_symbols
        ]

        self.assertEqual(offenders, [])

    def test_plugin_app_service_has_separated_package_modules(self) -> None:
        plugin_service_file = PACKAGE_ROOT / "app" / "services" / "plugins.py"
        plugin_service_package = PACKAGE_ROOT / "app" / "services" / "plugins"

        self.assertFalse(plugin_service_file.exists())
        self.assertTrue(plugin_service_package.is_dir())
        self.assertTrue((plugin_service_package / "__init__.py").is_file())
        self.assertTrue((plugin_service_package / "dtos.py").is_file())
        self.assertTrue((plugin_service_package / "queries.py").is_file())
        self.assertTrue((plugin_service_package / "commands.py").is_file())

    def test_http_surface_root_contains_only_package_marker_files(self) -> None:
        http_surface_path = PACKAGE_ROOT / "surfaces" / "http"
        root_files = sorted(
            path.name
            for path in http_surface_path.iterdir()
            if path.is_file() and "__pycache__" not in path.parts
        )

        self.assertEqual(root_files, ["__init__.py"])

    def test_uvicorn_imports_are_confined_to_app_server(self) -> None:
        offenders = []
        for path in python_source_files():
            relative_path = path.relative_to(PACKAGE_ROOT)
            if relative_path.parts[:2] == ("app", "server"):
                continue
            for imported_name in imported_module_names(path):
                if imported_name == "uvicorn" or imported_name.startswith("uvicorn."):
                    offenders.append(f"{relative_path} imports {imported_name}")

        self.assertEqual(offenders, [])

    def test_http_framework_imports_are_confined_to_surfaces_or_app_server(self) -> None:
        offenders = []
        for path in python_source_files():
            relative_path = path.relative_to(PACKAGE_ROOT)
            if relative_path.parts[:2] in {("app", "server"), ("surfaces", "http")}:
                continue
            for imported_name in imported_module_names(path):
                if imported_name in {"fastapi", "starlette", "uvicorn"} or imported_name.startswith(
                    ("fastapi.", "starlette.", "uvicorn.")
                ):
                    offenders.append(f"{relative_path} imports {imported_name}")

        self.assertEqual(offenders, [])


def python_source_files() -> tuple[Path, ...]:
    return tuple(path for path in PACKAGE_ROOT.rglob("*.py") if "__pycache__" not in path.parts)


def imported_module_names(path: Path) -> tuple[str, ...]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    names = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.extend(alias.name for alias in node.names)
            continue
        if isinstance(node, ast.ImportFrom) and node.module is not None:
            names.append(node.module)
    return tuple(names)


def imported_symbol_names(path: Path) -> tuple[str, ...]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    names = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.extend(alias.asname or alias.name.partition(".")[0] for alias in node.names)
            continue
        if isinstance(node, ast.ImportFrom):
            names.extend(alias.asname or alias.name for alias in node.names)
    return tuple(names)


def imports_forbidden_prefix(imported_name: str, forbidden_prefixes: tuple[str, ...]) -> bool:
    return any(
        imported_name == prefix or imported_name.startswith(f"{prefix}.")
        for prefix in forbidden_prefixes
    )


if __name__ == "__main__":
    unittest.main()
