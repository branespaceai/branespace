from __future__ import annotations

import ast
import re
from collections.abc import Iterable

from tests.support.architecture.http_routes import (
    route_call_path,
    router_call_methods,
    source_http_router_names,
)
from tests.support.architecture.paths import (
    cached_ast_walk,
    cached_python_ast,
    cached_python_ast_and_walk,
)


def find_function_definition(
    tree: ast.AST, name: str
) -> ast.FunctionDef | ast.AsyncFunctionDef | None:
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef) and node.name == name:
            return node
    return None


def source_without_function_symbols(
    source: str,
    function_name: str,
    symbols: Iterable[str],
) -> str:
    function = find_function_definition(cached_python_ast(source), function_name)
    if function is None:
        return source

    function_source = ast.get_source_segment(source, function)
    if function_source is None:
        return source

    cleaned_function_source = function_source
    for symbol in symbols:
        cleaned_function_source = cleaned_function_source.replace(symbol, "")

    return source.replace(function_source, cleaned_function_source, 1)


def source_without_functions_symbols(
    source: str,
    function_names: Iterable[str],
    symbols: Iterable[str],
) -> str:
    tree = cached_python_ast(source)
    function_sources = []
    for function_name in function_names:
        function = find_function_definition(tree, function_name)
        if function is None:
            continue
        function_source = ast.get_source_segment(source, function)
        if function_source is None:
            continue
        function_sources.append(function_source)

    for function_source in function_sources:
        cleaned_function_source = function_source
        for symbol in symbols:
            cleaned_function_source = cleaned_function_source.replace(symbol, "")
        source = source.replace(function_source, cleaned_function_source, 1)

    return source


def source_without_trusted_local_conversation_cli_blocks(source: str) -> str:
    source = source_without_functions_symbols(
        source,
        (
            "register_conversation_parsers",
            "run_conversations_create_text_message",
            "run_conversations_append_text_message",
            "run_conversations_append_capability_result_message",
            "run_conversations_list",
            "run_conversations_inspect",
            "run_conversations_message_inspect",
            "run_conversations_provenance_message",
            "run_conversations_provenance_invocation",
            "run_conversations_provenance_capability_result_message",
            "run_conversations_provenance_capability_invocation",
            "run_conversations_causality_model_request",
            "run_conversations_causality_capability_request",
            "run_conversations_turn_step_inspect",
            "run_conversations_window",
            "run_conversations_model_turn",
            "run_conversations_context_model_turn",
            "run_conversations_context_preview",
            "run_conversations_main_ensure",
            "run_conversations_main_inspect",
            "run_conversations_main_window",
            "print_text_message_creation_result",
            "print_text_message_append_result",
            "print_capability_result_message_append_result",
            "print_conversation_list_result",
            "print_conversation_inspect_result",
            "print_message_inspect_result",
            "print_message_model_provenance_result",
            "print_model_invocation_message_links_result",
            "provenance_relation_payload",
            "print_message_capability_result_provenance_result",
            "print_capability_invocation_message_links_result",
            "capability_result_provenance_relation_payload",
            "print_model_invocation_capability_request_links_result",
            "print_capability_invocation_model_request_links_result",
            "model_capability_request_relation_payload",
            "print_turn_step_chain_inspect_result",
            "capability_invocation_trace_event_payload",
            "print_conversation_message_window_result",
            "print_conversation_model_turn_result",
            "print_context_bound_conversation_model_turn_result",
            "print_context_preview_result",
            "print_local_main_conversation_result",
            "print_local_main_conversation_window_result",
            "conversation_window_messages_to_json",
        ),
        {
            "capability_invocation_trace_event_id",
            "conversation_id",
            "follow_up_model_invocation_event_id",
            "message_id",
            "model_invocation_event_id",
            "trace_event_id",
        },
    )

    parser_start_marker = "    conversations_parser = subcommands.add_parser("
    parser_end_marker = "    model_inference_parser = subcommands.add_parser("
    parser_start = source.find(parser_start_marker)
    parser_end = source.find(parser_end_marker, parser_start)
    if parser_start != -1 and parser_end != -1:
        source = source[:parser_start] + source[parser_end:]

    return source


def required_parser_options(source: str, *, parser_name: str) -> frozenset[str]:
    parser_option_pattern = re.compile(
        rf"{re.escape(parser_name)}\.add_argument\(\s*"
        r"(?P<quote>[\"'])(?P<option>--[A-Za-z0-9-]+)(?P=quote)"
        r"(?P<body>.*?)\n    \)",
        flags=re.DOTALL,
    )
    return frozenset(
        match.group("option")
        for match in parser_option_pattern.finditer(source)
        if "required=True" in match.group("body")
    )


def decorated_route_function(
    source: str,
    *,
    route_path: str,
    method: str,
) -> ast.FunctionDef | ast.AsyncFunctionDef | None:
    expected_method = method.casefold()
    tree, nodes = cached_python_ast_and_walk(source)
    router_names = source_http_router_names(tree)
    for node in nodes:
        if not isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
            continue
        for decorator in node.decorator_list:
            if not isinstance(decorator, ast.Call):
                continue
            if route_call_path(decorator) != route_path:
                continue
            if expected_method in router_call_methods(
                decorator,
                router_names=router_names,
            ):
                return node
    return None


