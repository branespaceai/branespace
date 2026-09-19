from __future__ import annotations

import ast
import unittest

from tests.support.architecture.import_references import (
    import_references_with_package_context,
    imports_forbidden_prefix,
)
from tests.support.architecture.paths import (
    PACKAGE_ROOT,
    display_path,
)
from tests.support.architecture.python_ast import (
    assignment_targets_and_value,
    ast_node_position_before,
    call_names,
    find_function_definition,
)
from tests.support.architecture.source_references import (
    text_symbol_references,
)


class ArchitectureBoundaryTests(unittest.TestCase):
    def test_generic_permission_grant_command_policy_remains_cli_only(self) -> None:
        path = PACKAGE_ROOT / "app/services/governance/permissions/commands.py"
        source = path.read_text(encoding="utf-8")
        tree = ast.parse(source)
        self.assertIn("PERMISSION_GRANTS_GRANT_COMMAND", source)
        self.assertIn("LOCAL_CLI_COMMAND_ORIGIN", source)
        self.assertNotIn("LOCAL_HTTP_COMMAND_ORIGIN", source)
        self.assertNotIn("local.http", source)
        grant_policy_assignment = next(
            node
            for node in ast.walk(tree)
            if isinstance(node, ast.Assign)
            if any(
                isinstance(target, ast.Name) and target.id == "PERMISSION_GRANT_COMMAND_POLICY"
                for target in node.targets
            )
        )
        assignment_source = ast.get_source_segment(source, grant_policy_assignment)
        self.assertIsNotNone(assignment_source)
        assert assignment_source is not None
        self.assertIn("allowed_origins=(LOCAL_CLI_COMMAND_ORIGIN,)", assignment_source)
        self.assertNotIn("LOCAL_HTTP_COMMAND_ORIGIN", assignment_source)

    def test_permission_grant_lifecycle_helper_is_not_public_http_grant_surface(
        self,
    ) -> None:
        allowed_calls = {
            (
                PACKAGE_ROOT / "app/services/governance/permissions/commands.py",
                "grant_permission",
            ),
            (
                PACKAGE_ROOT / "app/services/governance/permissions/recovery_commands.py",
                "_recover_system_permission_gate_prompt_after_admission",
            ),
        }
        call_sites = []
        for path in sorted(PACKAGE_ROOT.rglob("*.py")):
            source = path.read_text(encoding="utf-8")
            tree = ast.parse(source)
            for function in ast.walk(tree):
                if not isinstance(function, ast.FunctionDef | ast.AsyncFunctionDef):
                    continue
                for node in ast.walk(function):
                    if not isinstance(node, ast.Call):
                        continue
                    if isinstance(node.func, ast.Name):
                        function_name = node.func.id
                    elif isinstance(node.func, ast.Attribute):
                        function_name = node.func.attr
                    else:
                        continue
                    if function_name != "_grant_permission_through_lifecycle":
                        continue
                    call_sites.append((path, function.name, node.lineno))

        unexpected = tuple(
            f"{display_path(path)}:{lineno}:{function_name}"
            for path, function_name, lineno in call_sites
            if (path, function_name) not in allowed_calls
        )
        self.assertEqual(unexpected, ())
        actual_callers = set((path, function_name) for path, function_name, _ in call_sites)
        missing_callers = tuple(
            f"{display_path(path)}:{function_name}"
            for path, function_name in sorted(
                allowed_calls - actual_callers,
                key=lambda item: (str(item[0]), item[1]),
            )
        )
        self.assertEqual(missing_callers, ())

        command_path = PACKAGE_ROOT / "app/services/governance/permissions/commands.py"
        command_tree = ast.parse(command_path.read_text(encoding="utf-8"))
        helper_definitions = tuple(
            node
            for node in ast.walk(command_tree)
            if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef)
            if node.name == "_grant_permission_through_lifecycle"
        )
        self.assertEqual(len(helper_definitions), 1)
        helper_export_assignments = tuple(
            node
            for node in ast.walk(command_tree)
            if isinstance(node, ast.Assign | ast.AnnAssign)
            if assignment_targets_and_value(node) is not None
            if "__all__" in assignment_targets_and_value(node)[0]
        )
        for assignment in helper_export_assignments:
            assignment_source = ast.get_source_segment(
                command_path.read_text(encoding="utf-8"),
                assignment,
            )
            self.assertIsNotNone(assignment_source)
            assert assignment_source is not None
            self.assertNotIn("_grant_permission_through_lifecycle", assignment_source)

        package_init = PACKAGE_ROOT / "app/services/governance/permissions/__init__.py"
        init_source = package_init.read_text(encoding="utf-8")
        self.assertNotIn("_grant_permission_through_lifecycle", init_source)

    def test_fixed_local_http_permission_recovery_command_is_not_generic_grant(
        self,
    ) -> None:
        path = PACKAGE_ROOT / "app/services/governance/permissions/recovery_commands.py"
        source = path.read_text(encoding="utf-8")
        tree = ast.parse(source)
        command = find_function_definition(
            tree,
            "recover_system_permission_gate_prompt_from_local_http",
        )
        self.assertIsNotNone(command)
        assert command is not None
        parameter_names = tuple(
            argument.arg
            for argument in (command.args.posonlyargs + command.args.args + command.args.kwonlyargs)
        )
        self.assertEqual(
            parameter_names,
            ("home", "plugin_source_roots", "command_origin", "actor_id"),
        )
        self.assertEqual(command.args.posonlyargs, [])
        self.assertEqual(command.args.args, [])
        self.assertEqual(
            tuple(argument.arg for argument in command.args.kwonlyargs),
            ("home", "plugin_source_roots", "command_origin", "actor_id"),
        )
        self.assertIsNone(command.args.vararg)
        self.assertIsNone(command.args.kwarg)
        command_source = ast.get_source_segment(source, command)
        self.assertIsNotNone(command_source)
        assert command_source is not None
        self.assertNotIn("inspect_system_permission_gate_promptability(", command_source)
        self.assertNotIn("_grant_permission_through_lifecycle(", command_source)
        self.assertNotIn("grant_permission(", command_source)
        self.assertNotIn("Idempotency-Key", source)
        self.assertNotIn("reserve_command_idempotency", source)
        self.assertNotIn("invoke_capability_provider", source)
        self.assertNotIn("CapabilityInvocationRequestEnvelope", source)
        self.assertNotIn("CapabilityInvocationResponseEnvelope", source)

        policy_assignment = next(
            (
                node
                for node in ast.walk(tree)
                if isinstance(node, ast.Assign)
                if any(
                    isinstance(target, ast.Name)
                    and target.id == "PERMISSION_RECOVERY_COMMAND_POLICY"
                    for target in node.targets
                )
            ),
            None,
        )
        self.assertIsNotNone(policy_assignment)
        assert policy_assignment is not None
        policy_source = ast.get_source_segment(source, policy_assignment)
        self.assertIsNotNone(policy_source)
        assert policy_source is not None
        self.assertIn("PERMISSION_RECOVERY_SYSTEM_GATE_COMMAND", policy_source)
        self.assertIn("allowed_origins=(LOCAL_HTTP_COMMAND_ORIGIN,)", policy_source)
        self.assertNotIn("LOCAL_CLI_COMMAND_ORIGIN", policy_source)
        descriptor_calls = tuple(
            node
            for node in ast.walk(policy_assignment)
            if isinstance(node, ast.Call)
            if isinstance(node.func, ast.Name)
            if node.func.id == "CommandDescriptor"
        )
        self.assertEqual(len(descriptor_calls), 1)
        descriptor_call = descriptor_calls[0]
        self.assertEqual(descriptor_call.args, [])
        self.assertEqual(
            tuple(
                (keyword.arg, ast.unparse(keyword.value)) for keyword in descriptor_call.keywords
            ),
            (
                ("name", "PERMISSION_RECOVERY_SYSTEM_GATE_COMMAND"),
                ("allowed_origins", "(LOCAL_HTTP_COMMAND_ORIGIN,)"),
            ),
        )

        admission = find_function_definition(
            tree,
            "require_permission_recovery_command_allowed",
        )
        self.assertIsNotNone(admission)
        assert admission is not None
        admission_source = ast.get_source_segment(source, admission)
        self.assertIsNotNone(admission_source)
        assert admission_source is not None
        self.assertIn("PERMISSION_RECOVERY_COMMAND_POLICY.require_allowed", admission_source)
        self.assertIn("PERMISSION_RECOVERY_SYSTEM_GATE_COMMAND", admission_source)
        require_allowed_calls = tuple(
            node
            for node in ast.walk(admission)
            if isinstance(node, ast.Call)
            if isinstance(node.func, ast.Attribute)
            if ast.unparse(node.func) == "PERMISSION_RECOVERY_COMMAND_POLICY.require_allowed"
        )
        self.assertEqual(len(require_allowed_calls), 1)
        require_allowed_call = require_allowed_calls[0]
        self.assertEqual(require_allowed_call.keywords, [])
        self.assertEqual(len(require_allowed_call.args), 1)
        command_request = require_allowed_call.args[0]
        self.assertIsInstance(command_request, ast.Call)
        assert isinstance(command_request, ast.Call)
        self.assertEqual(ast.unparse(command_request.func), "CommandRequest")
        self.assertEqual(command_request.args, [])
        self.assertEqual(
            tuple(
                (keyword.arg, ast.unparse(keyword.value)) for keyword in command_request.keywords
            ),
            (
                ("command_name", "PERMISSION_RECOVERY_SYSTEM_GATE_COMMAND"),
                ("origin", "command_origin"),
                ("actor_id", "actor_id"),
            ),
        )

        admission_calls = tuple(
            node
            for node in ast.walk(command)
            if isinstance(node, ast.Call)
            if isinstance(node.func, ast.Name)
            if node.func.id == "require_permission_recovery_command_allowed"
        )
        self.assertEqual(len(admission_calls), 1)
        admission_call = admission_calls[0]
        self.assertEqual(admission_call.args, [])
        self.assertEqual(
            tuple((keyword.arg, ast.unparse(keyword.value)) for keyword in admission_call.keywords),
            (
                ("command_origin", "command_origin"),
                ("actor_id", "actor_id"),
            ),
        )
        post_admission_calls = tuple(
            node
            for node in ast.walk(command)
            if isinstance(node, ast.Call)
            if isinstance(node.func, ast.Name)
            if node.func.id == "_recover_system_permission_gate_prompt_after_admission"
        )
        self.assertEqual(len(post_admission_calls), 1)
        post_admission_call = post_admission_calls[0]
        self.assertTrue(ast_node_position_before(admission_call, post_admission_call))
        self.assertEqual(post_admission_call.args, [])
        self.assertEqual(
            tuple(
                (keyword.arg, ast.unparse(keyword.value))
                for keyword in post_admission_call.keywords
            ),
            (
                ("home", "home"),
                ("plugin_source_roots", "plugin_source_roots"),
                ("actor_id", "actor_id"),
            ),
        )

        shared_recovery = find_function_definition(
            tree,
            "_recover_system_permission_gate_prompt_after_admission",
        )
        self.assertIsNotNone(shared_recovery)
        assert shared_recovery is not None
        promptability_calls = tuple(
            node
            for node in ast.walk(shared_recovery)
            if isinstance(node, ast.Call)
            if isinstance(node.func, ast.Name)
            if node.func.id == "inspect_system_permission_gate_promptability"
        )
        grant_lifecycle_calls = tuple(
            node
            for node in ast.walk(shared_recovery)
            if isinstance(node, ast.Call)
            if isinstance(node.func, ast.Name)
            if node.func.id == "_grant_permission_through_lifecycle"
        )
        self.assertEqual(len(promptability_calls), 1)
        self.assertEqual(len(grant_lifecycle_calls), 1)
        self.assertTrue(ast_node_position_before(promptability_calls[0], grant_lifecycle_calls[0]))

    def test_permission_recovery_command_is_fixed_subject_cli_only(self) -> None:
        service_path = PACKAGE_ROOT / "app/services/governance/permissions/recovery_commands.py"
        source = service_path.read_text(encoding="utf-8")
        self.assertNotIn("__kwdefaults__", source)
        tree = ast.parse(source)
        command = find_function_definition(tree, "recover_system_permission_gate_prompt")
        self.assertIsNotNone(command)
        assert command is not None
        parameter_names = tuple(
            argument.arg
            for argument in (command.args.posonlyargs + command.args.args + command.args.kwonlyargs)
        )
        self.assertEqual(
            parameter_names,
            ("home", "plugin_source_roots", "command_origin", "actor_id"),
        )
        self.assertEqual(command.args.posonlyargs, [])
        self.assertEqual(command.args.args, [])
        self.assertEqual(
            tuple(argument.arg for argument in command.args.kwonlyargs),
            ("home", "plugin_source_roots", "command_origin", "actor_id"),
        )
        self.assertIsNone(command.args.vararg)
        self.assertIsNone(command.args.kwarg)
        self.assertEqual(command.args.defaults, [])
        self.assertEqual(
            tuple(
                None if default is None else ast.unparse(default)
                for default in command.args.kw_defaults
            ),
            (None, "()", None, "None"),
        )
        command_source = ast.get_source_segment(source, command)
        self.assertIsNotNone(command_source)
        assert command_source is not None
        self.assertIn("LOCAL_CLI_COMMAND_ORIGIN", command_source)
        self.assertIn("PermissionRecoveryCommandError", command_source)

        def is_recovery_eligibility_name(function_name: str) -> bool:
            lowered_name = function_name.casefold()
            return function_name == "recovery_is_allowed" or (
                ("recover" in lowered_name or "recovery" in lowered_name)
                and ("allow" in lowered_name or "eligib" in lowered_name)
            )

        def is_name(node: ast.AST, name: str) -> bool:
            return isinstance(node, ast.Name) and node.id == name

        def is_non_cli_origin_test(node: ast.AST) -> bool:
            return (
                isinstance(node, ast.Compare)
                and len(node.ops) == 1
                and isinstance(node.ops[0], ast.NotEq)
                and len(node.comparators) == 1
                and (
                    (
                        is_name(node.left, "command_origin")
                        and is_name(node.comparators[0], "LOCAL_CLI_COMMAND_ORIGIN")
                    )
                    or (
                        is_name(node.left, "LOCAL_CLI_COMMAND_ORIGIN")
                        and is_name(node.comparators[0], "command_origin")
                    )
                )
            )

        def raises_recovery_error(statements: list[ast.stmt]) -> bool:
            return any(
                isinstance(statement, ast.Raise)
                and statement.exc is not None
                and "PermissionRecoveryCommandError" in ast.unparse(statement.exc)
                for statement in statements
            )

        def is_origin_enforcement_guard(node: ast.If) -> bool:
            return is_non_cli_origin_test(node.test) and raises_recovery_error(node.body)

        post_admission_calls = tuple(
            node
            for node in ast.walk(command)
            if isinstance(node, ast.Call)
            if isinstance(node.func, ast.Name)
            if node.func.id == "_recover_system_permission_gate_prompt_after_admission"
        )
        if post_admission_calls:
            self.assertEqual(len(post_admission_calls), 1)
            post_admission_call = post_admission_calls[0]
            self.assertEqual(post_admission_call.args, [])
            self.assertEqual(
                tuple(
                    (keyword.arg, ast.unparse(keyword.value))
                    for keyword in post_admission_call.keywords
                ),
                (
                    ("home", "home"),
                    ("plugin_source_roots", "plugin_source_roots"),
                    ("actor_id", "actor_id"),
                ),
            )
            self.assertNotIn("inspect_system_permission_gate_promptability(", command_source)
            self.assertNotIn("grant_permission(", command_source)
            origin_guard_limit = post_admission_call
            recovery_body = find_function_definition(
                tree,
                "_recover_system_permission_gate_prompt_after_admission",
            )
            self.assertIsNotNone(recovery_body)
            assert recovery_body is not None
            grant_function_name = "_grant_permission_through_lifecycle"
            expected_grant_keywords = (
                ("home", "home"),
                ("caller_plugin_id", "SYSTEM_PERMISSION_GATE_PROMPT_CALLER_PLUGIN_ID"),
                ("capability_name", "SYSTEM_PERMISSION_GATE_PROMPT_CAPABILITY_NAME"),
                ("risk_class", "RiskClass.HIGH.value"),
                ("actor_id", "actor_id"),
            )
        else:
            recovery_body = command
            grant_function_name = "grant_permission"
            expected_grant_keywords = (
                ("home", "home"),
                ("caller_plugin_id", "SYSTEM_PERMISSION_GATE_PROMPT_CALLER_PLUGIN_ID"),
                ("capability_name", "SYSTEM_PERMISSION_GATE_PROMPT_CAPABILITY_NAME"),
                ("risk_class", "RiskClass.HIGH.value"),
                ("command_origin", "command_origin"),
                ("actor_id", "actor_id"),
            )

        promptability_calls = tuple(
            node
            for node in ast.walk(recovery_body)
            if isinstance(node, ast.Call)
            if isinstance(node.func, ast.Name)
            if node.func.id == "inspect_system_permission_gate_promptability"
        )
        self.assertEqual(len(promptability_calls), 1)
        promptability_call = promptability_calls[0]
        self.assertEqual(promptability_call.args, [])
        self.assertEqual(
            tuple(
                (keyword.arg, ast.unparse(keyword.value)) for keyword in promptability_call.keywords
            ),
            (
                ("home", "home"),
                ("plugin_source_roots", "plugin_source_roots"),
            ),
        )
        grant_calls = tuple(
            node
            for node in ast.walk(recovery_body)
            if isinstance(node, ast.Call)
            if isinstance(node.func, ast.Name)
            if node.func.id == grant_function_name
        )
        self.assertEqual(len(grant_calls), 1)
        grant_call = grant_calls[0]
        if not post_admission_calls:
            origin_guard_limit = grant_call
        self.assertTrue(ast_node_position_before(promptability_call, grant_call))
        self.assertEqual(grant_call.args, [])
        self.assertEqual(
            tuple((keyword.arg, ast.unparse(keyword.value)) for keyword in grant_call.keywords),
            expected_grant_keywords,
        )

        origin_guard_nodes = tuple(
            node
            for node in ast.walk(command)
            if isinstance(node, ast.If)
            if ast_node_position_before(node, origin_guard_limit)
            if is_origin_enforcement_guard(node)
        )
        self.assertTrue(origin_guard_nodes)

        def is_recovery_eligibility_guard(node: ast.If) -> bool:
            test_source = ast.get_source_segment(source, node.test) or ""
            lowered_test_source = test_source.casefold()
            return any(
                is_recovery_eligibility_name(function_name)
                for function_name in call_names(node.test)
            ) or any(
                marker in lowered_test_source
                for marker in (
                    "promptability",
                    "recoverable",
                    "recovery_allowed",
                    "recovery_is_allowed",
                    "eligibility",
                    "eligible",
                )
            )

        eligibility_guard_nodes = tuple(
            node
            for node in ast.walk(recovery_body)
            if isinstance(node, ast.If)
            if ast_node_position_before(node, grant_call)
            if is_recovery_eligibility_guard(node)
        )
        self.assertTrue(eligibility_guard_nodes)

        forbidden_import_roots = (
            "branespace.app.server",
            "branespace.app.cli",
            "branespace.surfaces",
            "branespace.data_layer",
            "branespace.app.services.governance.capabilities.invocations",
            "branespace.app.services.governance.local_access.http_capability_invocations",
            "branespace.app.services.governance.local_access.command_idempotency",
            "branespace.app.services.governance.capabilities.invocation_envelopes",
            "branespace.app.services.governance.capabilities.invocation_traces",
            "branespace.app.services.extensions.management.lifecycle",
            "branespace.data_layer.sqlite.extensions.plugins",
            "plugins",
            "sqlite3",
        )
        forbidden_symbols = (
            "connect_database",
            "SQLitePermissionGrantStore",
            "SQLiteEventStore",
            "sqlite3",
            ".execute(",
            ".executemany(",
            ".executescript(",
            "PermissionGrantService",
            "invoke_capability_provider",
            "invoke_capability_provider_with_trace",
            "invoke_capability_from_local_http",
            "reserve_command_idempotency",
            "complete_command_idempotency",
            "fail_command_idempotency",
            "prepare_capability_invocation_envelope",
            "CapabilityInvocationRequestEnvelope",
            "CapabilityInvocationResponseEnvelope",
            "append_event",
            "append_prompt",
            "append_recovery",
            "prompt_event",
            "recovery_event",
            "permission.prompt",
            "permission.recovery",
            "create_job",
            "create_run",
            "create_move",
            "create_brane",
            "create_relation",
            "install_plugin",
            "enable_plugin",
            "disable_plugin",
            "activate_plugin",
            "deactivate_plugin",
            "PluginLifecycleService",
            "SQLitePluginLifecycleStore",
            "record_plugin_runtime_observation",
            "load_and_mount_plugin_runtime",
        )
        offenders = []
        for reference in import_references_with_package_context(service_path, PACKAGE_ROOT):
            if imports_forbidden_prefix(reference.module_name, forbidden_import_roots):
                offenders.append(
                    f"{service_path.relative_to(PACKAGE_ROOT)} imports "
                    f"{reference.module_name} on line {reference.lineno}"
                )
        offenders.extend(text_symbol_references(service_path, forbidden_symbols))
        self.assertEqual(offenders, [])
