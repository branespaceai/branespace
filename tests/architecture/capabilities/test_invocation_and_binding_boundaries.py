from __future__ import annotations

import ast
import unittest
from pathlib import Path

from tests.support.architecture.boundary_references import (
    invocation_storage_and_mutation_import_offenders,
    trace_storage_and_mutation_import_offenders,
)
from tests.support.architecture.http_routes import (
    registered_http_mutating_route_path_methods,
    registered_http_route_path_methods,
)
from tests.support.architecture.import_references import (
    import_references,
    imports_forbidden_prefix,
)
from tests.support.architecture.paths import (
    HTTP_FEATURES_ROOT,
    HTTP_SURFACE_ROOT,
    PACKAGE_ROOT,
    PROJECT_ROOT,
    display_path,
    http_route_source_paths,
    python_source_files,
)
from tests.support.architecture.source_references import (
    exact_symbol_references,
    function_text_symbol_references,
    runtime_context_assembly_role_claim_offenders,
    text_symbol_references,
)
from tests.support.architecture.web_shell import (
    shell_web_source_map,
)


class ProviderModelScopedAuthorityArchitectureTests(unittest.TestCase):
    def test_http_capability_and_view_services_require_composed_storage_ports(self) -> None:
        services = {
            "app/services/governance/local_access/http_capability_invocations/commands.py": {
                "invoke_capability_from_local_http",
                "prepare_local_http_capability_provider_invocation",
            },
            "app/services/extensions/views/catalog.py": {
                "list_activated_plugin_view_types",
                "resolve_activated_plugin_view_type",
                "read_activated_plugin_view_asset",
            },
            "app/services/extensions/views/operations.py": {"__init__"},
        }
        for relative, functions in services.items():
            path = PACKAGE_ROOT / relative
            with self.subTest(path=relative):
                self.assertFalse(
                    any(
                        imports_forbidden_prefix(
                            reference.module_name,
                            ("branespace.data_layer", "branespace.app.runtime.storage"),
                        )
                        for reference in import_references(path)
                    )
                )
                tree = ast.parse(path.read_text())
                selected = [
                    node
                    for node in ast.walk(tree)
                    if isinstance(node, ast.FunctionDef) and node.name in functions
                ]
                self.assertEqual({node.name for node in selected}, functions)
                for node in selected:
                    arguments = {
                        arg.arg: default
                        for arg, default in zip(
                            node.args.kwonlyargs, node.args.kw_defaults, strict=True
                        )
                    }
                    self.assertIn("storage_provider", arguments)
                    self.assertIsNone(arguments["storage_provider"], node.name)

    def test_adr_079_active_provider_descriptor_stays_minimal(self) -> None:
        source = (PACKAGE_ROOT / "kernel" / "services" / "capabilities" / "registry.py").read_text(
            encoding="utf-8"
        )
        tree = ast.parse(source)
        descriptor = next(
            (
                node
                for node in ast.walk(tree)
                if isinstance(node, ast.ClassDef)
                and node.name == "ActiveCapabilityProviderDescriptor"
            ),
            None,
        )
        self.assertIsNotNone(descriptor)
        assert descriptor is not None
        annotated = tuple(
            statement.target.id
            for statement in descriptor.body
            if isinstance(statement, ast.AnnAssign)
            if isinstance(statement.target, ast.Name)
        )

        self.assertEqual(
            annotated,
            ("provider_id", "provider_plugin_id", "capability_name", "risk_class"),
        )

    def test_adr_079_admits_only_the_exact_direct_agent_model_authority_routes(
        self,
    ) -> None:
        route_path_terms = (
            "scoped-permission",
            "scoped-permissions",
            "model-authority",
            "model-authorities",
        )
        route_paths = http_route_source_paths()
        server_paths = tuple(sorted((PACKAGE_ROOT / "app" / "server").rglob("*.py")))
        observed = set()

        for path in (*route_paths, *server_paths):
            for route_path, method in sorted(registered_http_mutating_route_path_methods(path)):
                if any(route_path_term in route_path for route_path_term in route_path_terms):
                    observed.add((display_path(path), route_path, method))

        self.assertEqual(
            observed,
            {
                (
                    "surfaces/http/features/agents/agent_runs/model_profiles/model_only_routes.py",
                    "/api/v1/agent-runs/model-authority",
                    "delete",
                ),
                (
                    "surfaces/http/features/agents/agent_runs/model_profiles/model_only_routes.py",
                    "/api/v1/agent-runs/model-authority",
                    "put",
                ),
            },
        )

    def test_adr_079_untyped_capability_invocation_helpers_are_confined(self) -> None:
        helper_names = (
            "_invoke_untyped_prepared_capability_provider",
            "_prepare_untyped_capability_provider_invocation",
        )
        allowed_paths = {
            PACKAGE_ROOT / "app/services/governance/capabilities/invocations/queries.py",
            PACKAGE_ROOT / "app" / "services" / "models" / "inference" / "commands.py",
            # ADR-153 v2/v3 declared view operations retain their exact contract fences.
            PACKAGE_ROOT / "app/services/extensions/views/operations.py",
            # ADR-116's strict child uses the already-prepared leaf handler exactly once.
            PACKAGE_ROOT / "app/services/agents/runs/core/model_child.py",
        }
        offenders = []

        for path in sorted(PACKAGE_ROOT.rglob("*.py")):
            if path in allowed_paths:
                continue
            source = path.read_text(encoding="utf-8")
            if any(helper_name in source for helper_name in helper_names):
                offenders.append(display_path(path))

        self.assertEqual(offenders, [])


