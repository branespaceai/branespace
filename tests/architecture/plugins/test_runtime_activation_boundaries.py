from __future__ import annotations

import ast
import unittest
from pathlib import Path

from tests.support.architecture.boundary_references import (
    forbidden_call_references,
    runtime_loading_symbol_references,
)
from tests.support.architecture.import_references import (
    import_references,
    imported_module_names,
    imported_symbol_names,
    imports_forbidden_prefix,
)
from tests.support.architecture.paths import (
    HTTP_FEATURES_ROOT,
    PACKAGE_ROOT,
    python_source_files,
)
from tests.support.architecture.source_references import (
    text_symbol_references,
)


class ArchitectureBoundaryTests(unittest.TestCase):
    def test_sequential_agent_worker_bootstrap_is_private_and_profile_specific(self) -> None:
        runtime_root = PACKAGE_ROOT / "app" / "runtime"
        recipe_path = runtime_root / "agent_run_worker_recipe.py"
        protocol_path = runtime_root / "agent_run_worker_protocol.py"
        process_path = runtime_root / "agent_run_worker_process.py"
        parent_path = runtime_root / "agent_run_worker.py"

        recipe_imports = imported_module_names(recipe_path)
        self.assertTrue(recipe_imports)
        self.assertTrue(
            all(
                not imported.startswith("branespace.")
                or imported.startswith("branespace.kernel.domain.")
                for imported in recipe_imports
            )
        )
        combined_source = "".join(
            path.read_text(encoding="utf-8")
            for path in (recipe_path, protocol_path, process_path, parent_path)
        )
        for forbidden in (
            "branespace.app.services",
            "branespace.data_layer",
            "branespace.surfaces",
            "RuntimeRegistrationContext",
            "ProviderHandlerReference",
            "generic_capability",
        ):
            with self.subTest(forbidden=forbidden):
                self.assertNotIn(forbidden, combined_source)

        parent_source = parent_path.read_text(encoding="utf-8")
        self.assertNotIn("importlib", parent_source)
        self.assertNotIn("runtime_import_scope", parent_source)
        self.assertIn('"-I"', parent_source)
        self.assertIn('"-B"', parent_source)

        process_tree = ast.parse(process_path.read_text(encoding="utf-8"))
        direct_handler_calls = [
            node
            for node in ast.walk(process_tree)
            if isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id == "handler"
        ]
        semantic_invokers = [
            node
            for node in process_tree.body
            if isinstance(node, ast.FunctionDef) and node.name == "_invoke_semantic_handler"
        ]
        self.assertEqual(len(semantic_invokers), 1)
        semantic_handler_calls = [
            node
            for node in ast.walk(semantic_invokers[0])
            if isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id == "handler"
        ]
        self.assertEqual(direct_handler_calls, semantic_handler_calls)
        self.assertEqual(len(semantic_handler_calls), 1)
        self.assertEqual(len(semantic_handler_calls[0].args), 2)
        self.assertEqual(
            [
                argument.id
                for argument in semantic_handler_calls[0].args
                if isinstance(argument, ast.Name)
            ],
            ["request", "context"],
        )
        self.assertEqual(semantic_handler_calls[0].keywords, [])

        from branespace.app.runtime.agent_run_worker_protocol import _LAUNCH_FIELDS

        self.assertEqual(
            _LAUNCH_FIELDS
            & {
                "request",
                "settings",
                "plan",
                "callback_authority",
                "goal",
                "model",
                "memory",
                "computer",
            },
            frozenset(),
        )
        runtime_init = (runtime_root / "__init__.py").read_text(encoding="utf-8")
        self.assertNotIn("agent_run_worker", runtime_init)

    def test_activation_paths_do_not_populate_active_capability_registry_or_load_runtime(
        self,
    ) -> None:
        activation_paths = (
            PACKAGE_ROOT / "kernel" / "services" / "plugins" / "activation.py",
            PACKAGE_ROOT / "app/services/plugin_management/lifecycle/commands.py",
        )
        forbidden_symbols = (
            "ActiveCapabilityRegistry",
            "from_active_manifests",
            "register_active_manifest",
            "__import__",
            "importlib",
            "runpy",
            "subprocess",
        )
        offenders = []

        for path in activation_paths:
            offenders.extend(text_symbol_references(path, forbidden_symbols))

        self.assertEqual(offenders, [])

    def test_activated_contract_paths_do_not_populate_active_providers_or_load_runtime(
        self,
    ) -> None:
        activated_contract_paths = (
            PACKAGE_ROOT / "kernel" / "services" / "plugins" / "activated_contracts.py",
            PACKAGE_ROOT / "app/services/plugin_management/activated_contracts/__init__.py",
            PACKAGE_ROOT / "app/services/plugin_management/activated_contracts/dtos.py",
            PACKAGE_ROOT / "app/services/plugin_management/activated_contracts/queries.py",
            PACKAGE_ROOT / "app/server/features/plugin_management/composition.py",
            HTTP_FEATURES_ROOT / "plugin_management/contracts.py",
            HTTP_FEATURES_ROOT / "plugin_management/catalog_schemas.py",
            HTTP_FEATURES_ROOT / "plugin_management/routes.py",
        )
        forbidden_symbols = (
            "ActiveCapabilityRegistry",
            "from_active_manifests",
            "register_active_manifest",
            "__import__",
            "importlib",
            "runpy",
            "subprocess",
            "connect_plugin_database",
            "load_plugin_migrations",
            "run_plugin_migrations",
        )
        offenders = []

        for path in activated_contract_paths:
            if not path.exists():
                continue
            offenders.extend(text_symbol_references(path, forbidden_symbols))

        self.assertEqual(offenders, [])

    def test_runtime_loading_imports_are_confined_to_admitted_composition_paths(self) -> None:
        allowed_prefix = ("app", "services", "plugin_runtime")
        allowed_runtime_paths = {
            # ADR-122 admits its verified snapshot loader and only the exact
            # dedicated supervisor runtime-process symbol owners under app/runtime.
            Path("app/runtime/plugin_runtime_snapshot_imports.py"),
            Path("app/runtime/computer_supervisor.py"),
            Path("app/runtime/computer_supervisor_process.py"),
            Path("app/runtime/computer_supervisor_proxy.py"),
            Path("app/runtime/computer_supervisor_worker.py"),
            # ADR-123 admits only this closed, profile-specific worker bootstrap.
            Path("app/runtime/agent_run_worker.py"),
            Path("app/runtime/agent_run_worker_evidence.py"),
            Path("app/runtime/agent_run_worker_process.py"),
            Path("app/runtime/agent_run_worker_protocol.py"),
            Path("app/runtime/agent_run_worker_recipe.py"),
        }
        offenders = []

        for path in python_source_files():
            relative_path = path.relative_to(PACKAGE_ROOT)
            if relative_path.parts[:3] == allowed_prefix or relative_path in allowed_runtime_paths:
                continue
            offenders.extend(runtime_loading_symbol_references(path))

        self.assertEqual(offenders, [])

    def test_provider_handler_callables_stay_confined_to_app_plugin_runtime_service(
        self,
    ) -> None:
        allowed_prefix = ("app", "services", "plugin_runtime")
        allowed_paths = {
            Path("app/services/capabilities/invocations/queries.py"),
            # ADR-116 derives and revalidates the dedicated agent/model binding here.
            Path("app") / "services" / "agent_runs" / "core" / "bindings.py",
            Path("app/services/agent_runs/memory_aware/outer_evidence.py"),
            Path("app/services/agent_runs/memory_aware/outer_evidence_values.py"),
            # ADR-123 rejects an ordinary handler through one exact host-custody seam.
            Path("app/services/agent_runs/sequential/host_custody.py"),
            # ADR-125 seals one exact selected-v2 handler during private preflight.
            Path("app/services/agent_runs/sequential/response_construction_preflight.py"),
            # ADR-124 binds and revalidates exact handlers in private flow custody.
            Path("app/services/construction_flows/operator_bindings.py"),
            Path("app/services/construction_flows/operator_evidence.py"),
            # ADR-121 derives the exact Memory provider database facet binding here.
            Path("app/services/memory/provider_databases/queries.py"),
            # ADR-121 prepares and revalidates the exact selected Memory handler here.
            Path("app/services/memory/operation_coordination/plans/currentness.py"),
            Path("app/services/memory/operation_coordination/plans/models.py"),
            Path("app/services/memory/operation_coordination/plans/runtime_evidence.py"),
            # ADR-121 reacquires the exact Job-bound Memory handler here.
            Path("app/services/memory/revectorizations/reacquisition.py"),
            # ADR-131 revalidates one exact provider handler before its bounded
            # account-scoped metadata read; it never invokes that handler.
            Path("app/services/models/provider_account_catalog/queries.py"),
            # ADR-159's immutable Profile metadata preserves mounted handler
            # identity as opaque custody; this owner does not invoke handlers.
            Path("app/services/agent_tools/function_tool_profile_snapshot.py"),
        }
        forbidden_symbols = (
            "ProviderHandlerReference",
            "ProviderHandler",
            "provider_handlers",
        )
        offenders = []

        for path in python_source_files():
            relative_path = path.relative_to(PACKAGE_ROOT)
            if relative_path.parts[:3] == allowed_prefix:
                continue
            if relative_path in allowed_paths:
                continue
            offenders.extend(text_symbol_references(path, forbidden_symbols))

        self.assertEqual(offenders, [])

    def test_kernel_data_and_surfaces_do_not_import_plugin_runtime_loader(self) -> None:
        forbidden_prefixes = ("branespace.app.services.plugin_runtime",)
        boundary_roots = (
            PACKAGE_ROOT / "kernel",
            PACKAGE_ROOT / "data_layer",
            PACKAGE_ROOT / "surfaces",
        )
        offenders = []

        for root in boundary_roots:
            for path in root.rglob("*.py"):
                for reference in import_references(path):
                    if imports_forbidden_prefix(reference.module_name, forbidden_prefixes):
                        offenders.append(
                            f"{path.relative_to(PACKAGE_ROOT)} imports "
                            f"{reference.module_name} on line {reference.lineno}"
                        )

        self.assertEqual(offenders, [])

    def test_source_activation_and_activated_contract_paths_do_not_runtime_load(self) -> None:
        inert_paths = (
            PACKAGE_ROOT / "app" / "runtime" / "plugin_manifest_io.py",
            PACKAGE_ROOT / "app" / "runtime" / "plugin_sources.py",
            PACKAGE_ROOT / "app/services/plugin_management/lifecycle/commands.py",
            PACKAGE_ROOT / "kernel" / "services" / "plugins" / "activation_preflight.py",
            PACKAGE_ROOT / "kernel" / "services" / "plugins" / "activation.py",
            PACKAGE_ROOT / "kernel" / "services" / "plugins" / "activated_contracts.py",
            PACKAGE_ROOT / "app/services/plugin_management/activated_contracts/queries.py",
        )
        forbidden_symbols = (
            "load_plugin_runtime_providers",
            "RuntimeRegistrationContext",
            "importlib",
            "__import__",
            "runpy",
            "subprocess",
        )
        offenders = []

        for path in inert_paths:
            offenders.extend(text_symbol_references(path, forbidden_symbols))
            offenders.extend(runtime_loading_symbol_references(path))

        self.assertEqual(offenders, [])

    def test_kernel_activation_does_not_import_plugin_migration_sqlite_boundary(self) -> None:
        activation_path = PACKAGE_ROOT / "kernel" / "services" / "plugins" / "activation.py"
        forbidden_symbols = (
            "branespace.data_layer",
            "connect_plugin_database",
            "load_plugin_migrations",
            "plugin_database_path",
            "run_plugin_migrations",
        )
        text = activation_path.read_text(encoding="utf-8")
        offenders = [
            forbidden_symbol for forbidden_symbol in forbidden_symbols if forbidden_symbol in text
        ]

        self.assertEqual(offenders, [])

    def test_no_plugin_phase_or_activated_contract_projection_table_or_lifecycle_cache_is_declared(
        self,
    ) -> None:
        migration_root = PACKAGE_ROOT / "data_layer" / "sqlite" / "migrations"
        forbidden_symbols = (
            "activated_plugin_contracts",
            "activated_contracts",
            "plugin_phase_status",
            "projection_phase",
        )
        offenders = []

        for path in sorted(migration_root.glob("*.sql")):
            text = path.read_text(encoding="utf-8")
            for forbidden_symbol in forbidden_symbols:
                if forbidden_symbol in text:
                    offenders.append(
                        f"{path.relative_to(PACKAGE_ROOT)} references {forbidden_symbol}"
                    )

        self.assertEqual(offenders, [])

    def test_activation_preflight_dependency_solver_uses_bounded_iteration(self) -> None:
        preflight_path = (
            PACKAGE_ROOT / "kernel" / "services" / "plugins" / "activation_preflight.py"
        )
        tree = ast.parse(preflight_path.read_text(encoding="utf-8"))
        offenders = [
            node.lineno
            for node in ast.walk(tree)
            if isinstance(node, ast.While)
            and isinstance(node.test, ast.Constant)
            and node.test.value is True
        ]

        self.assertEqual(offenders, [])

    def test_activation_preflight_remains_filesystem_and_runtime_inert(self) -> None:
        preflight_path = (
            PACKAGE_ROOT / "kernel" / "services" / "plugins" / "activation_preflight.py"
        )
        forbidden_imports = (
            "importlib",
            "os",
            "pathlib",
            "runpy",
            "sqlite3",
            "subprocess",
        )
        forbidden_calls = (
            "__import__",
            "compile",
            "eval",
            "exec",
            "open",
        )
        forbidden_methods = (
            "exists",
            "glob",
            "is_dir",
            "is_file",
            "iterdir",
            "mkdir",
            "open",
            "read_bytes",
            "read_text",
            "rglob",
            "unlink",
            "write_bytes",
            "write_text",
        )

        offenders = []
        for imported_name in imported_module_names(preflight_path):
            if imports_forbidden_prefix(imported_name, forbidden_imports):
                offenders.append(
                    f"{preflight_path.relative_to(PACKAGE_ROOT)} imports {imported_name}"
                )
        offenders.extend(
            forbidden_call_references(
                preflight_path,
                forbidden_calls=forbidden_calls,
                forbidden_methods=forbidden_methods,
            )
        )

        self.assertEqual(offenders, [])

    def test_plugin_source_discovery_only_checks_migration_file_presence(self) -> None:
        source_path = PACKAGE_ROOT / "app" / "runtime" / "plugin_sources.py"
        forbidden_imports = (
            "importlib",
            "runpy",
            "sqlite3",
            "subprocess",
        )
        forbidden_calls = (
            "__import__",
            "compile",
            "eval",
            "exec",
            "open",
        )
        forbidden_methods = (
            "open",
            "read_bytes",
            "read_text",
            "write_bytes",
            "write_text",
        )

        offenders = []
        for imported_name in imported_module_names(source_path):
            if imports_forbidden_prefix(imported_name, forbidden_imports):
                offenders.append(f"{source_path.relative_to(PACKAGE_ROOT)} imports {imported_name}")
        offenders.extend(
            forbidden_call_references(
                source_path,
                forbidden_calls=forbidden_calls,
                forbidden_methods=forbidden_methods,
            )
        )

        self.assertEqual(offenders, [])

    def test_cli_does_not_compose_plugin_lifecycle_install_dependencies(self) -> None:
        cli_path = PACKAGE_ROOT / "app" / "cli" / "commands" / "administration.py"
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

        self.assertIn("run_plugins_install", cli_path.read_text())
        self.assertEqual(offenders, [])

    def test_cli_does_not_compose_plugin_lifecycle_change_dependencies(self) -> None:
        cli_path = PACKAGE_ROOT / "app" / "cli" / "commands" / "administration.py"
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

        self.assertIn("run_plugins_activate", cli_path.read_text())
        self.assertEqual(offenders, [])

    def test_cli_does_not_compose_plugin_list_dependencies(self) -> None:
        cli_path = PACKAGE_ROOT / "app" / "cli" / "commands" / "administration.py"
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

        self.assertIn("run_plugins_list", cli_path.read_text())
        self.assertEqual(offenders, [])

    def test_cli_does_not_compose_plugin_preflight_dependencies(self) -> None:
        cli_path = PACKAGE_ROOT / "app" / "cli" / "commands" / "administration.py"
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

        self.assertIn("run_plugins_preflight", cli_path.read_text())
        self.assertEqual(offenders, [])

    def test_plugin_settings_schema_catalog_remains_runtime_and_settings_write_inert(
        self,
    ) -> None:
        catalog_paths = (
            PACKAGE_ROOT / "app/services/plugin_management/settings_schemas/queries.py",
            PACKAGE_ROOT / "app/server/features/plugin_management/settings_schemas.py",
            PACKAGE_ROOT / "kernel" / "services" / "plugins" / "settings_schema_catalog.py",
            HTTP_FEATURES_ROOT / "plugin_management/routes.py",
        )
        forbidden_imports = (
            "branespace.app.services.capabilities.invocations",
            "branespace.app.services.local_access.command_idempotency",
            "branespace.app.services.plugin_runtime",
            "branespace.data_layer",
            "branespace.kernel.services.capabilities.registry",
            "branespace.kernel.services.jobs",
            "branespace.kernel.services.permissions",
            "branespace.kernel.services.settings",
            "importlib",
            "runpy",
            "sqlite3",
            "subprocess",
        )
        forbidden_symbols = (
            "CommandPolicy",
            "EventAppender",
            "JobService",
            "PermissionGrant",
            "SettingService",
            "SQLiteSettingStore",
            "__import__",
            "compile",
            "dispatch_action",
            "eval",
            "exec",
            "invoke_capability_provider",
            "load_plugin_runtime_providers",
            "register_provider",
            "reserve_command_idempotency",
        )

        offenders = []
        for path in catalog_paths:
            for imported_name in imported_module_names(path):
                if imports_forbidden_prefix(imported_name, forbidden_imports):
                    offenders.append(f"{path.relative_to(PACKAGE_ROOT)} imports {imported_name}")
            text = path.read_text(encoding="utf-8")
            for forbidden_symbol in forbidden_symbols:
                if forbidden_symbol in text:
                    offenders.append(
                        f"{path.relative_to(PACKAGE_ROOT)} references {forbidden_symbol}"
                    )

        self.assertEqual(offenders, [])