def literal_string(node: ast.AST) -> str | None:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    return None


def ast_node_position(node: ast.AST) -> tuple[int, int]:
    return (getattr(node, "lineno", 0), getattr(node, "col_offset", 0))


def ast_node_position_before(left: ast.AST, right: ast.AST) -> bool:
    return ast_node_position(left) < ast_node_position(right)


def decorated_function_for_decorator(
    tree: ast.AST,
    decorator_call: ast.Call,
) -> ast.FunctionDef | ast.AsyncFunctionDef | None:
    for node in ast.walk(tree):
        if not isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
            continue
        for decorator in node.decorator_list:
            if decorator is decorator_call:
                return node
    return None


def attribute_call_matches(node: ast.Call, *, receiver: str, attribute: str) -> bool:
    return (
        isinstance(node.func, ast.Attribute)
        and node.func.attr == attribute
        and isinstance(node.func.value, ast.Name)
        and node.func.value.id == receiver
    )


def node_line_number(node: ast.AST) -> int:
    return getattr(node, "lineno", 0)


def first_attribute_call_line(
    node: ast.AST,
    *,
    receiver: str,
    attribute: str,
) -> int | None:
    call_lines = tuple(
        node_line_number(child)
        for child in ast.walk(node)
        if isinstance(child, ast.Call)
        if attribute_call_matches(child, receiver=receiver, attribute=attribute)
    )
    if not call_lines:
        return None
    return min(call_lines)


def first_if_node(node: ast.AST, expected_test_source: str) -> ast.If | None:
    for child in ast.walk(node):
        if isinstance(child, ast.If) and ast.unparse(child.test) == expected_test_source:
            return child
    return None


def if_body_raises_http_status(node: ast.If, status_code: int) -> bool:
    for statement in node.body:
        if not isinstance(statement, ast.Raise) or statement.exc is None:
            continue
        if not isinstance(statement.exc, ast.Call):
            continue
        if ast.unparse(statement.exc.func) != "HTTPException":
            continue
        for keyword in statement.exc.keywords:
            if keyword.arg == "status_code" and ast.unparse(keyword.value) == str(status_code):
                return True
    return False


def first_direct_assignment(
    function: ast.FunctionDef | ast.AsyncFunctionDef,
    target_name: str,
) -> tuple[ast.stmt, ast.AST] | None:
    for statement in function.body:
        targets_and_value = assignment_targets_and_value(statement)
        if targets_and_value is None:
            continue
        targets, value = targets_and_value
        if target_name in targets and value is not None:
            return (statement, value)
    return None


def assigned_name_targets(node: ast.AST) -> tuple[str, ...]:
    if isinstance(node, ast.Name):
        return (node.id,)
    if isinstance(node, ast.Tuple | ast.List):
        return tuple(name for element in node.elts for name in assigned_name_targets(element))
    return ()


def assignment_targets_and_value(
    node: ast.AST,
) -> tuple[tuple[str, ...], ast.AST | None] | None:
    if isinstance(node, ast.Assign):
        return (
            tuple(
                target_name
                for target in node.targets
                for target_name in assigned_name_targets(target)
            ),
            node.value,
        )
    if isinstance(node, ast.AnnAssign):
        return (assigned_name_targets(node.target), node.value)
    return None


def called_function_name(node: ast.Call) -> str | None:
    if isinstance(node.func, ast.Name):
        return node.func.id
    if isinstance(node.func, ast.Attribute):
        return node.func.attr
    return None


def call_names(node: ast.AST) -> frozenset[str]:
    return frozenset(
        function_name
        for child in ast.walk(node)
        if isinstance(child, ast.Call)
        if (function_name := called_function_name(child)) is not None
    )


def response_class_blocks(source: str) -> tuple[tuple[str, str], ...]:
    blocks = []
    for node in cached_ast_walk(source):
        if not isinstance(node, ast.ClassDef) or not node.name.endswith("Response"):
            continue
        class_source = ast.get_source_segment(source, node)
        if class_source is not None:
            blocks.append((node.name, class_source))
    return tuple(blocks)


def _call_callee_name(call: ast.Call) -> str | None:
    if isinstance(call.func, ast.Name):
        return call.func.id
    if isinstance(call.func, ast.Attribute):
        return call.func.attr
    return None


def _literal_string_sequence(node: ast.AST) -> tuple[str, ...] | None:
    if not isinstance(node, ast.Tuple | ast.List):
        return None
    values = []
    for item in node.elts:
        if not isinstance(item, ast.Constant) or not isinstance(item.value, str):
            return None
        values.append(item.value)
    return tuple(values)


REQUIRED_KEYWORD_ONLY_DEFAULT = object()


def _keyword_only_default_marker(default: ast.expr | None) -> object:
    if default is None:
        return REQUIRED_KEYWORD_ONLY_DEFAULT
    if isinstance(default, ast.Constant):
        return default.value
    return ast.unparse(default)
