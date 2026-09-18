from __future__ import annotations

import ast
import unittest
from pathlib import Path

from tests.support.architecture.import_references import (
    imported_module_names,
    imports_forbidden_prefix,
)
from tests.support.architecture.paths import (
    PACKAGE_ROOT,
    PROJECT_ROOT,
    python_source_files,
)
from tests.support.architecture.source_references import (
    text_symbol_references,
)


class ArchitectureBoundaryTests(unittest.TestCase):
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
            "branespace.app.services.agent_runs.sequential.execution.coordinator.preparation"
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
            "branespace/app/services/agent_runs/sequential/execution/coordinator/production_preparation.py"
        }
        fixture_adapter = {"tests/support/agents/sequential_execution_preparation.py"}
        preparation_owner = {
            "branespace/app/services/agent_runs/sequential/execution/coordinator/preparation.py"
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
            "app/services/agent_runs/sequential/execution/coordinator/preparation.py"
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
            "branespace.app.services.agent_runs.sequential.execution.coordinator.coordinator": {
                "SequentialAgentRunCoordinator",
            },
            (
                "branespace.app.services.agent_runs.sequential.execution.coordinator.production_preparation"
            ): {
                "_claim_consumed_sequential_run_for_worker_launch",
                "_launch_and_prepare_sequential_agent_run_execution",
            },
            "branespace.app.services.agent_runs.sequential.execution.lifecycle.live_cancellation": {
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

        facade = {"branespace/app/services/agent_runs/sequential/execution/foreground/execution.py"}
        self.assertTrue(all(paths == facade for paths in importers.values()))
        self.assertTrue(all(paths == facade for paths in callers.values()))

    def test_app_services_use_explicit_package_layout(self) -> None:
        service_root = PACKAGE_ROOT / "app" / "services"
        root_modules = sorted(
            path.name for path in service_root.glob("*.py") if path.name != "__init__.py"
        )
        missing_modules = []
        unexpected_modules = []
        allowed_modules = {
            "__init__.py",
            "commands.py",
            "dtos.py",
            "queries.py",
            "results.py",
        }
        specialized_private_modules_by_package = {
            Path("app/services/construction_flows"): {
                "__init__.py",
                "claims.py",
                "contracts.py",
                "coordination_support.py",
                "coordinator.py",
                "exact_subject_codec.py",
                "exact_subject_evidence.py",
                "exact_subject_operation.py",
                "exact_subjects.py",
                "json_custody.py",
                "operator_bindings.py",
                "operator_evidence.py",
                "operator_invocations.py",
                "runtime_fence.py",
            },
        }
        specialized_public_modules_by_package = {
            Path("app/services/agent_tools"): {
                "__init__.py",
                "bound_invocations.py",
                "function_tool_admission.py",
                "function_tool_agent_preparation.py",
                "function_tool_custody.py",
                "function_tool_execution_facts.py",
                "function_tool_leaf_authority.py",
                "function_tool_local_execution.py",
                "function_tool_model_execution.py",
                "function_tool_model_moves.py",
                "function_tool_model_preparation.py",
                "function_tool_oauth_context.py",
                "function_tool_operation_approval.py",
                "function_tool_operations.py",
                "function_tool_options.py",
                "function_tool_preparation.py",
                "function_tool_profile_preparation.py",
                "function_tool_profile_snapshot.py",
                "function_tool_protocol.py",
                "function_tool_remembered_consent.py",
                "function_tool_selection.py",
                "function_tool_worker_context.py",
                "profile_preparation_changes.py",
                "profile_preparation_index.py",
                "provider_options.py",
                "remembered_consent_management.py",
            },
            Path("app/services/plugin_registry"): {
                "__init__.py",
                "client.py",
                "contracts.py",
                "parsing.py",
                "urls.py",
            },
            Path("app/services/authorizations"): {
                "__init__.py",
                "browser_custody.py",
                "callback_attempt.py",
                "ceremony_effect_admission.py",
                "client_registrations.py",
                "client_setup.py",
                "client_setup_effect.py",
                "commands.py",
                "credential_custody.py",
                "disconnect_attempt.py",
                "discovery_attempt.py",
                "discovery_review.py",
                "discovery_sources.py",
                "metadata_effect_admission.py",
                "oauth_metadata_custody.py",
                "plugin_registrations.py",
                "private_custody.py",
                "protected_resource_context.py",
                "reconciliation.py",
                "refresh_attempt.py",
                "refresh_coordinator.py",
                "registration_selections.py",
                "resource_authorization.py",
                "source_admission.py",
                "source_observation.py",
                "token_attempt.py",
                "token_custody.py",
                "web_setup.py",
            },
            Path("app/services/feedback"): {"__init__.py", "commands.py"},
            Path("app/services/relevance"): {
                "__init__.py",
                "_route_primitives.py",
                "authority_local_readiness.py",
                "authorization_ceremony.py",
                "catalog.py",
                "coordinator.py",
                "domain_records.py",
                "federation.py",
                "focus_preparation.py",
                "host_local_execution.py",
                "host_projection_authorization.py",
                "host_projection_contracts.py",
                "host_projection_custody.py",
                "host_projection_maintenance.py",
                "host_projection_materialization.py",
                "host_projection_planner_protocol.py",
                "host_projection_planning.py",
                "host_projection_runtime.py",
                "host_projection_worker_protocol.py",
                "invocations.py",
                "maintenance_authorization_ceremony.py",
                "maintenance_worker.py",
                "materialization.py",
                "preparation.py",
                "production.py",
                "provider_context.py",
                "provider_database.py",
                "provider_publication.py",
                "query_sources.py",
                "canonical_sources.py",
                "routes.py",
                "source_coordinates.py",
            },
            Path("app/services/plugin_views"): {
                "__init__.py",
                "assets.py",
                "catalog.py",
            },
        }
        allowed_modules_by_package = {
            Path("app/services/operational_failures"): {
                "fallback.py",
                "recovery.py",
                "relevance.py",
                "uncertainty.py",
            },
            Path("app/services/artifacts"): {
                "http_commands.py",
                "local_files.py",
                "publication.py",
            },
            Path("app/services/agent_run_composition_presets"): {
                "availability.py",
            },
            Path("app/services/sequential_agent_run_composition_presets"): {
                "availability.py",
                "function_tool_authority.py",
                "function_tool_choices.py",
                "function_tool_dependencies.py",
                "function_tool_grant_reviews.py",
                "function_tools.py",
                "legacy_computer_selection.py",
                "managed_standard_identity.py",
            },
            Path("app/services/model_embedding_target_presets"): {
                "availability.py",
            },
            Path("app/services/onboarding"): {
                "agent_tool_selection.py",
                "provider_catalog.py",
                "runtime_reconciliation.py",
                "standard_memory_settings.py",
                "standard_sequential_preset_identity.py",
            },
            Path("app/services/plugin_registry_sources"): {
                "recommendations.py",
            },
            Path("app/services/local_access/http_command_authority"): {
                "service.py",
            },
            Path("app/services/models/inference"): {
                "authority_commands.py",
                "binding_inspection.py",
                "bindings.py",
                "bound_invocations.py",
                "contracts.py",
                "delegation_runtime.py",
                "invocation_event_queries.py",
                "invocation_events.py",
            },
            Path("app/services/models/embedding"): {
                "authority_commands.py",
                "binding_evidence.py",
                "bindings.py",
                "bound_invocations.py",
                "invocation_events.py",
                "provider_artifact_compatibility.py",
            },
            Path("app/services/models/provider_options"): {
                "foreground.py",
            },
            Path("app/services/spatial_semantic_neighborhoods"): {
                "dtos_v2.py",
                "foreground.py",
                "pagination.py",
                "queries_v2.py",
            },
            Path("app/services/permissions"): {
                "audit_queries.py",
                "decision_queries.py",
                "promptability_queries.py",
                "recovery_commands.py",
            },
            Path("app/services/plugin_runtime"): {
                "agent_tool_facets.py",
                "authorization_metadata.py",
                "authorization_profiles.py",
                "authorization_resources.py",
                "computer_challenge_preparation_handoff.py",
                "computer_facets.py",
                "computer_mount_state.py",
                "computer_mounts.py",
                "computer_stop_evidence.py",
                "contribution_materialization.py",
                "contribution_publication.py",
                "domain_record_facets.py",
                "facet_normalization.py",
                "health.py",
                "lifecycle.py",
                "model_embedding_artifact_facets.py",
                "mount.py",
                "mounted_currentness.py",
                "onboarding_expansion.py",
                "provider_registration_views.py",
                "publication_metadata.py",
                "registration.py",
                "relevance_authority_local_readiness_facets.py",
                "relevance_projection_planner_facets.py",
                "relevance_projection_worker_facets.py",
                "relevance_provider_facets.py",
                "requirement_normalization.py",
                "runtime_loading.py",
                "scopes.py",
            },
            Path("app/services/domain_records"): {
                "authority.py",
                "authority_ceremony.py",
                "catalog.py",
                "external_authority.py",
                "semantic_authorities.py",
                "semantic_snapshots.py",
            },
            Path("app/services/secrets"): {
                "mcp_bearer_response.py",
            },
            Path("app/services/spatial_semantic_record_neighborhoods"): {
                "dtos_v2.py",
                "queries_v2.py",
            },
        }
        for service_package in sorted(
            path
            for path in service_root.iterdir()
            if path.is_dir()
            and path.name != "__pycache__"
            and (any(path.glob("*.py")) or any(path.glob("*/__init__.py")))
        ):
            module_names = {path.name for path in service_package.glob("*.py")}
            is_hub = any(service_package.glob("*/__init__.py"))
            relative_package = service_package.relative_to(PACKAGE_ROOT)
            specialized_private_modules = specialized_private_modules_by_package.get(
                relative_package
            )
            if specialized_private_modules is not None:
                for module_name in sorted(specialized_private_modules - module_names):
                    missing_modules.append(f"{relative_package}/{module_name}")
                for module_name in sorted(module_names - specialized_private_modules):
                    unexpected_modules.append(f"{relative_package}/{module_name}")
                self.assertIn(
                    "__all__: tuple[str, ...] = ()",
                    (service_package / "__init__.py").read_text(encoding="utf-8"),
                )
                continue
            specialized_public_modules = specialized_public_modules_by_package.get(relative_package)
            if specialized_public_modules is not None:
                for module_name in sorted(specialized_public_modules - module_names):
                    missing_modules.append(f"{relative_package}/{module_name}")
                for module_name in sorted(module_names - specialized_public_modules):
                    unexpected_modules.append(f"{relative_package}/{module_name}")
                continue
            extras = allowed_modules_by_package.get(relative_package, set())
            required_modules = {"__init__.py"} if is_hub else {"__init__.py", "dtos.py"}
            package_allowed_modules = {"__init__.py"} if is_hub else allowed_modules | extras
            for module_name in sorted(required_modules - module_names):
                missing_modules.append(f"{relative_package}/{module_name}")
            if not is_hub and not {"queries.py", "commands.py"} & module_names:
                missing_modules.append(f"{relative_package}/queries.py or commands.py")
            for module_name in sorted(module_names - package_allowed_modules):
                unexpected_modules.append(f"{relative_package}/{module_name}")

        grouped_service_modules = {
            "computer_executions/approvals": {
                "packets.py",
                "presenter.py",
                "rendering.py",
                "resource_preparations.py",
            },
            "computer_executions/custody": {
                "gates.py",
                "live_challenge_owners.py",
                "primitives.py",
            },
            "computer_executions/direct": {
                "commands.py",
                "dtos.py",
                "lifecycle.py",
                "queries.py",
                "results.py",
            },
            "computer_executions/persistence": {
                "challenge_access.py",
                "dtos.py",
                "operations.py",
                "proofs.py",
            },
            "connections/catalog": {
                "authority.py",
                "bindings.py",
                "client_options.py",
                "context.py",
                "credentials.py",
                "discovery.py",
                "recipient_review.py",
                "runtime_observation.py",
                "sources.py",
            },
            "connections/execution": {
                "credentials.py",
                "tools.py",
            },
            "connections/lifecycle": {
                "commands.py",
                "contract_resolution.py",
                "default_credentials.py",
                "dtos.py",
                "onboarding.py",
                "queries.py",
                "secret_cleanup.py",
            },
            "connections/network": {
                "policy.py",
                "public_addresses.py",
            },
            "conversations/contracts": {
                "dtos.py",
                "identities.py",
            },
            "conversations/messages": {
                "capability_result_messages.py",
                "commands.py",
                "main_conversation.py",
                "message_graph.py",
                "queries.py",
            },
            "conversations/provenance": {
                "capability_result_provenance_queries.py",
                "model_capability_causality.py",
                "model_provenance_queries.py",
                "relation_shapes.py",
                "turn_step_chain.py",
            },
            "conversations/turns": {
                "context_model_turns.py",
                "context_preview.py",
                "model_turns.py",
            },
        }
        for service in ("computer_executions", "connections", "conversations"):
            root = service_root / service
            expected = {f"{service}/__init__.py"} | {
                f"{leaf}/{module}"
                for leaf, modules in grouped_service_modules.items()
                if leaf.startswith(f"{service}/")
                for module in modules | {"__init__.py"}
            }
            self.assertEqual(
                {path.relative_to(service_root).as_posix() for path in root.rglob("*.py")},
                expected,
            )

        session_root = service_root / "agent_sessions"
        session_leaves = {
            "contracts": {"dtos.py", "errors.py"},
            "lifecycle": {
                "commands.py",
                "command_support.py",
                "completion.py",
                "completion_graph.py",
                "session_mutations.py",
                "submission.py",
                "sequential_completion.py",
                "turn_state.py",
            },
            "context": {
                "history.py",
                "turn_context.py",
                "operation_workspace.py",
                "function_tool_context.py",
                "artifact_graph.py",
                "model_lineage.py",
                "preset_selection.py",
            },
            "runtime": {
                "function_tool_execution.py",
                "function_tool_preparation.py",
                "function_tool_run_binding.py",
                "function_tool_web.py",
                "sequential_runtime.py",
            },
            "projections": {
                "activity.py",
                "corpus_revision.py",
                "provider_failures.py",
                "queries.py",
            },
        }
        self.assertEqual(
            {
                path.name
                for path in session_root.iterdir()
                if path.is_dir() and path.name != "__pycache__"
            },
            set(session_leaves),
        )
        for leaf, module_names in session_leaves.items():
            self.assertEqual(
                {path.name for path in (session_root / leaf).glob("*.py")},
                {"__init__.py"} | module_names,
            )

        memory_root = service_root / "memory"
        expected_memory_subagendas = {
            "management",
            "operation_authority",
            "operation_contracts",
            "operation_coordination",
            "operation_databases",
            "operation_invocations",
            "provider_databases",
            "revectorizations",
        }
        actual_memory_subagendas = {
            path.name
            for path in memory_root.iterdir()
            if path.is_dir() and path.name != "__pycache__"
        }
        self.assertEqual(actual_memory_subagendas, expected_memory_subagendas)
        self.assertEqual(
            {
                path.name
                for path in (memory_root / "operation_coordination").iterdir()
                if path.is_dir() and path.name != "__pycache__"
            },
            {"active_generation", "plans", "profiles"},
        )
        expected_memory_modules = {
            Path("operation_contracts"): {
                "__init__.py",
                "active_generation_pin_values.py",
                "bindings.py",
                "dtos.py",
                "execution_profiles.py",
                "observations.py",
            },
            Path("operation_authority"): {
                "__init__.py",
                "authority_checks.py",
                "authority_commands.py",
                "caller_evidence.py",
                "caller_execution_identity.py",
                "caller_operations.py",
                "caller_owners.py",
                "caller_runtime_bridge.py",
                "caller_seals.py",
                "invocation_events.py",
                "prepared_pair_snapshot.py",
                "queries.py",
            },
            Path("operation_coordination"): {"__init__.py"},
            Path("operation_coordination/active_generation"): {
                "__init__.py",
                "admission.py",
                "binding_resolution.py",
                "custody_types.py",
                "lane_claims.py",
                "lane_database.py",
                "lane_state.py",
                "participant_materialization.py",
                "plan_admission.py",
                "profile_binding.py",
                "profile_database_admission.py",
                "profile_database_cleanup.py",
                "profile_participant_admission.py",
                "profile_selected_cleanup.py",
                "profile_validation.py",
            },
            Path("operation_coordination/plans"): {
                "__init__.py",
                "currentness.py",
                "models.py",
                "preparation.py",
                "retention_dependencies.py",
                "runtime_evidence.py",
            },
            Path("operation_coordination/profiles"): {
                "__init__.py",
                "coordination.py",
                "failures.py",
                "routes.py",
                "pair_currentness.py",
            },
            Path("operation_databases"): {
                "__init__.py",
                "database_facets.py",
                "profile_database_facets.py",
            },
            Path("operation_invocations"): {
                "__init__.py",
                "coordinator.py",
                "fanout_execution.py",
                "fanout_types.py",
                "fanout_validation.py",
                "observe_context.py",
                "observe_context_values.py",
                "observe_execution.py",
                "observe_outcomes.py",
                "recall_context.py",
                "recall_execution.py",
                "recall_outcomes.py",
            },
            Path("provider_databases"): {
                "__init__.py",
                "binding_evidence.py",
                "commands.py",
                "dtos.py",
                "generation_fences.py",
                "pin_reads.py",
                "queries.py",
            },
            Path("revectorizations"): {"__init__.py"},
            Path("revectorizations/execution"): {
                "__init__.py",
                "acquisition.py",
                "driver.py",
                "reacquisition.py",
                "runner.py",
                "terminal_reconciliation.py",
                "wake_worker.py",
            },
            Path("revectorizations/operator"): {
                "__init__.py",
                "cancel.py",
                "cancel_dtos.py",
                "dtos.py",
                "foreground.py",
                "queries.py",
                "start.py",
                "target_admission.py",
            },
            Path("revectorizations/provider"): {
                "__init__.py",
                "checkpoints.py",
                "context.py",
                "contracts.py",
            },
        }
        for relative_package, expected_modules in expected_memory_modules.items():
            with self.subTest(memory_package=relative_package.as_posix()):
                self.assertEqual(
                    {path.name for path in (memory_root / relative_package).glob("*.py")},
                    expected_modules,
                )

        self.assertEqual(
            {
                path.relative_to(memory_root).as_posix()
                for path in (memory_root / "revectorizations").rglob("*.py")
            },
            {
                (package / module).as_posix()
                for package, modules in expected_memory_modules.items()
                if package.parts[0] == "revectorizations"
                for module in modules
            },
        )

        active_generation_root = memory_root / "operation_coordination" / "active_generation"
        active_generation_fragment_classes = {
            "lane_claims.py": "_MemoryProfileLaneClaimsMixin",
            "lane_database.py": "_MemoryProfileLaneDatabaseMixin",
            "lane_state.py": "_MemoryProfileLaneStateMixin",
            "profile_binding.py": "_MemoryProfileBindingMixin",
            "profile_database_admission.py": "_MemoryProfileDatabaseAdmissionMixin",
            "profile_database_cleanup.py": "_MemoryProfileDatabaseCleanupMixin",
            "profile_validation.py": "_MemoryProfileValidationMixin",
        }
        for module_name, expected_class_name in active_generation_fragment_classes.items():
            tree = ast.parse((active_generation_root / module_name).read_text(encoding="utf-8"))
            with self.subTest(active_generation_fragment=module_name):
                self.assertEqual(
                    tuple(node.name for node in tree.body if isinstance(node, ast.ClassDef)),
                    (expected_class_name,),
                )
        for module_name, expected_function_name in (
            (
                "profile_database_admission.py",
                "_require_memory_profile_database_lane_eligible",
            ),
            (
                "lane_state.py",
                "_require_memory_profile_database_cleanup_lane_identity",
            ),
        ):
            tree = ast.parse((active_generation_root / module_name).read_text(encoding="utf-8"))
            with self.subTest(active_generation_function=module_name):
                self.assertIn(
                    expected_function_name,
                    tuple(
                        node.name
                        for node in tree.body
                        if isinstance(node, (ast.AsyncFunctionDef, ast.FunctionDef))
                    ),
                )
        custody_tree = ast.parse(
            (active_generation_root / "custody_types.py").read_text(encoding="utf-8")
        )
        custody_bases = {
            node.name: tuple(base.id for base in node.bases if isinstance(base, ast.Name))
            for node in custody_tree.body
            if isinstance(node, ast.ClassDef)
        }
        self.assertEqual(
            custody_bases["_MemoryProfileLaneExecutionCustody"],
            (
                "_MemoryProfileLaneClaimsMixin",
                "_MemoryProfileLaneDatabaseMixin",
                "_MemoryProfileLaneStateMixin",
            ),
        )
        self.assertEqual(
            custody_bases["_VolatileMemoryProfilePlanCoordinationCapsule"],
            (
                "_MemoryProfileBindingMixin",
                "_MemoryProfileDatabaseAdmissionMixin",
                "_MemoryProfileDatabaseCleanupMixin",
                "_MemoryProfileValidationMixin",
            ),
        )

        self.assertEqual(root_modules, [])
        self.assertEqual(missing_modules, [])
        self.assertEqual(unexpected_modules, [])

    def test_http_command_authority_service_owns_verifier_implementation(self) -> None:
        service_package = PACKAGE_ROOT / "app/services/local_access/http_command_authority"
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
            PACKAGE_ROOT / "data_layer" / "sqlite" / "migrations" / "0004_command_idempotency.sql",
            PACKAGE_ROOT / "data_layer" / "sqlite" / "command_idempotency" / "store.py",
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
            *(PACKAGE_ROOT / "app" / "services").glob("*/dtos.py"),
            PACKAGE_ROOT / "app/services/agent_sessions/contracts/dtos.py",
            PACKAGE_ROOT / "app/services/computer_executions/direct/dtos.py",
            PACKAGE_ROOT / "app/services/connections/lifecycle/dtos.py",
            PACKAGE_ROOT / "app/services/conversations/contracts/dtos.py",
        }
        for path in sorted(dto_paths):
            for imported_name in imported_module_names(path):
                # Transport-neutral DTOs may name kernel domain contracts.
                if imports_forbidden_prefix(imported_name, ("branespace.kernel.domain",)):
                    continue
                if path == PACKAGE_ROOT / "app/services/plugin_runtime/dtos.py" and (
                    imports_forbidden_prefix(
                        imported_name, ("branespace.kernel.services.capabilities.registry",)
                    )
                ):
                    continue
                if imports_forbidden_prefix(imported_name, forbidden_prefixes):
                    offenders.append(f"{path.relative_to(PACKAGE_ROOT)} imports {imported_name}")

        self.assertEqual(offenders, [])

    def test_agent_session_history_has_explicit_reads_and_no_transaction_owner(self) -> None:
        path = PACKAGE_ROOT / "app/services/agent_sessions/context/history.py"
        tree = ast.parse(path.read_text(encoding="utf-8"))
        functions = {node.name: node for node in tree.body if isinstance(node, ast.FunctionDef)}
        materializer = functions["_materialize_bounded_conversation_history"]
        self.assertEqual(materializer.args.args, [])
        self.assertEqual(
            [argument.arg for argument in materializer.args.kwonlyargs],
            ["branes", "relations", "objects", "conversation_id", "candidates"],
        )
        forbidden_imports = (
            "branespace.app.services.agent_sessions.lifecycle",
            "branespace.app.services.agent_sessions.runtime",
            "branespace.data_layer.sqlite.database",
            "branespace.data_layer.sqlite.events",
            "branespace.data_layer.sqlite.transactions",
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
