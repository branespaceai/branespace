from __future__ import annotations

import ast
import re
import unittest

from tests.support.architecture.http_policy import (
    nonliteral_registered_route_path_lines,
    registered_route_paths_containing,
)
from tests.support.architecture.http_routes import (
    route_call_path,
)
from tests.support.architecture.paths import (
    HTTP_APPLICATION_ROOT,
    HTTP_SURFACE_ROOT,
    PACKAGE_ROOT,
    PROJECT_ROOT,
    http_route_source_paths,
)
from tests.support.architecture.python_ast import (
    find_function_definition,
)
from tests.support.architecture.source_references import (
    exact_symbol_references,
    text_symbol_references,
)


class ArchitectureBoundaryTests(unittest.TestCase):
    def test_http_routes_do_not_expose_permission_grant_lifecycle_mutation(
        self,
    ) -> None:
        route_paths = http_route_source_paths()
        forbidden_symbols = (
            "grant_permission",
            "revoke_permission",
            "permission-grants grant",
            "permission-grants revoke",
            "kernel.permission_grants.grant",
            "kernel.permission_grants.revoke",
            "kernel.permission.granted",
            "kernel.permission.revoked",
        )
        offenders = []

        for route_path in route_paths:
            offenders.extend(text_symbol_references(route_path, forbidden_symbols))

        self.assertEqual(offenders, [])

    def test_adr_010_governs_permission_promptability_and_trusted_recovery(
        self,
    ) -> None:
        adr_path = (
            PROJECT_ROOT
            / "docs"
            / "adr"
            / "decisions/governance/ADR-010-durable-permission-grant-registry.md"
        )
        source = adr_path.read_text(encoding="utf-8")
        normalized_source = re.sub(r"\s+", " ", source)
        required_contract_terms = (
            "`not_promptable`",
            "Promptability is a conservative read-only classification",
            "never grants authority",
            "Selected provider identity is explanatory context",
            "Recovery first recomputes current promptability",
            "successful recovery delegates to the existing grant lifecycle",
            "generic grant and revoke commands remain CLI-only",
            "Recovery does not approve, retry, or replay the denied request",
            "invocation trace",
            "idempotency reservation",
            "provider call",
            "prompt event",
        )

        self.assertIn("## Status\n\nAccepted", source)
        for term in required_contract_terms:
            with self.subTest(term=term):
                self.assertIn(term, normalized_source)

    def test_adr_034_governs_invocation_trace_eligibility(self) -> None:
        adr_path = (
            PROJECT_ROOT
            / "docs"
            / "adr"
            / "decisions/governance/ADR-034-first-local-capability-provider-invocation.md"
        )
        source = adr_path.read_text(encoding="utf-8")
        normalized_source = re.sub(r"\s+", " ", source)

        self.assertIn("## Status\n\nAccepted", source)
        self.assertIn("`command_denied`", normalized_source)
        self.assertIn("`payload_invalid`", normalized_source)
        self.assertIn("are not trace-eligible", normalized_source)
        self.assertIn("initialized writable event ledger already exists", normalized_source)
        self.assertIn("Trace recording is reported separately", normalized_source)
        self.assertIn("never reinvokes the provider", normalized_source)

    def test_adr_040_governs_fixed_http_permission_recovery(
        self,
    ) -> None:
        adr_path = (
            PROJECT_ROOT
            / "docs"
            / "adr"
            / "decisions/surfaces/ADR-040-local-http-command-authority-and-bounded-idempotency-registry.md"
        )
        source = adr_path.read_text(encoding="utf-8")
        normalized_source = re.sub(r"\s+", " ", source)
        required_contract_terms = (
            "kernel.permission_recovery.recover_system_gate",
            "ai.branespace.system.permission_gate_probe_caller",
            "system.permission_gate_probe.observe",
            "no caller-selected provider",
            "local.http invocation preflight",
            "immediately recomputed promptability result",
            "existing durable permission-grant lifecycle",
            "generic HTTP grant command",
            "denied-request replay",
            "capability trace",
            "creates no command-idempotency row",
            "accepts no idempotency key",
            "trusted CLI operations under ADR-010",
        )

        self.assertIn("## Status\n\nAccepted", source)
        for term in required_contract_terms:
            with self.subTest(term=term):
                self.assertIn(term, normalized_source)

    def test_http_routes_do_not_expose_permission_prompt_or_recovery_surface(
        self,
    ) -> None:
        http_python_paths = tuple(sorted(HTTP_SURFACE_ROOT.rglob("*.py")))
        route_paths = http_route_source_paths()
        forbidden_symbols = (
            "/permission-prompts",
            "recover-system-gate",
            "recover_system_permission_gate_prompt",
            "PermissionRecoveryCommandResult",
            "kernel.permission_prompt",
            "kernel.permission.prompt",
            "kernel.permission.recovery",
            "append_recovery",
            "recovery_event",
            "permission.recovery",
        )
        forbidden_exact_symbols = (
            "permission_prompt",
            "permission_prompts",
            "permissionPrompt",
            "permissionPrompts",
            "PermissionPrompt",
            "PermissionPrompts",
            "PermissionRecovery",
            "promptPermission",
            "recoverPermission",
            "approvePermission",
            "append_prompt",
        )
        forbidden_http_exact_symbols = ("permission_recovery",)
        offenders = []

        for route_path in route_paths:
            route_source = route_path.read_text(encoding="utf-8")
            for registered_route_path in registered_route_paths_containing(
                route_source,
                "permission-recovery",
            ):
                if registered_route_path != "/permission-recovery/system-gate":
                    offenders.append(
                        f"{route_path.relative_to(PACKAGE_ROOT)} registers {registered_route_path}"
                    )
            for registered_route_path in registered_route_paths_containing(
                route_source,
                "permission-prompts",
            ):
                offenders.append(
                    f"{route_path.relative_to(PACKAGE_ROOT)} registers {registered_route_path}"
                )
            for lineno in nonliteral_registered_route_path_lines(route_source):
                offenders.append(
                    f"{route_path.relative_to(PACKAGE_ROOT)} registers "
                    f"non-literal route path on line {lineno}"
                )
            for node in ast.walk(ast.parse(route_source)):
                if not isinstance(node, ast.Call):
                    continue
                route_path_value = route_call_path(node)
                if route_path_value is None:
                    continue
                if route_path_value == "/permission-prompt" or route_path_value.startswith(
                    "/permission-prompt/"
                ):
                    offenders.append(
                        f"{route_path.relative_to(PACKAGE_ROOT)} registers {route_path_value}"
                    )
            offenders.extend(text_symbol_references(route_path, forbidden_symbols))
            offenders.extend(exact_symbol_references(route_path, forbidden_exact_symbols))

        for path in http_python_paths:
            offenders.extend(text_symbol_references(path, forbidden_symbols))
            offenders.extend(exact_symbol_references(path, forbidden_http_exact_symbols))

        self.assertEqual(offenders, [])
        for path in http_python_paths:
            source = path.read_text(encoding="utf-8")
            self.assertNotIn("/permission-prompts", source)
            self.assertNotIn("recover-system-gate", source)
            self.assertNotIn("recover_system_permission_gate_prompt", source)
            self.assertNotIn("recoverPermission", source)
            self.assertNotIn("append_recovery", source)
            self.assertNotIn("recovery_event", source)
            self.assertNotIn("permission.recovery", source)

    def test_server_composition_permission_recovery_boundary_is_narrow(
        self,
    ) -> None:
        server_python_paths = tuple(sorted((PACKAGE_ROOT / "app" / "server").rglob("*.py")))
        forbidden_recovery_symbols = (
            "/permission-recovery",
            "/permission-prompts",
            "recover-system-gate",
            "PermissionRecoveryCommandError",
            "branespace.app.services.governance.permissions.recovery_commands",
            "recovery_commands",
            "permission.recovery",
            "append_recovery",
            "recovery_event",
            "prompt_id",
            "Idempotency-Key",
            "reserve_command_idempotency",
            "CapabilityInvocationRequestEnvelope",
            "CapabilityInvocationResponseEnvelope",
            "invoke_capability_provider",
            "denied_request_replay",
            "denied_request_retry",
            "replay_denied_request",
            "retry_denied_request",
        )
        offenders = []
        recovery_adapter = (
            PACKAGE_ROOT / "app/server/features/governance/permissions/composition.py"
        )
        app_composition = PACKAGE_ROOT / "app/server/application/main.py"
        for path in server_python_paths:
            offenders.extend(text_symbol_references(path, forbidden_recovery_symbols))
            if path == recovery_adapter:
                # Other host workflows have their own request IDs; fixed recovery has none.
                offenders.extend(text_symbol_references(path, ("request_id",)))
            else:
                offenders.extend(
                    text_symbol_references(path, ("recover_system_permission_gate_prompt",))
                )
            if path not in (recovery_adapter, app_composition):
                offenders.extend(
                    text_symbol_references(
                        path, ("AppPermissionRecoveryCommand", "permission_recovery_command")
                    )
                )

        self.assertEqual(offenders, [])

    def test_server_permission_recovery_adapter_is_fixed_local_http_subject(
        self,
    ) -> None:
        path = PACKAGE_ROOT / "app/server/features/governance/permissions/composition.py"
        source = path.read_text(encoding="utf-8")
        tree = ast.parse(source)
        imports_by_module: dict[str, list[str]] = {}
        for node in ast.walk(tree):
            if not isinstance(node, ast.ImportFrom) or node.module is None:
                continue
            imports_by_module.setdefault(node.module, []).extend(alias.name for alias in node.names)
        service_imports = imports_by_module.get(
            "branespace.app.services.governance.permissions", ()
        )
        self.assertIn("PermissionRecoveryCommandResult", service_imports)
        self.assertIn("recover_system_permission_gate_prompt_from_local_http", service_imports)
        command_imports = imports_by_module.get("branespace.kernel.domain.governance.commands", ())
        self.assertIn("LOCAL_HTTP_COMMAND_ORIGIN", command_imports)
        contract_imports = imports_by_module.get(
            "branespace.surfaces.http.features.governance.permissions.contracts",
            (),
        )
        self.assertIn("PermissionRecoveryProjection", contract_imports)
        projection_function = find_function_definition(
            tree,
            "permission_recovery_projection_from_result",
        )
        self.assertIsNotNone(projection_function)
        adapter = next(
            (
                node
                for node in ast.walk(tree)
                if isinstance(node, ast.ClassDef)
                if node.name == "AppPermissionRecoveryCommand"
            ),
            None,
        )
        self.assertIsNotNone(adapter)
        assert adapter is not None
        recover_method = find_function_definition(adapter, "recover_system_gate")
        self.assertIsNotNone(recover_method)
        assert recover_method is not None
        self.assertEqual(tuple(argument.arg for argument in recover_method.args.args), ("self",))
        self.assertEqual(recover_method.args.posonlyargs, [])
        self.assertEqual(recover_method.args.kwonlyargs, [])
        self.assertIsNone(recover_method.args.vararg)
        self.assertIsNone(recover_method.args.kwarg)

        method_source = ast.get_source_segment(source, recover_method)
        self.assertIsNotNone(method_source)
        assert method_source is not None
        forbidden_controls = (
            "caller_plugin_id",
            "capability_name",
            "provider_id",
            "payload",
            "risk_class",
            "actor_id",
            "prompt_id",
            "request_id",
            "idempotency",
        )
        offenders = tuple(symbol for symbol in forbidden_controls if symbol in method_source)
        self.assertEqual(offenders, ())

        return_statements = tuple(
            statement for statement in recover_method.body if isinstance(statement, ast.Return)
        )
        self.assertEqual(len(return_statements), 1)
        return_value = return_statements[0].value
        self.assertIsNotNone(return_value)
        assert return_value is not None
        self.assertIsInstance(return_value, ast.Call)
        assert isinstance(return_value, ast.Call)
        self.assertEqual(
            ast.unparse(return_value.func), "permission_recovery_projection_from_result"
        )
        self.assertEqual(return_value.keywords, [])
        self.assertEqual(len(return_value.args), 1)
        service_call = return_value.args[0]
        self.assertIsInstance(service_call, ast.Call)
        assert isinstance(service_call, ast.Call)
        self.assertEqual(
            ast.unparse(service_call.func),
            "recover_system_permission_gate_prompt_from_local_http",
        )
        self.assertEqual(service_call.args, [])
        self.assertEqual(
            tuple((keyword.arg, ast.unparse(keyword.value)) for keyword in service_call.keywords),
            (
                ("home", "self._app_home"),
                ("storage_provider", "self._storage_provider"),
                ("plugin_source_roots", "self._plugin_source_roots"),
                ("command_origin", "LOCAL_HTTP_COMMAND_ORIGIN"),
            ),
        )

    def test_server_composition_wires_fixed_permission_recovery_command(self) -> None:
        path = PACKAGE_ROOT / "app/server/application/main.py"
        source = path.read_text(encoding="utf-8")
        tree = ast.parse(source)
        permission_imports = tuple(
            alias.name
            for node in ast.walk(tree)
            if isinstance(node, ast.ImportFrom)
            if node.level == 2 and node.module == "features.governance.permissions.composition"
            for alias in node.names
        )
        self.assertIn("AppPermissionRecoveryCommand", permission_imports)
        create_server_app = find_function_definition(tree, "create_server_app")
        self.assertIsNotNone(create_server_app)
        assert create_server_app is not None
        http_services_calls = tuple(
            node
            for node in ast.walk(create_server_app)
            if isinstance(node, ast.Call)
            if ast.unparse(node.func) == "HttpServices"
        )
        self.assertEqual(len(http_services_calls), 1)
        http_services_call = http_services_calls[0]
        recovery_keywords = tuple(
            keyword
            for keyword in http_services_call.keywords
            if keyword.arg == "permission_recovery_command"
        )
        self.assertEqual(len(recovery_keywords), 1)
        recovery_value = recovery_keywords[0].value
        self.assertIsInstance(recovery_value, ast.Call)
        assert isinstance(recovery_value, ast.Call)
        self.assertEqual(ast.unparse(recovery_value.func), "AppPermissionRecoveryCommand")
        self.assertEqual(recovery_value.args, [])
        self.assertEqual(
            tuple((keyword.arg, ast.unparse(keyword.value)) for keyword in recovery_value.keywords),
            (
                ("app_home", "app_home"),
                ("plugin_source_roots", "source_roots"),
                ("storage_provider", "conversation_storage"),
            ),
        )

    def test_http_services_exposes_permission_recovery_command_slot(self) -> None:
        path = HTTP_APPLICATION_ROOT / "services.py"
        source = path.read_text(encoding="utf-8")
        tree = ast.parse(source)
        services_class = next(
            (
                node
                for node in ast.walk(tree)
                if isinstance(node, ast.ClassDef) and node.name == "HttpServices"
            ),
            None,
        )
        self.assertIsNotNone(services_class)
        assert services_class is not None
        field_names = tuple(
            statement.target.id
            for statement in services_class.body
            if isinstance(statement, ast.AnnAssign)
            if isinstance(statement.target, ast.Name)
        )
        self.assertIn("permission_recovery_command", field_names)
        recovery_fields = tuple(
            statement
            for statement in services_class.body
            if isinstance(statement, ast.AnnAssign)
            if isinstance(statement.target, ast.Name)
            if "recovery" in statement.target.id
        )
        self.assertEqual(len(recovery_fields), 1)
        recovery_field = recovery_fields[0]
        self.assertEqual(recovery_field.target.id, "permission_recovery_command")
        self.assertEqual(
            ast.unparse(recovery_field.annotation),
            "PermissionRecoveryCommand | None",
        )
        self.assertEqual(ast.unparse(recovery_field.value), "None")
        source = path.read_text(encoding="utf-8")
        self.assertIn("PermissionRecoveryCommand", source)
        self.assertNotIn("PermissionGrantCommand", source)