class CapabilityBindingArchitectureTests(unittest.TestCase):
    def test_capability_binding_inspection_has_no_http_or_web_shell_surface(
        self,
    ) -> None:
        route_terms = (
            "capability-binding",
            "capability_bind",
            "capability/binding",
            "capability-bindings",
        )
        source_terms = (
            "CapabilityBindingInspection",
            "capability_bindings",
            "capability-bindings",
            "requirements-json",
        )
        offenders = []

        for path in sorted(HTTP_SURFACE_ROOT.rglob("*.py")):
            if "__pycache__" in path.parts:
                continue
            for route_path, method in sorted(registered_http_route_path_methods(path)):
                if any(term in route_path for term in route_terms):
                    offenders.append(
                        f"{path.relative_to(PROJECT_ROOT)} registers {method} {route_path}"
                    )
            source = path.read_text(encoding="utf-8", errors="ignore")
            for term in source_terms:
                if term in source:
                    offenders.append(f"{path.relative_to(PROJECT_ROOT)} contains {term}")

        for path in sorted((PACKAGE_ROOT / "app" / "server").rglob("*.py")):
            source = path.read_text(encoding="utf-8", errors="ignore")
            for term in source_terms:
                if term in source:
                    offenders.append(f"{path.relative_to(PROJECT_ROOT)} contains {term}")

        for relative_path, source in shell_web_source_map(include_tests=False).items():
            if "generated" in Path(relative_path).parts:
                continue
            for term in (*route_terms, *source_terms):
                if term in source:
                    offenders.append(
                        f"{Path('shell') / 'web' / 'src' / relative_path} contains {term}"
                    )

        self.assertEqual(offenders, [])

    def test_capability_binding_inspection_adds_no_profile_or_plan_persistence(
        self,
    ) -> None:
        forbidden_terms = (
            "capability_binding",
            "capability-bindings",
            "binding_plan",
            "context_profile",
            "context_binding",
            "ContextAssemblyProfile",
            "ContextBindingPlan",
        )
        offenders = []

        for root in (
            PACKAGE_ROOT / "data_layer",
            PACKAGE_ROOT / "kernel" / "ports",
        ):
            if not root.exists():
                continue
            for path in sorted(root.rglob("*")):
                if not path.is_file() or "__pycache__" in path.parts:
                    continue
                if path.suffix not in {".py", ".sql"}:
                    continue
                source = path.read_text(encoding="utf-8", errors="ignore")
                for term in forbidden_terms:
                    if term in source:
                        offenders.append(f"{path.relative_to(PROJECT_ROOT)} contains {term}")

        self.assertEqual(offenders, [])

    def test_context_binding_profile_runtime_terms_stay_out_of_python_runtime(
        self,
    ) -> None:
        forbidden_terms = (
            "ContextAssemblyProfile",
            "ContextBindingPlan",
            "ContextPacket",
            "ContextTrace",
            "context_profile",
            "context_binding_plan",
        )
        offenders = []

        for path in python_source_files():
            source = path.read_text(encoding="utf-8", errors="ignore")
            for term in forbidden_terms:
                if term in source:
                    offenders.append(f"{path.relative_to(PROJECT_ROOT)} contains {term}")

        self.assertEqual(offenders, [])

    def test_context_assembly_role_capabilities_have_no_runtime_provider_claims(
        self,
    ) -> None:
        offenders = runtime_context_assembly_role_claim_offenders(PROJECT_ROOT / "plugins")

        self.assertEqual(offenders, ())

    def test_capability_binding_inspection_service_remains_read_only(
        self,
    ) -> None:
        service_root = PACKAGE_ROOT / "app/services/governance/capabilities/bindings"
        forbidden_terms = (
            "append(",
            ".append(",
            "initialize_database",
            "initialize_database_with_result",
            "SQLiteEventStore",
            "SQLitePluginLifecycleStore",
            "install_plugin",
            "enable_plugin",
            "activate_plugin",
            "invoke_capability_provider",
            "invoke_local_model_inference",
            "run_conversation_model_turn",
        )
        offenders = []

        for path in sorted(service_root.glob("*.py")):
            source = path.read_text(encoding="utf-8", errors="ignore")
            for term in forbidden_terms:
                if term in source:
                    offenders.append(f"{path.relative_to(PROJECT_ROOT)} contains {term}")

        self.assertEqual(offenders, [])


