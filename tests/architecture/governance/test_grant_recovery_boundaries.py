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
    called_function_name,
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
        command_path = PACKAGE_ROOT / "app/services/governance/permissions/commands.py"
        recovery_path = PACKAGE_ROOT / "app/services/governance/permissions/recovery_commands.py"
        channel_path = PACKAGE_ROOT / "app/services/governance/channel_setup/service.py"
        allowed_callers = {
            "_grant_permission_through_lifecycle": {
                (command_path, "grant_permission"),
                (recovery_path, "_recover_with_selected_storage"),
                (channel_path, "_grant"),
            },
            "_recover_with_selected_storage": {
                (recovery_path, "_recover_system_permission_gate_prompt_after_admission"),
            },
            "_recover_system_permission_gate_prompt_after_admission": {
                (recovery_path, "recover_system_permission_gate_prompt"),
                (recovery_path, "recover_system_permission_gate_prompt_from_local_http"),
            },
        }
        actual_callers = {name: set() for name in allowed_callers}
        for path in sorted(PACKAGE_ROOT.rglob("*.py")):
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for function in ast.walk(tree):
                if not isinstance(function, ast.FunctionDef | ast.AsyncFunctionDef):
                    continue
                for node in ast.walk(function):
                    if not isinstance(node, ast.Call):
                        continue
                    callee = called_function_name(node)
                    if callee in allowed_callers:
                        caller = (path, function.name)
                        self.assertIn(
                            caller,
                            allowed_callers[callee],
                            f"{display_path(path)}:{node.lineno} calls {callee}",
                        )
                        actual_callers[callee].add(caller)
        self.assertEqual(actual_callers, allowed_callers)

        # ADR-170 admits only reviewed channel setup operations from the trusted presenter.
        channel_tree = ast.parse(channel_path.read_text(encoding="utf-8"))
        confirm = find_function_definition(channel_tree, "_confirm")
        self.assertIsNotNone(confirm)
        assert confirm is not None
        grant_calls = {
            node
            for node in ast.walk(channel_tree)
            if isinstance(node, ast.Call) and ast.unparse(node.func) == "self._grant"
        }
        self.assertEqual(len(grant_calls), 3)
        confirmed_calls = []
        for branch in ast.walk(confirm):
            if not isinstance(branch, ast.If):
                continue
            for index, statement in enumerate(branch.body):
                if isinstance(statement, ast.For):
                    if grant_calls.isdisjoint(ast.walk(statement)):
                        continue
                    self.assertEqual(ast.unparse(statement.target), "name")
                    self.assertEqual(
                        ast.unparse(statement.iter),
                        "(CHANNEL_RECEIVE_CAPABILITY, CHANNEL_SEND_CAPABILITY)",
                    )
                    self.assertEqual(
                        [ast.unparse(item) for item in statement.body],
                        ["current()", "self._grant(calls, name)"],
                    )
                    confirmed_calls.append((ast.unparse(branch.test), "name"))
                elif isinstance(statement, ast.Expr) and statement.value in grant_calls:
                    self.assertGreater(index, 0)
                    self.assertEqual(ast.unparse(branch.body[index - 1]), "current()")
                    call = statement.value
                    self.assertEqual(call.keywords, [])
                    self.assertEqual(len(call.args), 2)
                    self.assertEqual(ast.unparse(call.args[0]), "calls")
                    confirmed_calls.append((ast.unparse(branch.test), ast.unparse(call.args[1])))
        self.assertCountEqual(
            confirmed_calls,
            [
                ("review.operation == 'review_native_action'", "CHANNEL_SETUP_ACTION_CAPABILITY"),
                ("review.operation == 'review_inspect'", "CHANNEL_INSPECT_CAPABILITY"),
                ("review.operation == 'review_enable'", "name"),
            ],
        )
        grant = find_function_definition(channel_tree, "_grant")
        self.assertIsNotNone(grant)
        assert grant is not None
        # A reviewed name is resolved to the mounted provider and its registered risk.
        self.assertEqual(
            [ast.unparse(stmt) for stmt in grant.body[:-1]],
            [
                "provider = _channel_provider(calls.runtime, calls.plugin_id, capability)",
                "risk = CHANNEL_SETUP_RISKS.get(capability, 'high')",
                "descriptors = [p for p in calls.runtime.active_capabilities.descriptors_for(capability) "
                "if p.provider_id == provider.provider_id and p.risk_class.value == risk]",
                "if len(descriptors) != 1:\n    raise ChannelSetupUnavailable('channel_setup_grant_unavailable')",
            ],
        )
        self.assertEqual(
            ast.unparse(grant.body[-1]),
            "_grant_permission_through_lifecycle(home=self.home, storage_provider=self.storage_provider, "
            "caller_plugin_id=calls.plugin_id, capability_name=capability, risk_class=risk, "
            "actor_id='local.node.operator')",
        )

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
            ("home", "plugin_source_roots", "command_origin", "actor_id", "storage_provider"),
        )
        self.assertEqual(command.args.posonlyargs, [])
        self.assertEqual(command.args.args, [])
        self.assertEqual(
            tuple(argument.arg for argument in command.args.kwonlyargs),
            ("home", "plugin_source_roots", "command_origin", "actor_id", "storage_provider"),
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
                ("storage_provider", "storage_provider"),
            ),
        )

        shared_recovery = find_function_definition(
            tree,
            "_recover_system_permission_gate_prompt_after_admission",
        )
        self.assertIsNotNone(shared_recovery)
        assert shared_recovery is not None
        selected_calls = [
            node
            for node in ast.walk(tree)
            if isinstance(node, ast.Call)
            and ast.unparse(node.func) == "_recover_with_selected_storage"
        ]
        self.assertEqual(len(selected_calls), 1)
        scopes = [node for node in ast.walk(shared_recovery) if isinstance(node, ast.With)]
        self.assertEqual(len(scopes), 1)
        self.assertEqual(len(scopes[0].items), 1)
        scope = scopes[0].items[0]
        self.assertEqual(
            ast.unparse(scope.context_expr), "permission_storage_scope(home, storage_provider)"
        )
        self.assertIsNotNone(scope.optional_vars)
        self.assertEqual(ast.unparse(scope.optional_vars), "provider")
        self.assertIn(selected_calls[0], ast.walk(scopes[0]))
        self.assertEqual(selected_calls[0].args, [])
        self.assertEqual(
            tuple((kw.arg, ast.unparse(kw.value)) for kw in selected_calls[0].keywords),
            (
                ("home", "home"),
                ("plugin_source_roots", "plugin_source_roots"),
                ("actor_id", "actor_id"),
                ("storage_provider", "provider"),
            ),
        )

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
            ("home", "plugin_source_roots", "command_origin", "actor_id", "storage_provider"),
        )
        self.assertEqual(command.args.posonlyargs, [])
        self.assertEqual(command.args.args, [])
        self.assertEqual(
            tuple(argument.arg for argument in command.args.kwonlyargs),
            ("home", "plugin_source_roots", "command_origin", "actor_id", "storage_provider"),
        )
        self.assertIsNone(command.args.vararg)
        self.assertIsNone(command.args.kwarg)
        self.assertEqual(command.args.defaults, [])
        self.assertEqual(
            tuple(
                None if default is None else ast.unparse(default)
                for default in command.args.kw_defaults
            ),
            (None, "()", None, "None", "None"),
        )
        command_source = ast.get_source_segment(source, command)
        self.assertIsNotNone(command_source)
        assert command_source is not None
        self.assertIn("LOCAL_CLI_COMMAND_ORIGIN", command_source)
        self.assertIn("PermissionRecoveryCommandError", command_source)

        guard = command.body[0]
        self.assertIsInstance(guard, ast.If)
        self.assertEqual(ast.unparse(guard.test), "command_origin != LOCAL_CLI_COMMAND_ORIGIN")
        self.assertEqual(
            [ast.unparse(stmt) for stmt in guard.body],
            ["raise PermissionRecoveryCommandError(RECOVERY_COMMAND_ORIGIN_REASON)"],
        )
        self.assertEqual(len(command.body), 2)
        self.assertIsInstance(command.body[1], ast.Return)
        delegation = command.body[1].value
        self.assertIsInstance(delegation, ast.Call)
        self.assertEqual(
            ast.unparse(delegation.func), "_recover_system_permission_gate_prompt_after_admission"
        )
        self.assertEqual(delegation.args, [])
        self.assertEqual(
            tuple((kw.arg, ast.unparse(kw.value)) for kw in delegation.keywords),
            (
                ("home", "home"),
                ("plugin_source_roots", "plugin_source_roots"),
                ("actor_id", "actor_id"),
                ("storage_provider", "storage_provider"),
            ),
        )

        recovery_body = find_function_definition(tree, "_recover_with_selected_storage")
        self.assertIsNotNone(recovery_body)
        assert recovery_body is not None
        self.assertEqual(ast.unparse(recovery_body.body[0]), "provider = storage_provider")
        inspection = recovery_body.body[1]
        self.assertIsInstance(inspection, ast.Assign)
        self.assertEqual([ast.unparse(target) for target in inspection.targets], ["promptability"])
        promptability_call = inspection.value
        self.assertIsInstance(promptability_call, ast.Call)
        self.assertEqual(
            ast.unparse(promptability_call.func), "inspect_system_permission_gate_promptability"
        )
        self.assertEqual(
            [
                node
                for node in ast.walk(recovery_body)
                if isinstance(node, ast.Call)
                and called_function_name(node) == "inspect_system_permission_gate_promptability"
            ],
            [promptability_call],
        )
        self.assertEqual(promptability_call.args, [])
        self.assertEqual(
            tuple((kw.arg, ast.unparse(kw.value)) for kw in promptability_call.keywords),
            (
                ("home", "home"),
                ("plugin_source_roots", "plugin_source_roots"),
                ("storage_provider", "provider"),
            ),
        )
        eligibility_guard = recovery_body.body[2]
        self.assertIsInstance(eligibility_guard, ast.If)
        self.assertEqual(
            ast.unparse(eligibility_guard.test), "not recovery_is_allowed(promptability)"
        )
        self.assertEqual(
            [ast.unparse(stmt) for stmt in eligibility_guard.body],
            ["return not_recovered_result(promptability, actor_id=actor_id)"],
        )
        self.assertEqual(eligibility_guard.orelse, [])
        grants = [
            node
            for node in ast.walk(recovery_body)
            if isinstance(node, ast.Call)
            and ast.unparse(node.func) == "_grant_permission_through_lifecycle"
        ]
        self.assertEqual(len(grants), 1)
        grant = grants[0]
        self.assertTrue(ast_node_position_before(eligibility_guard, grant))
        self.assertEqual(grant.args, [])
        self.assertEqual(
            tuple((kw.arg, ast.unparse(kw.value)) for kw in grant.keywords),
            (
                ("home", "home"),
                ("caller_plugin_id", "SYSTEM_PERMISSION_GATE_PROMPT_CALLER_PLUGIN_ID"),
                ("capability_name", "SYSTEM_PERMISSION_GATE_PROMPT_CAPABILITY_NAME"),
                ("risk_class", "RiskClass.HIGH.value"),
                ("actor_id", "actor_id"),
                ("storage_provider", "provider"),
            ),
        )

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
