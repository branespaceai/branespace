from __future__ import annotations

import ast
import unittest

from tests.support.architecture.http_policy import (
    PERMISSION_DECISION_ROUTE,
    mutation_route_registration_count,
    permission_audit_mutation_route_registration_count,
    permission_audit_route_method_count,
    route_method_count,
)
from tests.support.architecture.http_routes import (
    MUTATING_HTTP_METHODS,
)
from tests.support.architecture.import_references import (
    import_references_with_package_context,
    imports_forbidden_prefix,
)
from tests.support.architecture.paths import (
    HTTP_FEATURES_ROOT,
    HTTP_SURFACE_ROOT,
    PACKAGE_ROOT,
    http_route_source_paths,
)
from tests.support.architecture.python_ast import (
    find_function_definition,
)
from tests.support.architecture.source_references import (
    text_symbol_references,
)


class ArchitectureBoundaryTests(unittest.TestCase):
    def test_permission_grant_audit_query_is_read_only_and_transport_neutral(
        self,
    ) -> None:
        audit_path = PACKAGE_ROOT / "app/services/governance/permissions/audit_queries.py"
        forbidden_import_roots = (
            "branespace.app.server",
            "branespace.app.cli",
            "branespace.surfaces",
            "branespace.app.services.governance.permissions.commands",
            "branespace.app.services.extensions.runtime",
            "branespace.app.services.governance.capabilities.invocations",
            "branespace.data_layer.sqlite.governance.permissions",
            "branespace.data_layer.sqlite.extensions.plugins",
            "branespace.data_layer.sqlite.governance.command_idempotency",
            "plugins",
        )
        forbidden_symbols = (
            "grant_permission",
            "revoke_permission",
            "SQLitePermissionGrantStore",
            "SQLitePluginLifecycleStore",
            "load_plugin_runtime_providers",
            "invoke_capability_provider",
            "reserve_command_idempotency",
            "append_event",
        )
        offenders = []

        for reference in import_references_with_package_context(audit_path, PACKAGE_ROOT):
            if imports_forbidden_prefix(reference.module_name, forbidden_import_roots):
                offenders.append(
                    f"{audit_path.relative_to(PACKAGE_ROOT)} imports "
                    f"{reference.module_name} on line {reference.lineno}"
                )
        offenders.extend(text_symbol_references(audit_path, forbidden_symbols))

        self.assertEqual(offenders, [])

    def test_permission_grant_audit_http_route_is_read_only(
        self,
    ) -> None:
        http_routes_root = HTTP_SURFACE_ROOT
        permission_route_path = http_routes_root / "features/governance/permissions/routes.py"
        route_sources = {
            str(path.relative_to(http_routes_root)): path.read_text(encoding="utf-8")
            for path in http_route_source_paths()
        }
        permission_route_source = route_sources["features/governance/permissions/routes.py"]
        audit_route_files = tuple(
            relative_path
            for relative_path, source in route_sources.items()
            if "/permission-grants/audit" in source
        )
        forbidden_audit_methods = MUTATING_HTTP_METHODS
        forbidden_permission_route_symbols = (
            "grant_permission(",
            "revoke_permission(",
            "append_event",
            "CommandIdempotencyScope",
            "idempotency_key",
            "PermissionGrantService",
            "SQLitePermissionGrantStore",
            "load_and_mount_plugin_runtime",
            "load_plugin_runtime",
            "load_plugin_runtime_providers",
            "capability_invocation_envelopes",
            "CapabilityInvocationRequestEnvelope",
            "CapabilityInvocationResponseEnvelope",
            "invoke_capability_provider",
            "invoke_capability_provider_with_trace",
            "prepare_capability_invocation_envelope",
            "request_envelope",
            "response_envelope",
            "record_plugin_runtime_observation",
            "runtime_inspection",
            "reserve_command_idempotency",
            "complete_command_idempotency",
            "fail_command_idempotency",
            "Idempotency-Key",
            "plugin_source_roots",
            "plugin_source_root",
            "source_roots",
            "source_root",
        )

        self.assertEqual(audit_route_files, ("features/governance/permissions/routes.py",))
        self.assertEqual(permission_audit_route_method_count(permission_route_source, "get"), 1)
        for method in forbidden_audit_methods:
            self.assertEqual(
                permission_audit_route_method_count(permission_route_source, method),
                0,
            )
        self.assertEqual(
            permission_audit_mutation_route_registration_count(permission_route_source),
            0,
        )

        self.assertEqual(
            text_symbol_references(
                permission_route_path,
                forbidden_permission_route_symbols,
            ),
            (),
        )

    def test_permission_decision_http_route_is_read_only(
        self,
    ) -> None:
        http_routes_root = HTTP_SURFACE_ROOT
        permission_route_path = http_routes_root / "features/governance/permissions/routes.py"
        route_sources = {
            str(path.relative_to(http_routes_root)): path.read_text(encoding="utf-8")
            for path in http_route_source_paths()
        }
        permission_route_source = route_sources["features/governance/permissions/routes.py"]
        decision_route_files = tuple(
            relative_path
            for relative_path, source in route_sources.items()
            if "/permission-decisions/inspect" in source
        )
        forbidden_permission_route_symbols = (
            "grant_permission(",
            "revoke_permission(",
            "append_event",
            "CommandIdempotencyScope",
            "idempotency_key",
            "PermissionGrantService",
            "SQLitePermissionGrantStore",
            "SQLiteCommandIdempotencyRegistry",
            "load_and_mount_plugin_runtime",
            "load_plugin_runtime",
            "load_plugin_runtime_providers",
            "capability_invocation_envelopes",
            "CapabilityInvocationRequestEnvelope",
            "CapabilityInvocationResponseEnvelope",
            "invoke_capability_provider",
            "invoke_capability_provider_with_trace",
            "prepare_capability_invocation_envelope",
            "request_envelope",
            "response_envelope",
            "record_plugin_runtime_observation",
            "runtime_inspection",
            "reserve_command_idempotency",
            "complete_command_idempotency",
            "fail_command_idempotency",
            "Idempotency-Key",
            "plugin_source_roots",
            "plugin_source_root",
            "source_roots",
            "source_root",
            "provider_id",
        )

        self.assertEqual(decision_route_files, ("features/governance/permissions/routes.py",))
        self.assertEqual(
            route_method_count(
                permission_route_source,
                route_path=PERMISSION_DECISION_ROUTE,
                method="get",
            ),
            1,
        )
        for method in MUTATING_HTTP_METHODS:
            self.assertEqual(
                route_method_count(
                    permission_route_source,
                    route_path=PERMISSION_DECISION_ROUTE,
                    method=method,
                ),
                0,
            )
        self.assertEqual(
            mutation_route_registration_count(
                permission_route_source,
                route_path=PERMISSION_DECISION_ROUTE,
            ),
            0,
        )
        self.assertEqual(
            text_symbol_references(
                permission_route_path,
                forbidden_permission_route_symbols,
            ),
            (),
        )

    def test_permission_decision_queries_filter_active_permission_grants(
        self,
    ) -> None:
        query_paths = (
            PACKAGE_ROOT / "app/services/governance/capabilities/admissions/queries.py",
            PACKAGE_ROOT / "app/services/governance/permissions/decision_queries.py",
        )

        for query_path in query_paths:
            with self.subTest(path=query_path.relative_to(PACKAGE_ROOT)):
                source = query_path.read_text(encoding="utf-8")
                self.assertIn("PermissionGrantStatus.ACTIVE", source)
                self.assertIn("status=PermissionGrantStatus.ACTIVE", source)

    def test_permission_promptability_query_is_read_only_and_transport_neutral(
        self,
    ) -> None:
        query_path = PACKAGE_ROOT / "app/services/governance/permissions/promptability_queries.py"
        forbidden_import_roots = (
            "branespace.app.server",
            "branespace.app.cli",
            "branespace.surfaces",
            "branespace.app.services.governance.permissions.commands",
            "branespace.app.services.governance.capabilities.invocations",
            "branespace.app.services.governance.local_access.http_capability_invocations",
            "branespace.app.services.governance.local_access.command_idempotency",
            "branespace.app.services.governance.capabilities.invocation_envelopes",
            "branespace.app.services.governance.capabilities.invocation_traces",
            "branespace.kernel.services.permissions.grants",
            "branespace.data_layer.sqlite.governance.command_idempotency",
            "branespace.data_layer.sqlite.substrate.events",
            "branespace.data_layer.sqlite.extensions.plugins",
            "plugins",
        )
        forbidden_symbols = (
            "grant_permission",
            "revoke_permission",
            "invoke_capability_from_local_http",
            "invoke_capability_provider",
            "invoke_capability_provider_with_trace",
            "reserve_command_idempotency",
            "complete_command_idempotency",
            "fail_command_idempotency",
            "prepare_capability_invocation_envelope",
            "CapabilityInvocationRequestEnvelope",
            "CapabilityInvocationResponseEnvelope",
            "append_event",
            "SQLiteEventStore",
            "SQLiteCommandIdempotencyRegistry",
            "SQLitePluginLifecycleStore",
            "load_and_mount_plugin_runtime",
            "deliver_lifecycle_ready",
        )
        offenders = []

        for reference in import_references_with_package_context(query_path, PACKAGE_ROOT):
            if imports_forbidden_prefix(reference.module_name, forbidden_import_roots):
                offenders.append(
                    f"{query_path.relative_to(PACKAGE_ROOT)} imports "
                    f"{reference.module_name} on line {reference.lineno}"
                )
        offenders.extend(text_symbol_references(query_path, forbidden_symbols))

        self.assertEqual(offenders, [])

    def test_local_http_preflight_route_verifies_authority_before_query_values(
        self,
    ) -> None:
        route_path = HTTP_FEATURES_ROOT / "governance/capabilities/routes.py"
        source = route_path.read_text(encoding="utf-8")
        tree = ast.parse(source)
        local_preflight_function_sources = tuple(
            function_source
            for function_name in (
                "get_local_http_capability_invocation_preflight",
                "require_query_string",
                "optional_query_string",
            )
            if (function := find_function_definition(tree, function_name)) is not None
            if (function_source := ast.get_source_segment(source, function)) is not None
        )
        self.assertEqual(len(local_preflight_function_sources), 3)
        local_preflight_source = "\n".join(local_preflight_function_sources)
        verify_index = local_preflight_source.index("verifier.verify")
        query_index = local_preflight_source.index("require_query_string")

        self.assertLess(verify_index, query_index)
        self.assertNotIn("Query(", local_preflight_source)
        self.assertNotIn("Idempotency-Key", local_preflight_source)
        self.assertNotIn("await request.json", local_preflight_source)