class ArchitectureBoundaryTests(unittest.TestCase):
    def test_capability_route_inspection_does_not_import_mutation_or_permission_paths(
        self,
    ) -> None:
        capability_route_paths = tuple(
            sorted((PACKAGE_ROOT / "app/services/governance/capabilities/routes").rglob("*.py"))
        ) + (
            PACKAGE_ROOT / "kernel" / "domain" / "capabilities" / "capability_routing.py",
            PACKAGE_ROOT / "kernel" / "services" / "capabilities" / "routing.py",
            PACKAGE_ROOT / "kernel" / "services" / "capabilities" / "__init__.py",
        )
        forbidden_import_roots = (
            "branespace.app.services.governance.permissions",
            "branespace.kernel.services.permissions",
            "branespace.kernel.domain.governance.commands",
            "branespace.data_layer.sqlite.substrate.events",
            "branespace.data_layer.sqlite.governance.permissions",
            "branespace.data_layer.sqlite.extensions.plugins",
            "branespace.surfaces.http",
            "plugins",
        )
        forbidden_symbols = (
            "PermissionBroker",
            "PermissionGrant",
            "read_permission_grants",
            "grant_permission",
            "LOCAL_CLI_COMMAND_ORIGIN",
            "CommandAdmission",
            "CommandPolicy",
            "CommandRequest",
            "CommandDecision",
            "CommandDescriptor",
            "append_event",
            "SQLiteEventStore",
            "SQLitePermissionGrantStore",
        )
        offenders = []

        for path in capability_route_paths:
            for reference in import_references(path):
                if imports_forbidden_prefix(reference.module_name, forbidden_import_roots):
                    offenders.append(
                        f"{path.relative_to(PACKAGE_ROOT)} imports "
                        f"{reference.module_name} on line {reference.lineno}"
                    )
            offenders.extend(text_symbol_references(path, forbidden_symbols))

        self.assertEqual(offenders, [])

    def test_capability_admission_inspection_does_not_import_invocation_or_mutation_paths(
        self,
    ) -> None:
        admission_paths = tuple(
            sorted((PACKAGE_ROOT / "app/services/governance/capabilities/admissions").rglob("*.py"))
        ) + (PACKAGE_ROOT / "kernel" / "services" / "permissions" / "broker.py",)
        forbidden_import_roots = (
            "branespace.kernel.domain.governance.commands",
            "branespace.app.services.extensions.management.lifecycle.commands",
            "branespace.app.services.governance.permissions.commands",
            "branespace.data_layer.sqlite.substrate.events",
            "branespace.data_layer.sqlite.extensions.plugins",
            "branespace.surfaces.http",
            "plugins",
        )
        forbidden_symbols = (
            "LOCAL_CLI_COMMAND_ORIGIN",
            "CommandAdmission",
            "CommandPolicy",
            "CommandRequest",
            "CommandDecision",
            "CommandDescriptor",
            "append_event",
            "SQLiteEventStore",
            "SQLitePluginLifecycleStore",
            "activate_plugin",
            "enable_plugin",
            "install_plugin",
            "disable_plugin",
            "grant_permission",
            "invoke_provider",
            "ProviderInvocation",
            "ProviderHandler",
        )
        offenders = []

        for path in admission_paths:
            for reference in import_references(path):
                if imports_forbidden_prefix(reference.module_name, forbidden_import_roots):
                    offenders.append(
                        f"{path.relative_to(PACKAGE_ROOT)} imports "
                        f"{reference.module_name} on line {reference.lineno}"
                    )
            offenders.extend(text_symbol_references(path, forbidden_symbols))

        self.assertEqual(offenders, [])

    def test_capability_invocation_preflight_does_not_import_provider_invocation_or_mutation_paths(
        self,
    ) -> None:
        preflight_paths = tuple(
            sorted(
                (PACKAGE_ROOT / "app/services/governance/capabilities/invocation_preflights").rglob(
                    "*.py"
                )
            )
        )
        forbidden_import_roots = (
            "branespace.app.server",
            "branespace.app.services.governance.capabilities.invocations",
            "branespace.app.services.governance.capabilities.invocation_envelopes",
            "branespace.app.services.governance.capabilities.invocation_traces.commands",
            "branespace.app.services.governance.permissions.commands",
            "branespace.app.services.extensions.management.lifecycle.commands",
            "branespace.data_layer.sqlite.substrate.events",
            "branespace.data_layer.sqlite.governance.permissions",
            "branespace.data_layer.sqlite.extensions.plugins",
            "branespace.surfaces.http",
            "plugins",
        )
        forbidden_symbols = (
            "SQLiteEventStore",
            "SQLitePermissionGrantStore",
            "SQLitePluginLifecycleStore",
            "activate_plugin",
            "append_event",
            "create_job",
            "create_move",
            "create_run",
            "disable_plugin",
            "enable_plugin",
            "grant_permission",
            "invoke_capability_provider",
            "invoke_capability_provider_with_trace",
            "install_plugin",
            "invoke_provider",
            "prepare_capability_invocation_envelope",
            "record_capability_invocation_trace",
            "record_plugin_runtime_observation",
            "CapabilityInvocationRequestEnvelope",
            "CapabilityInvocationResponseEnvelope",
            "CallableProvider",
            "ProviderHandler",
            "ProviderHandlerReference",
            "ProviderInvocation",
            "provider_handlers",
        )
        offenders = []

        self.assertTrue(preflight_paths)

        for path in preflight_paths:
            for reference in import_references(path):
                if imports_forbidden_prefix(reference.module_name, forbidden_import_roots):
                    offenders.append(
                        f"{path.relative_to(PACKAGE_ROOT)} imports "
                        f"{reference.module_name} on line {reference.lineno}"
                    )
            offenders.extend(text_symbol_references(path, forbidden_symbols))

        self.assertEqual(offenders, [])

    def test_capability_invocation_envelopes_do_not_import_invocation_or_mutation_paths(
        self,
    ) -> None:
        envelope_paths = tuple(
            sorted(
                (PACKAGE_ROOT / "app/services/governance/capabilities/invocation_envelopes").rglob(
                    "*.py"
                )
            )
        ) + (PACKAGE_ROOT / "kernel" / "domain" / "capabilities" / "capability_invocations.py",)
        forbidden_import_roots = (
            "branespace.app.server",
            "branespace.app.services.governance.permissions.commands",
            "branespace.app.services.extensions.management.lifecycle.commands",
            "branespace.app.services.extensions.runtime",
            "branespace.data_layer",
            "branespace.surfaces.http",
            "plugins",
        )
        forbidden_symbols = (
            "SQLiteEventStore",
            "SQLitePermissionGrantStore",
            "SQLitePluginLifecycleStore",
            "activate_plugin",
            "append_event",
            "create_job",
            "disable_plugin",
            "enable_plugin",
            "grant_permission",
            "install_plugin",
            "invoke_provider",
            "CallableProvider",
            "ProviderHandler",
            "ProviderHandlerReference",
            "ProviderInvocation",
            "provider_handlers",
        )
        offenders = []

        handoff_owner = "branespace.app.services.extensions.runtime.loading.lifetime"
        preparation_path = (
            PACKAGE_ROOT / "app/services/governance/capabilities/invocation_envelopes/queries.py"
        )
        for path in envelope_paths:
            # Preparing an envelope takes custody of a preflight's owned runtime on success.
            # Only the exception cleanup import is permitted from the runtime-loading package.
            handoff_lines = {
                node.lineno
                for node in ast.walk(ast.parse(path.read_text(encoding="utf-8")))
                if path == preparation_path
                and isinstance(node, ast.ImportFrom)
                and node.module == handoff_owner
                and [(name.name, name.asname) for name in node.names]
                == [("runtime_result_handoff", None)]
            }
            for reference in import_references(path):
                if reference.lineno in handoff_lines and reference.module_name in {
                    handoff_owner,
                    handoff_owner + ".runtime_result_handoff",
                }:
                    continue
                if imports_forbidden_prefix(reference.module_name, forbidden_import_roots):
                    offenders.append(
                        f"{path.relative_to(PACKAGE_ROOT)} imports "
                        f"{reference.module_name} on line {reference.lineno}"
                    )
            offenders.extend(text_symbol_references(path, forbidden_symbols))

        self.assertEqual(offenders, [])

    def test_capability_invocations_do_not_import_http_sql_or_mutation_paths(
        self,
    ) -> None:
        invocation_root = PACKAGE_ROOT / "app/services/governance/capabilities/invocations"
        invocation_paths = tuple(sorted(invocation_root.rglob("*.py")))
        self.assertEqual(
            invocation_storage_and_mutation_import_offenders(
                invocation_paths, invocation_root=invocation_root
            ),
            [],
        )

    def test_capability_invocation_traces_confine_storage_and_mutation_imports(
        self,
    ) -> None:
        trace_root = PACKAGE_ROOT / "app/services/governance/capabilities/invocation_traces"
        trace_paths = tuple(sorted(trace_root.rglob("*.py")))

        self.assertEqual(
            trace_storage_and_mutation_import_offenders(trace_paths, trace_root=trace_root),
            [],
        )

    def test_capability_invocation_http_routes_do_not_import_mutation_paths(
        self,
    ) -> None:
        route_paths = (HTTP_FEATURES_ROOT / "governance/capabilities/routes.py",)
        forbidden_import_roots = (
            "branespace.kernel.ports.substrate.events",
            "branespace.kernel.ports.governance.permissions",
            "branespace.kernel.services.substrate.events",
            "branespace.kernel.services.permissions.grants",
            "branespace.kernel.services.extensions.runtime",
            "branespace.app.services.governance.capabilities.invocations",
            "branespace.app.services.governance.capabilities.invocation_envelopes",
            "branespace.app.services.governance.capabilities.invocation_traces.commands",
        )
        forbidden_symbols = (
            "append_event",
            "create_job",
            "create_run",
            "create_move",
            "grant_permission",
            "invoke_capability_provider",
            "invoke_capability_provider_with_trace",
            "prepare_capability_invocation_envelope",
            "record_plugin_runtime_observation",
            "reserve_command_idempotency",
            "complete_command_idempotency",
            "fail_command_idempotency",
            "Idempotency-Key",
        )
        offenders = []

        for route_path in route_paths:
            for reference in import_references(route_path):
                if imports_forbidden_prefix(reference.module_name, forbidden_import_roots):
                    offenders.append(
                        f"{route_path.relative_to(PACKAGE_ROOT)} imports "
                        f"{reference.module_name} on line {reference.lineno}"
                    )
            for function_name in (
                "get_capability_invocation_traces",
                "get_capability_invocation_preflight",
                "get_local_http_capability_invocation_preflight",
                "optional_query_string",
                "require_optional_unpadded_query_string",
                "require_query_string",
                "require_unpadded_query_string",
            ):
                offenders.extend(
                    function_text_symbol_references(
                        route_path,
                        function_name=function_name,
                        forbidden_symbols=forbidden_symbols,
                    )
                )

        self.assertEqual(offenders, [])

    def test_capability_invocation_public_outputs_do_not_expose_handler_callables(
        self,
    ) -> None:
        public_output_paths = (
            PACKAGE_ROOT / "app/services/governance/capabilities/invocations/dtos.py",
            PACKAGE_ROOT / "app/services/governance/capabilities/invocation_traces/dtos.py",
            PACKAGE_ROOT / "app" / "cli" / "commands" / "agentic" / "capabilities.py",
            PACKAGE_ROOT / "app" / "cli" / "presenters" / "rendering_invocations.py",
        )
        trace_public_output_paths = (
            PACKAGE_ROOT / "app/services/governance/capabilities/invocation_traces/dtos.py",
            HTTP_FEATURES_ROOT / "governance/capabilities/schemas.py",
            HTTP_FEATURES_ROOT / "governance/capabilities/routes.py",
        )
        forbidden_symbols = (
            "ProviderHandlerReference",
            "ProviderHandler",
            "handler_ref",
            "__module__",
            "__qualname__",
            "__name__",
            "traceback",
            "format_exc",
        )
        forbidden_public_output_substring_tokens = {
            "handler_name",
            "handler_ref",
            "module_name",
            "payload_json",
            "provider_handler_ids",
            "response_data_json",
            "source_path",
            "traceback",
        }
        forbidden_public_output_exact_tokens = {"handler"}
        offenders = []

        for path in public_output_paths:
            offenders.extend(text_symbol_references(path, forbidden_symbols))
        for path in trace_public_output_paths:
            offenders.extend(text_symbol_references(path, forbidden_public_output_substring_tokens))
            offenders.extend(exact_symbol_references(path, forbidden_public_output_exact_tokens))
        offenders.extend(
            function_text_symbol_references(
                PACKAGE_ROOT / "app" / "cli" / "presenters" / "rendering_invocations.py",
                function_name="print_capability_invocation_trace_list_result",
                forbidden_symbols=forbidden_public_output_substring_tokens
                | forbidden_public_output_exact_tokens,
            )
        )

        self.assertEqual(offenders, [])

    def test_capability_invocation_http_route_remains_thin(self) -> None:
        route_path = HTTP_FEATURES_ROOT / "governance/capabilities/routes.py"
        forbidden_prefixes = (
            "branespace.app",
            "branespace.data_layer",
            "branespace.kernel.services.commands",
            "branespace.app.services.extensions.runtime",
        )
        offenders = []
        for reference in import_references(route_path):
            if imports_forbidden_prefix(reference.module_name, forbidden_prefixes):
                offenders.append(
                    f"{route_path.relative_to(PACKAGE_ROOT)} imports "
                    f"{reference.module_name} on line {reference.lineno}"
                )

        self.assertEqual(offenders, [])
