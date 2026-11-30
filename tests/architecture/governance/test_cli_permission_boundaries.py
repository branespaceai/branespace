from __future__ import annotations

import ast
import unittest

from tests.support.architecture.import_references import (
    imported_symbol_names,
)
from tests.support.architecture.paths import (
    PACKAGE_ROOT,
)
from tests.support.architecture.python_ast import (
    assignment_targets_and_value,
    ast_node_position,
    find_function_definition,
    literal_string,
)


class ArchitectureBoundaryTests(unittest.TestCase):
    def test_cli_does_not_compose_permission_grant_dependencies(self) -> None:
        cli_path = PACKAGE_ROOT / "app" / "cli" / "commands" / "agentic" / "capabilities.py"
        forbidden_symbols = (
            "PermissionGrantReadError",
            "PermissionGrantRecord",
            "PermissionGrantService",
            "RiskClass",
            "SQLiteEventStore",
            "SQLitePermissionGrantStore",
            "SQLiteUnitOfWork",
            "read_permission_grants",
        )

        offenders = [
            imported_symbol
            for imported_symbol in imported_symbol_names(cli_path)
            if imported_symbol in forbidden_symbols
        ]

        self.assertEqual(offenders, [])

    def test_permission_promptability_cli_is_fixed_subject_read_only(self) -> None:
        cli_path = PACKAGE_ROOT / "app" / "cli" / "commands" / "agentic" / "capabilities.py"
        source = cli_path.read_text(encoding="utf-8")
        inspect_command_start = source.index(
            "permission_prompts_inspect_parser = permission_prompt_subcommands.add_parser("
        )
        inspect_command_end = source.index(
            "permission_prompts_recover_parser = permission_prompt_subcommands.add_parser(",
            inspect_command_start,
        )
        inspect_command_block = source[inspect_command_start:inspect_command_end]
        forbidden_symbols = (
            "--caller-plugin-id",
            "--capability-name",
            "--provider-id",
            "--payload-json",
            "--risk-class",
            "--actor-id",
            "grant_permission(",
            "revoke_permission(",
            "invoke_capability_provider",
            "invoke_capability_from_local_http",
            "reserve_command_idempotency",
            "Idempotency-Key",
        )

        offenders = [symbol for symbol in forbidden_symbols if symbol in inspect_command_block]

        self.assertEqual(offenders, [])
        self.assertIn(
            "func=run_permission_prompts_inspect_system_gate",
            inspect_command_block,
        )

        tree = ast.parse(source)
        runner = find_function_definition(tree, "run_permission_prompts_inspect_system_gate")
        self.assertIsNotNone(runner)
        assert runner is not None
        runner_source = ast.get_source_segment(source, runner)
        self.assertIsNotNone(runner_source)
        assert runner_source is not None
        self.assertIn(
            "inspect_system_permission_gate_promptability(",
            runner_source,
        )

    def test_permission_recovery_cli_is_fixed_subject_without_generic_controls(self) -> None:
        cli_path = PACKAGE_ROOT / "app" / "cli" / "commands" / "agentic" / "capabilities.py"
        source = cli_path.read_text(encoding="utf-8")
        tree = ast.parse(source)
        build_parser = find_function_definition(tree, "register_permission_and_capability_parsers")
        self.assertIsNotNone(build_parser)
        assert build_parser is not None

        recover_parser_names = {"permission_prompts_recover_parser"}

        def is_recover_parser_reference(node: ast.AST) -> bool:
            return isinstance(node, ast.Name) and node.id in recover_parser_names

        def parser_reference_assignment_value(node: ast.AST) -> bool:
            return is_recover_parser_reference(node)

        def is_recover_parser_creation_call(node: ast.AST) -> bool:
            return (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr == "add_parser"
                and isinstance(node.func.value, ast.Name)
                and node.func.value.id == "permission_prompt_subcommands"
                and tuple(literal_string(argument) for argument in node.args)
                == ("recover-system-gate",)
            )

        parser_creation_assignments = []
        for node in ast.walk(build_parser):
            assignment = assignment_targets_and_value(node)
            if assignment is None:
                continue
            _, assignment_value = assignment
            if assignment_value is not None and is_recover_parser_creation_call(assignment_value):
                parser_creation_assignments.append(node)

        self.assertEqual(len(parser_creation_assignments), 1)
        parser_creation_assignment = parser_creation_assignments[0]
        parser_creation_assignment_parts = assignment_targets_and_value(parser_creation_assignment)
        self.assertIsNotNone(parser_creation_assignment_parts)
        assert parser_creation_assignment_parts is not None
        parser_creation_targets, parser_creation_value = parser_creation_assignment_parts
        self.assertEqual(parser_creation_targets, ("permission_prompts_recover_parser",))
        self.assertIsInstance(parser_creation_value, ast.Call)
        assert isinstance(parser_creation_value, ast.Call)
        self.assertIsInstance(parser_creation_value.func, ast.Attribute)
        assert isinstance(parser_creation_value.func, ast.Attribute)
        self.assertIsInstance(parser_creation_value.func.value, ast.Name)
        assert isinstance(parser_creation_value.func.value, ast.Name)
        self.assertEqual(
            parser_creation_value.func.value.id,
            "permission_prompt_subcommands",
        )
        self.assertEqual(parser_creation_value.func.attr, "add_parser")
        self.assertEqual(
            tuple(literal_string(argument) for argument in parser_creation_value.args),
            ("recover-system-gate",),
        )
        parser_creation_keyword_names = tuple(
            keyword.arg for keyword in parser_creation_value.keywords
        )
        self.assertEqual(
            [
                keyword_name
                for keyword_name in parser_creation_keyword_names
                if keyword_name not in {"help", "description"}
            ],
            [],
        )
        parser_creation_position = ast_node_position(parser_creation_assignment)

        def call_uses_recover_parser_argument(node: ast.Call) -> bool:
            return any(is_recover_parser_reference(argument) for argument in node.args) or any(
                is_recover_parser_reference(keyword.value) for keyword in node.keywords
            )

        parser_control_calls = []
        for node in sorted(ast.walk(build_parser), key=ast_node_position):
            if ast_node_position(node) <= parser_creation_position:
                continue
            assignment = assignment_targets_and_value(node)
            if assignment is not None:
                assignment_targets, assignment_value = assignment
                if assignment_value is not None and parser_reference_assignment_value(
                    assignment_value
                ):
                    for alias_name in assignment_targets:
                        if alias_name in recover_parser_names:
                            continue
                        recover_parser_names.add(alias_name)
                        parser_control_calls.append(
                            (
                                node.lineno,
                                node.col_offset,
                                ("alias", alias_name),
                            )
                        )
                continue
            if not isinstance(node, ast.Call):
                continue
            if isinstance(node.func, ast.Name) and call_uses_recover_parser_argument(node):
                parser_control_calls.append(
                    (
                        node.lineno,
                        node.col_offset,
                        ("helper", node.func.id),
                    )
                )
                continue
            if not (
                isinstance(node.func, ast.Attribute)
                and is_recover_parser_reference(node.func.value)
            ):
                continue
            if node.func.attr == "set_defaults":
                continue
            if node.func.attr == "add_argument":
                parser_control_calls.append(
                    (
                        node.lineno,
                        node.col_offset,
                        (
                            "add_argument",
                            tuple(
                                argument_value
                                for argument in node.args
                                if (argument_value := literal_string(argument)) is not None
                                if argument_value.startswith("-")
                            ),
                            {
                                keyword.arg: ast.unparse(keyword.value) for keyword in node.keywords
                            }.get("default"),
                            tuple(
                                sorted(
                                    "<dynamic>" if keyword.arg is None else keyword.arg
                                    for keyword in node.keywords
                                    if keyword.arg not in {"default", "help"}
                                )
                            ),
                        ),
                    )
                )
                continue
            parser_control_calls.append(
                (
                    node.lineno,
                    node.col_offset,
                    ("method", node.func.attr),
                )
            )

        self.assertEqual(
            tuple(control_call for _, _, control_call in sorted(parser_control_calls)),
            (
                ("helper", "add_home_argument"),
                ("helper", "add_plugin_source_roots_argument"),
                ("add_argument", ("--actor-id",), "None", ()),
            ),
        )

        set_defaults_calls = tuple(
            node
            for node in ast.walk(build_parser)
            if isinstance(node, ast.Call)
            if isinstance(node.func, ast.Attribute)
            if node.func.attr == "set_defaults"
            if is_recover_parser_reference(node.func.value)
        )
        self.assertEqual(len(set_defaults_calls), 1)
        set_defaults_call = set_defaults_calls[0]
        self.assertEqual(set_defaults_call.args, [])
        self.assertEqual(
            tuple(
                (keyword.arg, ast.unparse(keyword.value)) for keyword in set_defaults_call.keywords
            ),
            (("func", "run_permission_prompts_recover_system_gate"),),
        )

        forbidden_cli_args = (
            "--caller-plugin-id",
            "--capability-name",
            "--provider-id",
            "--payload-json",
            "--risk-class",
            "--source-surface",
            "--prompt-id",
            "--request-id",
            "--idempotency-key",
        )
        parser_option_strings = tuple(
            option_string
            for _, _, control_call in parser_control_calls
            if control_call[0] == "add_argument"
            for option_string in control_call[1]
        )
        self.assertEqual(
            [arg for arg in forbidden_cli_args if arg in parser_option_strings],
            [],
        )

        runner = find_function_definition(tree, "run_permission_prompts_recover_system_gate")
        self.assertIsNotNone(runner)
        assert runner is not None
        self.assertEqual(tuple(arg.arg for arg in runner.args.kwonlyargs), ("storage_provider",))
        self.assertEqual(tuple(map(ast.unparse, runner.args.kw_defaults)), ("None",))
        runner_source = ast.get_source_segment(source, runner)
        self.assertIsNotNone(runner_source)
        assert runner_source is not None
        self.assertIn("recover_system_permission_gate_prompt(", runner_source)
        service_calls = tuple(
            node
            for node in ast.walk(runner)
            if isinstance(node, ast.Call)
            if isinstance(node.func, ast.Name)
            if node.func.id == "recover_system_permission_gate_prompt"
        )
        self.assertEqual(len(service_calls), 1)
        service_call = service_calls[0]
        self.assertEqual(service_call.args, [])
        service_keyword_values = {
            keyword.arg: ast.unparse(keyword.value) for keyword in service_call.keywords
        }
        self.assertEqual(
            service_keyword_values,
            {
                "home": "args.home",
                "storage_provider": "storage_provider",
                "plugin_source_roots": "plugin_source_roots_from_args(args)",
                "command_origin": "LOCAL_CLI_COMMAND_ORIGIN",
                "actor_id": "args.actor_id",
            },
        )
