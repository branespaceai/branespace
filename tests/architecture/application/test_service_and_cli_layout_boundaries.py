from __future__ import annotations

import ast
import unittest

from tests.support.architecture.import_references import (
    imported_module_names,
    imports_forbidden_prefix,
)
from tests.support.architecture.paths import (
    PACKAGE_ROOT,
    PROJECT_ROOT,
    app_service_package_paths,
    python_source_files,
)
from tests.support.architecture.source_references import (
    text_symbol_references,
)


class ArchitectureBoundaryTests(unittest.TestCase):
    def test_operational_reporting_and_tool_inspection_require_supplied_storage(self):
        from inspect import Parameter, signature

        from branespace.app.services.operational_failures import commands, uncertainty

        for operation, required in (
            (commands.record_observation, ("storage_provider",)),
            (commands.read_active_failure, ("storage_provider",)),
            (commands.resolve_observation, ("storage_provider",)),
            (uncertainty.report_unknown_tool, ("storage_provider", "expected_history")),
            (uncertainty.inspect_tool_outcome, ("journal",)),
            (uncertainty.tool_recovery_binding, ("journal",)),
        ):
            with self.subTest(operation=operation.__name__):
                parameters = signature(operation).parameters
                self.assertNotIn("connection", parameters)
                for name in required:
                    self.assertIn(name, parameters)
                    self.assertIs(parameters[name].default, Parameter.empty)
        for filename in ("commands.py", "uncertainty.py"):
            with self.subTest(filename=filename):
                imports = imported_module_names(
                    PACKAGE_ROOT / "app/services/operational_failures" / filename
                )
                # The independent negative file marker is not a database store.
                self.assertEqual(
                    [
                        name
                        for name in imports
                        if imports_forbidden_prefix(name, ("branespace.data_layer",))
                        and not imports_forbidden_prefix(
                            name,
                            ("branespace.data_layer.sqlite.operational_failures.reporting_health",),
                        )
                    ],
                    [],
                )

    def test_function_tool_launch_composes_only_selected_storage_interfaces(self):
        for filename in ("persistence.py", "coordinator.py"):
            with self.subTest(filename=filename):
                self.assertEqual(
                    [
                        name
                        for name in imported_module_names(
                            PACKAGE_ROOT
                            / "app/services/agents/runs/function_tools/execution"
                            / filename
                        )
                        if imports_forbidden_prefix(name, ("branespace.data_layer",))
                    ],
                    [],
                )

    def test_relevance_and_operational_storage_require_selected_sessions(self):
        from inspect import Parameter, signature

        from branespace.app.services.operational_failures.storage import OperationalStorage
        from branespace.app.services.relevance.sources.storage import RelevanceSourceStorage

        for owner in (RelevanceSourceStorage, OperationalStorage):
            with self.subTest(owner=owner.__name__):
                parameters = signature(owner).parameters
                self.assertNotIn("connection", parameters)
                self.assertIs(parameters["session"].default, Parameter.empty)
        for relative in (
            "operational_failures/storage.py",
            "relevance/sources/storage.py",
            "relevance/persistence/projections.py",
            "relevance/persistence/operations.py",
            "relevance/persistence/query_reads.py",
            "relevance/runtime/planner_facts.py",
        ):
            path = PACKAGE_ROOT / "app/services" / relative
            with self.subTest(path=relative):
                self.assertEqual(
                    [
                        name
                        for name in imported_module_names(path)
                        if imports_forbidden_prefix(name, ("branespace.data_layer",))
                    ],
                    [],
                )

    def test_relevance_recovery_validation_requires_selected_storage(self):
        from inspect import Parameter, signature

        from branespace.app.services.operational_failures.relevance import (
            indexing_resolution_is_current,
        )
        from branespace.app.services.relevance.maintenance.runtime import (
            promotion_metadata_is_current,
        )
        from branespace.app.services.relevance.sources.canonical import (
            canonical_source_corpus_revision,
        )

        for operation in (
            canonical_source_corpus_revision,
            promotion_metadata_is_current,
            indexing_resolution_is_current,
        ):
            with self.subTest(operation=operation.__name__):
                parameters = signature(operation).parameters
                self.assertNotIn("connection", parameters)
                self.assertIs(parameters["storage"].default, Parameter.empty)
        for relative in ("relevance/maintenance/runtime.py", "relevance/sources/canonical.py"):
            with self.subTest(path=relative):
                self.assertFalse(
                    any(
                        imports_forbidden_prefix(name, ("branespace.data_layer",))
                        for name in imported_module_names(PACKAGE_ROOT / "app/services" / relative)
                    )
                )

    def test_relevance_read_composition_requires_selected_storage(self):
        from inspect import Parameter, signature

        from branespace.app.services.relevance.maintenance.planning import (
            RelevanceHostProjectionPlanner,
        )
        from branespace.app.services.relevance.maintenance.service import (
            RelevanceHostProjectionMaintenanceService,
        )
        from branespace.app.services.relevance.maintenance.worker_protocol import (
            build_relevance_host_projection_worker_request,
        )
        from branespace.app.services.relevance.persistence.projections import (
            projection_storage_snapshot,
        )
        from branespace.app.services.relevance.query.local_execution import (
            resolve_host_local_query_projection,
        )
        from branespace.app.services.relevance.sources.coordinates import (
            resolve_core_local_domain_record_relevance_source_coordinate,
        )

        for operation in (
            RelevanceHostProjectionPlanner,
            RelevanceHostProjectionMaintenanceService,
            build_relevance_host_projection_worker_request,
            projection_storage_snapshot,
            resolve_host_local_query_projection,
            resolve_core_local_domain_record_relevance_source_coordinate,
        ):
            with self.subTest(operation=operation.__name__):
                self.assertNotIn("database_sessions", signature(operation).parameters)
        for operation, parameter in (
            (projection_storage_snapshot, "storage"),
            (resolve_host_local_query_projection, "storage"),
            (build_relevance_host_projection_worker_request, "storage"),
            (resolve_core_local_domain_record_relevance_source_coordinate, "source_storage"),
        ):
            with self.subTest(operation=operation.__name__):
                self.assertIs(signature(operation).parameters[parameter].default, Parameter.empty)

    def test_operational_recovery_uses_public_relevance_owner_contracts(self) -> None:
        path = PACKAGE_ROOT / "app/services/operational_failures/relevance.py"
        tree = ast.parse(path.read_text(encoding="utf-8"))
        private_access = [
            node.attr
            for node in ast.walk(tree)
            if isinstance(node, ast.Attribute) and node.attr.startswith("_")
        ]
        private_imports = [
            alias.name
            for node in ast.walk(tree)
            if isinstance(node, ast.ImportFrom)
            and (node.module or "").startswith("branespace.app.services.relevance")
            for alias in node.names
            if alias.name.startswith("_")
        ]
        storage_imports = [
            name
            for name in imported_module_names(path)
            if imports_forbidden_prefix(name, ("branespace.data_layer",))
        ]
        self.assertEqual(private_access, [])
        self.assertEqual(private_imports, [])
        self.assertEqual(storage_imports, [])

    def test_production_sources_do_not_import_repository_test_support(self) -> None:
        offenders = []
        for path in python_source_files():
            for imported_name in imported_module_names(path):
                if imports_forbidden_prefix(imported_name, ("tests",)):
                    offenders.append(f"{path.relative_to(PACKAGE_ROOT)} imports {imported_name}")

        self.assertEqual(offenders, [])

    def test_sequential_execution_preparation_uses_exact_provenance_seams(
        self,
    ) -> None:
        preparation_module = (
            "branespace.app.services.agents.runs.sequential.execution.coordinator.preparation"
        )
        production_seam = "_prepare_consumed_live_sequential_agent_run_execution"
        fixture_seam = "_prepare_preconsent_sequential_agent_run_execution_for_repository_test"
        shared_minter = "_mint_sequential_agent_run_execution_from_validated_composition"
        production_guard = "_PRODUCTION_COMPOSITION_GUARD"
        fixture_guard = "_FIXTURE_COMPOSITION_GUARD"
        protected_symbols = (
            production_seam,
            fixture_seam,
            shared_minter,
            production_guard,
            fixture_guard,
        )
        source_paths = (
            *python_source_files(),
            *tuple(
                path
                for path in (PROJECT_ROOT / "tests").rglob("*.py")
                if "__pycache__" not in path.parts
            ),
        )
        importers = {symbol: set() for symbol in protected_symbols}
        callers = {symbol: set() for symbol in (production_seam, fixture_seam, shared_minter)}

        for path in source_paths:
            imported_names = set(imported_module_names(path))
            relative_path = str(path.relative_to(PROJECT_ROOT))
            for symbol in protected_symbols:
                if f"{preparation_module}.{symbol}" in imported_names:
                    importers[symbol].add(relative_path)

            tree = ast.parse(path.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if not isinstance(node, ast.Call):
                    continue
                called_name = None
                if isinstance(node.func, ast.Name):
                    called_name = node.func.id
                elif isinstance(node.func, ast.Attribute):
                    called_name = node.func.attr
                if called_name in callers:
                    callers[called_name].add(relative_path)

        production_bridge = {
            "branespace/app/services/agents/runs/sequential/execution/coordinator/production_preparation.py"
        }
        fixture_adapter = {"tests/support/agents/sequential/execution_preparation.py"}
        preparation_owner = {
            "branespace/app/services/agents/runs/sequential/execution/coordinator/preparation.py"
        }

        self.assertEqual(importers[production_seam], production_bridge)
        self.assertEqual(importers[fixture_seam], fixture_adapter)
        self.assertEqual(importers[shared_minter], set())
        self.assertEqual(importers[production_guard], set())
        self.assertEqual(importers[fixture_guard], set())
        self.assertEqual(callers[production_seam], production_bridge)
        self.assertEqual(callers[fixture_seam], fixture_adapter)
        self.assertEqual(callers[shared_minter], preparation_owner)

        preparation_path = PACKAGE_ROOT / (
            "app/services/agents/runs/sequential/execution/coordinator/preparation.py"
        )
        preparation_tree = ast.parse(preparation_path.read_text(encoding="utf-8"))
        defined_functions = {
            node.name for node in ast.walk(preparation_tree) if isinstance(node, ast.FunctionDef)
        }
        self.assertNotIn(
            "_prepare_sequential_agent_run_execution_for_test_fixture",
            defined_functions,
        )

    def test_public_sequential_foreground_owns_coordinator_launch_and_cancel_seams(
        self,
    ) -> None:
        protected = {
            "branespace.app.services.agents.runs.sequential.execution.coordinator.coordinator": {
                "SequentialAgentRunCoordinator",
            },
            (
                "branespace.app.services.agents.runs.sequential.execution.coordinator.production_preparation"
            ): {
                "_claim_consumed_sequential_run_for_worker_launch",
                "_launch_and_prepare_sequential_agent_run_execution",
            },
            "branespace.app.services.agents.runs.sequential.execution.lifecycle.live_cancellation": {
                "_create_sequential_agent_live_cancellation_control_slot",
            },
        }
        importers = {
            (module_name, symbol): set()
            for module_name, symbols in protected.items()
            for symbol in symbols
        }
        callers = {symbol: set() for symbols in protected.values() for symbol in symbols}

        for path in python_source_files():
            imported_names = set(imported_module_names(path))
            relative_path = str(path.relative_to(PROJECT_ROOT))
            for module_name, symbols in protected.items():
                for symbol in symbols:
                    if f"{module_name}.{symbol}" in imported_names:
                        importers[(module_name, symbol)].add(relative_path)
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if not isinstance(node, ast.Call):
                    continue
                called_name = None
                if isinstance(node.func, ast.Name):
                    called_name = node.func.id
                elif isinstance(node.func, ast.Attribute):
                    called_name = node.func.attr
                if called_name in callers:
                    callers[called_name].add(relative_path)

        facade = {
            "branespace/app/services/agents/runs/sequential/execution/foreground/execution.py"
        }
        self.assertTrue(all(paths == facade for paths in importers.values()))
        self.assertTrue(all(paths == facade for paths in callers.values()))

    def test_http_command_authority_service_owns_verifier_implementation(self) -> None:
        service_package = (
            PACKAGE_ROOT / "app/services/governance/local_access/http_command_authority"
        )
        service_source = (service_package / "service.py").read_text(encoding="utf-8")
        commands_source = (service_package / "commands.py").read_text(encoding="utf-8")

        service_owned_markers = (
            "import hmac",
            "import secrets",
            "class LocalHttpCommandAuthorityVerifier:",
            "def bearer_token_from_authorization_header(",
            "def generate_local_http_command_authority_token(",
        )

        for marker in service_owned_markers:
            with self.subTest(marker=marker):
                self.assertIn(marker, service_source)
                self.assertNotIn(marker, commands_source)

    def test_command_idempotency_does_not_add_background_worker_or_scheduler(
        self,
    ) -> None:
        command_idempotency_paths = tuple(
            sorted(
                path
                for path in python_source_files()
                if "command_idempotency" in path.relative_to(PACKAGE_ROOT).parts
            )
        )
        forbidden_import_roots = (
            "asyncio",
            "threading",
            "multiprocessing",
            "sched",
        )
        forbidden_symbols = (
            "BackgroundTasks",
            "create_task",
            "ensure_future",
            "while True",
            "APScheduler",
            "schedule",
            "daemon",
        )
        offenders = []

        self.assertTrue(command_idempotency_paths)

        for path in command_idempotency_paths:
            for imported_name in imported_module_names(path):
                if imports_forbidden_prefix(imported_name, forbidden_import_roots):
                    offenders.append(f"{path.relative_to(PACKAGE_ROOT)} imports {imported_name}")
            offenders.extend(text_symbol_references(path, forbidden_symbols))

        self.assertEqual(offenders, [])

    def test_command_idempotency_registry_does_not_persist_payloads_responses_or_tokens(
        self,
    ) -> None:
        registry_paths = (
            PACKAGE_ROOT / "data_layer/sqlite/migrations/baseline/0004_work_execution.sql",
            PACKAGE_ROOT / "data_layer/sqlite/governance/command_idempotency/store.py",
        )
        forbidden_symbols = (
            "payload_json",
            "response_json",
            "response_data",
            "authority_token",
            "raw_token",
            "secret",
            "handler_name",
            "module_name",
            "traceback",
            "locals",
        )
        offenders = []

        for path in registry_paths:
            if path.suffix == ".sql":
                # The governance baseline also owns unrelated tables. Inspect
                # only the idempotency table and its indexes at this boundary.
                statements = path.read_text(encoding="utf-8").split(";")
                selected = [value for value in statements if "command_idempotency" in value]
                self.assertTrue(selected)
                for statement in selected:
                    offenders.extend(symbol for symbol in forbidden_symbols if symbol in statement)
            else:
                offenders.extend(text_symbol_references(path, forbidden_symbols))

        self.assertEqual(offenders, [])

    def test_app_service_dtos_are_transport_and_adapter_neutral(self) -> None:
        forbidden_prefixes = (
            "branespace",
            "fastapi",
            "starlette",
            "uvicorn",
            "pydantic",
            "sqlite3",
            "plugins",
        )
        offenders = []
        dto_paths = {
            *(
                package / "dtos.py"
                for package in app_service_package_paths()
                if (package / "dtos.py").is_file()
            ),
            PACKAGE_ROOT / "app/services/agents/sessions/contracts/dtos.py",
            PACKAGE_ROOT / "app/services/computer_executions/direct/dtos.py",
            PACKAGE_ROOT / "app/services/governance/connections/lifecycle/dtos.py",
            PACKAGE_ROOT / "app/services/agents/conversations/contracts/dtos.py",
            PACKAGE_ROOT / "app/services/extensions/runtime/loading/dtos.py",
        }
        for path in sorted(dto_paths):
            for imported_name in imported_module_names(path):
                # Transport-neutral DTOs may name kernel domain contracts.
                if imports_forbidden_prefix(imported_name, ("branespace.kernel.domain",)):
                    continue
                if path == PACKAGE_ROOT / "app/services/extensions/runtime/loading/dtos.py" and (
                    imports_forbidden_prefix(
                        imported_name, ("branespace.kernel.services.capabilities.registry",)
                    )
                ):
                    continue
                if imports_forbidden_prefix(imported_name, forbidden_prefixes):
                    offenders.append(f"{path.relative_to(PACKAGE_ROOT)} imports {imported_name}")

        self.assertEqual(offenders, [])

    def test_agent_session_history_has_explicit_reads_and_no_transaction_owner(self) -> None:
        path = PACKAGE_ROOT / "app/services/agents/sessions/context/history.py"
        tree = ast.parse(path.read_text(encoding="utf-8"))
        functions = {node.name: node for node in tree.body if isinstance(node, ast.FunctionDef)}
        materializer = functions["_materialize_bounded_conversation_history"]
        self.assertEqual(materializer.args.args, [])
        self.assertEqual(
            [argument.arg for argument in materializer.args.kwonlyargs],
            [
                "branes",
                "relations",
                "objects",
                "conversation_id",
                "candidates",
                "defer_bodies",
                "read_verified_bodies",
                "read_graph_counts",
                "creation_events",
            ],
        )
        attributes = {
            node.attr
            for function in (materializer, functions["_require_history_graphs"])
            for node in ast.walk(function)
            if isinstance(node, ast.Attribute)
        }
        self.assertFalse(
            attributes
            & {"session", "transaction", "transactions", "phase_session", "open_connection"}
        )
        forbidden_imports = (
            "branespace.app.services.agents.sessions.lifecycle",
            "branespace.app.services.agents.sessions.runtime",
            "branespace.data_layer",
        )
        self.assertFalse(
            any(
                imports_forbidden_prefix(name, forbidden_imports)
                for name in imported_module_names(path)
            )
        )

    def test_app_services_do_not_import_surfaces_server_or_cli(self) -> None:
        forbidden_prefixes = (
            "branespace.surfaces",
            "branespace.app.server",
            "branespace.app.cli",
        )
        offenders = []
        for path in (PACKAGE_ROOT / "app" / "services").rglob("*.py"):
            for imported_name in imported_module_names(path):
                if imports_forbidden_prefix(imported_name, forbidden_prefixes):
                    offenders.append(f"{path.relative_to(PACKAGE_ROOT)} imports {imported_name}")

        self.assertEqual(offenders, [])
