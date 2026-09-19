from __future__ import annotations

import ast
import unittest

from tests.support.architecture.http_routes import (
    route_call_path,
    router_call_methods,
    source_http_router_names,
)
from tests.support.architecture.paths import (
    HTTP_FEATURES_ROOT,
    http_route_source_paths,
)
from tests.support.architecture.python_ast import (
    attribute_call_matches,
    decorated_function_for_decorator,
    find_function_definition,
    first_attribute_call_line,
    first_direct_assignment,
    first_if_node,
    if_body_raises_http_status,
    node_line_number,
)


class ArchitectureBoundaryTests(unittest.TestCase):
    def test_permission_recovery_http_route_is_fixed_post_only_without_idempotency_or_body_controls(
        self,
    ) -> None:
        route_path = HTTP_FEATURES_ROOT / "governance/permissions/routes.py"
        route_files = http_route_source_paths()
        route_trees = {path: ast.parse(path.read_text(encoding="utf-8")) for path in route_files}
        fixed_route_path = "/permission-recovery/system-gate"
        fixed_route_calls = tuple(
            (path, node)
            for path, tree in route_trees.items()
            for node in ast.walk(tree)
            if isinstance(node, ast.Call)
            if route_call_path(node) == fixed_route_path
        )
        fixed_route_registrations = tuple(
            (path, node)
            for path, node in fixed_route_calls
            if router_call_methods(
                node,
                router_names=source_http_router_names(route_trees[path]),
            )
        )
        self.assertEqual(len(fixed_route_calls), 1)
        self.assertEqual(len(fixed_route_registrations), 1)
        self.assertEqual(fixed_route_registrations[0][0], route_path)
        source = route_path.read_text(encoding="utf-8")
        tree = route_trees[route_path]
        route_paths = tuple(
            route_call_path(node)
            for node in ast.walk(tree)
            if isinstance(node, ast.Call)
            if route_call_path(node) is not None
        )
        self.assertEqual(
            route_paths.count(fixed_route_path),
            1,
        )
        recovery_routes = tuple(
            node
            for node in ast.walk(tree)
            if isinstance(node, ast.Call)
            if route_call_path(node) == fixed_route_path
        )
        self.assertEqual(len(recovery_routes), 1)
        route_call = recovery_routes[0]
        self.assertTrue(
            isinstance(route_call.func, ast.Attribute) and route_call.func.attr == "post",
        )
        function = decorated_function_for_decorator(tree, route_call)
        self.assertIsNotNone(function)
        assert function is not None
        self.assertEqual(function.name, "post_permission_recovery_system_gate")
        parameter_names = tuple(
            argument.arg
            for argument in (
                function.args.posonlyargs + function.args.args + function.args.kwonlyargs
            )
        )
        self.assertEqual(parameter_names, ("services", "authorization"))
        self.assertEqual(function.args.posonlyargs, [])
        self.assertEqual(
            tuple(argument.arg for argument in function.args.args),
            ("services", "authorization"),
        )
        self.assertEqual(
            ast.unparse(function.args.args[1].annotation),
            "Annotated[str | None, Header(alias='Authorization')]",
        )
        self.assertEqual(
            tuple(ast.unparse(default) for default in function.args.defaults), ("None",)
        )
        self.assertEqual(function.args.kwonlyargs, [])
        self.assertIsNone(function.args.vararg)
        self.assertIsNone(function.args.kwarg)
        function_source = ast.get_source_segment(source, function)
        self.assertIsNotNone(function_source)
        assert function_source is not None
        verifier_assignment = first_direct_assignment(function, "verifier")
        command_assignment = first_direct_assignment(function, "command")
        authority_assignment = first_direct_assignment(function, "authority")
        self.assertIsNotNone(verifier_assignment)
        self.assertIsNotNone(command_assignment)
        self.assertIsNotNone(authority_assignment)
        assert verifier_assignment is not None
        assert command_assignment is not None
        assert authority_assignment is not None
        verifier_assignment_node, verifier_assignment_value = verifier_assignment
        command_assignment_node, command_assignment_value = command_assignment
        authority_assignment_node, authority_assignment_value = authority_assignment
        self.assertEqual(
            ast.unparse(verifier_assignment_value),
            "services.local_http_command_authority_verifier",
        )
        self.assertEqual(
            ast.unparse(command_assignment_value),
            "services.permission_recovery_command",
        )
        self.assertEqual(
            ast.unparse(authority_assignment_value),
            "verifier.verify(authorization_header=authorization)",
        )
        verify_calls = tuple(
            node
            for node in ast.walk(function)
            if isinstance(node, ast.Call)
            if attribute_call_matches(node, receiver="verifier", attribute="verify")
        )
        self.assertEqual(len(verify_calls), 1)
        verify_call = verify_calls[0]
        self.assertEqual(verify_call.args, [])
        self.assertEqual(
            tuple((keyword.arg, ast.unparse(keyword.value)) for keyword in verify_call.keywords),
            (("authorization_header", "authorization"),),
        )
        verify_line = node_line_number(verify_call)
        recover_line = first_attribute_call_line(
            function,
            receiver="command",
            attribute="recover_system_gate",
        )
        self.assertIsNotNone(verify_line)
        self.assertIsNotNone(recover_line)
        assert verify_line is not None
        assert recover_line is not None
        self.assertLess(node_line_number(verifier_assignment_node), verify_line)
        self.assertLess(node_line_number(command_assignment_node), recover_line)
        self.assertLess(node_line_number(authority_assignment_node), recover_line)
        self.assertLess(verify_line, recover_line)
        verifier_missing_guard = first_if_node(function, "verifier is None")
        allowed_guard = first_if_node(function, "not authority.allowed")
        command_missing_guard = first_if_node(function, "command is None")
        self.assertIsNotNone(verifier_missing_guard)
        self.assertIsNotNone(allowed_guard)
        self.assertIsNotNone(command_missing_guard)
        assert verifier_missing_guard is not None
        assert allowed_guard is not None
        assert command_missing_guard is not None
        self.assertTrue(if_body_raises_http_status(verifier_missing_guard, 503))
        self.assertTrue(if_body_raises_http_status(allowed_guard, 401))
        self.assertTrue(if_body_raises_http_status(command_missing_guard, 503))
        self.assertLess(node_line_number(verifier_missing_guard), verify_line)
        self.assertLess(
            node_line_number(verifier_assignment_node),
            node_line_number(verifier_missing_guard),
        )
        self.assertLess(
            node_line_number(command_assignment_node),
            node_line_number(command_missing_guard),
        )
        allowed_guard_line = node_line_number(allowed_guard)
        command_missing_guard_line = node_line_number(command_missing_guard)
        self.assertLess(verify_line, allowed_guard_line)
        self.assertLess(verify_line, command_missing_guard_line)
        self.assertLess(allowed_guard_line, recover_line)
        self.assertLess(allowed_guard_line, command_missing_guard_line)
        self.assertLess(command_missing_guard_line, recover_line)
        recover_calls = tuple(
            node
            for node in ast.walk(function)
            if isinstance(node, ast.Call)
            if attribute_call_matches(
                node,
                receiver="command",
                attribute="recover_system_gate",
            )
        )
        self.assertEqual(len(recover_calls), 1)
        recover_call = recover_calls[0]
        self.assertEqual(recover_call.args, [])
        self.assertEqual(recover_call.keywords, [])
        return_statements = tuple(
            statement for statement in function.body if isinstance(statement, ast.Return)
        )
        self.assertEqual(len(return_statements), 1)
        return_value = return_statements[0].value
        self.assertIsNotNone(return_value)
        assert return_value is not None
        self.assertEqual(
            ast.unparse(return_value),
            "PermissionRecoveryResponse.from_projection(command.recover_system_gate())",
        )
        self.assertNotIn("Request", function_source)
        self.assertNotIn("Idempotency-Key", function_source)
        self.assertNotIn("idempotency", function_source.casefold())
        forbidden_controls = (
            "actor",
            "actor_id",
            "caller",
            "caller_plugin_id",
            "capability",
            "capability_name",
            "provider",
            "provider_id",
            "payload",
            "risk",
            "risk_class",
            "prompt",
            "prompt_id",
            "request",
            "request_id",
            "source_root",
            "source_roots",
            "command_origin",
        )
        offenders = [symbol for symbol in forbidden_controls if symbol in function_source]
        self.assertEqual(offenders, [])

    def test_permission_recovery_http_contract_is_bounded_fixed_projection(
        self,
    ) -> None:
        contract_path = HTTP_FEATURES_ROOT / "governance/permissions/contracts.py"
        schema_path = HTTP_FEATURES_ROOT / "governance/permissions/schemas.py"
        expected_fields = (
            "recovery_state",
            "recovery_reason",
            "caller_plugin_id",
            "capability_name",
            "selected_provider_id",
            "selected_risk_class",
            "promptability",
            "promptability_reason",
            "effective_grant_state_before",
            "grant_status",
            "granted_by",
            "granted_at",
            "already_granted",
            "reactivated",
        )
        expected_annotations = {
            "recovery_state": "str",
            "recovery_reason": "str",
            "caller_plugin_id": "str",
            "capability_name": "str",
            "selected_provider_id": "str | None",
            "selected_risk_class": "str | None",
            "promptability": "str",
            "promptability_reason": "str",
            "effective_grant_state_before": "str",
            "grant_status": "str | None",
            "granted_by": "str | None",
            "granted_at": "str | None",
            "already_granted": "bool",
            "reactivated": "bool",
        }
        forbidden_fields = (
            "app_home",
            "command_name",
            "command_origin",
            "actor_id",
            "prompt_id",
            "request_id",
            "idempotency_key",
            "headers",
            "body",
            "payload",
            "source_root",
            "source_roots",
            "traceback",
            "raw_grants",
            "raw_events",
        )

        contract_source = contract_path.read_text(encoding="utf-8")
        schema_source = schema_path.read_text(encoding="utf-8")
        contract_tree = ast.parse(contract_source)
        projection = next(
            (
                node
                for node in ast.walk(contract_tree)
                if isinstance(node, ast.ClassDef)
                if node.name == "PermissionRecoveryProjection"
            ),
            None,
        )
        self.assertIsNotNone(projection)
        assert projection is not None
        self.assertEqual(
            tuple(ast.unparse(decorator) for decorator in projection.decorator_list),
            ("dataclass(frozen=True)",),
        )
        projection_fields = tuple(
            statement.target.id
            for statement in projection.body
            if isinstance(statement, ast.AnnAssign)
            if isinstance(statement.target, ast.Name)
        )
        self.assertEqual(projection_fields, expected_fields)
        projection_annotations = {
            statement.target.id: ast.unparse(statement.annotation)
            for statement in projection.body
            if isinstance(statement, ast.AnnAssign)
            if isinstance(statement.target, ast.Name)
        }
        self.assertEqual(projection_annotations, expected_annotations)

        protocol = next(
            (
                node
                for node in ast.walk(contract_tree)
                if isinstance(node, ast.ClassDef)
                if node.name == "PermissionRecoveryCommand"
            ),
            None,
        )
        self.assertIsNotNone(protocol)
        assert protocol is not None
        self.assertEqual(tuple(ast.unparse(base) for base in protocol.bases), ("Protocol",))
        protocol_methods = tuple(
            statement
            for statement in protocol.body
            if isinstance(statement, ast.FunctionDef | ast.AsyncFunctionDef)
        )
        self.assertEqual(
            tuple(method.name for method in protocol_methods), ("recover_system_gate",)
        )
        recover_method = protocol_methods[0]
        self.assertEqual(tuple(argument.arg for argument in recover_method.args.args), ("self",))
        self.assertEqual(recover_method.args.posonlyargs, [])
        self.assertEqual(recover_method.args.kwonlyargs, [])
        self.assertIsNone(recover_method.args.vararg)
        self.assertIsNone(recover_method.args.kwarg)
        self.assertEqual(ast.unparse(recover_method.returns), "PermissionRecoveryProjection")

        schema_tree = ast.parse(schema_source)
        response = next(
            (
                node
                for node in ast.walk(schema_tree)
                if isinstance(node, ast.ClassDef)
                if node.name == "PermissionRecoveryResponse"
            ),
            None,
        )
        self.assertIsNotNone(response)
        assert response is not None
        self.assertEqual(tuple(ast.unparse(base) for base in response.bases), ("BaseModel",))
        response_fields = tuple(
            statement.target.id
            for statement in response.body
            if isinstance(statement, ast.AnnAssign)
            if isinstance(statement.target, ast.Name)
        )
        self.assertEqual(response_fields, expected_fields)
        response_annotations = {
            statement.target.id: ast.unparse(statement.annotation)
            for statement in response.body
            if isinstance(statement, ast.AnnAssign)
            if isinstance(statement.target, ast.Name)
        }
        self.assertEqual(response_annotations, expected_annotations)
        from_projection = find_function_definition(response, "from_projection")
        self.assertIsNotNone(from_projection)
        assert from_projection is not None
        self.assertEqual(
            tuple(ast.unparse(decorator) for decorator in from_projection.decorator_list),
            ("classmethod",),
        )
        from_projection_parameters = tuple(
            argument.arg
            for argument in (
                from_projection.args.posonlyargs
                + from_projection.args.args
                + from_projection.args.kwonlyargs
            )
        )
        self.assertEqual(from_projection_parameters, ("cls", "projection"))
        response_returns = tuple(
            node
            for node in ast.walk(from_projection)
            if isinstance(node, ast.Return)
            if isinstance(node.value, ast.Call)
            if ast.unparse(node.value.func) == "cls"
        )
        self.assertEqual(len(response_returns), 1)
        return_call = response_returns[0].value
        assert isinstance(return_call, ast.Call)
        self.assertEqual(return_call.args, [])
        self.assertEqual(
            tuple((keyword.arg, ast.unparse(keyword.value)) for keyword in return_call.keywords),
            tuple((field, f"projection.{field}") for field in expected_fields),
        )

        recovery_contract_source = "\n".join(
            source_segment
            for source_segment in (
                ast.get_source_segment(contract_source, projection),
                ast.get_source_segment(contract_source, protocol),
                ast.get_source_segment(schema_source, response),
                ast.get_source_segment(schema_source, from_projection),
            )
            if source_segment is not None
        )
        offenders = tuple(field for field in forbidden_fields if field in recovery_contract_source)
        self.assertEqual(offenders, ())
