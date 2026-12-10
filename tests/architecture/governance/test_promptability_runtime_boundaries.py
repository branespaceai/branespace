from __future__ import annotations

import ast
import re
import unittest
from collections.abc import Iterable
from pathlib import Path

from tests.support.architecture.http_policy import (
    PERMISSION_PROMPTABILITY_ROUTE,
    mutation_route_registration_count,
    nonliteral_registered_route_method_lines,
    nonliteral_registered_route_path_lines,
    registered_route_paths_containing,
    route_method_count,
)
from tests.support.architecture.http_routes import (
    MUTATING_HTTP_METHODS,
    nonstandard_route_receiver_lines,
)
from tests.support.architecture.paths import (
    HTTP_APPLICATION_ROOT,
    HTTP_FEATURES_ROOT,
    HTTP_SURFACE_ROOT,
    PACKAGE_ROOT,
    cached_source_text,
    display_path,
    http_contract_source_paths,
    http_route_source_paths,
    http_schema_source_paths,
)
from tests.support.architecture.python_ast import (
    decorated_route_function,
)
from tests.support.architecture.source_references import (
    text_symbol_references,
)


class ArchitectureBoundaryTests(unittest.TestCase):
    def test_permission_promptability_http_route_is_fixed_read_only_boundary(
        self,
    ) -> None:
        http_routes_root = HTTP_SURFACE_ROOT
        permission_route_path = http_routes_root / "features/governance/permissions/routes.py"
        route_sources = {
            str(path.relative_to(http_routes_root)): path.read_text(encoding="utf-8")
            for path in http_route_source_paths()
        }
        permission_route_source = route_sources["features/governance/permissions/routes.py"]
        promptability_route_files = tuple(
            (relative_path, route_path)
            for relative_path, source in route_sources.items()
            for route_path in registered_route_paths_containing(
                source,
                "promptability",
            )
        )
        nonliteral_route_path_offenders = tuple(
            f"{relative_path} registers non-literal route path on line {lineno}"
            for relative_path, source in route_sources.items()
            for lineno in nonliteral_registered_route_path_lines(source)
        )
        nonliteral_route_method_offenders = tuple(
            f"{relative_path} registers non-literal route methods on line {lineno}"
            for relative_path, source in route_sources.items()
            for lineno in nonliteral_registered_route_method_lines(source)
        )
        nonstandard_route_receiver_offenders = tuple(
            f"{relative_path} registers route on nonstandard receiver on line {lineno}"
            for relative_path, source in route_sources.items()
            for lineno in nonstandard_route_receiver_lines(source)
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
            "caller_plugin_id =",
            "capability_name =",
            "provider_id =",
            "payload_json",
            "risk_class",
            "actor_id",
        )
        forbidden_promptability_function_symbols = (
            "Request",
            "Query(",
            "request.query_params",
            "payload_json",
            "risk_class",
            "actor_id",
            "provider_id",
            "caller_plugin_id",
            "capability_name",
            "idempotency_key",
            "Idempotency-Key",
            "source_root",
            "source_roots",
            "plugin_source_root",
            "plugin_source_roots",
        )

        self.assertEqual(
            promptability_route_files,
            (("features/governance/permissions/routes.py", PERMISSION_PROMPTABILITY_ROUTE),),
        )
        self.assertEqual(nonliteral_route_path_offenders, ())
        self.assertEqual(nonliteral_route_method_offenders, ())
        self.assertEqual(nonstandard_route_receiver_offenders, ())
        self.assertEqual(
            route_method_count(
                permission_route_source,
                route_path=PERMISSION_PROMPTABILITY_ROUTE,
                method="get",
            ),
            1,
        )
        for method in MUTATING_HTTP_METHODS:
            self.assertEqual(
                route_method_count(
                    permission_route_source,
                    route_path=PERMISSION_PROMPTABILITY_ROUTE,
                    method=method,
                ),
                0,
            )
        self.assertEqual(
            mutation_route_registration_count(
                permission_route_source,
                route_path=PERMISSION_PROMPTABILITY_ROUTE,
            ),
            0,
        )
        promptability_function = decorated_route_function(
            permission_route_source,
            route_path=PERMISSION_PROMPTABILITY_ROUTE,
            method="get",
        )
        self.assertIsNotNone(promptability_function)
        assert promptability_function is not None
        self.assertEqual(promptability_function.name, "get_permission_promptability_system_gate")
        promptability_function_parameters = tuple(
            argument.arg
            for argument in (
                promptability_function.args.posonlyargs
                + promptability_function.args.args
                + promptability_function.args.kwonlyargs
            )
        )
        self.assertEqual(promptability_function_parameters, ("services", "authorization"))
        self.assertIsNone(promptability_function.args.vararg)
        self.assertIsNone(promptability_function.args.kwarg)
        promptability_function_source = ast.get_source_segment(
            permission_route_source,
            promptability_function,
        )
        self.assertIsNotNone(promptability_function_source)
        assert promptability_function_source is not None
        required_promptability_function_snippets = (
            "services.local_http_command_authority_verifier",
            "verifier.verify(authorization_header=authorization)",
            "if not authority.allowed",
            "reader.inspect_system_gate()",
        )
        for snippet in required_promptability_function_snippets:
            with self.subTest(snippet=snippet):
                self.assertIn(snippet, promptability_function_source)
        self.assertLess(
            promptability_function_source.index("verifier.verify"),
            promptability_function_source.index("reader.inspect_system_gate()"),
        )
        promptability_function_offenders = tuple(
            symbol
            for symbol in forbidden_promptability_function_symbols
            if symbol in promptability_function_source
        )
        self.assertEqual(promptability_function_offenders, ())
        self.assertEqual(
            text_symbol_references(
                permission_route_path,
                forbidden_permission_route_symbols,
            ),
            (),
        )

    def test_permission_promptability_reader_shape_is_fixed_subject(
        self,
    ) -> None:
        server_permissions_path = (
            PACKAGE_ROOT / "app/server/features/governance/permissions/composition.py"
        )
        contracts_permissions_path = HTTP_FEATURES_ROOT / "governance/permissions/contracts.py"
        forbidden_request_control_symbols = (
            "caller_plugin_id",
            "capability_name",
            "provider_id",
            "payload_json",
            "risk_class",
            "actor_id",
        )

        def class_method(
            tree: ast.AST,
            *,
            class_name: str,
            method_name: str,
        ) -> ast.FunctionDef | ast.AsyncFunctionDef | None:
            for node in ast.walk(tree):
                if not isinstance(node, ast.ClassDef) or node.name != class_name:
                    continue
                for item in node.body:
                    if (
                        isinstance(
                            item,
                            ast.FunctionDef | ast.AsyncFunctionDef,
                        )
                        and item.name == method_name
                    ):
                        return item
            return None

        def parameter_names(function: ast.FunctionDef | ast.AsyncFunctionDef) -> tuple[str, ...]:
            return tuple(
                argument.arg
                for argument in (
                    function.args.posonlyargs + function.args.args + function.args.kwonlyargs
                )
            )

        server_source = server_permissions_path.read_text(encoding="utf-8")
        server_method = class_method(
            ast.parse(server_source),
            class_name="AppPermissionPromptabilityReader",
            method_name="inspect_system_gate",
        )
        self.assertIsNotNone(server_method)
        assert server_method is not None
        self.assertEqual(parameter_names(server_method), ("self",))
        self.assertIsNone(server_method.args.vararg)
        self.assertIsNone(server_method.args.kwarg)
        server_method_source = ast.get_source_segment(server_source, server_method)
        self.assertIsNotNone(server_method_source)
        assert server_method_source is not None
        self.assertIn("inspect_system_permission_gate_promptability(", server_method_source)
        promptability_calls = tuple(
            node
            for node in ast.walk(server_method)
            if isinstance(node, ast.Call)
            if isinstance(node.func, ast.Name)
            if node.func.id == "inspect_system_permission_gate_promptability"
        )
        self.assertEqual(len(promptability_calls), 1)
        promptability_call = promptability_calls[0]
        self.assertEqual(promptability_call.args, [])
        self.assertEqual(
            tuple((kw.arg, ast.unparse(kw.value)) for kw in promptability_call.keywords),
            (
                ("home", "self._app_home"),
                ("storage_provider", "self._storage_provider"),
                ("plugin_source_roots", "self._plugin_source_roots"),
                (
                    "runtime_loading_result",
                    "None if self._runtime_loading_result is None else "
                    "current_runtime_loading_result(self._runtime_loading_result)",
                ),
            ),
        )
        self.assertEqual(
            tuple(
                symbol
                for symbol in forbidden_request_control_symbols
                if symbol in server_method_source
            ),
            (),
        )

        contracts_source = contracts_permissions_path.read_text(encoding="utf-8")
        contracts_method = class_method(
            ast.parse(contracts_source),
            class_name="PermissionPromptabilityReader",
            method_name="inspect_system_gate",
        )
        self.assertIsNotNone(contracts_method)
        assert contracts_method is not None
        self.assertEqual(parameter_names(contracts_method), ("self",))
        self.assertIsNone(contracts_method.args.vararg)
        self.assertIsNone(contracts_method.args.kwarg)
        contracts_method_source = ast.get_source_segment(contracts_source, contracts_method)
        self.assertIsNotNone(contracts_method_source)
        assert contracts_method_source is not None
        self.assertEqual(
            tuple(
                symbol
                for symbol in forbidden_request_control_symbols
                if symbol in contracts_method_source
            ),
            (),
        )

    def test_python_runtime_only_exposes_accepted_permission_promptability_read_boundary(
        self,
    ) -> None:
        source_roots = (
            PACKAGE_ROOT / "kernel",
            PACKAGE_ROOT / "data_layer",
            PACKAGE_ROOT / "app" / "services",
            PACKAGE_ROOT / "app" / "server",
            PACKAGE_ROOT / "app" / "runtime",
            PACKAGE_ROOT / "app" / "cli",
        )
        source_paths = tuple(
            sorted(
                {path for source_root in source_roots for path in source_root.rglob("*.py")}
                | set(HTTP_APPLICATION_ROOT.rglob("*.py"))
                | set(http_contract_source_paths())
                | set(http_schema_source_paths())
            )
        )
        allowed_promptability_paths = {
            PACKAGE_ROOT / "app/services/governance/permissions/__init__.py",
            PACKAGE_ROOT / "app/services/governance/permissions/dtos.py",
            PACKAGE_ROOT / "app/services/governance/permissions/promptability_queries.py",
            PACKAGE_ROOT / "app/services/governance/permissions/recovery_commands.py",
            PACKAGE_ROOT / "app/server/application/main.py",
            PACKAGE_ROOT / "app/server/features/governance/permissions/composition.py",
            PACKAGE_ROOT / "app" / "cli" / "commands" / "agentic" / "capabilities.py",
            HTTP_FEATURES_ROOT / "governance/permissions/contracts.py",
            HTTP_APPLICATION_ROOT / "services.py",
            HTTP_FEATURES_ROOT / "governance/permissions/schemas.py",
        } | {PACKAGE_ROOT / "app/cli/presenters/rendering_permissions.py"}
        allowed_recovery_paths = {
            PACKAGE_ROOT / "app/services/governance/permissions/__init__.py",
            PACKAGE_ROOT / "app/services/governance/permissions/dtos.py",
            PACKAGE_ROOT / "app/services/governance/permissions/recovery_commands.py",
            PACKAGE_ROOT / "app/server/application/main.py",
            PACKAGE_ROOT / "app/server/features/governance/permissions/composition.py",
            PACKAGE_ROOT / "app" / "cli" / "commands" / "agentic" / "capabilities.py",
            HTTP_FEATURES_ROOT / "governance/permissions/contracts.py",
            HTTP_APPLICATION_ROOT / "services.py",
            HTTP_FEATURES_ROOT / "governance/permissions/schemas.py",
        } | {PACKAGE_ROOT / "app/cli/presenters/rendering_permissions.py"}
        forbidden_everywhere_symbols = (
            "permission_prompt",
            "permission_prompts",
            "prompt_permission",
            "approve_permission",
            "permissionPrompt",
            "permissionPrompts",
            "PermissionPrompt",
            "PermissionPrompts",
            "promptPermission",
            "approvePermission",
            "append_prompt",
            "append_recovery",
            "prompt_event",
            "recovery_event",
            "permission.prompt",
            "permission.recovery",
            "kernel.permission_prompt",
            "kernel.permission.prompt",
            "kernel.permission.recovery",
        )
        recovery_boundary_symbols = (
            "permission_recovery",
            "permission_recoveries",
            "recover_permission",
            "PermissionRecovery",
            "recoverPermission",
        )
        promptability_symbols = (
            "promptable",
            "promptability",
            "PermissionPromptability",
        )
        offenders = []

        def compile_symbol_patterns(
            forbidden_symbols: Iterable[str],
        ) -> tuple[tuple[str, re.Pattern[str] | None], ...]:
            compiled = []
            for forbidden_symbol in sorted(forbidden_symbols):
                if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", forbidden_symbol):
                    compiled.append(
                        (
                            forbidden_symbol,
                            re.compile(
                                rf"(?<![A-Za-z0-9_]){re.escape(forbidden_symbol)}(?![A-Za-z0-9_])"
                            ),
                        )
                    )
                else:
                    compiled.append((forbidden_symbol, None))
            return tuple(compiled)

        compiled_everywhere = compile_symbol_patterns(forbidden_everywhere_symbols)
        compiled_recovery = compile_symbol_patterns(recovery_boundary_symbols)

        def exact_line_symbol_references(
            path: Path,
            compiled_symbols: tuple[tuple[str, re.Pattern[str] | None], ...],
        ) -> tuple[str, ...]:
            source = cached_source_text(path)
            present = tuple(
                (symbol, pattern) for symbol, pattern in compiled_symbols if symbol in source
            )
            if not present:
                return ()
            path_offenders = []
            for lineno, line in enumerate(source.splitlines(), start=1):
                for forbidden_symbol, symbol_pattern in present:
                    if forbidden_symbol not in line:
                        continue
                    if symbol_pattern is not None:
                        if symbol_pattern.search(line):
                            path_offenders.append(
                                f"{display_path(path)} references {forbidden_symbol} "
                                f"on line {lineno}"
                            )
                        continue
                    path_offenders.append(
                        f"{display_path(path)} references {forbidden_symbol} on line {lineno}"
                    )
            return tuple(path_offenders)

        for path in source_paths:
            offenders.extend(exact_line_symbol_references(path, compiled_everywhere))
            if path not in allowed_promptability_paths:
                offenders.extend(text_symbol_references(path, promptability_symbols))
            if path not in allowed_recovery_paths:
                offenders.extend(exact_line_symbol_references(path, compiled_recovery))

        self.assertEqual(offenders, [])
