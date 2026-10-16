from __future__ import annotations

import ast
import unittest
from pathlib import Path

from tests.support.architecture.paths import PACKAGE_ROOT, app_service_package_paths


class ArchitectureBoundaryTests(unittest.TestCase):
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
            Path("app/services/extensions/registry_acquisition"): {
                "__init__.py",
                "commands.py",
                "sources.py",
            },
            # The v1 snapshot owner admits a captured storage profile before native inspection.
            Path("app/services/backups"): {
                "__init__.py",
                "admission.py",
                "commands.py",
                "dtos.py",
                "queries.py",
                "results.py",
            },
            # Existing storage, identity and scheduling composition owners.
            Path("app/services/agents/scheduling"): {
                "__init__.py",
                "admission.py",
                "planner.py",
                "service.py",
                "storage.py",
            },
            Path("app/services/governance/identity"): {
                "__init__.py",
                "context_join.py",
                "contexts.py",
                "enrolled_nodes.py",
                "human_sessions.py",
                "local.py",
                "local_nodes.py",
                "managed.py",
                "session_arms.py",
                "settlement.py",
                "storage.py",
            },
            Path("app/services/governance/managed_access"): {
                "__init__.py",
                "access_token.py",
                "admission.py",
                "config.py",
                "identity.py",
                "node_credentials.py",
                "node_enrollment.py",
                "oidc.py",
            },
            # Small typed settings owners retain their cohesive service modules;
            # these exact inventories still reject unrelated package growth.
            Path("app/services/agents/construction"): {
                "__init__.py",
                "response_selection.py",
            },
            # ADR-171 has a small selection owner and an independent Profile
            # configuration owner; neither is an Agent execution implementation.
            Path("app/services/agents/routing"): {
                "__init__.py",
                "catalog_readiness.py",
                "inspection.py",
                "invocation.py",
                "setup.py",
                "storage.py",
                "submission_context.py",
                "target_authority.py",
            },
            Path("app/services/agents/routing_profiles"): {
                "__init__.py",
                "authority.py",
                "candidates.py",
                "commands.py",
                "errors.py",
                "reviews.py",
                "service.py",
            },
            Path("app/services/agents/debugging"): {
                "attribution.py",
                "capture.py",
                "history.py",
                "history_facts.py",
                "projection.py",
                "values.py",
            },
            Path("app/services/governance/computer_delegation_policy"): {
                "__init__.py",
                "service.py",
            },
            Path("app/services/governance/agent_run_policy"): {
                "__init__.py",
                "service.py",
            },
            # Local setup composes route ceremonies, detached reviews and replay fences.
            Path("app/services/governance/channel_setup"): {
                "__init__.py",
                "service.py",
                "profile.py",
                "reviews.py",
                "journal.py",
            },
            Path("app/services/governance/notifications"): {
                "storage.py",
                "__init__.py",
                "publication.py",
                "completions.py",
            },
            Path("app/services/extensions/registry"): {
                "__init__.py",
                "client.py",
                "contracts.py",
                "parsing.py",
                "urls.py",
            },
            Path("app/services/feedback"): {"__init__.py", "commands.py"},
            Path("app/services/extensions/views"): {
                "tool_results.py",
                "__init__.py",
                "assets.py",
                "catalog.py",
                "operations.py",
            },
        }
        allowed_modules_by_package = {
            # Phone presentation owns control receipts and route-affine live custody.
            Path("app/services/governance/remote_channels"): {
                "presenter.py",
                "run.py",
                "tool_presenter.py",
                "computer_presenter.py",
                "setup.py",
                "control.py",
                "readiness.py",
                "operational.py",
                "worker.py",
                "supervisor.py",
            },
            Path("app/services/extensions/management/lifecycle"): {"admission.py"},
            Path("app/services/operational_failures"): {
                "storage.py",
                "fallback.py",
                "recovery.py",
                "query.py",
                "relevance.py",
                "uncertainty.py",
            },
            Path("app/services/artifacts"): {
                "private.py",
                "graph.py",
                "receipts.py",
                "http_commands.py",
                "local_files.py",
                "publication.py",
            },
            Path("app/services/agents/composition_presets"): {
                "storage.py",
                "availability.py",
            },
            Path("app/services/agents/sequential_presets"): {
                "storage.py",
                "command_values.py",
                "availability.py",
                "function_tool_authority.py",
                "function_tool_choices.py",
                "function_tool_dependencies.py",
                "function_tool_grant_reviews.py",
                "function_tools.py",
                "legacy_computer_selection.py",
                "managed_standard_identity.py",
            },
            Path("app/services/models/embedding_presets"): {
                "storage.py",
                "availability.py",
            },
            Path("app/services/onboarding"): {
                "command_values.py",
                "storage.py",
                "command_errors.py",
                "managed_profiles.py",
                "agent_tool_selection.py",
                "provider_catalog.py",
                "plugin_readiness.py",
                "runtime_reconciliation.py",
                "standard_memory_settings.py",
                "standard_sequential_preset_identity.py",
            },
            Path("app/services/extensions/registry_sources"): {
                "recommendations.py",
                "storage.py",
            },
            Path("app/services/governance/local_access/http_command_authority"): {
                "service.py",
            },
            Path("app/services/models/inference"): {
                "_invocation_event_inspection.py",
                "_local_invocation_values.py",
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
            Path("app/services/relevance/spatial_neighborhoods"): {
                "candidates.py",
                "materialization.py",
                "page_projection_v2.py",
                "provider_v2.py",
                "provider_invocation.py",
                "dtos_v2.py",
                "foreground.py",
                "pagination.py",
                "queries_v2.py",
            },
            Path("app/services/governance/permissions"): {
                "storage.py",
                "audit_queries.py",
                "decision_queries.py",
                "promptability_queries.py",
                "recovery_commands.py",
            },
            Path("app/services/extensions/domain_records"): {
                "authority.py",
                "authority_ceremony.py",
                "catalog.py",
                "command_results.py",
                "external_authority.py",
                "external_authority_admission.py",
                "external_authority_responses.py",
                "external_authority_values.py",
                "semantic_authorities.py",
                "semantic_snapshots.py",
                "tool_service.py",
            },
            Path("app/services/governance/secrets"): {
                "composition.py",
                "mcp_bearer_response.py",
            },
            Path("app/services/relevance/record_neighborhoods"): {
                "page_projection_v2.py",
                "provider_v2.py",
                "query_inputs.py",
                "dtos_v2.py",
                "queries_v2.py",
            },
        }
        for service_package in app_service_package_paths():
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
            "relevance/spatial_neighborhoods": {
                "candidates.py",
                "materialization.py",
                "page_projection_v2.py",
                "provider_v2.py",
                "provider_invocation.py",
                "dtos.py",
                "dtos_v2.py",
                "foreground.py",
                "pagination.py",
                "queries.py",
                "queries_v2.py",
            },
            "relevance/record_neighborhoods": {
                "page_projection_v2.py",
                "provider_v2.py",
                "query_inputs.py",
                "dtos.py",
                "dtos_v2.py",
                "queries.py",
                "queries_v2.py",
            },
            "extensions/runtime/computer": {
                "computer_catalog_metadata.py",
                "computer_challenge_preparation_handoff.py",
                "computer_mount_state.py",
                "computer_mounts.py",
                "computer_preparation_values.py",
                "computer_resource_identity.py",
                "computer_stop_evidence.py",
            },
            "extensions/runtime/facets": {
                "computer_registration.py",
                "agent_tool_facets.py",
                "authorization_metadata.py",
                "authorization_profiles.py",
                "authorization_resources.py",
                "computer_facets.py",
                "domain_record_facets.py",
                "model_embedding_artifact_facets.py",
                "relevance_authority_local_readiness_facets.py",
                "relevance_projection_planner_facets.py",
                "relevance_projection_worker_facets.py",
                "relevance_provider_facets.py",
                "requirement_normalization.py",
            },
            "extensions/runtime/loading": {
                "storage.py",
                "commands.py",
                "contribution_materialization.py",
                "contribution_publication.py",
                "dtos.py",
                "facet_normalization.py",
                "health.py",
                "provider_registration_views.py",
                "queries.py",
                "registration.py",
                "runtime_loading.py",
            },
            "extensions/runtime/mounted": {
                "lifecycle.py",
                "mount.py",
                "mounted_currentness.py",
                "onboarding_expansion.py",
                "publication_metadata.py",
                "scopes.py",
            },
            "agents/runs/function_tools/construction": {
                "execution.py",
                "preparation.py",
            },
            "agents/runs/function_tools/execution": {
                "persistence.py",
                "selected_currentness.py",
                "artifact_composition.py",
                "callbacks.py",
                "cli_presenter.py",
                "coordinator.py",
                "currentness.py",
                "delegation_custody.py",
                "host_session.py",
                "lifecycle.py",
                "native_roles.py",
                "rejections.py",
                "terminal_facts.py",
                "typed_tools.py",
            },
            "agents/runs/function_tools/inspection": {
                "selected.py",
                "selected_facts.py",
                "receipts.py",
                "runs.py",
                "turn_facts.py",
                "turn_receipts.py",
            },
            "agents/runs/function_tools/preparation": {
                "authority.py",
                "delegation.py",
                "initial.py",
                "launch_custody.py",
                "owner.py",
            },
            "agents/tools/authority": {
                "admission.py",
                "consent_management.py",
                "execution_facts.py",
                "leaf.py",
                "operation_approval.py",
                "operation_decisions.py",
                "operation_observation.py",
                "operation_review.py",
                "remembered_consent.py",
            },
            "agents/tools/artifact_approvals": {
                "owner.py",
                "presenter.py",
            },
            "agents/tools/execution": {
                "context.py",
                "artifact_custody.py",
                "custody.py",
                "local.py",
                "model.py",
                "model_moves.py",
                "oauth_context.py",
                "operations.py",
                "protocol.py",
                "worker_context.py",
            },
            "agents/tools/native": {
                "bound_invocations.py",
                "check_scope.py",
                "compatibility_checks.py",
                "discovery.py",
                "provider_options.py",
            },
            "agents/tools/preparation": {
                "storage.py",
                "services.py",
                "agent.py",
                "changes.py",
                "index.py",
                "model.py",
                "options.py",
                "profile.py",
                "selection.py",
                "snapshot.py",
                "tools.py",
            },
            "governance/authorizations/ceremony": {
                "writer.py",
                "browser_admission.py",
                "callback.py",
                "discovery.py",
                "exchange.py",
                "metadata_admission.py",
                "review.py",
                "sources.py",
                "web.py",
            },
            "governance/authorizations/custody": {
                "browser.py",
                "credentials.py",
                "metadata.py",
                "pending.py",
                "resource.py",
                "token.py",
            },
            "governance/authorizations/lifecycle": {
                "composition.py",
                "refresh_diagnostics.py",
                "commands.py",
                "disconnect.py",
                "readiness.py",
                "reconciliation.py",
                "refresh.py",
                "refresh_waiters.py",
            },
            "governance/authorizations/registration": {
                "clients.py",
                "effect.py",
                "observation.py",
                "plugins.py",
                "selections.py",
                "setup.py",
                "sources.py",
            },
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
            "governance/connections/catalog": {
                "saved_observations.py",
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
            "governance/connections/execution": {
                "credentials.py",
                "tools.py",
            },
            "governance/connections/lifecycle": {
                "composition.py",
                "storage.py",
                "commands.py",
                "contract_resolution.py",
                "default_credentials.py",
                "dtos.py",
                "onboarding.py",
                "queries.py",
                "secret_cleanup.py",
            },
            "governance/connections/network": {
                "policy.py",
                "public_addresses.py",
            },
            "agents/conversations/contracts": {
                "dtos.py",
                "identities.py",
            },
            "agents/conversations/messages": {
                "capability_result_messages.py",
                "commands.py",
                "main_conversation.py",
                "message_graph.py",
                "queries.py",
                "storage.py",
            },
            "agents/conversations/provenance": {
                "capability_result_provenance_queries.py",
                "model_capability_causality.py",
                "model_provenance_queries.py",
                "relation_shapes.py",
                "turn_step_chain.py",
            },
            "agents/conversations/turns": {
                "context_model_turns.py",
                "context_preview.py",
                "model_turns.py",
                "storage.py",
            },
            "relevance/maintenance": {
                "diagnostics.py",
                "abandonment.py",
                "operator.py",
                "authorization.py",
                "authorization_ceremony.py",
                "contracts.py",
                "custody.py",
                "materialization.py",
                "planner_protocol.py",
                "planning.py",
                "runtime.py",
                "service.py",
                "worker.py",
                "worker_protocol.py",
            },
            "relevance/query": {
                "admission.py",
                "diagnostics.py",
                "preparation_values.py",
                "authorization.py",
                "coordinator.py",
                "federation.py",
                "focus.py",
                "invocations.py",
                "local_execution.py",
                "preparation.py",
                "response_validation.py",
                "settlement.py",
                "settlement_recovery.py",
                "startup_recovery.py",
            },
            "relevance/runtime": {
                "planner_facts.py",
                "embedding_authority.py",
                "embedding_plans.py",
                "authority_local_readiness.py",
                "context.py",
                "database.py",
                "production.py",
                "projection_compatibility.py",
                "publication.py",
                "query_binding.py",
                "query_invocation.py",
                "query_recovery.py",
            },
            "relevance/sources": {
                "connection_authority.py",
                "storage.py",
                "message_images.py",
                "_route_primitives.py",
                "canonical.py",
                "catalog.py",
                "compatibility.py",
                "coordinates.py",
                "domain_records.py",
                "materialization.py",
                "query_access.py",
                "routes.py",
            },
            "agents/tools/unified_execution": {"catalogue.py", "custody.py", "diagnostics.py"},
            "relevance/persistence": {
                "authorization.py",
                "operations.py",
                "projections.py",
                "query_reads.py",
            },
        }
        for service in (
            "agents/runs/function_tools",
            "agents/tools",
            "governance/authorizations",
            "computer_executions",
            "governance/connections",
            "agents/conversations",
            "extensions/runtime",
            "relevance",
        ):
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

        session_root = service_root / "agents/sessions"
        session_leaves = {
            "construction": {"__init__.py", "execution.py", "preparation.py", "review.py"},
            "contracts": {"__init__.py", "dtos.py", "errors.py"},
            "lifecycle": {
                "__init__.py",
                "personal_storage.py",
                "private_deletions.py",
                "private_mutations.py",
                "private_receipts.py",
                "private_storage.py",
                "storage.py",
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
                "__init__.py",
                "artifact_authority.py",
                "history.py",
                "turn_context.py",
                "operation_workspace.py",
                "function_tool_context.py",
                "artifact_graph.py",
                "preset_selection.py",
            },
            "runtime": {
                "__init__.py",
                "function_tool_closed_presentation.py",
                "function_tool_execution.py",
                "function_tool_preparation.py",
                "function_tool_run_binding.py",
                "function_tool_web.py",
                "sequential_runtime.py",
            },
            "projections": {
                "__init__.py",
                "private_history.py",
                "turn_view.py",
                "acquired_artifacts.py",
                "activity.py",
                "corpus_revision.py",
                "provider_failures.py",
                "queries.py",
            },
            "personal": {
                "__init__.py",
                "acceptance.py",
                "artifacts.py",
                "completion.py",
                "function_tools.py",
                "history.py",
                "lineage.py",
                "operations.py",
                "projections.py",
                "sequential_completion.py",
                "storage.py",
                "submission.py",
                "turn_state.py",
            },
            "inputs": {"admission.py", "managed.py", "service.py"},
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
                module_names,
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
                "metadata.py",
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
                "handler_results.py",
                "reacquisition.py",
                "runner.py",
                "terminal_reconciliation.py",
                "wake_worker.py",
            },
            Path("revectorizations/operator"): {
                "__init__.py",
                "_start_values.py",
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
