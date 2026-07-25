from __future__ import annotations

import ast
import json
import re
import tempfile
import tomllib
import unittest
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
PACKAGE_ROOT = PROJECT_ROOT / "branespace"
SHELL_WEB_ROOT = PROJECT_ROOT / "shell" / "web"
SHELL_WEB_SRC_ROOT = SHELL_WEB_ROOT / "src"
SHELL_WEB_PACKAGE_JSON = SHELL_WEB_ROOT / "package.json"
PERMISSION_GRANT_AUDIT_ROUTE = "/permission-grants/audit"
PERMISSION_DECISION_ROUTE = "/permission-decisions/inspect"
PERMISSION_PROMPTABILITY_ROUTE = "/permission-promptability/system-gate"
MUTATING_HTTP_METHODS = ("post", "put", "patch", "delete")
ADR_074_CONNECTION_MUTATION_ROUTE_METHODS = frozenset(
    {
        ("/connections", "post"),
        ("/connections/{connection_id}", "put"),
        ("/connections/{connection_id}/disable", "post"),
        ("/connections/{connection_id}", "delete"),
        ("/connection-defaults/global", "put"),
    }
)
ADR_074_SECRET_ONBOARDING_MUTATION_ROUTE_METHODS = frozenset(
    {
        ("/secrets/store", "post"),
        ("/secrets/update", "post"),
        ("/secrets/delete", "post"),
        ("/connections/onboard", "post"),
    }
)
ADR_074_LOCAL_HTTP_MUTATION_ROUTE_METHODS = frozenset(
    (f"/api/v1{route_path}", method)
    for route_path, method in (
        ADR_074_CONNECTION_MUTATION_ROUTE_METHODS | ADR_074_SECRET_ONBOARDING_MUTATION_ROUTE_METHODS
    )
)
ADR_010_PROMPTABILITY_WEB_SHELL_FILES = frozenset(
    {
        "bridge/permissionPromptabilityClient.ts",
        "contracts/permissionPromptability.ts",
        "host/PermissionPromptabilityPanel.tsx",
        "host/ShellRoot.tsx",
        "styles/layout.css",
    }
)
WEB_SHELL_PERMISSION_RECOVERY_ROUTE = "/api/v1/permission-recovery/system-gate"
ADR_040_WEB_SHELL_RECOVERY_FILES = frozenset(
    {
        "bridge/permissionRecoveryClient.ts",
        "contracts/permissionRecovery.ts",
        "host/PermissionPromptabilityPanel.tsx",
        "styles/layout.css",
    }
)
ADR_040_INTERACTION_TEST = "host/PermissionPromptabilityPanel.interaction.test.tsx"
ADR_075_PROVIDER_RUNTIME_FORBIDDEN_PREFIXES = (
    "openai",
    "anthropic",
    "google",
    "slack_sdk",
    "ollama",
    "brave",
    "importlib",
    "runpy",
    "subprocess",
    "branespace.app.services.plugin_runtime",
    "branespace.app.runtime.plugin_loader",
)
ADR_074_PROVIDER_SDK_FORBIDDEN_PREFIXES = tuple(
    prefix
    for prefix in ADR_075_PROVIDER_RUNTIME_FORBIDDEN_PREFIXES
    if prefix
    not in {
        "importlib",
        "runpy",
        "subprocess",
        "branespace.app.services.plugin_runtime",
        "branespace.app.runtime.plugin_loader",
    }
)
ADR_075_CONCRETE_VAULT_FORBIDDEN_PREFIXES = (
    "branespace.bootstrap.adapters.secrets",
    "branespace.kernel.ports.secrets",
    "branespace.kernel.services.secrets",
    "keyring",
    "secretstorage",
    "win32cred",
)
ADR_075_TOP_LEVEL_PLUGIN_FORBIDDEN_PREFIXES = ("plugins", "branespace.plugins")
CONTEXT_ASSEMBLY_ROLE_CAPABILITY_NAMES = frozenset(
    {
        "context.contributor",
        "context.filter",
        "context.scorer",
        "context.ranker",
        "context.packer",
        "context.compactor",
        "context.composer",
        "context.auditor",
    }
)
SQLITE_DATABASE_CALL_MARKERS = (
    ".execute(",
    ".executemany(",
    ".executescript(",
)
SQLITE_SQL_LITERAL_PATTERN = re.compile(
    r"^\s*(?:SELECT|INSERT\s+INTO|UPDATE|DELETE\s+FROM|CREATE\s+TABLE|ALTER\s+TABLE|"
    r"DROP\s+TABLE|PRAGMA|BEGIN\s+IMMEDIATE|COMMIT|ROLLBACK)\b",
    flags=re.MULTILINE,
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
    function = find_function_definition(ast.parse(source), function_name)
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
    tree = ast.parse(source)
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


def python_source_and_plugin_manifest_files_under(root: Path) -> tuple[Path, ...]:
    if not root.exists():
        return ()
    return tuple(
        sorted(
            path
            for path in root.rglob("*")
            if path.is_file()
            and "__pycache__" not in path.parts
            and (path.suffix == ".py" or path.name == "plugin.json")
        )
    )


def shell_web_source_map(*, include_tests: bool = False) -> dict[str, str]:
    return {
        str(path.relative_to(SHELL_WEB_SRC_ROOT)): path.read_text(encoding="utf-8")
        for path in sorted(SHELL_WEB_SRC_ROOT.rglob("*"))
        if path.suffix in {".ts", ".tsx", ".js", ".jsx", ".css", ".scss"}
        if include_tests or not shell_web_is_test_source(path)
    }


def shell_web_is_test_source(path: Path) -> bool:
    return ".test." in path.name or ".spec." in path.name


def shell_web_required_source(sources: Mapping[str, str], relative_path: str) -> str:
    try:
        return sources[relative_path]
    except KeyError:
        raise FileNotFoundError(SHELL_WEB_SRC_ROOT / relative_path) from None


def shell_web_package_json() -> Mapping[str, object]:
    return json.loads(SHELL_WEB_PACKAGE_JSON.read_text(encoding="utf-8"))


def shell_web_files_containing(sources: Mapping[str, str], symbol: str) -> tuple[str, ...]:
    return tuple(
        relative_path for relative_path, source in sorted(sources.items()) if symbol in source
    )


def shell_web_files_containing_case_insensitive(
    sources: Mapping[str, str], symbol: str
) -> tuple[str, ...]:
    normalized_symbol = symbol.casefold()
    return tuple(
        relative_path
        for relative_path, source in sorted(sources.items())
        if normalized_symbol in source.casefold()
    )


def shell_web_files_containing_header_key(
    sources: Mapping[str, str],
    header_name: str,
) -> tuple[str, ...]:
    header_pattern = re.compile(
        rf"(?:"
        rf"[\"']{re.escape(header_name)}[\"']"
        rf"|\b{re.escape(header_name)}\s*:"
        rf"|headers\.(?:set|append)\(\s*[\"']{re.escape(header_name)}[\"']"
        rf"|new\s+Headers\s*\([^)]*[\"']{re.escape(header_name)}[\"']"
        rf")",
        flags=re.IGNORECASE,
    )
    return tuple(
        relative_path
        for relative_path, source in sorted(sources.items())
        if header_pattern.search(source)
    )


def shell_web_function_option_names(source: str, function_name: str) -> frozenset[str]:
    match = re.search(
        rf"\bfunction\s+{re.escape(function_name)}\s*\(\s*options\s*:\s*\{{"
        r"(?P<options>.*?)\}\s*\)",
        source,
        flags=re.DOTALL,
    )
    if match is None:
        raise AssertionError(f"{function_name} must expose a typed options object")

    return frozenset(
        option_match.group("name")
        for option_match in re.finditer(
            r"\b(?P<name>[A-Za-z][A-Za-z0-9_]*)\??\s*:",
            match.group("options"),
        )
    )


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


def permission_audit_route_method_count(source: str, method: str) -> int:
    return route_method_count(
        source,
        route_path=PERMISSION_GRANT_AUDIT_ROUTE,
        method=method,
    )


def permission_audit_mutation_route_registration_count(source: str) -> int:
    return mutation_route_registration_count(
        source,
        route_path=PERMISSION_GRANT_AUDIT_ROUTE,
    )


def permission_audit_route_method_sets(source: str) -> tuple[frozenset[str], ...]:
    return route_method_sets(source, route_path=PERMISSION_GRANT_AUDIT_ROUTE)


def route_method_count(source: str, *, route_path: str, method: str) -> int:
    expected_method = method.casefold()
    return sum(
        1
        for methods in route_method_sets(source, route_path=route_path)
        if expected_method in methods
    )


def mutation_route_registration_count(source: str, *, route_path: str) -> int:
    mutating_methods = frozenset(MUTATING_HTTP_METHODS)
    return sum(
        1
        for methods in route_method_sets(source, route_path=route_path)
        if methods & mutating_methods
    )


def route_method_sets(source: str, *, route_path: str) -> tuple[frozenset[str], ...]:
    tree = ast.parse(source)
    return tuple(
        methods
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        if route_call_path(node) == route_path
        if (methods := router_call_methods(node))
    )


def registered_route_paths_containing(source: str, route_path_substring: str) -> tuple[str, ...]:
    tree = ast.parse(source)
    return tuple(
        route_path
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        if router_call_methods(node)
        if (route_path := route_call_path(node)) is not None
        if route_path_substring in route_path
    )


def connection_route_mutation_offenders(
    path: Path,
    source: str,
    *,
    allowed_routes: Iterable[tuple[str, str]] = (),
) -> list[str]:
    mutating_methods = set(MUTATING_HTTP_METHODS)
    allowed_route_methods = frozenset(allowed_routes)
    offenders = []
    for route_path in registered_route_paths_containing(source, "connections"):
        route_mutating_methods = sorted(
            method
            for methods in route_method_sets(source, route_path=route_path)
            for method in methods & mutating_methods
            if (route_path, method) not in allowed_route_methods
        )
        if route_mutating_methods:
            offenders.append(
                f"{display_path(path)} registers mutating connection route "
                f"{route_path} with {','.join(route_mutating_methods)}"
            )
    return offenders


def mutating_route_path_offenders(
    path: Path,
    source: str,
    *,
    route_prefixes: Iterable[str],
    label: str,
    allowed_routes: Iterable[tuple[str, str]] = (),
) -> list[str]:
    mutating_methods = set(MUTATING_HTTP_METHODS)
    allowed_route_methods = frozenset(allowed_routes)
    offenders = []
    matched_route_paths = tuple(
        dict.fromkeys(
            route_path
            for route_prefix in route_prefixes
            for route_path in registered_route_paths_containing(source, route_prefix)
            if route_path == route_prefix or route_path.startswith(f"{route_prefix}/")
        )
    )
    for route_path in matched_route_paths:
        route_mutating_methods = sorted(
            method
            for methods in route_method_sets(source, route_path=route_path)
            for method in methods & mutating_methods
            if (route_path, method) not in allowed_route_methods
        )
        if route_mutating_methods:
            offenders.append(
                f"{display_path(path)} registers mutating {label} route "
                f"{route_path} with {','.join(route_mutating_methods)}"
            )
    return offenders


def nonliteral_registered_route_path_lines(source: str) -> tuple[int, ...]:
    tree = ast.parse(source)
    return tuple(
        node.lineno
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        if router_call_methods(node)
        if route_call_path(node) is None
    )


def nonliteral_registered_route_method_lines(source: str) -> tuple[int, ...]:
    tree = ast.parse(source)
    return tuple(
        node.lineno
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        if route_call_has_standard_receiver(node)
        if route_call_has_route_path_argument(node)
        if route_call_has_nonliteral_methods(node)
    )


def route_call_has_standard_receiver(node: ast.Call) -> bool:
    if not isinstance(node.func, ast.Attribute):
        return False
    if node.func.attr.casefold() not in {"get", *MUTATING_HTTP_METHODS} | {
        "api_route",
        "add_api_route",
    }:
        return False
    return isinstance(node.func.value, ast.Name) and node.func.value.id == "router"


def route_call_has_nonliteral_methods(node: ast.Call) -> bool:
    if not isinstance(node.func, ast.Attribute):
        return False
    if node.func.attr.casefold() not in {"api_route", "add_api_route"}:
        return False
    return any(
        keyword.arg == "methods" and not route_methods_are_literal(keyword.value)
        for keyword in node.keywords
    )


def route_methods_are_literal(node: ast.AST) -> bool:
    if literal_string(node) is not None:
        return True
    if not isinstance(node, ast.List | ast.Tuple | ast.Set):
        return False
    return all(literal_string(element) is not None for element in node.elts)


def nonstandard_route_receiver_lines(source: str) -> tuple[int, ...]:
    tree = ast.parse(source)
    return tuple(
        node.lineno
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        if route_call_uses_nonstandard_receiver(node)
    )


def lower_level_router_route_lines(source: str) -> tuple[int, ...]:
    tree = ast.parse(source)
    return tuple(
        node.lineno
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        if isinstance(node.func, ast.Attribute)
        if node.func.attr == "route"
        if isinstance(node.func.value, ast.Name)
        if node.func.value.id == "router"
        if route_call_has_route_path_argument(node)
    )


def route_call_uses_nonstandard_receiver(node: ast.Call) -> bool:
    if not isinstance(node.func, ast.Attribute):
        return False
    if node.func.attr.casefold() not in {"get", *MUTATING_HTTP_METHODS} | {
        "api_route",
        "add_api_route",
    }:
        return False
    if not isinstance(node.func.value, ast.Name):
        return False
    if node.func.value.id == "router":
        return False
    return route_call_has_route_path_argument(node)


def route_call_has_route_path_argument(node: ast.Call) -> bool:
    if node.args:
        return route_argument_is_route_path(node.args[0])
    return any(
        keyword.arg == "path" and route_argument_is_route_path(keyword.value)
        for keyword in node.keywords
    )


def route_argument_is_route_path(node: ast.AST) -> bool:
    route_path = literal_string(node)
    if route_path is None:
        return True
    return route_path.startswith("/")


def decorated_route_function(
    source: str,
    *,
    route_path: str,
    method: str,
) -> ast.FunctionDef | ast.AsyncFunctionDef | None:
    expected_method = method.casefold()
    tree = ast.parse(source)
    for node in ast.walk(tree):
        if not isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef):
            continue
        for decorator in node.decorator_list:
            if not isinstance(decorator, ast.Call):
                continue
            if route_call_path(decorator) != route_path:
                continue
            if expected_method in router_call_methods(decorator):
                return node
    return None


def route_call_path(node: ast.Call) -> str | None:
    if node.args:
        positional_path = literal_string(node.args[0])
        if positional_path is not None:
            return positional_path

    for keyword in node.keywords:
        if keyword.arg == "path":
            return literal_string(keyword.value)

    return None


def router_call_methods(node: ast.Call) -> frozenset[str]:
    if not isinstance(node.func, ast.Attribute):
        return frozenset()
    if not isinstance(node.func.value, ast.Name) or node.func.value.id != "router":
        return frozenset()

    method = node.func.attr.casefold()
    if method in {"get", *MUTATING_HTTP_METHODS}:
        return frozenset((method,))
    if method in {"api_route", "add_api_route"}:
        return api_route_methods(node)
    return frozenset()


def api_route_methods(node: ast.Call) -> frozenset[str]:
    for keyword in node.keywords:
        if keyword.arg == "methods":
            return literal_method_values(keyword.value)
    return frozenset(("get",))


def literal_method_values(node: ast.AST) -> frozenset[str]:
    method = literal_string(node)
    if method is not None:
        return frozenset((method.casefold(),))

    if not isinstance(node, ast.List | ast.Tuple | ast.Set):
        return frozenset()

    return frozenset(
        method.casefold()
        for element in node.elts
        if (method := literal_string(element)) is not None
    )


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


def http_router_prefix(tree: ast.AST) -> str:
    for node in ast.walk(tree):
        if not isinstance(node, ast.Assign):
            continue
        if not any(
            isinstance(target, ast.Name) and target.id == "router" for target in node.targets
        ):
            continue
        if not isinstance(node.value, ast.Call):
            continue
        if called_function_name(node.value) != "APIRouter":
            continue
        for keyword in node.value.keywords:
            if keyword.arg == "prefix" and (prefix := literal_string(keyword.value)) is not None:
                return prefix
    return ""


def registered_http_route_path_methods(path: Path) -> frozenset[tuple[str, str]]:
    source = path.read_text(encoding="utf-8")
    tree = ast.parse(source)
    prefix = http_router_prefix(tree)
    route_methods: set[tuple[str, str]] = set()

    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        route_path = route_call_path(node)
        methods = router_call_methods(node)
        if route_path is None or not methods:
            continue
        full_route_path = f"{prefix}{route_path}"
        route_methods.update((full_route_path, method) for method in methods)

    return frozenset(route_methods)


def registered_http_mutating_route_path_methods(path: Path) -> frozenset[tuple[str, str]]:
    return frozenset(
        (route_path, method)
        for route_path, method in registered_http_route_path_methods(path)
        if method in MUTATING_HTTP_METHODS
    )


def response_class_blocks(source: str) -> tuple[tuple[str, str], ...]:
    tree = ast.parse(source)
    blocks = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.ClassDef) or not node.name.endswith("Response"):
            continue
        class_source = ast.get_source_segment(source, node)
        if class_source is not None:
            blocks.append((node.name, class_source))
    return tuple(blocks)


class FastApiRouteGuardPatternTests(unittest.TestCase):
    def test_registered_route_paths_containing_matches_positional_and_path_keyword_routes(
        self,
    ) -> None:
        source = "\n".join(
            (
                '@router.get("/promptability")',
                "def positional() -> None:",
                "    pass",
                "@router.get(",
                '    path="/permissions/promptability",',
                ")",
                "def keyword() -> None:",
                "    pass",
                '@router.get("/permission-decisions/inspect")',
                "def unrelated() -> None:",
                "    pass",
            )
        )

        self.assertEqual(
            registered_route_paths_containing(source, "promptability"),
            ("/promptability", "/permissions/promptability"),
        )

    def test_permission_audit_get_route_count_accepts_positional_and_path_keyword(
        self,
    ) -> None:
        source = "\n".join(
            (
                '@router.get("/permission-grants/audit")',
                "def positional() -> None:",
                "    pass",
                "@router.get(",
                '    path="/permission-grants/audit",',
                ")",
                "def keyword() -> None:",
                "    pass",
            )
        )

        self.assertEqual(permission_audit_route_method_count(source, "get"), 2)

    def test_nonliteral_registered_route_path_lines_flags_constant_route_paths(
        self,
    ) -> None:
        source = "\n".join(
            (
                'PROMPTABILITY_PATH = "/permission-promptability/system-gate"',
                "@router.post(PROMPTABILITY_PATH)",
                "def constant_decorator() -> None:",
                "    pass",
                "router.add_api_route(",
                "    path=PROMPTABILITY_PATH,",
                "    endpoint=constant_call,",
                '    methods=["DELETE"],',
                ")",
                '@router.get("/permission-promptability/system-gate")',
                "def literal_decorator() -> None:",
                "    pass",
            )
        )

        self.assertEqual(nonliteral_registered_route_path_lines(source), (2, 5))

    def test_nonliteral_registered_route_method_lines_flags_dynamic_methods(
        self,
    ) -> None:
        source = "\n".join(
            (
                'METHODS = ["POST"]',
                '@router.api_route("/permission-promptability/system-gate", methods=METHODS)',
                "def dynamic_decorator() -> None:",
                "    pass",
                "router.add_api_route(",
                '    path="/permission-promptability/system-gate",',
                "    endpoint=dynamic_call,",
                "    methods=METHODS,",
                ")",
                '@router.api_route("/permission-promptability/system-gate", methods=["GET"])',
                "def literal_decorator() -> None:",
                "    pass",
                "router.add_api_route(",
                '    path="/permission-promptability/system-gate",',
                "    endpoint=default_get_call,",
                ")",
            )
        )

        self.assertEqual(nonliteral_registered_route_method_lines(source), (2, 5))

    def test_nonstandard_route_receiver_lines_flags_route_receiver_aliases(
        self,
    ) -> None:
        source = "\n".join(
            (
                'PROMPTABILITY_PATH = "/permission-promptability/system-gate"',
                'permission_router.get("/promptability")',
                "permission_router.post(PROMPTABILITY_PATH)",
                "permission_router.add_api_route(",
                "    path=PROMPTABILITY_PATH,",
                "    endpoint=constant_call,",
                '    methods=["DELETE"],',
                ")",
                '@router.get("/permission-promptability/system-gate")',
                "def literal_decorator() -> None:",
                "    pass",
                'error.get("type", "value_error")',
            )
        )

        self.assertEqual(nonstandard_route_receiver_lines(source), (2, 3, 4))

    def test_permission_audit_mutation_routes_include_path_keyword_forms(
        self,
    ) -> None:
        source = "\n".join(
            (
                '@router.post("/permission-grants/audit")',
                "def post_positional() -> None:",
                "    pass",
                "@router.delete(",
                '    path="/permission-grants/audit",',
                ")",
                "def delete_keyword() -> None:",
                "    pass",
            )
        )

        self.assertEqual(
            permission_audit_route_method_count(source, "post")
            + permission_audit_route_method_count(source, "delete"),
            2,
        )

    def test_permission_audit_mutation_routes_include_path_keyword_after_other_keywords(
        self,
    ) -> None:
        source = "\n".join(
            (
                "@router.post(",
                "    response_model=object,",
                '    path="/permission-grants/audit",',
                ")",
                "def post_keyword_after_other_keyword() -> None:",
                "    pass",
            )
        )

        self.assertEqual(permission_audit_route_method_count(source, "post"), 1)

    def test_permission_audit_mutation_routes_include_api_route_registrations(
        self,
    ) -> None:
        source = "\n".join(
            (
                '@router.api_route("/permission-grants/audit", methods=["POST"])',
                "def api_route() -> None:",
                "    pass",
                "router.add_api_route(",
                '    path="/permission-grants/audit",',
                "    endpoint=delete_keyword,",
                '    methods=["DELETE"],',
                ")",
            )
        )

        self.assertEqual(permission_audit_mutation_route_registration_count(source), 2)

    def test_mutating_route_path_offenders_include_single_quotes_and_add_api_route(
        self,
    ) -> None:
        source = "\n".join(
            (
                "@router.post('/secrets')",
                "def post_secret() -> None:",
                "    pass",
                "router.add_api_route(",
                "    path='/connections/onboard',",
                "    endpoint=onboard,",
                "    methods=['PATCH'],",
                ")",
                "@router.get('/secrets')",
                "def read_secret() -> None:",
                "    pass",
            )
        )

        self.assertEqual(
            mutating_route_path_offenders(
                write_temporary_source(source),
                source,
                route_prefixes=("/secrets", "/connections/onboard"),
                label="secret lifecycle",
            ),
            [
                (
                    "architecture_helper_fixture.py registers mutating "
                    "secret lifecycle route /secrets with post"
                ),
                (
                    "architecture_helper_fixture.py registers mutating "
                    "secret lifecycle route /connections/onboard with patch"
                ),
            ],
        )

    def test_mutating_route_path_offenders_include_nested_routes(self) -> None:
        source = "\n".join(
            (
                '@router.delete("/secrets/{secret_ref}")',
                "def delete_secret() -> None:",
                "    pass",
                '@router.post("/connections/onboard/{connection_type_id}")',
                "def onboard_connection() -> None:",
                "    pass",
            )
        )

        self.assertEqual(
            mutating_route_path_offenders(
                write_temporary_source(source),
                source,
                route_prefixes=("/secrets", "/connections/onboard"),
                label="secret lifecycle",
            ),
            [
                (
                    "architecture_helper_fixture.py registers mutating "
                    "secret lifecycle route /secrets/{secret_ref} with delete"
                ),
                (
                    "architecture_helper_fixture.py registers mutating "
                    "secret lifecycle route /connections/onboard/{connection_type_id} "
                    "with post"
                ),
            ],
        )

    def test_permission_audit_mutation_routes_include_nested_calls_before_methods(
        self,
    ) -> None:
        source = "\n".join(
            (
                "router.add_api_route(",
                '    path="/permission-grants/audit",',
                "    endpoint=factory(),",
                '    methods=["DELETE"],',
                ")",
            )
        )

        self.assertEqual(permission_audit_mutation_route_registration_count(source), 1)

    def test_permission_audit_get_route_count_includes_read_only_api_route(
        self,
    ) -> None:
        source = "\n".join(
            (
                "@router.api_route(",
                '    path="/permission-grants/audit",',
                '    methods=["GET"],',
                ")",
                "def read_only_api_route() -> None:",
                "    pass",
            )
        )

        self.assertEqual(permission_audit_route_method_count(source, "get"), 1)

    def test_permission_audit_get_route_count_includes_api_route_default_get(
        self,
    ) -> None:
        source = "\n".join(
            (
                '@router.api_route("/permission-grants/audit")',
                "def default_get_api_route() -> None:",
                "    pass",
            )
        )

        self.assertEqual(permission_audit_route_method_count(source, "get"), 1)
        self.assertEqual(permission_audit_mutation_route_registration_count(source), 0)

    def test_permission_audit_get_route_count_includes_add_api_route_default_get(
        self,
    ) -> None:
        source = "\n".join(
            (
                "router.add_api_route(",
                '    path="/permission-grants/audit",',
                "    endpoint=default_get_route,",
                ")",
            )
        )

        self.assertEqual(permission_audit_route_method_count(source, "get"), 1)
        self.assertEqual(permission_audit_mutation_route_registration_count(source), 0)

    def test_generic_route_method_count_accepts_distinct_routes(self) -> None:
        source = "\n".join(
            (
                '@router.get("/permission-grants/audit")',
                "def audit() -> None:",
                "    pass",
                '@router.get("/permission-decisions/inspect")',
                "def decision() -> None:",
                "    pass",
                '@router.post("/permission-decisions/inspect")',
                "def decision_post() -> None:",
                "    pass",
            )
        )

        self.assertEqual(
            route_method_count(
                source,
                route_path=PERMISSION_GRANT_AUDIT_ROUTE,
                method="get",
            ),
            1,
        )
        self.assertEqual(
            route_method_count(
                source,
                route_path=PERMISSION_DECISION_ROUTE,
                method="get",
            ),
            1,
        )
        self.assertEqual(
            mutation_route_registration_count(
                source,
                route_path=PERMISSION_DECISION_ROUTE,
            ),
            1,
        )


class RuntimeLoadingSymbolReferenceTests(unittest.TestCase):
    def test_detects_importlib_import_module_alias_calls(self) -> None:
        source = "\n".join(
            (
                "import importlib as module_loader",
                "import importlib.util",
                "from importlib import import_module as load_module",
                "",
                "module_loader.import_module('example_plugin')",
                "importlib.import_module('example_plugin')",
                "load_module('example_plugin')",
            )
        )

        offenders = runtime_loading_symbol_references(write_temporary_source(source))

        self.assertIn(
            "architecture_helper_fixture.py calls importlib.import_module "
            "via module_loader.import_module on line 5",
            offenders,
        )
        self.assertIn(
            "architecture_helper_fixture.py calls importlib.import_module "
            "via importlib.import_module on line 6",
            offenders,
        )
        self.assertIn(
            "architecture_helper_fixture.py calls importlib.import_module "
            "via load_module on line 7",
            offenders,
        )

    def test_detects_dunder_import_and_runtime_process_modules(self) -> None:
        source = "\n".join(
            (
                "import runpy",
                "import subprocess as process_runner",
                "",
                "__import__('example_plugin')",
                "runpy.run_path('plugin.py')",
                "process_runner.run(['python', 'plugin.py'])",
                "runner = process_runner",
            )
        )

        offenders = runtime_loading_symbol_references(write_temporary_source(source))

        self.assertIn(
            "architecture_helper_fixture.py imports runpy on line 1",
            offenders,
        )
        self.assertIn(
            "architecture_helper_fixture.py imports subprocess on line 2",
            offenders,
        )
        self.assertIn(
            "architecture_helper_fixture.py calls __import__ on line 4",
            offenders,
        )
        self.assertIn(
            "architecture_helper_fixture.py references runpy on line 5",
            offenders,
        )
        self.assertIn(
            "architecture_helper_fixture.py references subprocess via process_runner on line 6",
            offenders,
        )
        self.assertIn(
            "architecture_helper_fixture.py references subprocess via process_runner on line 7",
            offenders,
        )


class ImportReferenceTests(unittest.TestCase):
    def test_permission_broker_decide_reference_finds_inline_and_retained_brokers(
        self,
    ) -> None:
        source = "\n".join(
            (
                "from branespace.kernel.services.permissions.broker import PermissionBroker",
                "",
                "PermissionBroker(active_capabilities=registry).decide(request)",
                "broker = PermissionBroker(active_capabilities=registry)",
                "broker.decide(request)",
                "broker.decide_for_provider(request, provider)",
            )
        )

        offenders = permission_broker_decide_references(write_temporary_source(source))

        self.assertEqual(
            offenders,
            (
                "architecture_helper_fixture.py calls PermissionBroker.decide on line 3",
                "architecture_helper_fixture.py calls PermissionBroker.decide on line 5",
            ),
        )

    def test_plugin_sibling_import_guard_uses_entrypoint_module_ownership(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            first = root / "first"
            second = root / "second"
            first.mkdir()
            second.mkdir()
            (first / "plugin.json").write_text(
                json.dumps(
                    {
                        "id": "fixture.first",
                        "entrypoints": {"python": "first_runtime:register"},
                    }
                ),
                encoding="utf-8",
            )
            (second / "plugin.json").write_text(
                json.dumps(
                    {
                        "id": "fixture.second",
                        "entrypoints": {"python": "second_runtime:register"},
                    }
                ),
                encoding="utf-8",
            )
            (first / "first_runtime.py").write_text(
                "import second_runtime\n",
                encoding="utf-8",
            )
            (second / "second_runtime.py").write_text("", encoding="utf-8")

            offenders = plugin_sibling_import_offenders(root)

        self.assertEqual(
            offenders,
            ("first/first_runtime.py imports sibling entrypoint module second_runtime on line 1",),
        )

    def test_normalized_dependency_name_handles_versions_extras_and_direct_references(
        self,
    ) -> None:
        self.assertEqual(normalized_dependency_name("httpx>=0.27"), "httpx")
        self.assertEqual(normalized_dependency_name("Anthropic[bedrock] ~= 1.0"), "anthropic")
        self.assertEqual(
            normalized_dependency_name("google.cloud.aiplatform>=1"),
            "google-cloud-aiplatform",
        )
        self.assertEqual(
            normalized_dependency_name("httpx @ https://example.invalid/httpx.whl"), "httpx"
        )
        self.assertEqual(normalized_dependency_name("httpx2"), "httpx2")

    def test_forbidden_import_prefix_can_allow_narrow_package(self) -> None:
        forbidden_roots = ("branespace.app.services",)
        allowed_roots = ("branespace.app.services.shell_authority_handoff",)

        self.assertFalse(
            imports_forbidden_prefix_unless_allowed(
                "branespace.app.services.shell_authority_handoff.commands",
                forbidden_roots,
                allowed_roots,
            )
        )
        self.assertTrue(
            imports_forbidden_prefix_unless_allowed(
                "branespace.app.services.plugins",
                forbidden_roots,
                allowed_roots,
            )
        )

    def test_import_references_include_import_from_member_names_and_lines(self) -> None:
        source = "\n".join(
            (
                "from branespace.app.services import plugin_runtime",
                "from branespace.app.services import *",
                "from branespace.app.services.plugin_runtime import commands",
            )
        )

        references = import_references(write_temporary_source(source))

        self.assertIn(
            ImportReference(
                module_name="branespace.app.services",
                lineno=1,
            ),
            references,
        )
        self.assertIn(
            ImportReference(
                module_name="branespace.app.services.plugin_runtime",
                lineno=1,
            ),
            references,
        )
        self.assertIn(
            ImportReference(
                module_name="branespace.app.services",
                lineno=2,
            ),
            references,
        )
        self.assertNotIn(
            ImportReference(
                module_name="branespace.app.services.*",
                lineno=2,
            ),
            references,
        )
        self.assertIn(
            ImportReference(
                module_name="branespace.app.services.plugin_runtime",
                lineno=3,
            ),
            references,
        )
        self.assertIn(
            ImportReference(
                module_name="branespace.app.services.plugin_runtime.commands",
                lineno=3,
            ),
            references,
        )

    def test_import_references_with_package_context_resolves_relative_imports(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as directory:
            package_root = Path(directory) / "branespace"
            source_path = (
                package_root / "app" / "services" / "shell_authority_handoff" / "commands.py"
            )
            source_path.parent.mkdir(parents=True)
            source_path.write_text(
                "\n".join(
                    (
                        "from .dtos import ShellAuthorityHandoffResult",
                        "from ..events import queries",
                    )
                ),
                encoding="utf-8",
            )

            references = import_references_with_package_context(source_path, package_root)

        self.assertIn(
            ImportReference(
                module_name="branespace.app.services.shell_authority_handoff.dtos",
                lineno=1,
            ),
            references,
        )
        self.assertIn(
            ImportReference(
                module_name=(
                    "branespace.app.services.shell_authority_handoff.dtos."
                    "ShellAuthorityHandoffResult"
                ),
                lineno=1,
            ),
            references,
        )
        self.assertIn(
            ImportReference(
                module_name="branespace.app.services.events",
                lineno=2,
            ),
            references,
        )
        self.assertIn(
            ImportReference(
                module_name="branespace.app.services.events.queries",
                lineno=2,
            ),
            references,
        )
        self.assertEqual(
            tuple(
                reference.module_name
                for reference in references
                if imports_forbidden_prefix_unless_allowed(
                    reference.module_name,
                    ("branespace.app.services",),
                    ("branespace.app.services.shell_authority_handoff",),
                )
            ),
            (
                "branespace.app.services.events",
                "branespace.app.services.events.queries",
            ),
        )

    def test_imported_module_names_resolves_relative_imports_under_package_root(self) -> None:
        source_path = PACKAGE_ROOT / "kernel" / "_architecture_relative_import_fixture.py"
        try:
            source_path.write_text(
                "from ..data_layer.sqlite import database\n",
                encoding="utf-8",
            )

            names = imported_module_names(source_path)
        finally:
            source_path.unlink(missing_ok=True)

        self.assertIn("branespace.data_layer.sqlite", names)

    def test_imported_module_names_includes_absolute_and_relative_import_from_members(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as directory:
            package_root = Path(directory) / "branespace"
            source_path = package_root / "kernel" / "services" / "fixture.py"
            source_path.parent.mkdir(parents=True)
            source_path.write_text(
                "from branespace import data_layer\nfrom ... import app\n",
                encoding="utf-8",
            )

            names = imported_module_names(source_path, package_root=package_root)

        self.assertIn("branespace.data_layer", names)
        self.assertIn("branespace.app", names)

    def test_kernel_boundary_rejects_import_from_member_bypasses(self) -> None:
        source_path = PACKAGE_ROOT / "kernel" / "_architecture_member_import_fixture.py"
        bypasses = (
            "from branespace import data_layer\n",
            "from .. import app\n",
        )
        try:
            for source in bypasses:
                with self.subTest(source=source):
                    source_path.write_text(source, encoding="utf-8")

                    with self.assertRaises(AssertionError):
                        ArchitectureBoundaryTests(
                            "test_kernel_does_not_import_concrete_layers"
                        ).test_kernel_does_not_import_concrete_layers()
        finally:
            source_path.unlink(missing_ok=True)

    def test_sqlite_boundary_rejects_raw_sql_literals_outside_data_layer(self) -> None:
        source_path = PACKAGE_ROOT / "app" / "_architecture_sql_fixture.py"
        try:
            source_path.write_text(
                'QUERY = "SELECT * FROM events"\n',
                encoding="utf-8",
            )

            with self.assertRaises(AssertionError):
                ArchitectureBoundaryTests(
                    "test_sqlite_code_lives_only_in_data_layer"
                ).test_sqlite_code_lives_only_in_data_layer()
        finally:
            source_path.unlink(missing_ok=True)

    def test_sqlite_boundary_rejects_raw_sql_literals_in_executable_plugin_sources(
        self,
    ) -> None:
        fixture_dir = PROJECT_ROOT / "plugins" / "_architecture_sql_fixture"
        source_path = fixture_dir / "runtime.py"
        try:
            fixture_dir.mkdir()
            source_path.write_text(
                'QUERY = "SELECT * FROM events"\n',
                encoding="utf-8",
            )

            with self.assertRaises(AssertionError):
                ArchitectureBoundaryTests(
                    "test_sqlite_code_lives_only_in_data_layer"
                ).test_sqlite_code_lives_only_in_data_layer()
        finally:
            source_path.unlink(missing_ok=True)
            fixture_dir.rmdir()

    def test_executable_plugin_source_guard_rejects_import_from_member_bypasses(
        self,
    ) -> None:
        fixture_dir = PROJECT_ROOT / "plugins" / "_architecture_coupling_fixture"
        source_path = fixture_dir / "runtime.py"
        try:
            fixture_dir.mkdir()
            source_path.write_text(
                "from branespace import app, data_layer\n",
                encoding="utf-8",
            )

            with self.assertRaises(AssertionError):
                ArchitectureBoundaryTests(
                    "test_executable_plugin_sources_do_not_import_app_or_data_layer"
                ).test_executable_plugin_sources_do_not_import_app_or_data_layer()
        finally:
            source_path.unlink(missing_ok=True)
            fixture_dir.rmdir()

    def test_executable_plugin_source_guard_rejects_dynamic_import_bypasses(self) -> None:
        fixture_dir = PROJECT_ROOT / "plugins" / "_architecture_dynamic_import_fixture"
        source_path = fixture_dir / "runtime.py"
        bypasses = (
            '__import__("branespace.data_layer")\n',
            'import importlib\nimportlib.import_module("branespace.app")\n',
        )
        try:
            fixture_dir.mkdir()
            for source in bypasses:
                with self.subTest(source=source):
                    source_path.write_text(source, encoding="utf-8")

                    with self.assertRaises(AssertionError):
                        ArchitectureBoundaryTests(
                            "test_executable_plugin_sources_do_not_import_app_or_data_layer"
                        ).test_executable_plugin_sources_do_not_import_app_or_data_layer()
        finally:
            source_path.unlink(missing_ok=True)
            fixture_dir.rmdir()

    def test_kernel_plugin_service_guard_rejects_relocated_manifest_io(self) -> None:
        source_path = (
            PACKAGE_ROOT
            / "kernel"
            / "services"
            / "plugins"
            / "_architecture_manifest_io_fixture.py"
        )
        try:
            source_path.write_text(
                "import json\nfrom pathlib import Path\n"
                'MANIFEST = json.loads(Path("plugin.json").read_text())\n',
                encoding="utf-8",
            )

            with self.assertRaises(AssertionError):
                ArchitectureBoundaryTests(
                    "test_kernel_plugin_services_perform_no_filesystem_or_json_loading"
                ).test_kernel_plugin_services_perform_no_filesystem_or_json_loading()
        finally:
            source_path.unlink(missing_ok=True)

    def test_shell_handoff_route_guard_resolves_relative_imports(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            package_root = Path(directory) / "branespace"
            route_path = package_root / "surfaces" / "http" / "routes" / "shell.py"
            route_path.parent.mkdir(parents=True)
            route_path.write_text(
                "from ....kernel.ports import events\n",
                encoding="utf-8",
            )

            offenders = shell_authority_handoff_route_offenders(
                route_path,
                package_root=package_root,
            )

        self.assertEqual(
            offenders,
            [
                "shell.py imports branespace.kernel.ports on line 1",
                "shell.py imports branespace.kernel.ports.events on line 1",
            ],
        )

    def test_shell_handoff_service_guard_catches_relative_kernel_domain_imports(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as directory:
            package_root = Path(directory) / "branespace"
            service_path = (
                package_root / "app" / "services" / "shell_authority_handoff" / "commands.py"
            )
            service_path.parent.mkdir(parents=True)
            service_path.write_text(
                "from ....kernel.domain import branes\n",
                encoding="utf-8",
            )

            offenders = shell_authority_handoff_service_offenders(
                (service_path,),
                package_root=package_root,
            )

        self.assertEqual(
            offenders,
            [
                "commands.py imports branespace.kernel.domain on line 1",
                "commands.py imports branespace.kernel.domain.branes on line 1",
            ],
        )

    def test_broad_data_layer_import_references_include_package_member_import(
        self,
    ) -> None:
        source = "\n".join(
            (
                "from branespace import data_layer",
                "from branespace import app",
                "import branespace.data_layer.sqlite",
            )
        )

        references = broad_data_layer_import_references(write_temporary_source(source))

        self.assertIn(
            ImportReference(
                module_name="branespace.data_layer",
                lineno=1,
            ),
            references,
        )
        self.assertIn(
            ImportReference(
                module_name="branespace.data_layer.sqlite",
                lineno=3,
            ),
            references,
        )
        self.assertNotIn(
            ImportReference(
                module_name="branespace.app",
                lineno=2,
            ),
            references,
        )


class TextSymbolReferenceTests(unittest.TestCase):
    def test_exact_symbol_references_ignore_longer_identifiers_and_strings(self) -> None:
        source = "\n".join(
            (
                "exception_handler = None",
                "route_handler = None",
                "handler_name = None",
                "handler: str",
                'field = {"handler": "redacted"}',
                "projection.handler",
            )
        )

        offenders = exact_symbol_references(
            write_temporary_source(source),
            {"handler"},
        )

        self.assertEqual(
            offenders,
            (
                "architecture_helper_fixture.py references handler on line 4",
                "architecture_helper_fixture.py references handler on line 5",
                "architecture_helper_fixture.py references handler on line 6",
            ),
        )

    def test_python_source_and_plugin_manifest_files_under_includes_plugin_json_only(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "plugin_a").mkdir()
            (root / "plugin_a" / "plugin.json").write_text("{}", encoding="utf-8")
            (root / "plugin_a" / "package.json").write_text("{}", encoding="utf-8")
            (root / "plugin_a" / "runtime.py").write_text("", encoding="utf-8")
            (root / "__pycache__").mkdir()
            (root / "__pycache__" / "ignored.py").write_text("", encoding="utf-8")

            files = python_source_and_plugin_manifest_files_under(root)

        self.assertEqual(
            tuple(path.relative_to(root) for path in files),
            (
                Path("plugin_a") / "plugin.json",
                Path("plugin_a") / "runtime.py",
            ),
        )

    def test_runtime_context_assembly_role_claim_offenders_detect_runtime_manifest(
        self,
    ) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            plugin_dir = root / "context_runtime"
            plugin_dir.mkdir()
            (plugin_dir / "plugin.json").write_text(
                json.dumps(
                    {
                        "id": "fixture.context_runtime",
                        "entrypoints": {"python": "runtime:register"},
                        "capabilities": {
                            "provides": [
                                {
                                    "name": "context.composer",
                                    "risk_class": "high",
                                }
                            ],
                            "requires": [],
                        },
                    }
                ),
                encoding="utf-8",
            )

            offenders = runtime_context_assembly_role_claim_offenders(root)

        self.assertEqual(
            offenders,
            (
                "context_runtime/plugin.json declares runtime entrypoints for "
                "context assembly roles: context.composer",
            ),
        )

    def test_source_without_function_symbols_removes_only_named_symbols(
        self,
    ) -> None:
        source = "\n".join(
            (
                "def print_text_message_creation_result(result):",
                "    print(result.conversation_id)",
                "    print(result.message_id)",
                "    print(result.model_catalog)",
                "",
                "def unrelated(result):",
                "    print(result.conversation_id)",
            )
        )

        cleaned = source_without_function_symbols(
            source,
            "print_text_message_creation_result",
            {"conversation_id", "message_id"},
        )

        self.assertNotIn("result.conversation_id)\n    print(result.message_id)", cleaned)
        self.assertIn("result.model_catalog", cleaned)
        self.assertIn("def unrelated(result):\n    print(result.conversation_id)", cleaned)

    def test_source_without_trusted_local_conversation_cli_blocks_strips_model_turn_ids(
        self,
    ) -> None:
        source = "\n".join(
            (
                "def run_conversations_model_turn(args):",
                "    print(args.conversation_id)",
                "    print(args.message_id)",
                "",
                "def print_conversation_model_turn_result(result):",
                "    print(result.conversation_id)",
                "    print(result.message_id)",
                "",
                "def run_conversations_context_model_turn(args):",
                "    print(args.conversation_id)",
                "",
                "def run_conversations_append_capability_result_message(args):",
                "    print(args.conversation_id)",
                "    print(args.trace_event_id)",
                "",
                "def print_context_bound_conversation_model_turn_result(result):",
                "    print(result.conversation_id)",
                "    print(result.submitted_message_id)",
                "    print(result.selected_context_message_ids)",
                "",
                "def print_capability_result_message_append_result(result):",
                "    print(result.conversation_id)",
                "    print(result.message_id)",
                "    print(result.trace_event_id)",
                "",
                "def run_conversations_context_preview(args):",
                "    print(args.conversation_id)",
                "",
                "def print_context_preview_result(result):",
                "    print(result.conversation_id)",
                "    print(result.message_id)",
                "",
                "def run_conversations_provenance_message(args):",
                "    print(args.message_id)",
                "",
                "def run_conversations_provenance_capability_result_message(args):",
                "    print(args.message_id)",
                "",
                "def run_conversations_provenance_capability_invocation(args):",
                "    print(args.trace_event_id)",
                "",
                "def print_message_model_provenance_result(result):",
                "    print(result.message_id)",
                "",
                "def provenance_relation_payload(relation):",
                "    return {'message_id': relation.message_id}",
                "",
                "def print_message_capability_result_provenance_result(result):",
                "    print(result.message_id)",
                "",
                "def print_capability_invocation_message_links_result(result):",
                "    print(result.trace_event_id)",
                "",
                "def capability_result_provenance_relation_payload(relation):",
                "    return {'message_id': relation.message_id}",
                "",
                "def capability_invocation_trace_event_payload(event):",
                "    return {'event_id': event.event_id}",
                "",
                "def unrelated(result):",
                "    print(result.conversation_id)",
            )
        )

        cleaned = source_without_trusted_local_conversation_cli_blocks(source)

        self.assertNotIn("args.conversation_id", cleaned)
        self.assertNotIn("args.message_id", cleaned)
        self.assertNotIn("args.trace_event_id", cleaned)
        self.assertNotIn("result.conversation_id)\n    print(result.message_id)", cleaned)
        self.assertNotIn("result.message_id", cleaned)
        self.assertNotIn("result.trace_event_id", cleaned)
        self.assertNotIn("relation.message_id", cleaned)
        self.assertIn("def unrelated(result):\n    print(result.conversation_id)", cleaned)


class ServicesAttributeReferenceTests(unittest.TestCase):
    def test_flags_services_attributes_outside_allowlist(self) -> None:
        source = "\n".join(
            (
                "def route(services):",
                "    command = services.shell_authority_handoff_command",
                "    reader = services.event_ledger_reader",
            )
        )

        offenders = disallowed_services_attribute_references(
            write_temporary_source(source),
            allowed_attributes={"shell_authority_handoff_command"},
        )

        self.assertEqual(
            offenders,
            ("architecture_helper_fixture.py accesses services.event_ledger_reader on line 3",),
        )


class StartupSecretIsolationArchitectureTests(unittest.TestCase):
    def test_create_server_app_accepts_only_non_secret_handoff_configuration(self) -> None:
        source = (PACKAGE_ROOT / "app" / "server" / "main.py").read_text()
        tree = ast.parse(source)
        function = find_function_definition(tree, "create_server_app")
        self.assertIsNotNone(function)
        assert function is not None
        function_source = ast.get_source_segment(source, function)
        self.assertIsNotNone(function_source)
        assert function_source is not None
        parameter_names = {
            argument.arg
            for argument in (
                function.args.posonlyargs + function.args.args + function.args.kwonlyargs
            )
        }

        self.assertNotIn("local_http_command_authority_token", parameter_names)
        self.assertNotIn("local_shell_authority_handoff_code", parameter_names)
        self.assertFalse(any("factory" in parameter for parameter in parameter_names))
        self.assertIn("enable_local_shell_authority_handoff", parameter_names)
        self.assertIn("local_shell_authority_handoff_shell_url", parameter_names)
        self.assertIn("local_shell_authority_handoff_ttl_seconds", parameter_names)
        self.assertNotIn("local_http_command_authority_token", function_source)
        self.assertNotIn("local_shell_authority_handoff_code", function_source)
        self.assertNotIn("factory", function_source)

    def test_asgi_lifespan_accepts_startup_service_not_http_services(self) -> None:
        tree = ast.parse(
            (PACKAGE_ROOT / "surfaces" / "http" / "application" / "asgi.py").read_text()
        )
        function = find_function_definition(tree, "branespace_lifespan")
        self.assertIsNotNone(function)
        parameter_names = {
            argument.arg
            for argument in (
                function.args.posonlyargs + function.args.args + function.args.kwonlyargs
            )
        }

        self.assertNotIn("services", parameter_names)
        self.assertIn("lifespan_startup_service", parameter_names)


class TraceArchitectureGuardTests(unittest.TestCase):
    def test_rejects_query_data_layer_module_alias_imports(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            trace_root = Path(directory)
            query_path = trace_root / "queries.py"
            query_path.write_text(
                "\n".join(
                    (
                        "import branespace.data_layer.sqlite.events.store as event_store",
                        "",
                        "event_store.read_events_by_type('db', event_type='x')",
                    )
                ),
                encoding="utf-8",
            )

            offenders = trace_storage_and_mutation_import_offenders(
                (query_path,),
                trace_root=trace_root,
            )

        self.assertEqual(
            offenders,
            [
                "queries.py imports branespace.data_layer.sqlite.events.store on line 1",
            ],
        )

    def test_allows_query_direct_allowed_data_layer_member_imports(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            trace_root = Path(directory)
            query_path = trace_root / "queries.py"
            query_path.write_text(
                "\n".join(
                    (
                        "from branespace.data_layer.sqlite.database.manager import database_path",
                        (
                            "from branespace.data_layer.sqlite.events.store import "
                            "EventReadError, EventReadResult, read_event_results_by_type_after"
                        ),
                    )
                ),
                encoding="utf-8",
            )

            offenders = trace_storage_and_mutation_import_offenders(
                (query_path,),
                trace_root=trace_root,
            )

        self.assertEqual(offenders, [])

    def test_allows_command_direct_allowed_data_layer_member_imports(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            trace_root = Path(directory)
            command_path = trace_root / "commands.py"
            command_path.write_text(
                "\n".join(
                    (
                        (
                            "from branespace.data_layer.sqlite.database.manager import "
                            "connect_existing_database, database_path, inspect_database"
                        ),
                        "from branespace.data_layer.sqlite.events.store import SQLiteEventStore",
                    )
                ),
                encoding="utf-8",
            )

            offenders = trace_storage_and_mutation_import_offenders(
                (command_path,),
                trace_root=trace_root,
            )

        self.assertEqual(offenders, [])

    def test_nested_query_basename_does_not_inherit_trace_query_permissions(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            trace_root = Path(directory)
            query_path = trace_root / "nested" / "queries.py"
            query_path.parent.mkdir()
            query_path.write_text(
                "from branespace.data_layer.sqlite.database.manager import database_path\n",
                encoding="utf-8",
            )

            offenders = trace_storage_and_mutation_import_offenders(
                (query_path,),
                trace_root=trace_root,
            )

        self.assertEqual(
            offenders,
            [
                (
                    "nested/queries.py imports "
                    "branespace.data_layer.sqlite.database.manager.database_path on line 1"
                ),
            ],
        )


class ConnectionLifecycleArchitectureTests(unittest.TestCase):
    def test_connection_route_mutation_guard_allows_read_only_connection_routes(
        self,
    ) -> None:
        source = "\n".join(
            (
                '@router.get("/connections")',
                "def list_connections() -> None:",
                "    pass",
            )
        )

        self.assertEqual(
            connection_route_mutation_offenders(
                write_temporary_source(source),
                source,
            ),
            [],
        )

    def test_connection_route_mutation_guard_flags_mutating_connection_routes(
        self,
    ) -> None:
        source = "\n".join(
            (
                '@router.post("/connections")',
                "def create_connection() -> None:",
                "    pass",
            )
        )

        self.assertEqual(
            connection_route_mutation_offenders(
                write_temporary_source(source),
                source,
            ),
            [
                (
                    "architecture_helper_fixture.py registers mutating connection route "
                    "/connections with post"
                ),
            ],
        )

    def test_connection_route_mutation_guard_allows_adr_074_connection_routes(
        self,
    ) -> None:
        source = "\n".join(
            (
                '@router.post("/connections")',
                "def create_connection() -> None:",
                "    pass",
                '@router.put("/connections/{connection_id}")',
                "def update_connection() -> None:",
                "    pass",
                '@router.post("/connections/{connection_id}/disable")',
                "def disable_connection() -> None:",
                "    pass",
                '@router.delete("/connections/{connection_id}")',
                "def delete_connection() -> None:",
                "    pass",
                '@router.put("/connection-defaults/global")',
                "def set_global_default() -> None:",
                "    pass",
            )
        )

        self.assertEqual(
            connection_route_mutation_offenders(
                write_temporary_source(source),
                source,
                allowed_routes=ADR_074_CONNECTION_MUTATION_ROUTE_METHODS,
            ),
            [],
        )

    def test_connection_lifecycle_guard_includes_sqlite_connection_store(self) -> None:
        self.assertIn(
            PACKAGE_ROOT / "data_layer" / "sqlite" / "connections" / "store.py",
            self._connection_lifecycle_and_cli_paths(),
        )

    def test_kernel_connection_lifecycle_remains_provider_runtime_and_concrete_layer_inert(
        self,
    ) -> None:
        kernel_connection_paths = (
            PACKAGE_ROOT / "kernel" / "domain" / "connections.py",
            PACKAGE_ROOT / "kernel" / "ports" / "connections.py",
            PACKAGE_ROOT / "kernel" / "services" / "connections" / "service.py",
        )
        forbidden_prefixes = ADR_075_PROVIDER_RUNTIME_FORBIDDEN_PREFIXES + (
            "branespace.app.runtime",
            "branespace.app.server",
            "branespace.surfaces",
            "branespace.data_layer",
        )
        offenders = []

        for path in kernel_connection_paths:
            for reference in import_references_with_package_context(path, PACKAGE_ROOT):
                if imports_forbidden_prefix(reference.module_name, forbidden_prefixes):
                    offenders.append(
                        f"{display_path(path)} imports "
                        f"{reference.module_name} on line {reference.lineno}"
                    )
            offenders.extend(runtime_loading_symbol_references(path))

        self.assertEqual(offenders, [])

    def test_connection_lifecycle_paths_remain_provider_runtime_loader_and_sdk_inert(
        self,
    ) -> None:
        offenders = []

        for path in self._connection_lifecycle_and_cli_paths():
            for reference in import_references_with_package_context(path, PACKAGE_ROOT):
                if imports_forbidden_prefix(
                    reference.module_name,
                    ADR_075_PROVIDER_RUNTIME_FORBIDDEN_PREFIXES,
                ):
                    offenders.append(
                        f"{display_path(path)} imports "
                        f"{reference.module_name} on line {reference.lineno}"
                    )
            offenders.extend(runtime_loading_symbol_references(path))

        self.assertEqual(offenders, [])

    def test_connection_lifecycle_does_not_add_mutating_http_connection_routes(
        self,
    ) -> None:
        http_route_paths = tuple(
            sorted((PACKAGE_ROOT / "surfaces" / "http" / "routes").rglob("*.py"))
        )
        server_paths = tuple(sorted((PACKAGE_ROOT / "app" / "server").rglob("*.py")))
        offenders = []

        for path in (*http_route_paths, *server_paths):
            source = path.read_text(encoding="utf-8")
            offenders.extend(
                connection_route_mutation_offenders(
                    path,
                    source,
                    allowed_routes=(
                        ADR_074_CONNECTION_MUTATION_ROUTE_METHODS
                        | ADR_074_SECRET_ONBOARDING_MUTATION_ROUTE_METHODS
                    ),
                )
            )

        self.assertEqual(offenders, [])

    def test_connection_lifecycle_paths_do_not_import_concrete_vault_backends(
        self,
    ) -> None:
        offenders = []

        for path in self._connection_lifecycle_and_cli_paths():
            for reference in import_references_with_package_context(path, PACKAGE_ROOT):
                if imports_forbidden_prefix(
                    reference.module_name,
                    ADR_075_CONCRETE_VAULT_FORBIDDEN_PREFIXES,
                ):
                    offenders.append(
                        f"{display_path(path)} imports "
                        f"{reference.module_name} on line {reference.lineno}"
                    )

        self.assertEqual(offenders, [])

    def test_connection_lifecycle_paths_do_not_import_top_level_plugins_package(
        self,
    ) -> None:
        offenders = []

        for path in self._connection_lifecycle_and_cli_paths():
            for reference in import_references_with_package_context(path, PACKAGE_ROOT):
                if imports_forbidden_prefix(
                    reference.module_name,
                    ADR_075_TOP_LEVEL_PLUGIN_FORBIDDEN_PREFIXES,
                ):
                    offenders.append(
                        f"{display_path(path)} imports "
                        f"{reference.module_name} on line {reference.lineno}"
                    )

        self.assertEqual(offenders, [])

    @staticmethod
    def _connection_lifecycle_and_cli_paths() -> tuple[Path, ...]:
        kernel_paths = (
            PACKAGE_ROOT / "kernel" / "domain" / "connections.py",
            PACKAGE_ROOT / "kernel" / "ports" / "connections.py",
            PACKAGE_ROOT / "kernel" / "services" / "connections" / "service.py",
        )
        app_service_paths = tuple(
            path
            for path in sorted((PACKAGE_ROOT / "app" / "services" / "connections").glob("*.py"))
            if path.name not in {"onboarding.py", "secret_cleanup.py"}
        )
        data_layer_paths = tuple(
            sorted((PACKAGE_ROOT / "data_layer" / "sqlite" / "connections").glob("*.py"))
        )
        cli_paths = (PACKAGE_ROOT / "app" / "cli" / "main.py",)
        return (*kernel_paths, *app_service_paths, *data_layer_paths, *cli_paths)


class SecretLifecycleArchitectureTests(unittest.TestCase):
    def test_secret_lifecycle_paths_do_not_import_provider_runtime_or_plugins(
        self,
    ) -> None:
        forbidden_prefixes = (
            *ADR_075_PROVIDER_RUNTIME_FORBIDDEN_PREFIXES,
            *ADR_075_TOP_LEVEL_PLUGIN_FORBIDDEN_PREFIXES,
        )
        offenders = []

        for path in self._secret_lifecycle_paths():
            for reference in import_references_with_package_context(path, PACKAGE_ROOT):
                if imports_forbidden_prefix(reference.module_name, forbidden_prefixes):
                    offenders.append(
                        f"{display_path(path)} imports "
                        f"{reference.module_name} on line {reference.lineno}"
                    )
            offenders.extend(runtime_loading_symbol_references(path))

        self.assertEqual(offenders, [])

    def test_secret_lifecycle_does_not_add_http_or_web_shell_mutation(
        self,
    ) -> None:
        http_secret_route_paths = ("/secrets", "/connections/onboard")
        shell_web_forbidden_symbols = (
            "/api/v1/secrets",
            "/secrets",
            "/api/v1/connections/onboard",
            "/connections/onboard",
            "context.get_secret",
        )
        http_paths = tuple(sorted((PACKAGE_ROOT / "surfaces" / "http").rglob("*.py")))
        server_paths = tuple(sorted((PACKAGE_ROOT / "app" / "server").rglob("*.py")))
        shell_web_paths = tuple(
            sorted(
                path
                for path in SHELL_WEB_SRC_ROOT.rglob("*")
                if path.suffix in {".ts", ".tsx", ".js", ".jsx"}
            )
        )
        offenders = []

        for path in (*http_paths, *server_paths):
            offenders.extend(
                mutating_route_path_offenders(
                    path,
                    path.read_text(encoding="utf-8"),
                    route_prefixes=http_secret_route_paths,
                    label="secret lifecycle",
                    allowed_routes=ADR_074_SECRET_ONBOARDING_MUTATION_ROUTE_METHODS,
                )
            )

        for path in shell_web_paths:
            offenders.extend(text_symbol_references(path, shell_web_forbidden_symbols))

        for path in python_source_files():
            offenders.extend(text_symbol_references(path, ("context.get_secret",)))

        self.assertEqual(offenders, [])

    def test_sqlite_migrations_do_not_store_secret_values(self) -> None:
        forbidden_symbols = (
            "secret_value",
            "secret_values",
            "decrypted",
            "credential_value",
        )
        migration_paths = tuple(
            sorted((PACKAGE_ROOT / "data_layer" / "sqlite" / "migrations").glob("*.sql"))
        )
        offenders = []

        for path in migration_paths:
            offenders.extend(text_symbol_references(path, forbidden_symbols))

        self.assertEqual(offenders, [])

    @staticmethod
    def _secret_lifecycle_paths() -> tuple[Path, ...]:
        kernel_secret_paths = (
            PACKAGE_ROOT / "kernel" / "domain" / "secrets.py",
            PACKAGE_ROOT / "kernel" / "ports" / "secrets.py",
            PACKAGE_ROOT / "kernel" / "services" / "secrets" / "service.py",
        )
        connection_secret_paths = (
            PACKAGE_ROOT / "app" / "services" / "connections" / "onboarding.py",
            PACKAGE_ROOT / "app" / "services" / "connections" / "secret_cleanup.py",
        )
        app_secret_paths = tuple(
            sorted((PACKAGE_ROOT / "app" / "services" / "secrets").glob("*.py"))
        )
        bootstrap_secret_paths = tuple(
            sorted((PACKAGE_ROOT / "bootstrap" / "adapters" / "secrets").glob("*.py"))
        )
        cli_paths = (PACKAGE_ROOT / "app" / "cli" / "main.py",)
        return (
            *kernel_secret_paths,
            *connection_secret_paths,
            *app_secret_paths,
            *bootstrap_secret_paths,
            *cli_paths,
        )


class LocalHttpConnectionOnboardingArchitectureTests(unittest.TestCase):
    def test_adr_074_governs_local_http_connection_onboarding(self) -> None:
        adr_path = (
            PROJECT_ROOT
            / "docs"
            / "adr"
            / "ADR-074-connection-settings-and-secret-vault-boundary.md"
        )
        source = adr_path.read_text(encoding="utf-8")
        normalized_source = re.sub(r"\s+", " ", source)

        self.assertIn("## Status\n\nAccepted", source)
        self.assertIn("combined onboarding operation", normalized_source)
        self.assertIn("Local HTTP setup mutation", normalized_source)
        self.assertIn("Secret values must not be stored in SQLite", normalized_source)
        self.assertIn("no HTTP secret-read operation", normalized_source)

    def test_no_provider_sdks_or_generic_secret_read_api_were_added(self) -> None:
        offenders = []

        for path in python_source_files():
            offenders.extend(text_symbol_references(path, ("context.get_secret",)))
            for reference in import_references_with_package_context(path, PACKAGE_ROOT):
                if imports_forbidden_prefix(
                    reference.module_name,
                    ADR_074_PROVIDER_SDK_FORBIDDEN_PREFIXES,
                ):
                    offenders.append(
                        f"{display_path(path)} imports "
                        f"{reference.module_name} on line {reference.lineno}"
                    )

        for path in self._local_http_onboarding_boundary_paths():
            offenders.extend(runtime_loading_symbol_references(path))

        self.assertEqual(offenders, [])

    def test_connection_and_secret_routes_do_not_import_forbidden_concrete_layers(
        self,
    ) -> None:
        forbidden_prefixes = (
            "branespace.data_layer",
            "branespace.bootstrap",
            "branespace.app",
            "plugins",
            "branespace.plugins",
            *ADR_075_PROVIDER_RUNTIME_FORBIDDEN_PREFIXES,
        )
        offenders = []

        for path in self._connection_and_secret_route_paths():
            for reference in import_references_with_package_context(path, PACKAGE_ROOT):
                if imports_forbidden_prefix(reference.module_name, forbidden_prefixes):
                    offenders.append(
                        f"{display_path(path)} imports "
                        f"{reference.module_name} on line {reference.lineno}"
                    )
            offenders.extend(runtime_loading_symbol_references(path))

        self.assertEqual(offenders, [])

    def test_adr_074_mutating_route_inventory_is_exact(self) -> None:
        actual_route_methods = frozenset(
            route_method
            for path in self._connection_and_secret_route_paths()
            for route_method in registered_http_mutating_route_path_methods(path)
        )

        self.assertEqual(
            actual_route_methods,
            ADR_074_LOCAL_HTTP_MUTATION_ROUTE_METHODS,
        )

    def test_http_routes_do_not_expose_generic_command_provider_or_secret_read_routes(
        self,
    ) -> None:
        forbidden_route_paths = (
            "/api/v1/commands",
            "/api/v1/provider-calls",
            "/api/v1/connection-secret-read",
        )
        all_route_paths = frozenset(
            route_path
            for path in sorted((PACKAGE_ROOT / "surfaces" / "http" / "routes").glob("*.py"))
            for route_path, _method in registered_http_route_path_methods(path)
        )
        offenders = sorted(
            route_path
            for route_path in all_route_paths
            for forbidden_route_path in forbidden_route_paths
            if route_path == forbidden_route_path
            or route_path.startswith(f"{forbidden_route_path}/")
        )

        self.assertEqual(offenders, [])

    def test_secret_value_fields_are_request_only_in_http_response_schemas(self) -> None:
        response_schema_paths = (
            PACKAGE_ROOT / "surfaces" / "http" / "schemas" / "connections.py",
            PACKAGE_ROOT / "surfaces" / "http" / "schemas" / "secrets.py",
        )
        forbidden_fields = ("secret_value", "secret_values")
        offenders = []

        for path in response_schema_paths:
            source = path.read_text(encoding="utf-8")
            for class_name, class_block in response_class_blocks(source):
                for forbidden_field in forbidden_fields:
                    if forbidden_field in class_block:
                        offenders.append(
                            f"{display_path(path)} {class_name} exposes {forbidden_field}"
                        )

        self.assertEqual(offenders, [])

    @staticmethod
    def _connection_and_secret_route_paths() -> tuple[Path, ...]:
        return (
            PACKAGE_ROOT / "surfaces" / "http" / "routes" / "connections.py",
            PACKAGE_ROOT / "surfaces" / "http" / "routes" / "secrets.py",
        )

    @staticmethod
    def _local_http_onboarding_boundary_paths() -> tuple[Path, ...]:
        boundary_roots = (
            PACKAGE_ROOT / "app" / "services" / "local_http_connections",
            PACKAGE_ROOT / "app" / "services" / "local_http_secrets",
            PACKAGE_ROOT / "app" / "services" / "local_http_setup",
            PACKAGE_ROOT / "app" / "server",
            PACKAGE_ROOT / "surfaces" / "http" / "contracts",
            PACKAGE_ROOT / "surfaces" / "http" / "routes",
            PACKAGE_ROOT / "surfaces" / "http" / "schemas",
        )
        return tuple(
            sorted(
                path
                for root in boundary_roots
                for path in root.rglob("*.py")
                if root.name != "server" or path.name in {"connections.py", "secrets.py"}
            )
        )


class RuntimeConnectionSecretResolutionArchitectureTests(unittest.TestCase):
    def test_adr_074_governs_operation_scoped_runtime_secret_resolution(self) -> None:
        adr_path = (
            PROJECT_ROOT
            / "docs"
            / "adr"
            / "ADR-074-connection-settings-and-secret-vault-boundary.md"
        )
        source = adr_path.read_text(encoding="utf-8")
        normalized_source = re.sub(r"\s+", " ", source)

        self.assertIn("## Status\n\nAccepted", source)
        self.assertIn("approved capability invocation", normalized_source)
        self.assertIn("operation-scoped", normalized_source)
        self.assertIn("ephemerally", normalized_source)
        self.assertIn("does not receive a generic vault", normalized_source)
        self.assertIn('require_secret("api_key")', normalized_source)
        self.assertIn("invalidates the shared scope", normalized_source)

    def test_http_routes_do_not_expose_secret_read_routes(self) -> None:
        forbidden_route_paths = (
            "/api/v1/secrets/read",
            "/api/v1/connection-secret-read",
        )
        secret_ref_read_route_pattern = re.compile(r"^/api/v1/secrets/\{[^}/]+\}$")
        offenders = []

        for path in sorted((PACKAGE_ROOT / "surfaces" / "http" / "routes").glob("*.py")):
            for route_path, method in sorted(registered_http_route_path_methods(path)):
                if (
                    any(
                        route_path == forbidden_route_path
                        or route_path.startswith(f"{forbidden_route_path}/")
                        for forbidden_route_path in forbidden_route_paths
                    )
                    or (
                        route_path.startswith("/api/v1/connections/")
                        and "secrets/read" in route_path
                    )
                    or (method == "get" and secret_ref_read_route_pattern.fullmatch(route_path))
                ):
                    offenders.append(
                        f"{display_path(path)} registers {method} secret read route {route_path}"
                    )

        self.assertEqual(offenders, [])

    def test_runtime_connection_context_stays_out_of_kernel_and_http_surfaces(
        self,
    ) -> None:
        forbidden_prefixes = (
            "branespace.surfaces",
            "branespace.app.server",
            "plugins",
            "branespace.plugins",
            "branespace.data_layer",
        )
        offenders = []

        for path in sorted(
            (PACKAGE_ROOT / "app" / "services" / "runtime_connection_context").glob("*.py")
        ):
            for reference in import_references_with_package_context(path, PACKAGE_ROOT):
                if imports_forbidden_prefix(reference.module_name, forbidden_prefixes):
                    offenders.append(
                        f"{display_path(path)} imports "
                        f"{reference.module_name} on line {reference.lineno}"
                    )

        self.assertEqual(offenders, [])


class ProviderModelScopedAuthorityArchitectureTests(unittest.TestCase):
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

    def test_adr_079_does_not_add_mutating_http_scoped_model_authority_routes(
        self,
    ) -> None:
        route_path_terms = (
            "scoped-permission",
            "scoped-permissions",
            "model-authority",
            "model-authorities",
        )
        route_paths = tuple(sorted((PACKAGE_ROOT / "surfaces" / "http" / "routes").rglob("*.py")))
        server_paths = tuple(sorted((PACKAGE_ROOT / "app" / "server").rglob("*.py")))
        offenders = []

        for path in (*route_paths, *server_paths):
            for route_path, method in sorted(registered_http_mutating_route_path_methods(path)):
                if any(route_path_term in route_path for route_path_term in route_path_terms):
                    offenders.append(
                        f"{display_path(path)} registers {method.upper()} {route_path}"
                    )

        self.assertEqual(offenders, [])

    def test_adr_079_first_party_provider_plugin_source_does_not_import_provider_sdks(
        self,
    ) -> None:
        provider_plugin_roots = (
            PROJECT_ROOT / "plugins" / "provider.openai",
            PROJECT_ROOT / "plugins" / "provider.anthropic",
            PROJECT_ROOT / "plugins" / "provider.gemini",
            PROJECT_ROOT / "plugins" / "provider.ollama",
        )
        offenders = []

        for plugin_root in provider_plugin_roots:
            if not plugin_root.is_dir():
                offenders.append(f"{plugin_root.relative_to(PROJECT_ROOT)} is missing")
                continue
            for path in sorted(plugin_root.rglob("*.py")):
                for reference in import_references(path):
                    if imports_forbidden_prefix(
                        reference.module_name,
                        ADR_074_PROVIDER_SDK_FORBIDDEN_PREFIXES,
                    ):
                        offenders.append(
                            f"{path.relative_to(PROJECT_ROOT)} imports "
                            f"{reference.module_name} on line {reference.lineno}"
                        )

        self.assertEqual(offenders, [])

    def test_adr_079_untyped_capability_invocation_helpers_are_confined(self) -> None:
        helper_names = (
            "_invoke_untyped_prepared_capability_provider",
            "_prepare_untyped_capability_provider_invocation",
        )
        allowed_paths = {
            PACKAGE_ROOT / "app" / "services" / "capability_invocations" / "queries.py",
            PACKAGE_ROOT / "app" / "services" / "model_inference" / "commands.py",
            # ADR-116's strict child uses the already-prepared leaf handler exactly once.
            PACKAGE_ROOT / "app" / "services" / "agent_runs" / "model_child.py",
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

        for path in sorted((PACKAGE_ROOT / "surfaces" / "http").rglob("*.py")):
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

        for path in sorted((PACKAGE_ROOT / "app" / "server").glob("*.py")):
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
        service_root = PACKAGE_ROOT / "app" / "services" / "capability_bindings"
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
    def test_kernel_plugin_services_perform_no_filesystem_or_json_loading(self) -> None:
        service_root = PACKAGE_ROOT / "kernel" / "services" / "plugins"
        forbidden_imports = (
            "glob",
            "importlib.resources",
            "io",
            "os",
            "pathlib",
            "shutil",
            "tempfile",
        )
        forbidden_json_imports = ("json.load", "json.loads")
        forbidden_calls = ("open",)
        forbidden_methods = (
            "exists",
            "glob",
            "is_dir",
            "is_file",
            "iterdir",
            "load",
            "loads",
            "open",
            "read_bytes",
            "read_text",
            "rglob",
            "write_bytes",
            "write_text",
        )
        offenders = []

        for path in sorted(service_root.rglob("*.py")):
            for reference in import_references(path):
                if imports_forbidden_prefix(
                    reference.module_name,
                    (*forbidden_imports, *forbidden_json_imports),
                ):
                    offenders.append(
                        f"{path.relative_to(PACKAGE_ROOT)} imports "
                        f"{reference.module_name} on line {reference.lineno}"
                    )
            offenders.extend(
                forbidden_call_references(
                    path,
                    forbidden_calls=forbidden_calls,
                    forbidden_methods=forbidden_methods,
                )
            )

        self.assertEqual(offenders, [])

    def test_sqlite_code_lives_only_in_data_layer(self) -> None:
        offenders = []
        for path in (*python_source_files(), *executable_plugin_source_files()):
            if path.is_relative_to(PACKAGE_ROOT):
                relative_path = path.relative_to(PACKAGE_ROOT)
                if relative_path.parts[:1] == ("data_layer",):
                    continue
            else:
                relative_path = path.relative_to(PROJECT_ROOT)
            text = path.read_text(encoding="utf-8")
            for reason in sqlite_boundary_reasons(text):
                offenders.append(f"{relative_path} contains {reason}")

        self.assertEqual(offenders, [])

    def test_kernel_does_not_import_concrete_layers(self) -> None:
        forbidden_prefixes = (
            "branespace.app",
            "branespace.bootstrap",
            "branespace.data_layer",
            "branespace.surfaces",
        )
        offenders = []
        for path in (PACKAGE_ROOT / "kernel").rglob("*.py"):
            for imported_name in imported_module_names(path):
                if imported_name.startswith(forbidden_prefixes):
                    offenders.append(f"{path.relative_to(PACKAGE_ROOT)} imports {imported_name}")

        self.assertEqual(offenders, [])

    def test_data_layer_does_not_import_app_bootstrap_or_surfaces(self) -> None:
        forbidden_prefixes = (
            "branespace.app",
            "branespace.bootstrap",
            "branespace.surfaces",
        )
        offenders = []
        for path in (PACKAGE_ROOT / "data_layer").rglob("*.py"):
            for imported_name in imported_module_names(path):
                if imported_name.startswith(forbidden_prefixes):
                    offenders.append(f"{path.relative_to(PACKAGE_ROOT)} imports {imported_name}")

        self.assertEqual(offenders, [])

    def test_bootstrap_does_not_import_app_data_layer_or_surfaces(self) -> None:
        forbidden_prefixes = (
            "branespace.app",
            "branespace.data_layer",
            "branespace.surfaces",
        )
        offenders = []
        for path in (PACKAGE_ROOT / "bootstrap").rglob("*.py"):
            for imported_name in imported_module_names(path):
                if imported_name.startswith(forbidden_prefixes):
                    offenders.append(f"{path.relative_to(PACKAGE_ROOT)} imports {imported_name}")

        self.assertEqual(offenders, [])

    def test_top_level_adapters_package_is_not_used_for_bootstrap(self) -> None:
        adapters_path = PACKAGE_ROOT / "adapters"
        self.assertEqual(tuple(adapters_path.rglob("*.py")), ())

    def test_app_bootstrap_package_is_not_used(self) -> None:
        app_bootstrap_path = PACKAGE_ROOT / "app" / "bootstrap"
        self.assertEqual(tuple(app_bootstrap_path.rglob("*.py")), ())

    def test_infrastructure_package_is_not_used_for_persistence(self) -> None:
        infrastructure_path = PACKAGE_ROOT / "infrastructure"
        self.assertEqual(tuple(infrastructure_path.rglob("*.py")), ())

        offenders = []
        for path in python_source_files():
            for imported_name in imported_module_names(path):
                if imported_name.startswith("branespace.infrastructure"):
                    offenders.append(f"{path.relative_to(PACKAGE_ROOT)} imports {imported_name}")

        self.assertEqual(offenders, [])

    def test_http_surface_does_not_import_concrete_layers(self) -> None:
        http_surface_path = PACKAGE_ROOT / "surfaces" / "http"
        self.assertTrue(http_surface_path.is_dir())

        forbidden_prefixes = (
            "plugins",
            "branespace.app",
            "branespace.bootstrap",
            "branespace.data_layer",
            "branespace.plugins",
        )
        offenders = []
        for path in http_surface_path.rglob("*.py"):
            for imported_name in imported_module_names(path):
                if imports_forbidden_prefix(imported_name, forbidden_prefixes):
                    offenders.append(f"{path.relative_to(PACKAGE_ROOT)} imports {imported_name}")

        self.assertEqual(offenders, [])

    def test_top_level_plugins_is_source_catalog_not_python_package(self) -> None:
        plugins_path = PROJECT_ROOT / "plugins"
        self.assertTrue(plugins_path.is_dir())
        self.assertFalse((plugins_path / "__init__.py").exists())

    def test_branespace_source_does_not_import_top_level_plugins(self) -> None:
        offenders = []
        for path in python_source_files():
            for imported_name in imported_module_names(path):
                if imported_name == "plugins" or imported_name.startswith("plugins."):
                    offenders.append(f"{path.relative_to(PACKAGE_ROOT)} imports {imported_name}")

        self.assertEqual(offenders, [])

    def test_executable_plugin_sources_do_not_import_app_or_data_layer(self) -> None:
        forbidden_prefixes = (
            "branespace.app",
            "branespace.data_layer",
        )
        offenders = []

        for path in executable_plugin_source_files():
            for reference in import_references(path):
                if imports_forbidden_prefix(reference.module_name, forbidden_prefixes):
                    offenders.append(
                        f"{path.relative_to(PROJECT_ROOT)} imports "
                        f"{reference.module_name} on line {reference.lineno}"
                    )
            offenders.extend(runtime_loading_symbol_references(path))

        self.assertEqual(offenders, [])

    def test_executable_plugins_do_not_import_sibling_entrypoint_modules(self) -> None:
        self.assertEqual(plugin_sibling_import_offenders(PROJECT_ROOT / "plugins"), ())

    def test_generic_permission_broker_decision_stays_in_permission_service(self) -> None:
        allowed_path = PACKAGE_ROOT / "app" / "services" / "permissions" / "decision_queries.py"
        offenders = []
        for path in python_source_files():
            if path == allowed_path:
                continue
            offenders.extend(permission_broker_decide_references(path))

        self.assertEqual(offenders, [])

    def test_trusted_local_conversation_commands_have_no_http_shell_or_plugin_runtime_surface(
        self,
    ) -> None:
        forbidden_python_roots = (
            PROJECT_ROOT / "branespace" / "app" / "server",
            PROJECT_ROOT / "branespace" / "surfaces" / "http",
            PROJECT_ROOT / "plugins",
        )
        forbidden_symbols = (
            "create_text_message",
            "inspect_conversation",
            "inspect_message",
            "list_conversations",
            "CONVERSATION_CREATE_TEXT_MESSAGE_COMMAND",
            "kernel.conversations.create_text_message",
            "core.message.content.v1",
        )

        checked_files: list[str] = []
        for root in forbidden_python_roots:
            for path in python_source_and_plugin_manifest_files_under(root):
                relative = str(path.relative_to(PROJECT_ROOT))
                checked_files.append(relative)
                source = path.read_text(encoding="utf-8")
                for symbol in forbidden_symbols:
                    with self.subTest(path=relative, symbol=symbol):
                        self.assertNotIn(symbol, source)

        for relative_path, source in shell_web_source_map(include_tests=False).items():
            relative = str(Path("shell") / "web" / "src" / relative_path)
            checked_files.append(relative)
            for symbol in forbidden_symbols:
                with self.subTest(path=relative, symbol=symbol):
                    self.assertNotIn(symbol, source)

        self.assertTrue(checked_files)

    def test_conversation_model_turn_has_no_http_or_web_shell_surface(self) -> None:
        forbidden_terms = (
            "model-turn",
            "run_conversation_model_turn",
            "CONVERSATION_MODEL_TURN_COMMAND",
            "kernel.conversations.model_turn",
            "core.message.used_as_model_invocation_input",
            "core.message.generated_by_model_invocation",
        )
        offenders = []

        http_root = PACKAGE_ROOT / "surfaces" / "http"
        for path in python_source_and_plugin_manifest_files_under(http_root):
            relative = path.relative_to(PROJECT_ROOT)
            source = path.read_text(encoding="utf-8")
            for route_path, method in sorted(registered_http_route_path_methods(path)):
                if any(term.casefold() in route_path.casefold() for term in forbidden_terms):
                    offenders.append(f"{relative} registers {method} {route_path}")
            for term in forbidden_terms:
                if term in source:
                    offenders.append(f"{relative} contains {term}")

        for relative_path, source in shell_web_source_map(include_tests=False).items():
            if "generated" in Path(relative_path).parts:
                continue
            relative = Path("shell") / "web" / "src" / relative_path
            for term in forbidden_terms:
                if term in source:
                    offenders.append(f"{relative} contains {term}")

        self.assertEqual(offenders, [])

    def test_conversation_model_turn_provenance_inspection_has_no_http_or_web_shell_surface(
        self,
    ) -> None:
        forbidden_terms = (
            "conversations/provenance",
            "inspect_message_model_provenance",
            "inspect_model_invocation_message_links",
            "MessageModelProvenanceInspectResult",
            "ModelInvocationMessageLinksInspectResult",
        )
        offenders = []

        http_root = PACKAGE_ROOT / "surfaces" / "http"
        for path in python_source_and_plugin_manifest_files_under(http_root):
            relative = path.relative_to(PROJECT_ROOT)
            source = path.read_text(encoding="utf-8")
            for route_path, method in sorted(registered_http_route_path_methods(path)):
                if any(term.casefold() in route_path.casefold() for term in forbidden_terms):
                    offenders.append(f"{relative} registers {method} {route_path}")
            for term in forbidden_terms:
                if term in source:
                    offenders.append(f"{relative} contains {term}")

        for relative_path, source in shell_web_source_map(include_tests=False).items():
            if "generated" in Path(relative_path).parts:
                continue
            relative = Path("shell") / "web" / "src" / relative_path
            for term in forbidden_terms:
                if term in source:
                    offenders.append(f"{relative} contains {term}")

        self.assertEqual(offenders, [])

    def test_capability_result_message_recording_has_no_http_shell_or_tool_runtime(
        self,
    ) -> None:
        forbidden_terms = (
            "append-capability-result-message",
            "capability-result-message",
            "append_capability_result_message",
            "inspect_message_capability_result_provenance",
            "inspect_capability_invocation_message_links",
            "CapabilityResultMessageAppendResult",
            "MessageCapabilityResultProvenanceInspectResult",
            "CapabilityInvocationMessageLinksInspectResult",
            "CONVERSATION_APPEND_CAPABILITY_RESULT_MESSAGE_COMMAND",
            "kernel.conversations.append_capability_result_message",
            "generated_by_capability_invocation",
        )
        checked_roots = (
            PACKAGE_ROOT / "surfaces" / "http",
            PACKAGE_ROOT / "app" / "server",
            PACKAGE_ROOT / "app" / "services" / "model_inference",
            PACKAGE_ROOT / "app" / "services" / "capability_invocations",
            PACKAGE_ROOT / "app" / "services" / "plugin_runtime",
        )
        offenders = []

        for root in checked_roots:
            for path in python_source_and_plugin_manifest_files_under(root):
                relative = path.relative_to(PROJECT_ROOT)
                source = path.read_text(encoding="utf-8")
                for term in forbidden_terms:
                    if term in source:
                        offenders.append(f"{relative} contains {term}")
                if (PACKAGE_ROOT / "surfaces" / "http") in path.parents:
                    for route_path, method in sorted(registered_http_route_path_methods(path)):
                        normalized_route_path = route_path.casefold()
                        if "conversation" in normalized_route_path and (
                            "capability" in normalized_route_path
                            or "result" in normalized_route_path
                            or "tool" in normalized_route_path
                        ):
                            offenders.append(f"{relative} registers {method} {route_path}")

        migration_text = "\n".join(
            path.read_text(encoding="utf-8")
            for path in (PACKAGE_ROOT / "data_layer" / "sqlite" / "migrations").glob("*.sql")
        )
        for term in (
            "capability_result_messages",
            "tool_messages",
            "tool_results",
            "capability_result_provenance",
        ):
            if term in migration_text:
                offenders.append(f"sqlite migrations contain {term}")

        for relative_path, source in shell_web_source_map(include_tests=False).items():
            if "generated" in Path(relative_path).parts:
                continue
            relative = Path("shell") / "web" / "src" / relative_path
            for term in forbidden_terms:
                if term in source:
                    offenders.append(f"{relative} contains {term}")

        self.assertEqual(offenders, [])

    def test_local_main_conversation_adds_no_http_shell_context_or_transcript_surface(
        self,
    ) -> None:
        local_main_relation_type = "core.conversations.local_main_conversation"
        forbidden_terms = (
            local_main_relation_type,
            "main_conversation_messages",
            "conversation_messages_latest",
            "current_conversation_id",
            "active_conversation_id",
            "context_composition",
            "compose_context",
            "conversation_context",
            "memory_retrieval",
            "agent_inbox",
        )
        expected_relation_reference_paths = frozenset(
            {
                Path("branespace/app/services/conversations/contracts.py"),
                Path("plugins/core.conversations/plugin.json"),
            }
        )
        http_web_shell_api_terms = (
            "LocalMainConversation",
            "MainConversation",
            "ensure_local_main_conversation",
            "localMainConversation",
            "localMainConversationClient",
            "local-main",
            "local_main_conversation",
            "main-conversation",
            "mainConversation",
            "read_local_main_conversation_latest_window",
            "read_local_main_conversation_older_window",
        )
        offenders = []
        relation_reference_paths = set()

        for path in python_source_files():
            relative = path.relative_to(PROJECT_ROOT)
            if "generated" in relative.parts:
                continue
            source = path.read_text(encoding="utf-8")
            if local_main_relation_type in source:
                relation_reference_paths.add(relative)
            for term in forbidden_terms:
                if term == local_main_relation_type:
                    continue
                if term in source:
                    offenders.append(f"{relative} contains {term}")

        plugin_root = PROJECT_ROOT / "plugins"
        for path in sorted(plugin_root.rglob("*")):
            if not path.is_file() or path.suffix not in {".py", ".json"}:
                continue
            relative = path.relative_to(PROJECT_ROOT)
            if "__pycache__" in relative.parts or "generated" in relative.parts:
                continue
            source = path.read_text(encoding="utf-8")
            if local_main_relation_type in source:
                relation_reference_paths.add(relative)
            for term in forbidden_terms:
                if term == local_main_relation_type:
                    continue
                if term in source:
                    offenders.append(f"{relative} contains {term}")

        for relative_path, source in shell_web_source_map(include_tests=False).items():
            relative = Path("shell") / "web" / "src" / relative_path
            if "generated" in relative.parts:
                continue
            normalized_relative = str(relative).casefold()
            if local_main_relation_type in source:
                relation_reference_paths.add(relative)
            for term in forbidden_terms:
                if term == local_main_relation_type:
                    continue
                if term.casefold() in normalized_relative:
                    offenders.append(f"{relative} path contains {term}")
                if term in source:
                    offenders.append(f"{relative} contains {term}")

        self.assertEqual(frozenset(relation_reference_paths), expected_relation_reference_paths)

        http_roots = (
            PACKAGE_ROOT / "surfaces" / "http",
            PACKAGE_ROOT / "app" / "server",
        )
        for path in sorted(
            path for root in http_roots if root.exists() for path in root.rglob("*.py")
        ):
            relative = path.relative_to(PROJECT_ROOT)
            if "__pycache__" in relative.parts or "generated" in relative.parts:
                continue
            normalized_relative = str(relative).casefold()
            source = path.read_text(encoding="utf-8")
            for term in http_web_shell_api_terms:
                if term.casefold() in normalized_relative:
                    offenders.append(f"{relative} path contains {term}")
                if term in source:
                    offenders.append(f"{relative} contains {term}")
            for route_path, method in sorted(registered_http_route_path_methods(path)):
                normalized_route_path = route_path.casefold()
                normalized_route_path_kebab = normalized_route_path.replace("_", "-")
                normalized_route_path_compact = (
                    normalized_route_path.replace("/", "").replace("-", "").replace("_", "")
                )
                if "conversation" in normalized_route_path and "main" in normalized_route_path:
                    offenders.append(f"{relative} registers {method} {route_path}")
                if (
                    normalized_route_path_kebab in {"/api/v1/main", "/main"}
                    or normalized_route_path_kebab.startswith("/api/v1/main/")
                    or normalized_route_path_kebab.startswith("/main/")
                    or "/local-main" in normalized_route_path_kebab
                    or "/main-conversation" in normalized_route_path_kebab
                    or "/conversations/default" in normalized_route_path_kebab
                    or "/conversation/default" in normalized_route_path_kebab
                    or any(
                        term in normalized_route_path_compact
                        for term in (
                            "localmain",
                            "mainconversation",
                            "defaultconversation",
                            "conversationdefault",
                            "conversationsdefault",
                        )
                    )
                ):
                    offenders.append(f"{relative} registers {method} {route_path}")

        for relative_path, source in shell_web_source_map(include_tests=False).items():
            relative = Path("shell") / "web" / "src" / relative_path
            if "generated" in relative.parts:
                continue
            normalized_relative = str(relative).casefold()
            for term in http_web_shell_api_terms:
                if term.casefold() in normalized_relative:
                    offenders.append(f"{relative} path contains {term}")
                if term in source:
                    offenders.append(f"{relative} contains {term}")

        self.assertEqual(offenders, [])

    def test_context_preview_adds_no_kernel_http_shell_provider_or_model_turn_drift(
        self,
    ) -> None:
        forbidden_kernel_terms = (
            "context_preview",
            "preview_context_for_conversation",
            "ContextPreviewResult",
            "CONVERSATION_CONTEXT_PREVIEW_COMMAND",
        )
        offenders = []

        for path in python_source_files():
            if (PACKAGE_ROOT / "kernel") not in path.parents:
                continue
            source = path.read_text(encoding="utf-8")
            for term in forbidden_kernel_terms:
                if term in source:
                    offenders.append(f"{path.relative_to(PROJECT_ROOT)} contains {term}")

        http_roots = (
            PACKAGE_ROOT / "surfaces" / "http",
            PACKAGE_ROOT / "app" / "server",
        )
        http_terms = (
            "context_preview",
            "preview_context_for_conversation",
            "ContextPreviewResult",
            "CONVERSATION_CONTEXT_PREVIEW_COMMAND",
            "conversations/context",
            "context/preview",
        )
        for path in sorted(
            path for root in http_roots if root.exists() for path in root.rglob("*.py")
        ):
            source = path.read_text(encoding="utf-8")
            for term in http_terms:
                if term in source:
                    offenders.append(f"{path.relative_to(PROJECT_ROOT)} contains {term}")
            for route_path, method in sorted(registered_http_route_path_methods(path)):
                normalized_route_path = route_path.casefold()
                if "conversation" in normalized_route_path and "context" in normalized_route_path:
                    offenders.append(
                        f"{path.relative_to(PROJECT_ROOT)} registers {method} {route_path}"
                    )

        for relative_path, source in shell_web_source_map(include_tests=False).items():
            relative = Path("shell") / "web" / "src" / relative_path
            for term in http_terms:
                if term in source:
                    offenders.append(f"{relative} contains {term}")

        model_turn_source = (
            PACKAGE_ROOT / "app" / "services" / "conversations" / "model_turns.py"
        ).read_text(encoding="utf-8")
        for term in (
            "context_preview",
            "preview_context_for_conversation",
            "ContextPreviewResult",
            "CONVERSATION_CONTEXT_PREVIEW_COMMAND",
        ):
            if term in model_turn_source:
                offenders.append(f"model_turns.py contains {term}")

        model_inference_root = PACKAGE_ROOT / "app" / "services" / "model_inference"
        for path in sorted(model_inference_root.rglob("*.py")):
            source = path.read_text(encoding="utf-8")
            for term in forbidden_kernel_terms:
                if term in source:
                    offenders.append(f"{path.relative_to(PROJECT_ROOT)} contains {term}")

        provider_terms = (
            "invoke_prepared_model_inference_provider",
            "invoke_local_model_inference",
            "prepare_model_inference_provider_invocation",
        )
        context_preview_source = (
            PACKAGE_ROOT / "app" / "services" / "conversations" / "context_preview.py"
        ).read_text(encoding="utf-8")
        for term in provider_terms:
            if term in context_preview_source:
                offenders.append(f"context_preview.py contains {term}")

        self.assertEqual(offenders, [])

    def test_context_bound_conversation_model_turn_has_no_http_shell_or_runtime_context_surface(
        self,
    ) -> None:
        forbidden_terms = (
            "context-model-turn",
            "run_context_bound_conversation_model_turn",
            "CONVERSATION_CONTEXT_MODEL_TURN_COMMAND",
            "kernel.conversations.context_model_turn",
            "ContextBoundConversationModelTurnResult",
        )
        offenders = []

        http_roots = (
            PACKAGE_ROOT / "surfaces" / "http",
            PACKAGE_ROOT / "app" / "server",
        )
        for path in sorted(
            path for root in http_roots if root.exists() for path in root.rglob("*.py")
        ):
            source = path.read_text(encoding="utf-8")
            for term in forbidden_terms:
                if term in source:
                    offenders.append(f"{path.relative_to(PROJECT_ROOT)} contains {term}")
            for route_path, method in sorted(registered_http_route_path_methods(path)):
                normalized_route_path = route_path.casefold()
                if "conversation" in normalized_route_path and "context" in normalized_route_path:
                    offenders.append(
                        f"{path.relative_to(PROJECT_ROOT)} registers {method} {route_path}"
                    )

        for relative_path, source in shell_web_source_map(include_tests=False).items():
            if "generated" in Path(relative_path).parts:
                continue
            relative = Path("shell") / "web" / "src" / relative_path
            for term in forbidden_terms:
                if term in source:
                    offenders.append(f"{relative} contains {term}")

        self.assertEqual(offenders, [])

    def test_context_bound_conversation_model_turn_does_not_add_profile_or_runtime_context_terms(
        self,
    ) -> None:
        checked_paths = (
            PACKAGE_ROOT / "app" / "services" / "conversations" / "context_model_turns.py",
            PACKAGE_ROOT / "app" / "cli" / "main.py",
        )
        forbidden_terms = (
            "ContextAssemblyProfile",
            "ContextBindingPlan",
            "ContextPacket",
            "ContextTrace",
            "context_profile",
            "context_binding_plan",
            "context.contributor",
            "context.composer",
            "load_plugin_runtime_providers",
        )
        offenders = []

        for path in checked_paths:
            source = path.read_text(encoding="utf-8")
            for term in forbidden_terms:
                if term in source:
                    offenders.append(f"{path.relative_to(PROJECT_ROOT)} contains {term}")

        self.assertEqual(offenders, [])

    def test_active_capability_registry_does_not_accept_plugin_manifests(self) -> None:
        registry_path = PACKAGE_ROOT / "kernel" / "services" / "capabilities" / "registry.py"
        text = registry_path.read_text(encoding="utf-8")
        forbidden_symbols = (
            "PluginManifest",
            "from_active_manifests",
            "register_active_manifest",
        )

        offenders = [symbol for symbol in forbidden_symbols if symbol in text]

        self.assertEqual(offenders, [])

    def test_source_catalog_paths_do_not_populate_active_capability_registry(self) -> None:
        source_catalog_paths = (
            PACKAGE_ROOT / "app" / "runtime" / "plugin_manifest_io.py",
            PACKAGE_ROOT / "app" / "runtime" / "plugin_sources.py",
            PACKAGE_ROOT / "app" / "runtime" / "status.py",
            PACKAGE_ROOT / "app" / "services" / "capabilities" / "queries.py",
            PACKAGE_ROOT / "app" / "services" / "plugin_contracts" / "queries.py",
            PACKAGE_ROOT / "app" / "services" / "plugin_settings_schemas" / "queries.py",
            PACKAGE_ROOT / "kernel" / "services" / "capabilities" / "catalog.py",
            PACKAGE_ROOT / "kernel" / "services" / "plugins" / "activation_preflight.py",
            PACKAGE_ROOT / "kernel" / "services" / "plugins" / "connection_type_catalog.py",
            PACKAGE_ROOT / "kernel" / "services" / "plugins" / "contract_catalog.py",
            PACKAGE_ROOT / "kernel" / "services" / "plugins" / "lifecycle.py",
            PACKAGE_ROOT / "kernel" / "services" / "plugins" / "metadata_facet_schema_catalog.py",
            PACKAGE_ROOT / "kernel" / "services" / "plugins" / "settings_schema_catalog.py",
            PACKAGE_ROOT / "kernel" / "services" / "plugins" / "source_catalog.py",
        )
        forbidden_symbols = (
            "ActiveCapabilityRegistry",
            "from_active_manifests",
            "register_active_manifest",
        )
        offenders = []

        for path in source_catalog_paths:
            text = path.read_text(encoding="utf-8")
            for forbidden_symbol in forbidden_symbols:
                if forbidden_symbol in text:
                    offenders.append(
                        f"{path.relative_to(PACKAGE_ROOT)} references {forbidden_symbol}"
                    )

        self.assertEqual(offenders, [])

    def test_core_settings_manifest_remains_source_only_contract_data(self) -> None:
        manifest_path = PROJECT_ROOT / "plugins" / "core.settings" / "plugin.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        plugin_files = sorted(
            str(path.relative_to(manifest_path.parent))
            for path in manifest_path.parent.rglob("*")
            if path.is_file()
        )

        self.assertEqual(plugin_files, ["plugin.json"])
        self.assertEqual(manifest["id"], "ai.branespace.core.settings")
        self.assertEqual(manifest["entrypoints"], {})
        self.assertEqual(manifest["capabilities"], {"provides": [], "requires": []})
        self.assertEqual(manifest["brane_types"], [])
        self.assertEqual(manifest["relation_types"], [])
        self.assertEqual(manifest["event_types"], [])
        self.assertEqual(manifest["projections"], [])
        self.assertEqual(manifest["streams"], [])
        self.assertEqual(manifest["migrations"], [])
        self.assertEqual(
            manifest["settings_schema"],
            {
                "type": "object",
                "additionalProperties": False,
                "description": (
                    "Source-only Core Settings schema boundary. "
                    "It declares no accepted setting keys yet."
                ),
            },
        )

    def test_core_models_manifest_remains_source_only_model_contract_data(
        self,
    ) -> None:
        manifest_path = PROJECT_ROOT / "plugins" / "core.models" / "plugin.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        plugin_files = sorted(
            str(path.relative_to(manifest_path.parent))
            for path in manifest_path.parent.rglob("*")
            if path.is_file()
        )

        self.assertEqual(plugin_files, ["plugin.json"])
        self.assertEqual(manifest["id"], "ai.branespace.core.models")
        self.assertEqual(manifest["entrypoints"], {})
        self.assertEqual(manifest["version"], "0.1.2")
        self.assertEqual(manifest["capabilities"]["provides"], [])
        self.assertEqual(manifest["capabilities"]["requires"], [])
        self.assertEqual(len(manifest["capabilities"]["contracts"]), 2)
        contracts = {
            contract["contract_id"]: contract for contract in manifest["capabilities"]["contracts"]
        }
        self.assertEqual(set(contracts), {"model.infer.v1", "model.embed.v1"})
        model_contract = contracts["model.infer.v1"]
        self.assertEqual(model_contract["contract_id"], "model.infer.v1")
        self.assertEqual(model_contract["capability_name"], "model.infer")
        self.assertEqual(
            model_contract["semantic_profile"]["profile_id"],
            "model.infer.semantics.v1",
        )
        self.assertEqual(
            model_contract["request_schema"]["schema_id"],
            "model.infer.request.v1",
        )
        self.assertEqual(
            model_contract["response_schema"]["schema_id"],
            "model.infer.response.v1",
        )
        embedding_contract = contracts["model.embed.v1"]
        self.assertEqual(embedding_contract["capability_name"], "model.embed")
        self.assertEqual(
            embedding_contract["semantic_profile"]["profile_id"],
            "model.embed.semantics.v1",
        )
        self.assertEqual(
            embedding_contract["request_schema"]["schema_id"],
            "model.embed.request.v1",
        )
        self.assertEqual(
            embedding_contract["response_schema"]["schema_id"],
            "model.embed.response.v1",
        )
        self.assertEqual(manifest["brane_types"], [])
        self.assertEqual(
            manifest["relation_types"],
            ["core.model_invocation.delegated_model_inference"],
        )
        self.assertEqual(manifest["event_types"], [])
        self.assertEqual(manifest["projections"], [])
        self.assertEqual(manifest["streams"], [])
        self.assertEqual(manifest["migrations"], [])
        self.assertEqual(manifest["settings_schema"], {})
        self.assertEqual(
            manifest["metadata_facet_schemas"],
            [
                {
                    "name": "model.infer.provider_metadata",
                    "schema_id": "model.infer.provider_metadata.v1",
                    "subject_type": "provider",
                    "schema": {
                        "type": "object",
                        "additionalProperties": False,
                        "description": (
                            "Source-only model inference provider metadata facet boundary. "
                            "It declares no accepted facet value fields yet."
                        ),
                    },
                },
            ],
        )

    def test_core_memory_manifest_is_contract_only_and_runtime_inert(self) -> None:
        manifest_path = PROJECT_ROOT / "plugins" / "core.memory" / "plugin.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        plugin_files = sorted(
            str(path.relative_to(manifest_path.parent))
            for path in manifest_path.parent.rglob("*")
            if path.is_file()
        )

        self.assertEqual(plugin_files, ["plugin.json"])
        self.assertEqual(manifest["id"], "ai.branespace.core.memory")
        self.assertEqual(manifest["version"], "0.1.0")
        self.assertEqual(manifest["entrypoints"], {})
        self.assertEqual(manifest["capabilities"]["provides"], [])
        self.assertEqual(manifest["capabilities"]["requires"], [])
        self.assertEqual(
            [contract["contract_id"] for contract in manifest["capabilities"]["contracts"]],
            [
                "memory.observe.v1",
                "memory.recall.v1",
                "memory.revectorize.v1",
            ],
        )
        self.assertEqual(manifest["brane_types"], [])
        self.assertEqual(manifest["relation_types"], [])
        self.assertEqual(manifest["event_types"], [])
        self.assertEqual(manifest["projections"], [])
        self.assertEqual(manifest["streams"], [])
        self.assertEqual(manifest["migrations"], [])
        self.assertEqual(manifest["settings_schema"], {})

    def test_delegated_model_inference_relation_literal_stays_contract_scoped(
        self,
    ) -> None:
        relation_type = "core.model_invocation.delegated_model_inference"
        allowed_manifest_path = PROJECT_ROOT / "plugins" / "core.models" / "plugin.json"
        allowed_contract_path = (
            PROJECT_ROOT / "branespace" / "app" / "services" / "model_inference" / "contracts.py"
        )
        allowed_non_runtime_roots = (
            PROJECT_ROOT / "docs",
            PROJECT_ROOT / "tests",
        )

        offenders: list[str] = []
        for path in python_source_and_plugin_manifest_files_under(PROJECT_ROOT):
            if any(path.is_relative_to(root) for root in allowed_non_runtime_roots):
                continue
            if path in {allowed_manifest_path, allowed_contract_path}:
                continue
            if relation_type in path.read_text(encoding="utf-8"):
                offenders.append(str(path.relative_to(PROJECT_ROOT)))

        self.assertEqual(offenders, [])

    def test_delegated_model_inference_inspection_has_no_cli_http_or_shell_surface(
        self,
    ) -> None:
        forbidden_terms = (
            "inspect_model_invocation_delegated_model_inference_links",
            "inspect_delegated_model_inference_trace_parent_links",
            "delegated-model-inference",
            "delegated_model_inference",
            "core.model_invocation.delegated_model_inference",
        )
        checked_roots = (
            PACKAGE_ROOT / "app" / "cli",
            PACKAGE_ROOT / "app" / "server",
            PACKAGE_ROOT / "surfaces" / "http",
            SHELL_WEB_ROOT,
        )
        offenders: list[str] = []

        for root in checked_roots:
            for path in python_source_and_plugin_manifest_files_under(root):
                relative = path.relative_to(PROJECT_ROOT)
                source = path.read_text(encoding="utf-8", errors="ignore")
                for term in forbidden_terms:
                    if term in source:
                        offenders.append(f"{relative} contains {term}")
            if root == SHELL_WEB_ROOT and root.exists():
                for path in sorted(root.rglob("*")):
                    if not path.is_file() or path.suffix not in {".ts", ".tsx", ".js", ".jsx"}:
                        continue
                    relative = path.relative_to(PROJECT_ROOT)
                    source = path.read_text(encoding="utf-8", errors="ignore")
                    for term in forbidden_terms:
                        if term in source:
                            offenders.append(f"{relative} contains {term}")

        self.assertEqual(offenders, [])

    def test_core_artifacts_manifest_remains_source_only_artifact_contract_data(
        self,
    ) -> None:
        manifest_path = PROJECT_ROOT / "plugins" / "core.artifacts" / "plugin.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        plugin_files = sorted(
            str(path.relative_to(manifest_path.parent))
            for path in manifest_path.parent.rglob("*")
            if path.is_file()
        )

        self.assertEqual(plugin_files, ["plugin.json"])
        self.assertEqual(manifest["id"], "ai.branespace.core.artifacts")
        self.assertEqual(manifest["entrypoints"], {})
        self.assertEqual(manifest["capabilities"], {"provides": [], "requires": []})
        self.assertEqual(
            manifest["brane_types"],
            [
                "core.artifact",
                "core.artifact.version",
            ],
        )
        self.assertEqual(
            manifest["relation_types"],
            [
                "core.artifact.has_version",
                "core.artifact.has_content_object",
            ],
        )
        self.assertEqual(manifest["event_types"], [])
        self.assertEqual(manifest["projections"], [])
        self.assertEqual(manifest["streams"], [])
        self.assertEqual(manifest["migrations"], [])
        self.assertEqual(manifest["settings_schema"], {})

    def test_core_conversations_manifest_remains_source_only_conversation_contract_data(
        self,
    ) -> None:
        manifest_path = PROJECT_ROOT / "plugins" / "core.conversations" / "plugin.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        plugin_files = sorted(
            str(path.relative_to(manifest_path.parent))
            for path in manifest_path.parent.rglob("*")
            if path.is_file()
        )

        self.assertEqual(plugin_files, ["plugin.json"])
        self.assertEqual(
            sorted(manifest),
            [
                "brane_types",
                "capabilities",
                "entrypoints",
                "event_types",
                "id",
                "migrations",
                "name",
                "projections",
                "relation_types",
                "settings_schema",
                "streams",
                "type",
                "version",
            ],
        )
        self.assertEqual(manifest["id"], "ai.branespace.core.conversations")
        self.assertEqual(manifest["name"], "Core Conversations")
        self.assertEqual(manifest["version"], "0.1.0")
        self.assertEqual(manifest["type"], "feature")
        self.assertEqual(manifest["entrypoints"], {})
        self.assertEqual(manifest["capabilities"], {"provides": [], "requires": []})
        self.assertEqual(
            manifest["brane_types"],
            [
                "core.conversation",
                "core.message",
            ],
        )
        self.assertEqual(
            manifest["relation_types"],
            [
                "core.conversation.has_message",
                "core.message.has_content_object",
                "core.message.used_as_model_invocation_input",
                "core.message.generated_by_model_invocation",
                "core.conversations.local_main_conversation",
                "core.message.authored_by",
                "core.message.generated_by_capability_invocation",
                "core.model_invocation.requested_capability_invocation",
            ],
        )
        self.assertEqual(manifest["event_types"], [])
        self.assertEqual(manifest["projections"], [])
        self.assertEqual(manifest["streams"], [])
        self.assertEqual(manifest["migrations"], [])
        self.assertEqual(manifest["settings_schema"], {})

    def test_message_authorship_source_contract_adds_no_runtime_behavior(self) -> None:
        relation_type = "core.message.authored_by"
        allowed_manifest_path = PROJECT_ROOT / "plugins" / "core.conversations" / "plugin.json"
        allowed_non_runtime_roots = (
            PROJECT_ROOT / "docs",
            PROJECT_ROOT / "tests",
        )

        offenders: list[str] = []
        for path in python_source_and_plugin_manifest_files_under(PROJECT_ROOT):
            if any(path.is_relative_to(root) for root in allowed_non_runtime_roots):
                continue
            if path == allowed_manifest_path:
                continue
            if relation_type in path.read_text(encoding="utf-8"):
                offenders.append(str(path.relative_to(PROJECT_ROOT)))

        self.assertEqual(offenders, [])

    def test_capability_result_message_relation_literal_stays_contract_scoped(
        self,
    ) -> None:
        relation_type = "core.message.generated_by_capability_invocation"
        allowed_manifest_path = PROJECT_ROOT / "plugins" / "core.conversations" / "plugin.json"
        allowed_contract_path = (
            PROJECT_ROOT / "branespace" / "app" / "services" / "conversations" / "contracts.py"
        )
        allowed_non_runtime_roots = (
            PROJECT_ROOT / "docs",
            PROJECT_ROOT / "tests",
        )

        offenders: list[str] = []
        for path in python_source_and_plugin_manifest_files_under(PROJECT_ROOT):
            if any(path.is_relative_to(root) for root in allowed_non_runtime_roots):
                continue
            if path in {allowed_manifest_path, allowed_contract_path}:
                continue
            if relation_type in path.read_text(encoding="utf-8"):
                offenders.append(str(path.relative_to(PROJECT_ROOT)))

        self.assertEqual(offenders, [])

    def test_model_capability_request_causality_relation_literal_stays_runtime_scoped(
        self,
    ) -> None:
        relation_type = "core.model_invocation.requested_capability_invocation"
        allowed_manifest_path = PROJECT_ROOT / "plugins" / "core.conversations" / "plugin.json"
        allowed_contract_path = (
            PROJECT_ROOT / "branespace" / "app" / "services" / "conversations" / "contracts.py"
        )
        allowed_non_runtime_roots = (
            PROJECT_ROOT / "docs",
            PROJECT_ROOT / "tests",
        )

        offenders: list[str] = []
        for path in python_source_and_plugin_manifest_files_under(PROJECT_ROOT):
            if any(path.is_relative_to(root) for root in allowed_non_runtime_roots):
                continue
            if path in {allowed_manifest_path, allowed_contract_path}:
                continue
            if relation_type in path.read_text(encoding="utf-8"):
                offenders.append(str(path.relative_to(PROJECT_ROOT)))

        self.assertEqual(offenders, [])

    def test_model_capability_request_causality_has_no_http_shell_or_tool_runtime(
        self,
    ) -> None:
        forbidden_terms = (
            "record-model-capability-request",
            "record_model_capability_request_causality",
            "conversations causality",
            "conversations turn-step",
            "inspect_turn_step_chain",
            "inspect_model_invocation_capability_request_links",
            "inspect_capability_invocation_model_request_links",
            "CONVERSATION_RECORD_MODEL_CAPABILITY_REQUEST_COMMAND",
            "kernel.conversations.record_model_capability_request",
            "core.model_invocation.requested_capability_invocation",
        )
        checked_roots = (
            PACKAGE_ROOT / "surfaces" / "http",
            PACKAGE_ROOT / "app" / "server",
            PACKAGE_ROOT / "app" / "services" / "model_inference",
            PACKAGE_ROOT / "app" / "services" / "capability_invocations",
            PACKAGE_ROOT / "app" / "services" / "plugin_runtime",
        )
        offenders: list[str] = []

        for root in checked_roots:
            for path in python_source_and_plugin_manifest_files_under(root):
                relative = path.relative_to(PROJECT_ROOT)
                source = path.read_text(encoding="utf-8")
                for term in forbidden_terms:
                    if term in source:
                        offenders.append(f"{relative} contains {term}")
                if (PACKAGE_ROOT / "surfaces" / "http") in path.parents:
                    for route_path, method in sorted(registered_http_route_path_methods(path)):
                        normalized_route_path = route_path.casefold()
                        if "conversation" in normalized_route_path and (
                            "capability" in normalized_route_path
                            or "model" in normalized_route_path
                            or "causality" in normalized_route_path
                            or "turn-step" in normalized_route_path
                            or "turn_step" in normalized_route_path
                        ):
                            offenders.append(f"{relative} registers {method} {route_path}")

        for relative_path, source in shell_web_source_map(include_tests=False).items():
            if "generated" in Path(relative_path).parts:
                continue
            relative = Path("shell") / "web" / "src" / relative_path
            for term in forbidden_terms:
                if term in source:
                    offenders.append(f"{relative} contains {term}")

        migration_text = "\n".join(
            path.read_text(encoding="utf-8")
            for path in (PACKAGE_ROOT / "data_layer" / "sqlite" / "migrations").glob("*.sql")
        )
        for term in (
            "model_capability_request",
            "requested_capability_invocation",
            "turn_step_chain",
            "tool_calls",
            "tool_results",
        ):
            if term in migration_text:
                offenders.append(f"sqlite migration contains {term}")

        self.assertEqual(offenders, [])

    def test_core_context_assembly_manifest_remains_inert_stewardship_data(
        self,
    ) -> None:
        manifest_path = PROJECT_ROOT / "plugins" / "core.context_assembly" / "plugin.json"
        self.assertTrue(manifest_path.is_file())
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        plugin_files = sorted(
            str(path.relative_to(manifest_path.parent))
            for path in manifest_path.parent.rglob("*")
            if path.is_file()
        )
        self.assertEqual(plugin_files, ["plugin.json"])
        self.assertEqual(
            sorted(manifest),
            [
                "brane_types",
                "capabilities",
                "entrypoints",
                "event_types",
                "id",
                "migrations",
                "name",
                "projections",
                "relation_types",
                "settings_schema",
                "streams",
                "type",
                "version",
            ],
        )
        self.assertEqual(manifest["id"], "ai.branespace.core.context_assembly")
        self.assertEqual(manifest["name"], "Core Context Assembly")
        self.assertEqual(manifest["version"], "0.1.0")
        self.assertEqual(manifest["type"], "feature")
        self.assertEqual(manifest["entrypoints"], {})
        self.assertEqual(
            manifest["capabilities"],
            {
                "provides": [],
                "requires": [],
            },
        )
        self.assertEqual(manifest["brane_types"], [])
        self.assertEqual(manifest["relation_types"], [])
        self.assertEqual(manifest["event_types"], [])
        self.assertEqual(manifest["projections"], [])
        self.assertEqual(manifest["streams"], [])
        self.assertEqual(manifest["migrations"], [])
        self.assertEqual(manifest["settings_schema"], {})

    def test_conversation_read_queries_add_no_conversation_specific_migrations(
        self,
    ) -> None:
        migration_text = "\n".join(
            path.read_text(encoding="utf-8")
            for path in (PACKAGE_ROOT / "data_layer" / "sqlite" / "migrations").glob("*.sql")
        )

        forbidden_terms = (
            "conversation_messages",
            "conversation_timeline",
            "message_content",
            "current_conversation",
            "conversation_turns",
            "model_turns",
            "message_model_provenance",
            "model_invocation_message_links",
        )
        for term in forbidden_terms:
            with self.subTest(term=term):
                self.assertNotIn(term, migration_text)

    def test_conversation_model_turn_does_not_add_transcript_or_history_tables(
        self,
    ) -> None:
        migration_text = "\n".join(
            path.read_text(encoding="utf-8")
            for path in (PACKAGE_ROOT / "data_layer" / "sqlite" / "migrations").glob("*.sql")
        )

        forbidden_terms = (
            "conversation_messages",
            "message_transcript",
            "chat_messages",
            "assistant_messages",
            "conversation_history",
            "message_roles",
            "message_participants",
        )
        for term in forbidden_terms:
            with self.subTest(term=term):
                self.assertNotIn(term, migration_text)

    def test_conversation_append_window_adds_no_http_shell_model_or_transcript_surface(
        self,
    ) -> None:
        forbidden_relation_type = "core.conversation.has_message"
        forbidden_source_roots = (
            PACKAGE_ROOT / "surfaces",
            PACKAGE_ROOT / "app" / "server",
        )
        checked_files = []
        offenders = []

        for path in python_source_and_plugin_manifest_files_under(PACKAGE_ROOT):
            if not any(
                root.exists() and path.is_relative_to(root) for root in forbidden_source_roots
            ):
                continue
            relative = path.relative_to(PROJECT_ROOT)
            checked_files.append(str(relative))
            source = path.read_text(encoding="utf-8")
            if forbidden_relation_type in source:
                offenders.append(f"{relative} contains {forbidden_relation_type}")

        self.assertTrue(checked_files)
        self.assertEqual(offenders, [])

        migration_text = "\n".join(
            path.read_text(encoding="utf-8")
            for path in (PACKAGE_ROOT / "data_layer" / "sqlite" / "migrations").glob("*.sql")
        )

        self.assertIn("relation_adjacency", migration_text)
        for term in ("conversation_messages", "message_text"):
            with self.subTest(term=term):
                self.assertNotIn(term, migration_text)

    def test_first_party_connection_type_manifests_remain_source_only(self) -> None:
        expected = {
            "provider.anthropic": {
                "id": "ai.branespace.provider.anthropic",
                "connection_type_id": "ai.branespace.provider.anthropic.connection.account",
            },
            "provider.gemini": {
                "id": "ai.branespace.provider.gemini",
                "connection_type_id": "ai.branespace.provider.gemini.connection.account",
            },
            "search.brave": {
                "id": "ai.branespace.search.brave",
                "connection_type_id": "ai.branespace.search.brave.connection.account",
            },
            "channel.slack": {
                "id": "ai.branespace.channel.slack",
                "connection_type_id": "ai.branespace.channel.slack.connection.workspace",
            },
        }

        for plugin_dir, expectation in expected.items():
            with self.subTest(plugin_dir=plugin_dir):
                manifest_path = PROJECT_ROOT / "plugins" / plugin_dir / "plugin.json"
                manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
                plugin_files = sorted(
                    str(path.relative_to(manifest_path.parent))
                    for path in manifest_path.parent.rglob("*")
                    if path.is_file() and "__pycache__" not in path.parts
                )

                self.assertEqual(plugin_files, ["plugin.json"])
                self.assertEqual(manifest["id"], expectation["id"])
                self.assertEqual(manifest["entrypoints"], {})
                self.assertEqual(manifest["capabilities"], {"provides": [], "requires": []})
                self.assertEqual(manifest["brane_types"], [])
                self.assertEqual(manifest["relation_types"], [])
                self.assertEqual(manifest["event_types"], [])
                self.assertEqual(manifest["projections"], [])
                self.assertEqual(manifest["streams"], [])
                self.assertEqual(manifest["migrations"], [])
                self.assertEqual(manifest["settings_schema"], {})
                self.assertEqual(len(manifest["connection_types"]), 1)
                self.assertEqual(
                    manifest["connection_types"][0]["id"],
                    expectation["connection_type_id"],
                )

    def test_activation_paths_do_not_populate_active_capability_registry_or_load_runtime(
        self,
    ) -> None:
        activation_paths = (
            PACKAGE_ROOT / "kernel" / "services" / "plugins" / "activation.py",
            PACKAGE_ROOT / "app" / "services" / "plugins" / "commands.py",
        )
        forbidden_symbols = (
            "ActiveCapabilityRegistry",
            "from_active_manifests",
            "register_active_manifest",
            "__import__",
            "importlib",
            "runpy",
            "subprocess",
        )
        offenders = []

        for path in activation_paths:
            offenders.extend(text_symbol_references(path, forbidden_symbols))

        self.assertEqual(offenders, [])

    def test_activated_contract_paths_do_not_populate_active_providers_or_load_runtime(
        self,
    ) -> None:
        activated_contract_paths = (
            PACKAGE_ROOT / "kernel" / "services" / "plugins" / "activated_contracts.py",
            PACKAGE_ROOT / "app" / "services" / "activated_plugin_contracts" / "__init__.py",
            PACKAGE_ROOT / "app" / "services" / "activated_plugin_contracts" / "dtos.py",
            PACKAGE_ROOT / "app" / "services" / "activated_plugin_contracts" / "queries.py",
            PACKAGE_ROOT / "app" / "server" / "activated_plugin_contracts.py",
            PACKAGE_ROOT / "surfaces" / "http" / "contracts" / "activated_plugin_contracts.py",
            PACKAGE_ROOT / "surfaces" / "http" / "schemas" / "activated_plugin_contracts.py",
            PACKAGE_ROOT / "surfaces" / "http" / "routes" / "activated_plugin_contracts.py",
        )
        forbidden_symbols = (
            "ActiveCapabilityRegistry",
            "from_active_manifests",
            "register_active_manifest",
            "__import__",
            "importlib",
            "runpy",
            "subprocess",
            "connect_plugin_database",
            "load_plugin_migrations",
            "run_plugin_migrations",
        )
        offenders = []

        for path in activated_contract_paths:
            if not path.exists():
                continue
            offenders.extend(text_symbol_references(path, forbidden_symbols))

        self.assertEqual(offenders, [])

    def test_runtime_loading_imports_are_confined_to_admitted_composition_paths(self) -> None:
        allowed_prefix = ("app", "services", "plugin_runtime")
        allowed_runtime_paths = {
            # ADR-122's clean provider supervisor reuses the verified snapshot loader
            # without importing the plugin-runtime command composition module.
            Path("app/runtime/plugin_runtime_snapshot_imports.py"),
            # ADR-122's exact dedicated host supervisor is the only runtime process
            # composition allowed to load that verified snapshot and callback.
            Path("app/runtime/computer_supervisor.py"),
            Path("app/runtime/computer_supervisor_worker.py"),
        }
        offenders = []

        for path in python_source_files():
            relative_path = path.relative_to(PACKAGE_ROOT)
            if relative_path.parts[:3] == allowed_prefix or relative_path in allowed_runtime_paths:
                continue
            offenders.extend(runtime_loading_symbol_references(path))

        self.assertEqual(offenders, [])

    def test_provider_handler_callables_stay_confined_to_app_plugin_runtime_service(
        self,
    ) -> None:
        allowed_prefix = ("app", "services", "plugin_runtime")
        allowed_paths = {
            Path("app") / "services" / "capability_invocations" / "queries.py",
            # ADR-116 derives and revalidates the dedicated agent/model binding here.
            Path("app") / "services" / "agent_runs" / "bindings.py",
            # ADR-121 derives the distinct Memory-aware agent/model prebinding here.
            Path("app") / "services" / "agent_runs" / "memory_aware_bindings.py",
            # ADR-121 derives the exact Memory provider database facet binding here.
            Path("app") / "services" / "memory_provider_databases" / "queries.py",
            # ADR-121 prepares and revalidates the exact selected Memory handler here.
            Path("app") / "services" / "memory_operations" / "plans.py",
            # ADR-121 reacquires the exact Job-bound Memory handler here.
            Path("app") / "services" / "memory_revectorizations" / "reacquisition.py",
        }
        forbidden_symbols = (
            "ProviderHandlerReference",
            "ProviderHandler",
            "provider_handlers",
        )
        offenders = []

        for path in python_source_files():
            relative_path = path.relative_to(PACKAGE_ROOT)
            if relative_path.parts[:3] == allowed_prefix:
                continue
            if relative_path in allowed_paths:
                continue
            offenders.extend(text_symbol_references(path, forbidden_symbols))

        self.assertEqual(offenders, [])

    def test_memory_active_generation_pin_resolver_reference_has_one_exact_coordinator(
        self,
    ) -> None:
        allowed_prefix = ("app", "services", "plugin_runtime")
        allowed_path = Path("app") / "services" / "memory_operations" / "active_generation_pins.py"
        offenders = []

        for path in python_source_files():
            relative_path = path.relative_to(PACKAGE_ROOT)
            if relative_path.parts[:3] == allowed_prefix or relative_path == allowed_path:
                continue
            offenders.extend(
                text_symbol_references(
                    path,
                    ("MemoryActiveGenerationPinResolverReference",),
                )
            )

        self.assertEqual(offenders, [])

    def test_memory_provider_database_composition_is_confined_to_exact_memory_bridges(
        self,
    ) -> None:
        allowed_prefix = ("app", "services", "memory_provider_databases")
        allowed_paths = {
            Path("app") / "services" / "memory_operations" / "database_facets.py",
            Path("app") / "services" / "memory_operations" / "active_generation_pins.py",
            Path("app") / "services" / "memory_operations" / "profile_database_facets.py",
            Path("app") / "services" / "memory_revectorizations" / "provider_context.py",
            Path("app") / "services" / "memory_revectorizations" / "reacquisition.py",
            # ADR-121 gives one operation-specific runner the exact private facet.
            Path("app") / "services" / "memory_revectorizations" / "runner.py",
        }
        internal_symbols = (
            "MemoryProviderDatabaseContext",
            "MemoryProviderDatabaseOperation",
            "MemoryProviderDatabaseOperationSnapshot",
            "MemoryProviderDatabaseSessionMode",
            "branespace.app.services.memory_provider_databases.dtos",
            "_PreparedMemoryProviderDatabase",
            "_PreparedMemoryActiveGenerationPinDatabase",
            "_open_memory_provider_database",
            "_prepare_memory_active_generation_pin_database",
            "_prepare_memory_revectorization_active_generation_pin_database",
            "_prepare_memory_provider_database",
            "_read_prepared_memory_active_generation_pin_database",
        )
        offenders = []

        for path in python_source_files():
            relative_path = path.relative_to(PACKAGE_ROOT)
            if relative_path.parts[:3] == allowed_prefix:
                continue
            if relative_path in allowed_paths:
                continue
            offenders.extend(text_symbol_references(path, internal_symbols))

        facet_root = PACKAGE_ROOT / "app" / "services" / "memory_provider_databases"
        for path in sorted(facet_root.glob("*.py")):
            offenders.extend(
                text_symbol_references(
                    path,
                    (
                        "ProviderInvocationContext",
                        "branespace.app.cli",
                        "branespace.surfaces.http",
                    ),
                )
            )
        package_source = (facet_root / "__init__.py").read_text(encoding="utf-8")
        if "__all__: tuple[str, ...] = ()" not in package_source:
            offenders.append(
                "memory_provider_databases/__init__.py must keep the raw Task 7 seam private"
            )

        for path in sorted(facet_root.glob("*.py")):
            offenders.extend(
                text_symbol_references(
                    path,
                    ("branespace.app.services.memory_operations.database_facets",),
                )
            )

        self.assertEqual(offenders, [])

    def test_memory_profile_database_bridge_never_owns_lower_task_7_authority(self) -> None:
        path = (
            PACKAGE_ROOT / "app" / "services" / "memory_operations" / "profile_database_facets.py"
        )
        tree = ast.parse(path.read_text(encoding="utf-8"))
        forbidden_package = "branespace.app.services.memory_provider_databases"
        forbidden_modules = {
            f"{forbidden_package}.commands",
            f"{forbidden_package}.queries",
        }
        forbidden_module_members = {
            "commands",
            "memory_provider_databases",
            "queries",
        }
        forbidden_names = {
            "MemoryProviderDatabaseContext",
            "MemoryProviderDatabaseOperation",
            "_MemoryProfileProviderDatabaseOperation",
            "_PreparedMemoryProviderDatabase",
            "_PreparedMemoryProfileProviderDatabase",
            "_open_memory_provider_database",
            "_open_memory_profile_provider_database",
            "_prepare_memory_provider_database",
            "_prepare_memory_profile_provider_database",
            "_revalidate_prepared_memory_provider_database",
            "_revalidate_prepared_memory_profile_provider_database",
            "_profile_provider_database_for_claimed_effect",
        }
        offenders = []
        for node in ast.walk(tree):
            forbidden_reference = False
            if isinstance(node, ast.Import):
                forbidden_reference = any(
                    alias.name == forbidden_package or alias.name in forbidden_modules
                    for alias in node.names
                )
            elif isinstance(node, ast.ImportFrom):
                imported_names = {alias.name for alias in node.names}
                forbidden_reference = (
                    node.module in forbidden_modules
                    or (
                        node.module == forbidden_package
                        and bool(imported_names & (forbidden_module_members | forbidden_names))
                    )
                    or bool(imported_names & forbidden_names)
                    or (
                        node.module == "branespace.app.services"
                        and "memory_provider_databases" in imported_names
                    )
                )
            elif isinstance(node, ast.Name):
                forbidden_reference = node.id in forbidden_names
            elif isinstance(node, ast.Attribute):
                forbidden_reference = node.attr in (forbidden_module_members | forbidden_names)
            if forbidden_reference:
                offenders.append(f"{path.relative_to(PACKAGE_ROOT)}:{node.lineno}")

        self.assertEqual(offenders, [])

    def test_lower_profile_database_authority_is_confined_to_capsule_composition(self) -> None:
        allowed_prefix = ("app", "services", "memory_provider_databases")
        allowed_path = Path("app") / "services" / "memory_operations" / "active_generation_pins.py"
        forbidden_names = {
            "_MemoryProfileProviderDatabaseOperation",
            "_PreparedMemoryProfileProviderDatabase",
            "_open_memory_profile_provider_database",
            "_prepare_memory_profile_provider_database",
            "_revalidate_prepared_memory_profile_provider_database",
        }
        offenders = []

        for path in python_source_files():
            relative_path = path.relative_to(PACKAGE_ROOT)
            if relative_path.parts[:3] == allowed_prefix or relative_path == allowed_path:
                continue
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                referenced_names: tuple[str, ...] = ()
                if isinstance(node, ast.ImportFrom):
                    referenced_names = tuple(alias.name for alias in node.names)
                elif isinstance(node, ast.Name):
                    referenced_names = (node.id,)
                elif isinstance(node, ast.Attribute):
                    referenced_names = (node.attr,)
                if any(name in forbidden_names for name in referenced_names):
                    offenders.append(f"{relative_path}:{node.lineno}")

        self.assertEqual(offenders, [])

    def test_mounted_runtime_host_identity_is_confined_to_explicit_host_custody(self) -> None:
        allowed_paths = {
            Path("app") / "services" / "plugin_runtime" / "mount.py",
            # The Memory-aware outer seal binds agent/model roles to one exact host.
            Path("app") / "services" / "agent_runs" / "memory_aware_bindings.py",
            # The composite owner revalidates that exact host before each effect.
            Path("app") / "services" / "agent_runs" / "memory_aware_execution.py",
            # Final profile preparation revalidates every lane against that host.
            Path("app") / "services" / "agent_runs" / "memory_aware_profile_preparation.py",
            # The private coordinator cross-checks the selected child against that host.
            Path("app") / "services" / "agent_runs" / "memory_aware_coordinator.py",
            Path("app") / "services" / "memory_provider_databases" / "queries.py",
            Path("app") / "services" / "memory_operations" / "database_facets.py",
            # Finalized profile coordination is sealed to one mounted host.
            Path("app") / "services" / "memory_operations" / "profile_coordination.py",
            # Transient options are inspected from one exact mounted generation.
            Path("app") / "services" / "model_provider_options" / "queries.py",
            # ADR-121 binds cutover checks to the exact reacquired mounted host.
            Path("app") / "services" / "memory_revectorizations" / "context_checkpoints.py",
            # ADR-121 validates the exact mounted host before reacquiring a context.
            Path("app") / "services" / "memory_revectorizations" / "reacquisition.py",
            # ADR-121 validates one operation-specific recovery driver's host once.
            Path("app") / "services" / "memory_revectorizations" / "driver.py",
            # ADR-121 validates the host before one synchronous Job attempt.
            Path("app") / "services" / "memory_revectorizations" / "runner.py",
        }
        offenders = []

        for path in python_source_files():
            relative_path = path.relative_to(PACKAGE_ROOT)
            if relative_path in allowed_paths:
                continue
            offenders.extend(
                text_symbol_references(
                    path,
                    (
                        "_MountedPluginRuntimeHostIdentity",
                        "_matches_host_identity",
                        "loading_result_for_host",
                    ),
                )
            )

        self.assertEqual(offenders, [])

    def test_kernel_data_and_surfaces_do_not_import_plugin_runtime_loader(self) -> None:
        forbidden_prefixes = ("branespace.app.services.plugin_runtime",)
        boundary_roots = (
            PACKAGE_ROOT / "kernel",
            PACKAGE_ROOT / "data_layer",
            PACKAGE_ROOT / "surfaces",
        )
        offenders = []

        for root in boundary_roots:
            for path in root.rglob("*.py"):
                for reference in import_references(path):
                    if imports_forbidden_prefix(reference.module_name, forbidden_prefixes):
                        offenders.append(
                            f"{path.relative_to(PACKAGE_ROOT)} imports "
                            f"{reference.module_name} on line {reference.lineno}"
                        )

        self.assertEqual(offenders, [])

    def test_source_activation_and_activated_contract_paths_do_not_runtime_load(self) -> None:
        inert_paths = (
            PACKAGE_ROOT / "app" / "runtime" / "plugin_manifest_io.py",
            PACKAGE_ROOT / "app" / "runtime" / "plugin_sources.py",
            PACKAGE_ROOT / "app" / "services" / "plugins" / "commands.py",
            PACKAGE_ROOT / "kernel" / "services" / "plugins" / "activation_preflight.py",
            PACKAGE_ROOT / "kernel" / "services" / "plugins" / "activation.py",
            PACKAGE_ROOT / "kernel" / "services" / "plugins" / "activated_contracts.py",
            PACKAGE_ROOT / "app" / "services" / "activated_plugin_contracts" / "queries.py",
        )
        forbidden_symbols = (
            "load_plugin_runtime_providers",
            "RuntimeRegistrationContext",
            "importlib",
            "__import__",
            "runpy",
            "subprocess",
        )
        offenders = []

        for path in inert_paths:
            offenders.extend(text_symbol_references(path, forbidden_symbols))
            offenders.extend(runtime_loading_symbol_references(path))

        self.assertEqual(offenders, [])

    def test_kernel_activation_does_not_import_plugin_migration_sqlite_boundary(self) -> None:
        activation_path = PACKAGE_ROOT / "kernel" / "services" / "plugins" / "activation.py"
        forbidden_symbols = (
            "branespace.data_layer",
            "connect_plugin_database",
            "load_plugin_migrations",
            "plugin_database_path",
            "run_plugin_migrations",
        )
        text = activation_path.read_text(encoding="utf-8")
        offenders = [
            forbidden_symbol for forbidden_symbol in forbidden_symbols if forbidden_symbol in text
        ]

        self.assertEqual(offenders, [])

    def test_no_plugin_phase_or_activated_contract_projection_table_or_lifecycle_cache_is_declared(
        self,
    ) -> None:
        migration_root = PACKAGE_ROOT / "data_layer" / "sqlite" / "migrations"
        forbidden_symbols = (
            "activated_plugin_contracts",
            "activated_contracts",
            "plugin_phase_status",
            "projection_phase",
        )
        offenders = []

        for path in sorted(migration_root.glob("*.sql")):
            text = path.read_text(encoding="utf-8")
            for forbidden_symbol in forbidden_symbols:
                if forbidden_symbol in text:
                    offenders.append(
                        f"{path.relative_to(PACKAGE_ROOT)} references {forbidden_symbol}"
                    )

        self.assertEqual(offenders, [])

    def test_activation_preflight_dependency_solver_uses_bounded_iteration(self) -> None:
        preflight_path = (
            PACKAGE_ROOT / "kernel" / "services" / "plugins" / "activation_preflight.py"
        )
        tree = ast.parse(preflight_path.read_text(encoding="utf-8"))
        offenders = [
            node.lineno
            for node in ast.walk(tree)
            if isinstance(node, ast.While)
            and isinstance(node.test, ast.Constant)
            and node.test.value is True
        ]

        self.assertEqual(offenders, [])

    def test_activation_preflight_remains_filesystem_and_runtime_inert(self) -> None:
        preflight_path = (
            PACKAGE_ROOT / "kernel" / "services" / "plugins" / "activation_preflight.py"
        )
        forbidden_imports = (
            "importlib",
            "os",
            "pathlib",
            "runpy",
            "sqlite3",
            "subprocess",
        )
        forbidden_calls = (
            "__import__",
            "compile",
            "eval",
            "exec",
            "open",
        )
        forbidden_methods = (
            "exists",
            "glob",
            "is_dir",
            "is_file",
            "iterdir",
            "mkdir",
            "open",
            "read_bytes",
            "read_text",
            "rglob",
            "unlink",
            "write_bytes",
            "write_text",
        )

        offenders = []
        for imported_name in imported_module_names(preflight_path):
            if imports_forbidden_prefix(imported_name, forbidden_imports):
                offenders.append(
                    f"{preflight_path.relative_to(PACKAGE_ROOT)} imports {imported_name}"
                )
        offenders.extend(
            forbidden_call_references(
                preflight_path,
                forbidden_calls=forbidden_calls,
                forbidden_methods=forbidden_methods,
            )
        )

        self.assertEqual(offenders, [])

    def test_plugin_source_discovery_only_checks_migration_file_presence(self) -> None:
        source_path = PACKAGE_ROOT / "app" / "runtime" / "plugin_sources.py"
        forbidden_imports = (
            "importlib",
            "runpy",
            "sqlite3",
            "subprocess",
        )
        forbidden_calls = (
            "__import__",
            "compile",
            "eval",
            "exec",
            "open",
        )
        forbidden_methods = (
            "open",
            "read_bytes",
            "read_text",
            "write_bytes",
            "write_text",
        )

        offenders = []
        for imported_name in imported_module_names(source_path):
            if imports_forbidden_prefix(imported_name, forbidden_imports):
                offenders.append(f"{source_path.relative_to(PACKAGE_ROOT)} imports {imported_name}")
        offenders.extend(
            forbidden_call_references(
                source_path,
                forbidden_calls=forbidden_calls,
                forbidden_methods=forbidden_methods,
            )
        )

        self.assertEqual(offenders, [])

    def test_cli_does_not_compose_plugin_lifecycle_install_dependencies(self) -> None:
        cli_path = PACKAGE_ROOT / "app" / "cli" / "main.py"
        forbidden_symbols = (
            "SQLiteEventStore",
            "SQLitePluginLifecycleStore",
            "SQLiteUnitOfWork",
            "PluginLifecycleService",
        )

        offenders = [
            imported_symbol
            for imported_symbol in imported_symbol_names(cli_path)
            if imported_symbol in forbidden_symbols
        ]

        self.assertEqual(offenders, [])

    def test_cli_does_not_compose_plugin_lifecycle_change_dependencies(self) -> None:
        cli_path = PACKAGE_ROOT / "app" / "cli" / "main.py"
        forbidden_symbols = (
            "SQLiteEventStore",
            "SQLitePluginLifecycleStore",
            "SQLiteUnitOfWork",
            "PluginLifecycleService",
            "PluginLifecycleValidationError",
        )

        offenders = [
            imported_symbol
            for imported_symbol in imported_symbol_names(cli_path)
            if imported_symbol in forbidden_symbols
        ]

        self.assertEqual(offenders, [])

    def test_cli_does_not_compose_plugin_list_dependencies(self) -> None:
        cli_path = PACKAGE_ROOT / "app" / "cli" / "main.py"
        forbidden_symbols = (
            "discover_source_plugins",
            "PluginLifecycleReadError",
            "read_plugin_lifecycle_records",
            "PluginLifecycleRecord",
            "PluginLifecycleState",
            "SourcePluginRecord",
        )

        offenders = [
            imported_symbol
            for imported_symbol in imported_symbol_names(cli_path)
            if imported_symbol in forbidden_symbols
        ]

        self.assertEqual(offenders, [])

    def test_cli_does_not_compose_plugin_preflight_dependencies(self) -> None:
        cli_path = PACKAGE_ROOT / "app" / "cli" / "main.py"
        forbidden_symbols = (
            "build_activation_preflight_report",
            "discover_activation_manifest_candidates",
            "discover_source_plugins",
            "read_plugin_lifecycle_records",
            "ActivationManifestCandidate",
            "PluginActivationPreflightReport",
            "PluginActivationPreflightRecord",
            "PluginLifecycleReadError",
        )

        offenders = [
            imported_symbol
            for imported_symbol in imported_symbol_names(cli_path)
            if imported_symbol in forbidden_symbols
        ]

        self.assertEqual(offenders, [])

    def test_cli_does_not_compose_permission_grant_dependencies(self) -> None:
        cli_path = PACKAGE_ROOT / "app" / "cli" / "main.py"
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
        cli_path = PACKAGE_ROOT / "app" / "cli" / "main.py"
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
        cli_path = PACKAGE_ROOT / "app" / "cli" / "main.py"
        source = cli_path.read_text(encoding="utf-8")
        tree = ast.parse(source)
        build_parser = find_function_definition(tree, "build_parser")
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
                "plugin_source_roots": "plugin_source_roots_from_args(args)",
                "command_origin": "LOCAL_CLI_COMMAND_ORIGIN",
                "actor_id": "args.actor_id",
            },
        )

    def test_app_services_use_explicit_package_layout(self) -> None:
        service_root = PACKAGE_ROOT / "app" / "services"
        root_modules = sorted(
            path.name for path in service_root.glob("*.py") if path.name != "__init__.py"
        )

        missing_modules = []
        unexpected_modules = []
        allowed_modules = {"__init__.py", "dtos.py", "queries.py", "commands.py"}
        allowed_modules_by_package = {
            Path("app/services/computer_executions"): {
                "challenge_packets.py",
                "persistence.py",
                "presenter.py",
                "process_gates.py",
                "resource_preparations.py",
            },
            Path("app/services/agent_runs"): {
                "authority_commands.py",
                "bindings.py",
                "context.py",
                "foreground.py",
                "inspection.py",
                "lifecycle.py",
                "memory_aware_authority.py",
                "memory_aware_authority_commands.py",
                "memory_aware_bindings.py",
                "memory_aware_commands.py",
                "memory_aware_context.py",
                "memory_aware_coordinator.py",
                "memory_aware_dtos.py",
                "memory_aware_execution.py",
                "memory_aware_profile_preparation.py",
                "memory_aware_selection.py",
                "model_child.py",
            },
            Path("app/services/conversations"): {
                "capability_result_messages.py",
                "contracts.py",
                "context_model_turns.py",
                "context_preview.py",
                "main_conversation.py",
                "message_graph.py",
                "model_capability_causality.py",
                "model_turns.py",
                "provenance_queries.py",
                "relation_shapes.py",
                "turn_step_chain.py",
            },
            Path("app/services/connections"): {
                "contract_resolution.py",
                "onboarding.py",
                "secret_cleanup.py",
            },
            Path("app/services/http_command_authority"): {"service.py"},
            Path("app/services/model_inference"): {
                "authority_commands.py",
                "binding_inspection.py",
                "bindings.py",
                "bound_invocations.py",
                "contracts.py",
                "delegation_runtime.py",
                "invocation_event_queries.py",
                "invocation_events.py",
            },
            Path("app/services/model_embedding"): {
                "authority_commands.py",
                "bindings.py",
                "bound_invocations.py",
                "invocation_events.py",
            },
            Path("app/services/model_provider_options"): {
                "foreground.py",
            },
            Path("app/services/memory_operations"): {
                "active_generation_pin_values.py",
                "active_generation_pins.py",
                "authority_commands.py",
                "authority_checks.py",
                "bindings.py",
                "coordinator.py",
                "database_facets.py",
                "execution_profiles.py",
                "fanout.py",
                "invocation_events.py",
                "observations.py",
                "observe_invocations.py",
                "plans.py",
                "profile_coordination.py",
                "profile_database_facets.py",
                "profile_scoped_callers.py",
                "recall_invocations.py",
                "retention_dependencies.py",
            },
            Path("app/services/memory_revectorizations"): {
                "acquisition.py",
                "cancel_commands.py",
                "cancel_dtos.py",
                "context_checkpoints.py",
                "driver.py",
                "foreground.py",
                "provider_context.py",
                "reacquisition.py",
                "runner.py",
                "terminal_reconciliation.py",
                "wake_worker.py",
            },
            Path("app/services/memory_provider_databases"): {
                "pin_reads.py",
            },
            Path("app/services/permissions"): {
                "audit_queries.py",
                "decision_queries.py",
                "promptability_queries.py",
                "recovery_commands.py",
            },
            Path("app/services/plugin_runtime"): {
                "computer_facets.py",
                "computer_mounts.py",
                "health.py",
                "lifecycle.py",
                "mount.py",
                "scopes.py",
            },
        }
        for service_package in sorted(
            path for path in service_root.iterdir() if path.is_dir() and path.name != "__pycache__"
        ):
            module_names = {path.name for path in service_package.glob("*.py")}
            relative_package = service_package.relative_to(PACKAGE_ROOT)
            package_allowed_modules = allowed_modules | allowed_modules_by_package.get(
                relative_package,
                set(),
            )

            for module_name in sorted({"__init__.py", "dtos.py"} - module_names):
                missing_modules.append(f"{relative_package}/{module_name}")
            if not {"queries.py", "commands.py"} & module_names:
                missing_modules.append(f"{relative_package}/queries.py or commands.py")

            for module_name in sorted(module_names - package_allowed_modules):
                unexpected_modules.append(f"{relative_package}/{module_name}")

        self.assertEqual(root_modules, [])
        self.assertEqual(missing_modules, [])
        self.assertEqual(unexpected_modules, [])

    def test_http_command_authority_service_owns_verifier_implementation(self) -> None:
        service_package = PACKAGE_ROOT / "app" / "services" / "http_command_authority"
        service_source = (service_package / "service.py").read_text(encoding="utf-8")
        commands_source = (service_package / "commands.py").read_text(encoding="utf-8")

        service_owned_markers = (
            "import hmac",
            "import secrets",
            "class LocalHttpCommandAuthorityVerifier:",
            "def bearer_token_from_authorization_header(",
            "def generate_local_http_command_authority_token(",
        )

        for marker in service_owned_markers:
            with self.subTest(marker=marker):
                self.assertIn(marker, service_source)
                self.assertNotIn(marker, commands_source)

    def test_command_idempotency_does_not_add_background_worker_or_scheduler(
        self,
    ) -> None:
        command_idempotency_paths = tuple(
            sorted(
                path
                for path in python_source_files()
                if "command_idempotency" in path.relative_to(PACKAGE_ROOT).parts
            )
        )
        forbidden_import_roots = (
            "asyncio",
            "threading",
            "multiprocessing",
            "sched",
        )
        forbidden_symbols = (
            "BackgroundTasks",
            "create_task",
            "ensure_future",
            "while True",
            "APScheduler",
            "schedule",
            "daemon",
        )
        offenders = []

        self.assertTrue(command_idempotency_paths)

        for path in command_idempotency_paths:
            for imported_name in imported_module_names(path):
                if imports_forbidden_prefix(imported_name, forbidden_import_roots):
                    offenders.append(f"{path.relative_to(PACKAGE_ROOT)} imports {imported_name}")
            offenders.extend(text_symbol_references(path, forbidden_symbols))

        self.assertEqual(offenders, [])

    def test_command_idempotency_registry_does_not_persist_payloads_responses_or_tokens(
        self,
    ) -> None:
        registry_paths = (
            PACKAGE_ROOT / "data_layer" / "sqlite" / "migrations" / "0004_command_idempotency.sql",
            PACKAGE_ROOT / "data_layer" / "sqlite" / "command_idempotency" / "store.py",
        )
        forbidden_symbols = (
            "payload_json",
            "response_json",
            "response_data",
            "authority_token",
            "raw_token",
            "secret",
            "handler_name",
            "module_name",
            "traceback",
            "locals",
        )
        offenders = []

        for path in registry_paths:
            offenders.extend(text_symbol_references(path, forbidden_symbols))

        self.assertEqual(offenders, [])

    def test_app_service_dtos_are_transport_and_adapter_neutral(self) -> None:
        forbidden_prefixes = (
            "branespace",
            "fastapi",
            "starlette",
            "uvicorn",
            "pydantic",
            "sqlite3",
            "plugins",
        )
        offenders = []
        for path in (PACKAGE_ROOT / "app" / "services").glob("*/dtos.py"):
            for imported_name in imported_module_names(path):
                if imports_forbidden_prefix(imported_name, forbidden_prefixes):
                    offenders.append(f"{path.relative_to(PACKAGE_ROOT)} imports {imported_name}")

        self.assertEqual(offenders, [])

    def test_app_services_do_not_import_surfaces_server_or_cli(self) -> None:
        forbidden_prefixes = (
            "branespace.surfaces",
            "branespace.app.server",
            "branespace.app.cli",
        )
        offenders = []
        for path in (PACKAGE_ROOT / "app" / "services").rglob("*.py"):
            for imported_name in imported_module_names(path):
                if imports_forbidden_prefix(imported_name, forbidden_prefixes):
                    offenders.append(f"{path.relative_to(PACKAGE_ROOT)} imports {imported_name}")

        self.assertEqual(offenders, [])

    def test_capability_route_inspection_does_not_import_mutation_or_permission_paths(
        self,
    ) -> None:
        capability_route_paths = tuple(
            sorted((PACKAGE_ROOT / "app" / "services" / "capability_routes").rglob("*.py"))
        ) + (
            PACKAGE_ROOT / "kernel" / "domain" / "capability_routing.py",
            PACKAGE_ROOT / "kernel" / "services" / "capabilities" / "routing.py",
            PACKAGE_ROOT / "kernel" / "services" / "capabilities" / "__init__.py",
        )
        forbidden_import_roots = (
            "branespace.app.services.permissions",
            "branespace.kernel.services.permissions",
            "branespace.kernel.domain.commands",
            "branespace.data_layer.sqlite.events",
            "branespace.data_layer.sqlite.permissions",
            "branespace.data_layer.sqlite.plugins",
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
            sorted((PACKAGE_ROOT / "app" / "services" / "capability_admissions").rglob("*.py"))
        ) + (PACKAGE_ROOT / "kernel" / "services" / "permissions" / "broker.py",)
        forbidden_import_roots = (
            "branespace.kernel.domain.commands",
            "branespace.app.services.plugins.commands",
            "branespace.app.services.permissions.commands",
            "branespace.data_layer.sqlite.events",
            "branespace.data_layer.sqlite.plugins",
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
                (PACKAGE_ROOT / "app" / "services" / "capability_invocation_preflights").rglob(
                    "*.py"
                )
            )
        )
        forbidden_import_roots = (
            "branespace.app.server",
            "branespace.app.services.capability_invocations",
            "branespace.app.services.capability_invocation_envelopes",
            "branespace.app.services.capability_invocation_traces.commands",
            "branespace.app.services.permissions.commands",
            "branespace.app.services.plugins.commands",
            "branespace.data_layer.sqlite.events",
            "branespace.data_layer.sqlite.permissions",
            "branespace.data_layer.sqlite.plugins",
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
                (PACKAGE_ROOT / "app" / "services" / "capability_invocation_envelopes").rglob(
                    "*.py"
                )
            )
        ) + (PACKAGE_ROOT / "kernel" / "domain" / "capability_invocations.py",)
        forbidden_import_roots = (
            "branespace.app.server",
            "branespace.app.services.permissions.commands",
            "branespace.app.services.plugins.commands",
            "branespace.app.services.plugin_runtime",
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

        for path in envelope_paths:
            for reference in import_references(path):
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
        invocation_paths = tuple(
            sorted((PACKAGE_ROOT / "app" / "services" / "capability_invocations").rglob("*.py"))
        )
        forbidden_import_roots = (
            "branespace.app.server",
            "branespace.app.services.permissions.commands",
            "branespace.app.services.plugins.commands",
            "branespace.data_layer",
            "branespace.kernel.ports.events",
            "branespace.kernel.ports.permissions",
            "branespace.kernel.services.events",
            "branespace.kernel.services.permissions.grants",
            "branespace.kernel.services.runtime",
            "branespace.surfaces.http",
            "plugins",
        )
        forbidden_symbols = (
            "EventAppender",
            "EventBus",
            "EventPublisher",
            "InMemoryEventBus",
            "PermissionGrantService",
            "PermissionGrantStore",
            "PublishingEventAppender",
            "PublishingTransactionManager",
            "SQLiteEventStore",
            "SQLitePermissionGrantStore",
            "SQLitePluginLifecycleStore",
            "SQLiteRuntimeStore",
            "RuntimeService",
            "activate_plugin",
            "append_event",
            "create_job",
            "create_run",
            "create_move",
            "disable_plugin",
            "enable_plugin",
            "grant_permission",
            "install_plugin",
            "record_plugin_runtime_observation",
        )
        offenders = []

        for path in invocation_paths:
            for reference in import_references(path):
                if imports_forbidden_prefix(reference.module_name, forbidden_import_roots):
                    offenders.append(
                        f"{path.relative_to(PACKAGE_ROOT)} imports "
                        f"{reference.module_name} on line {reference.lineno}"
                    )
            offenders.extend(text_symbol_references(path, forbidden_symbols))

        self.assertEqual(offenders, [])

    def test_capability_invocation_traces_confine_storage_and_mutation_imports(
        self,
    ) -> None:
        trace_root = PACKAGE_ROOT / "app" / "services" / "capability_invocation_traces"
        trace_paths = tuple(sorted(trace_root.rglob("*.py")))

        self.assertEqual(
            trace_storage_and_mutation_import_offenders(trace_paths, trace_root=trace_root),
            [],
        )

    def test_capability_invocation_http_routes_do_not_import_mutation_paths(
        self,
    ) -> None:
        route_paths = (
            PACKAGE_ROOT / "surfaces" / "http" / "routes" / "capability_invocation_traces.py",
            PACKAGE_ROOT / "surfaces" / "http" / "routes" / "capability_invocation_preflights.py",
            PACKAGE_ROOT
            / "surfaces"
            / "http"
            / "routes"
            / "capability_invocation_local_http_preflights.py",
        )
        forbidden_import_roots = (
            "branespace.kernel.ports.events",
            "branespace.kernel.ports.permissions",
            "branespace.kernel.services.events",
            "branespace.kernel.services.permissions.grants",
            "branespace.kernel.services.runtime",
            "branespace.app.services.capability_invocations",
            "branespace.app.services.capability_invocation_envelopes",
            "branespace.app.services.capability_invocation_traces.commands",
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
            offenders.extend(text_symbol_references(route_path, forbidden_symbols))

        self.assertEqual(offenders, [])

    def test_http_routes_do_not_expose_permission_grant_lifecycle_mutation(
        self,
    ) -> None:
        route_paths = tuple(sorted((PACKAGE_ROOT / "surfaces" / "http" / "routes").rglob("*.py")))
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
        adr_path = PROJECT_ROOT / "docs" / "adr" / "ADR-010-durable-permission-grant-registry.md"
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
            PROJECT_ROOT / "docs" / "adr" / "ADR-034-first-local-capability-provider-invocation.md"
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
            / "ADR-040-local-http-command-authority-and-bounded-idempotency-registry.md"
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
        http_python_paths = tuple(sorted((PACKAGE_ROOT / "surfaces" / "http").rglob("*.py")))
        route_paths = tuple(sorted((PACKAGE_ROOT / "surfaces" / "http" / "routes").rglob("*.py")))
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
            "branespace.app.services.permissions.recovery_commands",
            "recovery_commands",
            "permission.recovery",
            "append_recovery",
            "recovery_event",
            "prompt_id",
            "request_id",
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
        for path in server_python_paths:
            offenders.extend(text_symbol_references(path, forbidden_recovery_symbols))

        self.assertEqual(offenders, [])

    def test_server_permission_recovery_adapter_is_fixed_local_http_subject(
        self,
    ) -> None:
        path = PACKAGE_ROOT / "app" / "server" / "permissions.py"
        source = path.read_text(encoding="utf-8")
        tree = ast.parse(source)
        imports_by_module: dict[str, list[str]] = {}
        for node in ast.walk(tree):
            if not isinstance(node, ast.ImportFrom) or node.module is None:
                continue
            imports_by_module.setdefault(node.module, []).extend(alias.name for alias in node.names)
        service_imports = imports_by_module.get("branespace.app.services.permissions", ())
        self.assertIn("PermissionRecoveryCommandResult", service_imports)
        self.assertIn("recover_system_permission_gate_prompt_from_local_http", service_imports)
        command_imports = imports_by_module.get("branespace.kernel.domain.commands", ())
        self.assertIn("LOCAL_HTTP_COMMAND_ORIGIN", command_imports)
        contract_imports = imports_by_module.get(
            "branespace.surfaces.http.contracts.permissions",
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
                ("plugin_source_roots", "self._plugin_source_roots"),
                ("command_origin", "LOCAL_HTTP_COMMAND_ORIGIN"),
            ),
        )

    def test_server_composition_wires_fixed_permission_recovery_command(self) -> None:
        path = PACKAGE_ROOT / "app" / "server" / "main.py"
        source = path.read_text(encoding="utf-8")
        tree = ast.parse(source)
        permission_imports = tuple(
            alias.name
            for node in ast.walk(tree)
            if isinstance(node, ast.ImportFrom)
            if node.module == "branespace.app.server.permissions"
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
            ),
        )

    def test_http_services_exposes_permission_recovery_command_slot(self) -> None:
        path = PACKAGE_ROOT / "surfaces" / "http" / "contracts" / "services.py"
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

    def test_permission_recovery_http_route_is_fixed_post_only_without_idempotency_or_body_controls(
        self,
    ) -> None:
        http_routes_root = PACKAGE_ROOT / "surfaces" / "http" / "routes"
        route_path = PACKAGE_ROOT / "surfaces" / "http" / "routes" / "permissions.py"
        route_files = tuple(sorted(http_routes_root.rglob("*.py")))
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
            (path, node) for path, node in fixed_route_calls if router_call_methods(node)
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
        contract_path = PACKAGE_ROOT / "surfaces" / "http" / "contracts" / "permissions.py"
        schema_path = PACKAGE_ROOT / "surfaces" / "http" / "schemas" / "permissions.py"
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

    def test_permission_promptability_http_route_is_fixed_read_only_boundary(
        self,
    ) -> None:
        http_routes_root = PACKAGE_ROOT / "surfaces" / "http" / "routes"
        permission_route_path = http_routes_root / "permissions.py"
        route_sources = {
            str(path.relative_to(http_routes_root)): path.read_text(encoding="utf-8")
            for path in sorted(http_routes_root.rglob("*.py"))
        }
        permission_route_source = route_sources["permissions.py"]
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
            (("permissions.py", PERMISSION_PROMPTABILITY_ROUTE),),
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
        server_permissions_path = PACKAGE_ROOT / "app" / "server" / "permissions.py"
        contracts_permissions_path = (
            PACKAGE_ROOT / "surfaces" / "http" / "contracts" / "permissions.py"
        )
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
            tuple(keyword.arg for keyword in promptability_call.keywords),
            ("home", "plugin_source_roots", "runtime_loading_result"),
        )
        self.assertEqual(
            ast.unparse(promptability_call.keywords[0].value),
            "self._app_home",
        )
        self.assertEqual(
            ast.unparse(promptability_call.keywords[1].value),
            "self._plugin_source_roots",
        )
        self.assertEqual(
            ast.unparse(promptability_call.keywords[2].value),
            "self._runtime_loading_result",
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
            PACKAGE_ROOT / "surfaces" / "http" / "application",
            PACKAGE_ROOT / "surfaces" / "http" / "contracts",
            PACKAGE_ROOT / "surfaces" / "http" / "schemas",
        )
        allowed_promptability_paths = {
            PACKAGE_ROOT / "app" / "services" / "permissions" / "__init__.py",
            PACKAGE_ROOT / "app" / "services" / "permissions" / "dtos.py",
            PACKAGE_ROOT / "app" / "services" / "permissions" / "promptability_queries.py",
            PACKAGE_ROOT / "app" / "services" / "permissions" / "recovery_commands.py",
            PACKAGE_ROOT / "app" / "server" / "main.py",
            PACKAGE_ROOT / "app" / "server" / "permissions.py",
            PACKAGE_ROOT / "app" / "cli" / "main.py",
            PACKAGE_ROOT / "surfaces" / "http" / "contracts" / "permissions.py",
            PACKAGE_ROOT / "surfaces" / "http" / "contracts" / "services.py",
            PACKAGE_ROOT / "surfaces" / "http" / "schemas" / "permissions.py",
        }
        allowed_recovery_paths = {
            PACKAGE_ROOT / "app" / "services" / "permissions" / "__init__.py",
            PACKAGE_ROOT / "app" / "services" / "permissions" / "dtos.py",
            PACKAGE_ROOT / "app" / "services" / "permissions" / "recovery_commands.py",
            PACKAGE_ROOT / "app" / "server" / "main.py",
            PACKAGE_ROOT / "app" / "server" / "permissions.py",
            PACKAGE_ROOT / "app" / "cli" / "main.py",
            PACKAGE_ROOT / "surfaces" / "http" / "contracts" / "permissions.py",
            PACKAGE_ROOT / "surfaces" / "http" / "contracts" / "services.py",
            PACKAGE_ROOT / "surfaces" / "http" / "schemas" / "permissions.py",
        }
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

        def exact_line_symbol_references(
            path: Path,
            forbidden_symbols: Iterable[str],
        ) -> tuple[str, ...]:
            path_offenders = []
            for lineno, line in enumerate(
                path.read_text(encoding="utf-8").splitlines(),
                start=1,
            ):
                for forbidden_symbol in sorted(forbidden_symbols):
                    if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", forbidden_symbol):
                        symbol_pattern = re.compile(
                            rf"(?<![A-Za-z0-9_]){re.escape(forbidden_symbol)}"
                            rf"(?![A-Za-z0-9_])"
                        )
                        if symbol_pattern.search(line):
                            path_offenders.append(
                                f"{display_path(path)} references {forbidden_symbol} "
                                f"on line {lineno}"
                            )
                        continue
                    if forbidden_symbol in line:
                        path_offenders.append(
                            f"{display_path(path)} references {forbidden_symbol} on line {lineno}"
                        )
            return tuple(path_offenders)

        for source_root in source_roots:
            for path in sorted(source_root.rglob("*.py")):
                offenders.extend(exact_line_symbol_references(path, forbidden_everywhere_symbols))
                if path not in allowed_promptability_paths:
                    offenders.extend(text_symbol_references(path, promptability_symbols))
                if path not in allowed_recovery_paths:
                    offenders.extend(exact_line_symbol_references(path, recovery_boundary_symbols))

        self.assertEqual(offenders, [])

    def test_generic_permission_grant_command_policy_remains_cli_only(self) -> None:
        path = PACKAGE_ROOT / "app" / "services" / "permissions" / "commands.py"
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
                PACKAGE_ROOT / "app" / "services" / "permissions" / "commands.py",
                "grant_permission",
            ),
            (
                PACKAGE_ROOT / "app" / "services" / "permissions" / "recovery_commands.py",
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

        command_path = PACKAGE_ROOT / "app" / "services" / "permissions" / "commands.py"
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

        package_init = PACKAGE_ROOT / "app" / "services" / "permissions" / "__init__.py"
        init_source = package_init.read_text(encoding="utf-8")
        self.assertNotIn("_grant_permission_through_lifecycle", init_source)

    def test_fixed_local_http_permission_recovery_command_is_not_generic_grant(
        self,
    ) -> None:
        path = PACKAGE_ROOT / "app" / "services" / "permissions" / "recovery_commands.py"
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
        service_path = PACKAGE_ROOT / "app" / "services" / "permissions" / "recovery_commands.py"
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
            "branespace.app.services.capability_invocations",
            "branespace.app.services.local_http_capability_invocations",
            "branespace.app.services.command_idempotency",
            "branespace.app.services.capability_invocation_envelopes",
            "branespace.app.services.capability_invocation_traces",
            "branespace.app.services.plugins",
            "branespace.data_layer.sqlite.plugins",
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

    def test_permission_grant_audit_query_is_read_only_and_transport_neutral(
        self,
    ) -> None:
        audit_path = PACKAGE_ROOT / "app" / "services" / "permissions" / "audit_queries.py"
        forbidden_import_roots = (
            "branespace.app.server",
            "branespace.app.cli",
            "branespace.surfaces",
            "branespace.app.services.permissions.commands",
            "branespace.app.services.plugin_runtime",
            "branespace.app.services.capability_invocations",
            "branespace.data_layer.sqlite.permissions",
            "branespace.data_layer.sqlite.plugins",
            "branespace.data_layer.sqlite.command_idempotency",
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
        http_routes_root = PACKAGE_ROOT / "surfaces" / "http" / "routes"
        permission_route_path = http_routes_root / "permissions.py"
        route_sources = {
            str(path.relative_to(http_routes_root)): path.read_text(encoding="utf-8")
            for path in sorted(http_routes_root.rglob("*.py"))
        }
        permission_route_source = route_sources["permissions.py"]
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

        self.assertEqual(audit_route_files, ("permissions.py",))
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
        http_routes_root = PACKAGE_ROOT / "surfaces" / "http" / "routes"
        permission_route_path = http_routes_root / "permissions.py"
        route_sources = {
            str(path.relative_to(http_routes_root)): path.read_text(encoding="utf-8")
            for path in sorted(http_routes_root.rglob("*.py"))
        }
        permission_route_source = route_sources["permissions.py"]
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

        self.assertEqual(decision_route_files, ("permissions.py",))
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
            PACKAGE_ROOT / "app" / "services" / "capability_admissions" / "queries.py",
            PACKAGE_ROOT / "app" / "services" / "permissions" / "decision_queries.py",
        )

        for query_path in query_paths:
            with self.subTest(path=query_path.relative_to(PACKAGE_ROOT)):
                source = query_path.read_text(encoding="utf-8")
                self.assertIn("PermissionGrantStatus.ACTIVE", source)
                self.assertIn("status=PermissionGrantStatus.ACTIVE", source)

    def test_permission_promptability_query_is_read_only_and_transport_neutral(
        self,
    ) -> None:
        query_path = PACKAGE_ROOT / "app" / "services" / "permissions" / "promptability_queries.py"
        forbidden_import_roots = (
            "branespace.app.server",
            "branespace.app.cli",
            "branespace.surfaces",
            "branespace.app.services.permissions.commands",
            "branespace.app.services.capability_invocations",
            "branespace.app.services.local_http_capability_invocations",
            "branespace.app.services.command_idempotency",
            "branespace.app.services.capability_invocation_envelopes",
            "branespace.app.services.capability_invocation_traces",
            "branespace.kernel.services.permissions.grants",
            "branespace.data_layer.sqlite.command_idempotency",
            "branespace.data_layer.sqlite.events",
            "branespace.data_layer.sqlite.plugins",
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
        route_path = (
            PACKAGE_ROOT
            / "surfaces"
            / "http"
            / "routes"
            / "capability_invocation_local_http_preflights.py"
        )
        source = route_path.read_text(encoding="utf-8")
        verify_index = source.index("verifier.verify")
        query_index = source.index("require_query_string")

        self.assertLess(verify_index, query_index)
        self.assertNotIn("Query(", source)
        self.assertNotIn("Idempotency-Key", source)
        self.assertNotIn("await request.json", source)

    def test_capability_invocation_public_outputs_do_not_expose_handler_callables(
        self,
    ) -> None:
        public_output_paths = (
            PACKAGE_ROOT / "app" / "services" / "capability_invocations" / "dtos.py",
            PACKAGE_ROOT / "app" / "services" / "capability_invocation_traces" / "dtos.py",
            PACKAGE_ROOT / "app" / "cli" / "main.py",
        )
        trace_public_output_paths = (
            PACKAGE_ROOT / "app" / "services" / "capability_invocation_traces" / "dtos.py",
            PACKAGE_ROOT / "surfaces" / "http" / "schemas" / "capability_invocation_traces.py",
            PACKAGE_ROOT / "surfaces" / "http" / "routes" / "capability_invocation_traces.py",
            PACKAGE_ROOT / "surfaces" / "http" / "schemas" / "capability_invocation_preflights.py",
            PACKAGE_ROOT / "surfaces" / "http" / "routes" / "capability_invocation_preflights.py",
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
        forbidden_public_output_exact_tokens = {
            "handler",
        }
        offenders = []

        for path in public_output_paths:
            offenders.extend(text_symbol_references(path, forbidden_symbols))
        for path in trace_public_output_paths:
            offenders.extend(text_symbol_references(path, forbidden_public_output_substring_tokens))
            offenders.extend(exact_symbol_references(path, forbidden_public_output_exact_tokens))
        offenders.extend(
            function_text_symbol_references(
                PACKAGE_ROOT / "app" / "cli" / "main.py",
                function_name="print_capability_invocation_trace_list_result",
                forbidden_symbols=forbidden_public_output_substring_tokens
                | forbidden_public_output_exact_tokens,
            )
        )

        self.assertEqual(offenders, [])

    def test_plugin_settings_schema_catalog_remains_runtime_and_settings_write_inert(
        self,
    ) -> None:
        catalog_paths = (
            PACKAGE_ROOT / "app" / "services" / "plugin_settings_schemas" / "queries.py",
            PACKAGE_ROOT / "app" / "server" / "plugin_settings_schemas.py",
            PACKAGE_ROOT / "kernel" / "services" / "plugins" / "settings_schema_catalog.py",
            PACKAGE_ROOT / "surfaces" / "http" / "routes" / "plugin_settings_schemas.py",
        )
        forbidden_imports = (
            "branespace.app.services.capability_invocations",
            "branespace.app.services.command_idempotency",
            "branespace.app.services.plugin_runtime",
            "branespace.data_layer",
            "branespace.kernel.services.capabilities.registry",
            "branespace.kernel.services.jobs",
            "branespace.kernel.services.permissions",
            "branespace.kernel.services.settings",
            "importlib",
            "runpy",
            "sqlite3",
            "subprocess",
        )
        forbidden_symbols = (
            "CommandPolicy",
            "EventAppender",
            "JobService",
            "PermissionGrant",
            "SettingService",
            "SQLiteSettingStore",
            "__import__",
            "compile",
            "dispatch_action",
            "eval",
            "exec",
            "invoke_capability_provider",
            "load_plugin_runtime_providers",
            "register_provider",
            "reserve_command_idempotency",
        )

        offenders = []
        for path in catalog_paths:
            for imported_name in imported_module_names(path):
                if imports_forbidden_prefix(imported_name, forbidden_imports):
                    offenders.append(f"{path.relative_to(PACKAGE_ROOT)} imports {imported_name}")
            text = path.read_text(encoding="utf-8")
            for forbidden_symbol in forbidden_symbols:
                if forbidden_symbol in text:
                    offenders.append(
                        f"{path.relative_to(PACKAGE_ROOT)} references {forbidden_symbol}"
                    )

        self.assertEqual(offenders, [])

    def test_connection_type_catalog_remains_runtime_settings_and_vault_inert(
        self,
    ) -> None:
        catalog_paths = (
            PACKAGE_ROOT / "kernel" / "services" / "plugins" / "connection_type_catalog.py",
            PACKAGE_ROOT / "app" / "services" / "activated_plugin_contracts" / "queries.py",
        )
        forbidden_imports = (
            "branespace.data_layer",
            "branespace.kernel.services.settings",
            "branespace.kernel.services.secrets",
            "branespace.kernel.services.capabilities.registry",
            "branespace.app.runtime.plugin_loader",
            "importlib",
            "runpy",
            "sqlite3",
            "subprocess",
        )
        forbidden_symbols = (
            "SecretVault",
            "SecretService",
            "SettingService",
            "SQLiteSettingStore",
            "ActiveCapabilityRegistry",
            "register_provider",
            "__import__",
            "compile",
            "eval",
            "exec",
        )

        offenders = []
        for path in catalog_paths:
            for imported_name in imported_module_names(path):
                if imports_forbidden_prefix(imported_name, forbidden_imports):
                    offenders.append(f"{path.relative_to(PACKAGE_ROOT)} imports {imported_name}")
            text = path.read_text(encoding="utf-8")
            for forbidden_symbol in forbidden_symbols:
                if forbidden_symbol in text:
                    offenders.append(
                        f"{path.relative_to(PACKAGE_ROOT)} references {forbidden_symbol}"
                    )

        self.assertEqual(offenders, [])

    def test_http_contracts_are_framework_and_adapter_neutral(self) -> None:
        forbidden_prefixes = (
            "branespace.app",
            "branespace.bootstrap",
            "branespace.data_layer",
            "branespace.plugins",
            "fastapi",
            "starlette",
            "uvicorn",
            "pydantic",
            "plugins",
        )
        offenders = []
        for path in (PACKAGE_ROOT / "surfaces" / "http" / "contracts").rglob("*.py"):
            for imported_name in imported_module_names(path):
                if imports_forbidden_prefix(imported_name, forbidden_prefixes):
                    offenders.append(f"{path.relative_to(PACKAGE_ROOT)} imports {imported_name}")

        self.assertEqual(offenders, [])

    def test_http_surface_allows_only_explicit_mutating_routes(self) -> None:
        allowed_routes = {
            ("routes/agent_runs.py", "/agent-runs", "post"): 1,
            ("routes/memory_aware_agent_runs.py", "/memory-aware", "post"): 1,
            ("routes/capability_invocations.py", "/capability-invocations", "post"): 1,
            ("routes/connections.py", "/connections", "post"): 1,
            ("routes/connections.py", "/connections/{connection_id}", "delete"): 1,
            ("routes/connections.py", "/connections/{connection_id}", "put"): 1,
            ("routes/connections.py", "/connections/{connection_id}/disable", "post"): 1,
            ("routes/connections.py", "/connection-defaults/global", "put"): 1,
            (
                "routes/computer_executions.py",
                "/api/v1/computer-execution-challenges",
                "post",
            ): 1,
            (
                "routes/computer_executions.py",
                "/api/v1/computer-executions",
                "post",
            ): 1,
            ("routes/memory_revectorizations.py", "", "post"): 1,
            (
                "routes/memory_revectorizations.py",
                "/{job_id}/cancel",
                "post",
            ): 1,
            ("routes/plugin_settings.py", "/{plugin_id}", "put"): 1,
            ("routes/secrets.py", "/connections/onboard", "post"): 1,
            ("routes/secrets.py", "/secrets/delete", "post"): 1,
            ("routes/secrets.py", "/secrets/store", "post"): 1,
            ("routes/secrets.py", "/secrets/update", "post"): 1,
            ("routes/shell_authority_handoff.py", "/shell/authority-handoff", "post"): 1,
        }
        optional_allowed_routes = {
            ("routes/permissions.py", "/permission-recovery/system-gate", "post"): 1,
        }
        observed_allowed_routes = {}
        observed_optional_allowed_routes = {}
        offenders = []
        for path in sorted((PACKAGE_ROOT / "surfaces" / "http" / "routes").rglob("*.py")):
            relative = str(path.relative_to(PACKAGE_ROOT / "surfaces" / "http"))
            source = path.read_text(encoding="utf-8")
            for lineno in nonliteral_registered_route_path_lines(source):
                offenders.append(f"{relative} registers non-literal route path on line {lineno}")
            for lineno in nonliteral_registered_route_method_lines(source):
                offenders.append(f"{relative} registers non-literal route methods on line {lineno}")
            for lineno in nonstandard_route_receiver_lines(source):
                offenders.append(
                    f"{relative} registers route on non-standard receiver on line {lineno}"
                )
            for lineno in lower_level_router_route_lines(source):
                offenders.append(f"{relative} registers lower-level router.route on line {lineno}")
            for node in ast.walk(ast.parse(source)):
                if not isinstance(node, ast.Call):
                    continue
                route_path = route_call_path(node)
                methods = router_call_methods(node)
                if route_path is None or not methods:
                    continue
                for method in sorted(methods & frozenset(MUTATING_HTTP_METHODS)):
                    key = (relative, route_path, method)
                    if key in allowed_routes:
                        observed_allowed_routes[key] = observed_allowed_routes.get(key, 0) + 1
                    elif key in optional_allowed_routes:
                        observed_optional_allowed_routes[key] = (
                            observed_optional_allowed_routes.get(key, 0) + 1
                        )
                    else:
                        offenders.append(
                            f"{relative} registers {method.upper()} {route_path} "
                            f"on line {node.lineno}"
                        )

        self.assertEqual(offenders, [])
        self.assertEqual(observed_allowed_routes, allowed_routes)
        self.assertEqual(
            tuple(
                f"{relative} registers {method.upper()} {route_path} {count} time(s)"
                for (relative, route_path, method), count in sorted(
                    observed_optional_allowed_routes.items()
                )
                if optional_allowed_routes[(relative, route_path, method)] != count
            ),
            (),
        )

    def test_shell_authority_handoff_http_route_remains_thin(self) -> None:
        route_path = PACKAGE_ROOT / "surfaces" / "http" / "routes" / "shell_authority_handoff.py"
        offenders = shell_authority_handoff_route_offenders(route_path)

        self.assertEqual(offenders, [])

    def test_shell_authority_handoff_service_is_memory_only(self) -> None:
        handoff_paths = tuple(
            sorted((PACKAGE_ROOT / "app" / "services" / "shell_authority_handoff").rglob("*.py"))
        )

        self.assertTrue(handoff_paths)
        offenders = shell_authority_handoff_service_offenders(handoff_paths)
        self.assertEqual(offenders, [])

    def test_web_shell_authority_handoff_is_memory_only(self) -> None:
        shell_authority_path = PROJECT_ROOT / "shell" / "web" / "src" / "host" / "shellAuthority.ts"
        bridge_path = PROJECT_ROOT / "shell" / "web" / "src" / "bridge" / "shellAuthorityClient.ts"
        api_client_path = PROJECT_ROOT / "shell" / "web" / "src" / "bridge" / "apiClient.ts"
        shell_authority_source = shell_authority_path.read_text(encoding="utf-8")
        bridge_source = bridge_path.read_text(encoding="utf-8")
        source = (
            shell_authority_source + bridge_source + api_client_path.read_text(encoding="utf-8")
        )
        forbidden_symbols = (
            "localStorage",
            "sessionStorage",
            "indexedDB",
            "document.cookie",
            "Authorization",
        )

        offenders = [symbol for symbol in forbidden_symbols if symbol in source]

        self.assertEqual(offenders, [])
        self.assertIn('credentials: "omit"', source)
        self.assertIn('cache: "no-store"', source)
        self.assertIn("history.replaceState", source)
        self.assertIn("branespace_handoff", source)
        self.assertIn("/^[A-Za-z0-9_-]+$/", shell_authority_source)
        self.assertIn("/^[A-Za-z0-9_-]+$/.test(payload.authority_token)", bridge_source)
        valid_handoff_source = shell_authority_source.split(
            'return { state: "absent" };',
            maxsplit=1,
        )[1]
        self.assertLess(
            valid_handoff_source.index("clearHandoffFragment(window.location, window.history);"),
            valid_handoff_source.index("await redeemShellAuthorityHandoff(handoffCode)"),
        )

    def test_web_shell_capability_invocation_authorization_is_narrow(self) -> None:
        sources = shell_web_source_map()
        authorization_files = shell_web_files_containing_header_key(
            sources,
            "Authorization",
        )
        idempotency_files = shell_web_files_containing_header_key(
            sources,
            "Idempotency-Key",
        )
        invocation_route_files = shell_web_files_containing(
            sources,
            "/api/v1/capability-invocations",
        )

        self.assertEqual(invocation_route_files, ("bridge/capabilityInvocationClient.ts",))
        self.assertEqual(
            authorization_files,
            (
                "bridge/capabilityInvocationClient.ts",
                "bridge/permissionPromptabilityClient.ts",
                "bridge/permissionRecoveryClient.ts",
            ),
        )
        self.assertEqual(idempotency_files, ("bridge/capabilityInvocationClient.ts",))
        capability_client_source = shell_web_required_source(
            sources,
            "bridge/capabilityInvocationClient.ts",
        )
        capability_contract_source = shell_web_required_source(
            sources,
            "contracts/capabilityInvocation.ts",
        )
        response_interface_match = re.search(
            r"export interface CapabilityInvocationResponse \{(?P<body>.*?)\n\}",
            capability_contract_source,
            flags=re.DOTALL,
        )
        self.assertIsNotNone(response_interface_match)
        assert response_interface_match is not None
        response_field_names = frozenset(
            re.findall(
                r"^\s*(?P<name>[A-Za-z][A-Za-z0-9]*)\??\s*:",
                response_interface_match.group("body"),
                flags=re.MULTILINE,
            )
        )

        self.assertIn('"/api/v1/capability-invocations"', capability_client_source)
        self.assertEqual(
            response_field_names,
            frozenset(
                {
                    "commandName",
                    "commandOrigin",
                    "callerPluginId",
                    "capabilityName",
                    "requestedProviderId",
                    "resultState",
                    "resultReason",
                    "selectedProviderId",
                    "selectedProviderPluginId",
                    "selectedCapabilityName",
                    "selectedRiskClass",
                    "responseProbe",
                    "traceState",
                    "traceReason",
                    "traceEventId",
                    "traceEventSequence",
                }
            ),
        )

    def test_web_shell_capability_invocation_dogfood_is_memory_only(self) -> None:
        sources = shell_web_source_map()
        dogfood_source = shell_web_required_source(
            sources,
            "host/CapabilityInvocationDogfood.tsx",
        )
        client_source = shell_web_required_source(
            sources,
            "bridge/capabilityInvocationClient.ts",
        )
        combined_source = dogfood_source + client_source

        forbidden_symbols = (
            "localStorage",
            "sessionStorage",
            "indexedDB",
            "document.cookie",
            "window.location.hash",
            "branespace_handoff",
        )
        offenders = [symbol for symbol in forbidden_symbols if symbol in combined_source]

        self.assertEqual(offenders, [])
        self.assertIn("getCommandAuthorityToken", dogfood_source)
        self.assertIn("crypto.randomUUID", dogfood_source)
        self.assertIn("crypto.getRandomValues", dogfood_source)
        self.assertIn("invokeSystemProviderProbe", dogfood_source)

    def test_web_shell_capability_invocation_is_fixed_probe_only(self) -> None:
        sources = shell_web_source_map()
        client_source = shell_web_required_source(
            sources,
            "bridge/capabilityInvocationClient.ts",
        )
        dogfood_source = shell_web_required_source(
            sources,
            "host/CapabilityInvocationDogfood.tsx",
        )
        combined_source = client_source + dogfood_source
        allowed_dogfood_files = (
            "bridge/capabilityInvocationClient.ts",
            "host/CapabilityInvocationDogfood.tsx",
        )
        fixed_probe_symbols = (
            "ai.branespace.system.caller_probe",
            "system.provider_probe.observe",
            "ai.branespace.system.provider_probe.default",
        )
        for symbol in fixed_probe_symbols:
            symbol_files = shell_web_files_containing(sources, symbol)
            symbol_offenders = tuple(
                relative_path
                for relative_path in symbol_files
                if relative_path not in allowed_dogfood_files
            )
            self.assertEqual(symbol_offenders, ())
            self.assertIn("bridge/capabilityInvocationClient.ts", symbol_files)

        option_names = shell_web_function_option_names(
            client_source,
            "invokeSystemProviderProbe",
        )
        preflight_option_names = shell_web_function_option_names(
            client_source,
            "preflightSystemProviderProbe",
        )
        generic_command_option_names = frozenset(
            {
                "request",
                "body",
                "payload",
                "provider",
                "providerId",
                "provider_id",
                "capability",
                "capabilityName",
                "capability_name",
                "caller",
                "callerPluginId",
                "caller_plugin_id",
            }
        )

        self.assertEqual(
            option_names,
            frozenset({"authorityToken", "idempotencyKey", "apiBase"}),
        )
        self.assertEqual(
            preflight_option_names,
            frozenset({"authorityToken", "apiBase"}),
        )
        self.assertEqual(option_names & generic_command_option_names, frozenset())
        self.assertEqual(
            preflight_option_names & generic_command_option_names,
            frozenset(),
        )
        self.assertRegex(client_source, r"\bpayload\s*:\s*\{\s*\}")

        forbidden_ui_symbols = (
            "<form",
            "<input",
            "<textarea",
            "<select",
            "contenteditable",
            "contentEditable",
            "settings form",
            "payload editor",
            "command history",
            "install plugin",
            "plugin install",
            "enable plugin",
            "activate plugin",
            "deactivate plugin",
            "grant permission",
            "permission grant",
            "provider dropdown",
            "json.parse",
        )
        combined_source_lower = combined_source.lower()
        offenders = [
            symbol for symbol in forbidden_ui_symbols if symbol.lower() in combined_source_lower
        ]

        self.assertEqual(offenders, [])

    def test_web_shell_capability_preflight_diagnostics_display_is_read_only(
        self,
    ) -> None:
        sources = shell_web_source_map()
        dogfood_source = shell_web_required_source(
            sources,
            "host/CapabilityInvocationDogfood.tsx",
        )
        client_source = shell_web_required_source(
            sources,
            "bridge/capabilityInvocationClient.ts",
        )
        contract_source = shell_web_required_source(
            sources,
            "contracts/capabilityInvocation.ts",
        )

        preflight_route_files = shell_web_files_containing(
            sources,
            "/api/v1/capability-invocations/local-http-preflight",
        )

        self.assertEqual(
            preflight_route_files,
            ("bridge/capabilityInvocationClient.ts",),
        )
        self.assertEqual(
            shell_web_function_option_names(
                client_source,
                "preflightSystemProviderProbe",
            ),
            frozenset({"authorityToken", "apiBase"}),
        )
        self.assertIn("preflightSystemProviderProbe", dogfood_source)
        self.assertIn("CapabilityInvocationPreflightResponse", contract_source)
        self.assertIn("preflightState: string", contract_source)
        self.assertIn("preflightReason: string", contract_source)
        self.assertIn("commandOrigin: string", contract_source)
        self.assertIn("commandAllowed: boolean", contract_source)
        self.assertIn("commandReason: string", contract_source)
        self.assertIn("callerPluginId: string", contract_source)
        self.assertIn("capabilityName: string", contract_source)
        self.assertIn("requestedProviderId: string | null", contract_source)
        self.assertIn("selectedProviderId: string | null", contract_source)
        self.assertIn(
            "selectedProviderPluginId: string | null",
            contract_source,
        )
        self.assertIn("selectedCapabilityName: string | null", contract_source)
        self.assertIn("selectedRiskClass: string | null", contract_source)
        self.assertIn("handlerReady: boolean | null", contract_source)

        expected_display_snippets = (
            "Readiness",
            "Readiness reason",
            "Command origin",
            "Command allowed",
            "Command reason",
            "Caller",
            "Capability",
            "Requested provider",
            "Selected provider",
            "Selected provider plugin",
            "Selected capability",
            "Selected risk",
            "Handler ready",
            "snapshot().preflightState",
            "snapshot().preflightReason",
            "snapshot().commandOrigin",
            "formatBoolean(snapshot().commandAllowed)",
            "snapshot().commandReason",
            "snapshot().callerPluginId",
            "snapshot().capabilityName",
            "formatNullable(snapshot().requestedProviderId)",
            "formatNullable(snapshot().selectedProviderId)",
            "formatNullable(snapshot().selectedProviderPluginId)",
            "formatNullable(snapshot().selectedCapabilityName)",
            "formatNullable(snapshot().selectedRiskClass)",
            "formatNullableBoolean(snapshot().handlerReady)",
        )
        for snippet in expected_display_snippets:
            with self.subTest(snippet=snippet):
                self.assertIn(snippet, dogfood_source)

        forbidden_display_symbols = (
            "<form",
            "<input",
            "<textarea",
            "<select",
            "contenteditable",
            "contentEditable",
            "Provider selector",
            "provider selector",
            "provider dropdown",
            "payload editor",
            "JSON editor",
            "Command history",
            "Replay",
            "plugin_source_root",
            "plugin_source_roots",
            "source_root",
            "source_roots",
            "localStorage",
            "sessionStorage",
            "indexedDB",
            "document.cookie",
            "window.location.hash",
            "branespace_handoff",
            "grantPermission",
            "revokePermission",
            "Grant permission",
            "Revoke permission",
            "Approve",
            "Prompt",
        )
        dogfood_source_lower = dogfood_source.lower()
        offenders = [
            symbol for symbol in forbidden_display_symbols if symbol.lower() in dogfood_source_lower
        ]

        self.assertEqual(offenders, [])

    def test_web_shell_does_not_expose_permission_gate_probe_controls(self) -> None:
        sources = shell_web_source_map()
        permission_audit_client_path = "bridge/permissionGrantAuditClient.ts"
        permission_audit_contract_path = "contracts/permissionGrantAudit.ts"
        permission_audit_panel_path = "host/PermissionGrantAuditPanel.tsx"
        permission_decision_client_path = "bridge/permissionDecisionClient.ts"
        permission_decision_contract_path = "contracts/permissionDecision.ts"
        permission_decision_panel_path = "host/PermissionDecisionPanel.tsx"
        shell_root_path = "host/ShellRoot.tsx"
        forbidden_exact_symbols = (
            "ai.branespace.system.permission_gate_probe",
            "ai.branespace.system.permission_gate_probe_caller",
            "system.permission_gate_probe.observe",
            "permission-grants",
            "grant_permission",
            "revoke_permission",
            "grantPermission",
            "revokePermission",
            "kernel.permission_grants.grant",
            "kernel.permission_grants.revoke",
            "kernel.permission.revoked",
            "permissionGrant",
            "permissionGrants",
            "PermissionGrant",
            "PermissionGrants",
        )
        forbidden_text_symbols = (
            "grant permission",
            "revoke permission",
            "permission grant",
            "permission grants",
        )
        allowed_permission_decision_probe_symbols = frozenset(
            {
                "ai.branespace.system.permission_gate_probe_caller",
                "system.permission_gate_probe.observe",
            }
        )

        def permission_decision_identifiers(source: str) -> frozenset[str]:
            source_without_strings = re.sub(
                r'"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\'|`(?:\\.|[^`\\])*`',
                '""',
                source,
                flags=re.DOTALL,
            )
            return frozenset(
                identifier
                for identifier in re.findall(r"\b[A-Za-z_][A-Za-z0-9_]*\b", source_without_strings)
                if "PermissionDecision" in identifier or "permissionDecision" in identifier
            )

        offenders = []
        allowed_permission_grant_audit_identifiers = frozenset(
            {
                "InvalidPermissionGrantAuditEntry",
                "PermissionGrantAuditEntry",
                "PermissionGrantAuditResponse",
                "parseInvalidPermissionGrantAuditEntry",
                "parsePermissionGrantAuditEntry",
                "parsePermissionGrantAuditResponse",
            }
        )
        allowed_permission_grant_audit_client_identifiers = frozenset(
            {
                "PermissionGrantAuditResponse",
                "fetchPermissionGrantAudit",
                "parsePermissionGrantAuditResponse",
            }
        )
        allowed_permission_grant_audit_diagnostics = frozenset(
            {
                "invalid permission grant audit entry",
                "permission grant audit entry",
                "permission grant audit response",
            }
        )
        allowed_permission_decision_identifiers_by_path = {
            permission_decision_contract_path: frozenset(
                {
                    "PermissionDecisionResponse",
                    "parsePermissionDecisionResponse",
                }
            ),
            permission_decision_client_path: frozenset(
                {
                    "PermissionDecisionResponse",
                    "fetchPermissionDecision",
                    "parsePermissionDecisionResponse",
                }
            ),
            permission_decision_panel_path: frozenset(
                {
                    "PermissionDecisionPanel",
                    "PermissionDecisionResponse",
                    "fetchPermissionDecision",
                }
            ),
            shell_root_path: frozenset({"PermissionDecisionPanel"}),
        }
        for symbol in forbidden_exact_symbols:
            for relative_path in shell_web_files_containing(sources, symbol):
                if (
                    relative_path == permission_decision_client_path
                    and symbol == "ai.branespace.system.permission_gate_probe"
                ):
                    source_without_allowed_caller = sources[relative_path].replace(
                        "ai.branespace.system.permission_gate_probe_caller",
                        "",
                    )
                    if symbol not in source_without_allowed_caller and shell_web_files_containing(
                        sources, symbol
                    ) == (permission_decision_client_path,):
                        continue
                if (
                    relative_path == permission_decision_client_path
                    and symbol in allowed_permission_decision_probe_symbols
                    and shell_web_files_containing(sources, symbol)
                    == (permission_decision_client_path,)
                ):
                    continue
                if (
                    relative_path == permission_audit_client_path
                    and symbol == "permission-grants"
                    and shell_web_files_containing(
                        sources,
                        "/api/v1/permission-grants/audit",
                    )
                    == (permission_audit_client_path,)
                ):
                    continue
                if relative_path == permission_audit_client_path and symbol in {
                    "permissionGrant",
                    "PermissionGrant",
                }:
                    permission_grant_identifiers = frozenset(
                        identifier
                        for identifier in re.findall(
                            r"\b[A-Za-z_][A-Za-z0-9_]*\b", sources[relative_path]
                        )
                        if "PermissionGrant" in identifier
                    )
                    if (
                        permission_grant_identifiers
                        == allowed_permission_grant_audit_client_identifiers
                    ):
                        continue
                    offenders.append(
                        f"{relative_path} references unexpected PermissionGrant identifiers "
                        f"{sorted(permission_grant_identifiers)}"
                    )
                    continue
                if relative_path == permission_audit_contract_path and symbol == "PermissionGrant":
                    permission_grant_identifiers = frozenset(
                        identifier
                        for identifier in re.findall(
                            r"\b[A-Za-z_][A-Za-z0-9_]*\b", sources[relative_path]
                        )
                        if "PermissionGrant" in identifier
                    )
                    if permission_grant_identifiers == allowed_permission_grant_audit_identifiers:
                        continue
                    offenders.append(
                        f"{relative_path} references unexpected PermissionGrant identifiers "
                        f"{sorted(permission_grant_identifiers)}"
                    )
                    continue
                if relative_path == permission_audit_panel_path and symbol in {
                    "permissionGrant",
                    "PermissionGrant",
                }:
                    permission_grant_identifiers = frozenset(
                        identifier
                        for identifier in re.findall(
                            r"\b[A-Za-z_][A-Za-z0-9_]*\b", sources[relative_path]
                        )
                        if "PermissionGrant" in identifier
                    )
                    if permission_grant_identifiers == frozenset(
                        {
                            "InvalidPermissionGrantAuditEntry",
                            "PermissionGrantAuditEntry",
                            "PermissionGrantAuditPanel",
                            "PermissionGrantAuditResponse",
                            "fetchPermissionGrantAudit",
                        }
                    ):
                        continue
                    offenders.append(
                        f"{relative_path} references unexpected PermissionGrant identifiers "
                        f"{sorted(permission_grant_identifiers)}"
                    )
                    continue
                if relative_path == shell_root_path and symbol == "PermissionGrant":
                    permission_grant_identifiers = frozenset(
                        identifier
                        for identifier in re.findall(
                            r"\b[A-Za-z_][A-Za-z0-9_]*\b", sources[relative_path]
                        )
                        if "PermissionGrant" in identifier
                    )
                    if permission_grant_identifiers == frozenset({"PermissionGrantAuditPanel"}):
                        continue
                    offenders.append(
                        f"{relative_path} references unexpected PermissionGrant identifiers "
                        f"{sorted(permission_grant_identifiers)}"
                    )
                    continue
                offenders.append(f"{relative_path} references {symbol}")
        for relative_path, source in sorted(sources.items()):
            identifiers = permission_decision_identifiers(source)
            if not identifiers:
                continue
            if identifiers == allowed_permission_decision_identifiers_by_path.get(relative_path):
                continue
            offenders.append(
                f"{relative_path} references unexpected PermissionDecision identifiers "
                f"{sorted(identifiers)}"
            )
        for symbol in forbidden_text_symbols:
            for relative_path in shell_web_files_containing_case_insensitive(sources, symbol):
                if relative_path == permission_audit_contract_path and symbol == "permission grant":
                    permission_grant_diagnostics = frozenset(
                        match.casefold()
                        for groups in re.findall(
                            r'"([^"]*permission grant[^"]*)"'
                            r"|'([^']*permission grant[^']*)'"
                            r"|`([^`]*permission grant[^`]*)`",
                            sources[relative_path],
                            flags=re.IGNORECASE,
                        )
                        for match in groups
                        if match
                    )
                    if permission_grant_diagnostics == allowed_permission_grant_audit_diagnostics:
                        continue
                    offenders.append(
                        f"{relative_path} references unexpected permission grant diagnostics "
                        f"{sorted(permission_grant_diagnostics)}"
                    )
                    continue
                offenders.append(f"{relative_path} references {symbol}")

        self.assertEqual(offenders, [])

    def test_web_shell_does_not_expose_permission_prompt_or_recovery_controls(
        self,
    ) -> None:
        sources = shell_web_source_map()
        forbidden_exact_symbols = (
            "PermissionPrompt",
            "PermissionPrompts",
            "PermissionRecovery",
            "permissionPrompt",
            "permissionPrompts",
            "permissionRecovery",
            "promptPermission",
            "recoverPermission",
            "approvePermission",
            "/api/v1/permission-prompt",
            "/api/v1/permission-prompts",
            "/api/v1/permission-recovery",
            "/api/v1/permission-recovery/system-gate",
        )
        forbidden_text_symbols = (
            "prompt permission",
            "recover permission",
            "permission recovery",
            "recovery prompt",
            "approve permission",
            "approval prompt",
        )
        allowed_permission_grant_audit_diagnostics = (
            "permission grant audit response",
            "permission grant audit entry",
            "invalid permission grant audit entry",
        )
        allowed_promptability_diagnostics = (
            "effective grant",
            "grant diagnostic",
            "grant diagnostics",
        )

        def exact_prompt_symbol_is_present(source: str, symbol: str) -> bool:
            if symbol.startswith("/"):
                return (
                    re.search(
                        rf"{re.escape(symbol)}(?![A-Za-z0-9_-])",
                        source,
                    )
                    is not None
                )
            return (
                re.search(
                    rf"(?<![A-Za-z0-9_]){re.escape(symbol)}(?![A-Za-z0-9_])",
                    source,
                )
                is not None
            )

        def control_scan_source(source: str, relative_path: str) -> str:
            if relative_path == "contracts/permissionGrantAudit.ts":
                for diagnostic in allowed_permission_grant_audit_diagnostics:
                    source = re.sub(
                        re.escape(diagnostic),
                        "",
                        source,
                        flags=re.IGNORECASE,
                    )
            if relative_path in ADR_010_PROMPTABILITY_WEB_SHELL_FILES:
                for diagnostic in allowed_promptability_diagnostics:
                    source = re.sub(
                        re.escape(diagnostic),
                        "",
                        source,
                        flags=re.IGNORECASE,
                    )
            if relative_path in ADR_040_WEB_SHELL_RECOVERY_FILES:
                for identifier in ("PermissionRecovery", "permissionRecovery"):
                    source = re.sub(
                        rf"(?<![A-Za-z0-9_]){re.escape(identifier)}(?![A-Za-z0-9_])",
                        "",
                        source,
                    )
            return source

        forbidden_control_patterns = (
            re.compile(
                r"(?<![A-Za-z0-9_.$])(?:window\s*\.\s*)?prompt\s*\(",
            ),
            re.compile(
                r"\b(?:grant|revoke|approve|recover|retry|replay)Permission\b",
                flags=re.IGNORECASE,
            ),
            re.compile(
                r"\bpermission"
                r"(?:Grant|Grants|Recovery|Recoveries|Approval|Approvals|Retry|Replay)\b",
                flags=re.IGNORECASE,
            ),
            re.compile(
                r"\bpermission-(?:grants?|recovery|approvals?)\s+"
                r"(?:grant|revoke|approve|recover|retry|replay)\b",
                flags=re.IGNORECASE,
            ),
            re.compile(
                r"<(?:button|input|select|textarea)\b[^>]*"
                r"\b(?:grant|revoke|approval|approve|recovery|recover|retry|replay)\b",
                flags=re.IGNORECASE | re.DOTALL,
            ),
            re.compile(
                r"<button\b[^>]*>[^<]*"
                r"\b(?:grant|revoke|approval|approve|recovery|recover|retry|replay)\b",
                flags=re.IGNORECASE | re.DOTALL,
            ),
            re.compile(
                r"<button\b[^>]*>.*?"
                r"\b(?:grant|revoke|approval|approve|recovery|recover|retry|replay)\b"
                r".*?</button>",
                flags=re.IGNORECASE | re.DOTALL,
            ),
            re.compile(
                r"\b(?:aria-label|title)\s*=\s*(?:\{\s*)?[\"'][^\"']*"
                r"\b(?:grant|revoke|approval|approve|recovery|recover|retry|replay)\b",
                flags=re.IGNORECASE,
            ),
            re.compile(
                r"\bonClick\s*=\s*\{[^}]*"
                r"\b(?:grant|revoke|approval|approve|recovery|recover|retry|replay)\b",
                flags=re.IGNORECASE | re.DOTALL,
            ),
        )

        exact_offenders = tuple(
            f"{relative_path} references {symbol}"
            for relative_path, source in sorted(sources.items())
            for symbol in forbidden_exact_symbols
            if exact_prompt_symbol_is_present(source, symbol)
            if not (
                relative_path in ADR_040_WEB_SHELL_RECOVERY_FILES
                and symbol in {"PermissionRecovery", "permissionRecovery"}
            )
            if not (
                relative_path == "bridge/permissionRecoveryClient.ts"
                and symbol
                in {
                    "/api/v1/permission-recovery",
                    "/api/v1/permission-recovery/system-gate",
                }
            )
        )
        control_offenders = tuple(
            f"{relative_path} references forbidden prompt/recovery control pattern"
            for relative_path, source in sorted(sources.items())
            if any(
                pattern.search(control_scan_source(source, relative_path))
                for pattern in forbidden_control_patterns
            )
        )
        diagnostic_promptability_offenders = tuple(
            f"{relative_path} references diagnostic {symbol}"
            for symbol in ("promptable", "promptability")
            for relative_path in shell_web_files_containing_case_insensitive(
                sources,
                symbol,
            )
            if relative_path not in ADR_010_PROMPTABILITY_WEB_SHELL_FILES
            if relative_path not in ADR_040_WEB_SHELL_RECOVERY_FILES
        )
        text_offenders = tuple(
            f"{relative_path} references {symbol}"
            for symbol in forbidden_text_symbols
            for relative_path in shell_web_files_containing_case_insensitive(
                sources,
                symbol,
            )
            if not (
                relative_path in ADR_040_WEB_SHELL_RECOVERY_FILES
                and symbol == "permission recovery"
            )
        )
        recovery_surface_offenders = tuple(
            f"{relative_path} references {symbol}"
            for relative_path, source in sorted(sources.items())
            for symbol in (
                "/api/v1/permission-recovery",
                "/api/v1/permission-recovery/system-gate",
                "/api/v1/permission-prompts",
                "recover-system-gate",
                "recover_system_permission_gate_prompt",
                "PermissionRecovery",
            )
            if symbol in source
            if not (
                relative_path == "bridge/permissionRecoveryClient.ts"
                and symbol
                in {
                    "/api/v1/permission-recovery",
                    "/api/v1/permission-recovery/system-gate",
                }
            )
            if not (
                relative_path in ADR_040_WEB_SHELL_RECOVERY_FILES and symbol == "PermissionRecovery"
            )
        )

        self.assertEqual(
            exact_offenders
            + control_offenders
            + diagnostic_promptability_offenders
            + text_offenders
            + recovery_surface_offenders,
            (),
        )

    def test_web_shell_permission_promptability_display_allows_only_read_surface(
        self,
    ) -> None:
        sources = shell_web_source_map()
        promptability_route_files = shell_web_files_containing(
            sources,
            "/api/v1/permission-promptability/system-gate",
        )
        promptability_reference_offenders = tuple(
            f"{relative_path} references {symbol}"
            for relative_path, source in sorted(sources.items())
            for symbol in ("promptability", "promptable")
            if symbol.casefold() in source.casefold()
            if relative_path not in ADR_010_PROMPTABILITY_WEB_SHELL_FILES
            if relative_path not in ADR_040_WEB_SHELL_RECOVERY_FILES
        )

        self.assertEqual(
            promptability_route_files,
            ("bridge/permissionPromptabilityClient.ts",),
        )
        self.assertEqual(promptability_reference_offenders, ())

        shell_root_source = shell_web_required_source(sources, "host/ShellRoot.tsx")
        self.assertIn(
            'import { PermissionPromptabilityPanel } from "./PermissionPromptabilityPanel";',
            shell_root_source,
        )
        self.assertIn(
            "<PermissionPromptabilityPanel authorityState={authorityState()} />",
            shell_root_source,
        )
        shell_root_forbidden_exact_symbols = (
            "PermissionPrompt",
            "PermissionPrompts",
            "PermissionRecovery",
            "permissionPrompt",
            "permissionPrompts",
            "permissionRecovery",
            "promptPermission",
            "recoverPermission",
            "approvePermission",
        )
        shell_root_forbidden_substrings = (
            "/api/v1/permission-promptability/system-gate",
            "fetchPermissionPromptability",
            "fetchJson",
            "fetch(",
            "Authorization",
            "Idempotency-Key",
            "postJson",
            "grantPermission",
            "revokePermission",
            "Grant permission",
            "Revoke permission",
            "Approve permission",
            "Recover permission",
            "Recovery prompt",
            "Retry",
            "Replay",
            "retry",
            "replay",
            "plugin_source_root",
            "plugin_source_roots",
            "source_root",
            "source_roots",
            "sourceRoot",
            "sourceRoots",
            "source-root",
            "source-roots",
            "localStorage",
            "sessionStorage",
            "indexedDB",
            "document.cookie",
            "window.location.hash",
            "branespace_handoff",
        )
        shell_root_forbidden_plain_words = (
            "grant",
            "revoke",
            "recovery",
            "retry",
            "replay",
        )
        self.assertEqual(
            [
                symbol
                for symbol in shell_root_forbidden_exact_symbols
                if re.search(
                    rf"(?<![A-Za-z0-9_]){re.escape(symbol)}(?![A-Za-z0-9_])",
                    shell_root_source,
                )
            ],
            [],
        )
        self.assertEqual(
            [symbol for symbol in shell_root_forbidden_substrings if symbol in shell_root_source],
            [],
        )
        self.assertEqual(
            [
                word
                for word in shell_root_forbidden_plain_words
                if re.search(
                    rf"(?<![A-Za-z0-9_]){re.escape(word)}(?![A-Za-z0-9_])",
                    shell_root_source,
                    flags=re.IGNORECASE,
                )
            ],
            [],
        )

    def test_web_shell_permission_recovery_control_allows_only_fixed_surface(self) -> None:
        sources = shell_web_source_map()
        route_files = shell_web_files_containing(
            sources,
            WEB_SHELL_PERMISSION_RECOVERY_ROUTE,
        )
        self.assertEqual(route_files, ("bridge/permissionRecoveryClient.ts",))

        allowed_files = ADR_040_WEB_SHELL_RECOVERY_FILES
        recovery_symbols = (
            "PermissionRecoveryResponse",
            "parsePermissionRecoveryResponse",
            "recoverPermissionGate",
        )
        offenders = tuple(
            f"{relative_path} references {symbol}"
            for relative_path, source in sorted(sources.items())
            for symbol in recovery_symbols
            if symbol in source
            if relative_path not in allowed_files
        )
        self.assertEqual(offenders, ())

        shell_root_source = shell_web_required_source(sources, "host/ShellRoot.tsx")
        shell_root_forbidden_symbols = (
            WEB_SHELL_PERMISSION_RECOVERY_ROUTE,
            "permissionRecovery",
            "PermissionRecovery",
            "recoverPermissionGate",
            "Authorization",
            "Idempotency-Key",
            "Content-Type",
            "body:",
            "prompt_id",
            "request_id",
            "retry",
            "replay",
        )
        self.assertEqual(
            [symbol for symbol in shell_root_forbidden_symbols if symbol in shell_root_source],
            [],
        )

    def test_web_shell_interaction_test_harness_is_dev_only_and_bounded(self) -> None:
        package_config = shell_web_package_json()
        scripts = package_config.get("scripts")
        dependencies = package_config.get("dependencies")
        dev_dependencies = package_config.get("devDependencies")
        self.assertIsInstance(scripts, dict)
        self.assertIsInstance(dependencies, dict)
        self.assertIsInstance(dev_dependencies, dict)
        assert isinstance(scripts, dict)
        assert isinstance(dependencies, dict)
        assert isinstance(dev_dependencies, dict)

        self.assertEqual(
            scripts.get("test:interaction"),
            "vitest run --environment jsdom",
        )
        self.assertEqual(set(dependencies), {"solid-js"})
        self.assertIn("vitest", dev_dependencies)
        self.assertIn("jsdom", dev_dependencies)

        forbidden_runtime_dependencies = {
            "vitest",
            "jsdom",
            "happy-dom",
            "playwright",
            "@playwright/test",
            "cypress",
            "puppeteer",
            "selenium-webdriver",
            "@testing-library/dom",
            "@testing-library/jest-dom",
            "@testing-library/solid",
            "@testing-library/user-event",
            "react",
            "react-dom",
        }
        self.assertEqual(sorted(forbidden_runtime_dependencies & set(dependencies)), [])

        forbidden_dev_dependencies = {
            "happy-dom",
            "playwright",
            "@playwright/test",
            "cypress",
            "puppeteer",
            "selenium-webdriver",
            "@testing-library/dom",
            "@testing-library/jest-dom",
            "@testing-library/solid",
            "@testing-library/user-event",
            "react",
            "react-dom",
        }
        self.assertEqual(sorted(forbidden_dev_dependencies & set(dev_dependencies)), [])

    def test_web_shell_permission_promptability_interaction_test_is_fixed_scope(
        self,
    ) -> None:
        sources = shell_web_source_map(include_tests=True)
        test_source_paths = {
            relative_path
            for relative_path in sources
            if shell_web_is_test_source(SHELL_WEB_SRC_ROOT / relative_path)
        }
        self.assertEqual(test_source_paths, {ADR_040_INTERACTION_TEST})
        test_source = shell_web_required_source(sources, ADR_040_INTERACTION_TEST)

        required_snippets = (
            'import { render } from "solid-js/web";',
            'from "vitest"',
            'vi.mock("../bridge/permissionPromptabilityClient"',
            'vi.mock("../bridge/permissionRecoveryClient"',
            'vi.mock("./shellAuthority"',
            "<PermissionPromptabilityPanel",
            'authorityState="redeemed"',
            '"not_promptable"',
            '"promptable"',
            "queryRecoveryAction",
            "recoverPermissionGate",
            "fetchPermissionPromptability",
            "getCommandAuthorityToken",
            "toHaveBeenCalledTimes(1)",
            "toHaveBeenCalledWith({ authorityToken: COMMAND_AUTHORITY })",
            "expect(fetchPromptability).toHaveBeenCalledTimes(2)",
        )
        self.assertEqual(
            [snippet for snippet in required_snippets if snippet not in test_source],
            [],
        )

        forbidden_symbols = (
            "/api/v1/",
            "Authorization",
            "Content-Type",
            "Idempotency-Key",
            "body:",
            "query:",
            "URLSearchParams",
            "prompt_id",
            "promptId",
            "request_id",
            "requestId",
            "provider_id",
            "providerId",
            "payload",
            "risk_class",
            "riskClass",
            "actor_id",
            "actorId",
            "source_root",
            "sourceRoot",
            "plugin_source_root",
            "pluginSourceRoot",
            "localStorage",
            "sessionStorage",
            "indexedDB",
            "document.cookie",
            "window.location.hash",
            "branespace_handoff",
            "invokeSystemProviderProbe",
            "preflightSystemProviderProbe",
            "capabilityInvocationClient",
            "/api/v1/capability-invocations",
            "Retry",
            "Replay",
            "grantPermission",
            "revokePermission",
        )
        self.assertEqual(
            [symbol for symbol in forbidden_symbols if symbol in test_source],
            [],
        )

    def test_web_shell_permission_promptability_panel_has_only_fixed_recovery_control(
        self,
    ) -> None:
        sources = shell_web_source_map()
        shell_root_source = shell_web_required_source(sources, "host/ShellRoot.tsx")
        panel_source = shell_web_required_source(
            sources,
            "host/PermissionPromptabilityPanel.tsx",
        )
        style_source = shell_web_required_source(sources, "styles/layout.css")

        self.assertIn(
            'import { PermissionPromptabilityPanel } from "./PermissionPromptabilityPanel";',
            shell_root_source,
        )
        self.assertIn(
            "<PermissionPromptabilityPanel authorityState={authorityState()} />",
            shell_root_source,
        )
        self.assertIn("fetchPermissionPromptability", panel_source)
        self.assertIn("getCommandAuthorityToken", panel_source)
        self.assertIn("Permission promptability", panel_source)
        self.assertIn("Refresh", panel_source)
        self.assertIn(
            'import { recoverPermissionGate } from "../bridge/permissionRecoveryClient";',
            panel_source,
        )
        self.assertIn(
            'import type { PermissionRecoveryResponse } from "../contracts/permissionRecovery";',
            panel_source,
        )
        recovery_available_match = re.search(
            r"const recoveryAvailable = createMemo\(\s*\(\) =>(?P<body>.*?)\n\s*\);",
            panel_source,
            flags=re.DOTALL,
        )
        self.assertIsNotNone(recovery_available_match)
        assert recovery_available_match is not None
        recovery_available_source = recovery_available_match.group("body")
        recovery_available_snippets = (
            "authorityAvailable()",
            "error() === undefined",
            'snapshot()?.promptability === "promptable"',
            "!loading()",
            "!recoveryLoading()",
        )
        self.assertEqual(
            [
                snippet
                for snippet in recovery_available_snippets
                if snippet not in recovery_available_source
            ],
            [],
        )
        self.assertIn("<Show when={recoveryAvailable()}>", panel_source)
        self.assertIn("disabled={!recoveryAvailable()}", panel_source)
        self.assertIn("void recoverPromptableGate();", panel_source)
        recover_gate_match = re.search(
            r"async function recoverPromptableGate\(\) \{(?P<body>.*?)\n\}",
            panel_source,
            flags=re.DOTALL,
        )
        self.assertIsNotNone(recover_gate_match)
        assert recover_gate_match is not None
        recover_gate_source = recover_gate_match.group("body")
        recover_gate_snippets = (
            "getCommandAuthorityToken()",
            "recoverPermissionGate({ authorityToken })",
            "await refreshPromptability();",
        )
        self.assertEqual(
            [snippet for snippet in recover_gate_snippets if snippet not in recover_gate_source],
            [],
        )
        self.assertIn("Enable system gate", panel_source)
        if "permission-promptability-panel" in panel_source:
            self.assertIn("permission-promptability-panel", style_source)

        combined_promptability_sources = "\n".join(
            (
                shell_root_source,
                panel_source,
                style_source,
            )
        )
        forbidden_symbols = (
            "<form",
            "<input",
            "<textarea",
            "<select",
            "contenteditable",
            "postJson",
            "Idempotency-Key",
            "Content-Type",
            "generateCapabilityInvocationIdempotencyKey",
            "invokeSystemProviderProbe",
            "permission-grants grant",
            "permission-grants revoke",
            "grantPermission",
            "revokePermission",
            "Approve",
            "Retry",
            "Replay",
            "/api/v1/permission-recovery/system-gate",
            "/api/v1/capability-invocations",
            "Provider selector",
            "payload editor",
            "Command history",
            "plugin_source_root",
            "source_root",
            "localStorage",
            "sessionStorage",
            "indexedDB",
            "document.cookie",
            "window.location.hash",
            "branespace_handoff",
        )
        self.assertEqual(
            [symbol for symbol in forbidden_symbols if symbol in combined_promptability_sources],
            [],
        )

        self.assertNotIn("Authorization", panel_source)
        self.assertNotIn("Authorization", shell_root_source)
        self.assertNotIn("recoverPermissionGate", shell_root_source)
        self.assertNotIn("PermissionRecoveryResponse", shell_root_source)

    def test_web_shell_permission_decision_display_allows_only_read_surface(
        self,
    ) -> None:
        sources = shell_web_source_map()
        decision_allowed_files = (
            "bridge/permissionDecisionClient.ts",
            "contracts/permissionDecision.ts",
            "host/PermissionDecisionPanel.tsx",
            "host/ShellRoot.tsx",
            "styles/layout.css",
        )
        decision_guarded_files = (
            "bridge/permissionDecisionClient.ts",
            "contracts/permissionDecision.ts",
            "host/PermissionDecisionPanel.tsx",
            "styles/layout.css",
        )
        decision_route_files = shell_web_files_containing(
            sources,
            "/api/v1/permission-decisions/inspect",
        )
        decision_phrase_allowed_files = {
            "Permission decision": frozenset(decision_allowed_files),
            "permission decision response": frozenset({"contracts/permissionDecision.ts"}),
        }
        route_offenders = tuple(
            relative_path
            for relative_path in decision_route_files
            if relative_path != "bridge/permissionDecisionClient.ts"
        )
        phrase_offenders = tuple(
            f"{relative_path} references {phrase}"
            for phrase, allowed_files in decision_phrase_allowed_files.items()
            for relative_path in shell_web_files_containing_case_insensitive(
                sources,
                phrase,
            )
            if relative_path not in allowed_files
        )

        self.assertEqual(decision_route_files, ("bridge/permissionDecisionClient.ts",))
        self.assertEqual(route_offenders, ())
        self.assertEqual(phrase_offenders, ())

        shell_root_source = shell_web_required_source(sources, "host/ShellRoot.tsx")
        self.assertIn(
            'import { PermissionDecisionPanel } from "./PermissionDecisionPanel";',
            shell_root_source,
        )
        self.assertIn("<PermissionDecisionPanel />", shell_root_source)
        decision_identifiers = frozenset(
            identifier
            for identifier in re.findall(r"\b[A-Za-z_][A-Za-z0-9_]*\b", shell_root_source)
            if "PermissionDecision" in identifier
        )
        self.assertEqual(
            decision_identifiers,
            frozenset({"PermissionDecisionPanel"}),
        )

        decision_sources = "".join(
            sources[relative_path]
            for relative_path in decision_guarded_files
            if relative_path in sources
        )
        forbidden_symbols = (
            "@router.post",
            "@router.put",
            "@router.patch",
            "@router.delete",
            "postJson",
            "Authorization",
            "Idempotency-Key",
            "getCommandAuthorityToken",
            "bootstrapShellAuthorityFromLocation",
            "generateCapabilityInvocationIdempotencyKey",
            "invokeSystemProviderProbe",
            "preflightSystemProviderProbe",
            "permission-grants grant",
            "permission-grants revoke",
            "grantPermission",
            "revokePermission",
            "Grant permission",
            "Revoke permission",
            "Approve permission",
            "Prompt approval",
            "Provider selector",
            "payload editor",
            "Command history",
            "Replay",
            "plugin_source_root",
            "plugin_source_roots",
            "source_root",
            "source_roots",
            "provider_id=",
            "provider_id:",
            "requested_provider_id",
            "localStorage",
            "sessionStorage",
            "indexedDB",
            "document.cookie",
            "window.location.hash",
            "branespace_handoff",
        )
        offenders = [symbol for symbol in forbidden_symbols if symbol in decision_sources]

        self.assertEqual(offenders, [])

        shell_root_forbidden_symbols = (
            "/api/v1/permission-decisions/inspect",
            "fetchPermissionDecision",
            "postJson",
            "Authorization",
            "Idempotency-Key",
            "getCommandAuthorityToken",
            "generateCapabilityInvocationIdempotencyKey",
            "invokeSystemProviderProbe",
            "preflightSystemProviderProbe",
            "permission-grants grant",
            "permission-grants revoke",
            "grantPermission",
            "revokePermission",
            "Grant permission",
            "Revoke permission",
            "Approve permission",
            "Prompt approval",
            "Provider selector",
            "payload editor",
            "Command history",
            "Replay",
            "plugin_source_root",
            "plugin_source_roots",
            "source_root",
            "source_roots",
            "localStorage",
            "sessionStorage",
            "indexedDB",
            "document.cookie",
            "window.location.hash",
            "branespace_handoff",
        )
        self.assertEqual(
            [symbol for symbol in shell_root_forbidden_symbols if symbol in shell_root_source],
            [],
        )

    def test_web_shell_permission_audit_display_allows_only_read_surface(
        self,
    ) -> None:
        sources = shell_web_source_map()
        audit_allowed_files = (
            "bridge/permissionGrantAuditClient.ts",
            "contracts/permissionGrantAudit.ts",
            "host/PermissionGrantAuditPanel.tsx",
            "host/ShellRoot.tsx",
            "styles/layout.css",
        )
        audit_guarded_files = (
            "bridge/permissionGrantAuditClient.ts",
            "contracts/permissionGrantAudit.ts",
            "host/PermissionGrantAuditPanel.tsx",
            "styles/layout.css",
        )
        audit_route_files = shell_web_files_containing(
            sources,
            "/api/v1/permission-grants/audit",
        )
        audit_phrase_allowed_files = {
            "Permission audit": frozenset(audit_allowed_files),
            "permission grant audit": frozenset({"contracts/permissionGrantAudit.ts"}),
            "grant audit": frozenset({"contracts/permissionGrantAudit.ts"}),
            "revoke audit": frozenset({"contracts/permissionGrantAudit.ts"}),
        }
        route_offenders = tuple(
            relative_path
            for relative_path in audit_route_files
            if relative_path != "bridge/permissionGrantAuditClient.ts"
        )
        phrase_offenders = tuple(
            f"{relative_path} references {phrase}"
            for phrase, allowed_files in audit_phrase_allowed_files.items()
            for relative_path in shell_web_files_containing_case_insensitive(
                sources,
                phrase,
            )
            if relative_path not in allowed_files
        )

        self.assertEqual(audit_route_files, ("bridge/permissionGrantAuditClient.ts",))
        self.assertEqual(route_offenders, ())
        self.assertEqual(phrase_offenders, ())
        shell_root_source = shell_web_required_source(sources, "host/ShellRoot.tsx")
        self.assertIn(
            'import { PermissionGrantAuditPanel } from "./PermissionGrantAuditPanel";',
            shell_root_source,
        )
        self.assertIn(
            "<PermissionGrantAuditPanel />",
            shell_root_source,
        )
        permission_audit_identifiers = frozenset(
            identifier
            for identifier in re.findall(r"\b[A-Za-z_][A-Za-z0-9_]*\b", shell_root_source)
            if "PermissionGrant" in identifier
        )
        self.assertEqual(
            permission_audit_identifiers,
            frozenset({"PermissionGrantAuditPanel"}),
        )

        audit_sources = "".join(
            sources[relative_path]
            for relative_path in audit_guarded_files
            if relative_path in sources
        )
        forbidden_symbols = (
            "@router.post",
            "@router.put",
            "@router.patch",
            "@router.delete",
            "postJson",
            "Authorization",
            "Idempotency-Key",
            "getCommandAuthorityToken",
            "bootstrapShellAuthorityFromLocation",
            "generateCapabilityInvocationIdempotencyKey",
            "invokeSystemProviderProbe",
            "preflightSystemProviderProbe",
            "permission-grants grant",
            "permission-grants revoke",
            "grantPermission",
            "revokePermission",
            "Grant permission",
            "Revoke permission",
            "Approve permission",
            "Prompt approval",
            "Provider selector",
            "payload editor",
            "Command history",
            "Replay",
            "plugin_source_root",
            "plugin_source_roots",
            "source_root",
            "source_roots",
            "localStorage",
            "sessionStorage",
            "indexedDB",
            "document.cookie",
            "window.location.hash",
            "branespace_handoff",
        )
        offenders = [symbol for symbol in forbidden_symbols if symbol in audit_sources]

        self.assertEqual(offenders, [])
        shell_root_forbidden_symbols = (
            "/api/v1/permission-grants/audit",
            "fetchPermissionGrantAudit",
            "postJson",
            "Authorization",
            "Idempotency-Key",
            "getCommandAuthorityToken",
            "generateCapabilityInvocationIdempotencyKey",
            "invokeSystemProviderProbe",
            "preflightSystemProviderProbe",
            "permission-grants grant",
            "permission-grants revoke",
            "grantPermission",
            "revokePermission",
            "Grant permission",
            "Revoke permission",
            "Approve permission",
            "Prompt approval",
            "Provider selector",
            "payload editor",
            "Command history",
            "Replay",
            "plugin_source_root",
            "plugin_source_roots",
            "source_root",
            "source_roots",
            "localStorage",
            "sessionStorage",
            "indexedDB",
            "document.cookie",
            "window.location.hash",
            "branespace_handoff",
        )
        self.assertEqual(
            [symbol for symbol in shell_root_forbidden_symbols if symbol in shell_root_source],
            [],
        )

    def test_web_shell_permission_audit_client_is_read_only(self) -> None:
        sources = shell_web_source_map()
        audit_route_files = shell_web_files_containing(
            sources,
            "/api/v1/permission-grants/audit",
        )

        self.assertEqual(audit_route_files, ("bridge/permissionGrantAuditClient.ts",))

        client_source = shell_web_required_source(
            sources,
            "bridge/permissionGrantAuditClient.ts",
        )
        self.assertEqual(
            shell_web_function_option_names(client_source, "fetchPermissionGrantAudit"),
            frozenset({"apiBase", "signal"}),
        )
        self.assertIn("fetchJson<unknown>(", client_source)
        self.assertIn(
            "`/api/v1/permission-grants/audit?${query.toString()}`",
            client_source,
        )
        self.assertIn("parsePermissionGrantAuditResponse", client_source)
        self.assertIn('new URLSearchParams({ limit: "50" })', client_source)
        self.assertNotIn("postJson", client_source)
        forbidden_symbols = (
            "Authorization",
            "Idempotency-Key",
            "getCommandAuthorityToken",
            "generateCapabilityInvocationIdempotencyKey",
            "branespace_handoff",
            "plugin_source_root",
            "plugin_source_roots",
            "source_root",
            "source_roots",
            "caller_plugin_id",
            "capability_name",
            "after_sequence",
            "body:",
            "method:",
            "localStorage",
            "sessionStorage",
            "indexedDB",
            "document.cookie",
        )
        offenders = [symbol for symbol in forbidden_symbols if symbol in client_source]

        self.assertEqual(offenders, [])

    def test_web_shell_permission_decision_client_is_read_only(self) -> None:
        sources = shell_web_source_map()
        decision_route_files = shell_web_files_containing(
            sources,
            "/api/v1/permission-decisions/inspect",
        )

        self.assertEqual(decision_route_files, ("bridge/permissionDecisionClient.ts",))

        client_source = shell_web_required_source(
            sources,
            "bridge/permissionDecisionClient.ts",
        )
        self.assertEqual(
            shell_web_function_option_names(client_source, "fetchPermissionDecision"),
            frozenset({"apiBase", "signal"}),
        )
        self.assertIn("fetchJson<unknown>(", client_source)
        self.assertIn(
            "`/api/v1/permission-decisions/inspect?${query.toString()}`",
            client_source,
        )
        self.assertIn("parsePermissionDecisionResponse", client_source)
        self.assertIn(
            "caller_plugin_id: PERMISSION_GATE_CALLER_PLUGIN_ID",
            client_source,
        )
        self.assertIn(
            "capability_name: PERMISSION_GATE_CAPABILITY_NAME",
            client_source,
        )
        self.assertIn("system.permission_gate_probe.observe", client_source)
        self.assertIn("const PERMISSION_GATE_CALLER_PLUGIN_ID = [", client_source)
        self.assertIn('"ai.branespace.system"', client_source)
        self.assertIn('"permission_gate_probe_caller"', client_source)
        self.assertIn('].join(".")', client_source)
        self.assertNotIn("postJson", client_source)
        forbidden_symbols = (
            "Authorization",
            "Idempotency-Key",
            "getCommandAuthorityToken",
            "generateCapabilityInvocationIdempotencyKey",
            "branespace_handoff",
            "plugin_source_root",
            "plugin_source_roots",
            "source_root",
            "source_roots",
            "provider_id",
            '"permission_gate_probe"',
            "'permission_gate_probe'",
            "`permission_gate_probe`",
            "body:",
            "method:",
            "localStorage",
            "sessionStorage",
            "indexedDB",
            "document.cookie",
        )
        offenders = [symbol for symbol in forbidden_symbols if symbol in client_source]

        self.assertEqual(offenders, [])

    def test_web_shell_permission_promptability_client_is_authorized_read_only(
        self,
    ) -> None:
        sources = shell_web_source_map()
        promptability_route_files = shell_web_files_containing(
            sources,
            "/api/v1/permission-promptability/system-gate",
        )

        self.assertEqual(
            promptability_route_files,
            ("bridge/permissionPromptabilityClient.ts",),
        )

        client_source = shell_web_required_source(
            sources,
            "bridge/permissionPromptabilityClient.ts",
        )
        self.assertEqual(
            shell_web_function_option_names(
                client_source,
                "fetchPermissionPromptability",
            ),
            frozenset({"authorityToken", "apiBase", "signal"}),
        )
        self.assertIn("fetchJson<unknown>(", client_source)
        fetch_path_match = re.search(
            r"fetchJson<unknown>\(\s*(?P<quote>[\"'])"
            r"(?P<path>[^\"']+)(?P=quote)\s*,",
            client_source,
            flags=re.DOTALL,
        )
        self.assertIsNotNone(fetch_path_match)
        assert fetch_path_match is not None
        self.assertEqual(
            fetch_path_match.group("path"),
            "/api/v1/permission-promptability/system-gate",
        )
        self.assertIn("Authorization: `Bearer ${authorityToken}`", client_source)
        self.assertIn("parsePermissionPromptabilityResponse", client_source)
        forbidden_symbols = (
            "postJson",
            "Idempotency-Key",
            "new URLSearchParams",
            "body:",
            "method:",
            "caller_plugin_id",
            "capability_name",
            "provider_id",
            "payload",
            "risk_class",
            "actor_id",
            "source_root",
            "plugin_source_root",
            "localStorage",
            "sessionStorage",
            "indexedDB",
            "document.cookie",
            "window.location.hash",
            "branespace_handoff",
        )
        offenders = [symbol for symbol in forbidden_symbols if symbol in client_source]

        self.assertEqual(offenders, [])

    def test_web_shell_permission_recovery_client_is_fixed_bodyless_post(self) -> None:
        sources = shell_web_source_map()
        client_source = shell_web_required_source(
            sources,
            "bridge/permissionRecoveryClient.ts",
        )
        self.assertEqual(
            shell_web_function_option_names(client_source, "recoverPermissionGate"),
            frozenset({"authorityToken", "apiBase", "signal"}),
        )
        self.assertIn(
            f'const SYSTEM_GATE_RECOVERY_PATH = "{WEB_SHELL_PERMISSION_RECOVERY_ROUTE}";',
            client_source,
        )
        self.assertIn(
            "postBodylessRecoveryJson(SYSTEM_GATE_RECOVERY_PATH, {",
            client_source,
        )
        self.assertIn(WEB_SHELL_PERMISSION_RECOVERY_ROUTE, client_source)
        self.assertIn('method: "POST"', client_source)
        self.assertIn('Accept: "application/json"', client_source)
        self.assertIn("Authorization: `Bearer ${authorityToken}`", client_source)
        self.assertIn("parsePermissionRecoveryResponse", client_source)
        self.assertNotIn("postJson", client_source)
        self.assertIsNone(
            re.search(
                r"(?:^|[,{])\s*(?:body|[\"']body[\"'])\s*:",
                client_source,
                flags=re.MULTILINE,
            )
        )
        self.assertIsNone(
            re.search(
                rf"{re.escape(WEB_SHELL_PERMISSION_RECOVERY_ROUTE)}\?",
                client_source,
            )
        )
        self.assertNotIn("`${SYSTEM_GATE_RECOVERY_PATH}?", client_source)
        forbidden_symbols = (
            "Content-Type",
            "Idempotency-Key",
            "body:",
            "JSON.stringify",
            "URLSearchParams",
            "new URLSearchParams",
            "caller_plugin_id",
            "callerPluginId",
            "capability_name",
            "capabilityName",
            "provider_id",
            "providerId",
            "payload",
            "risk_class",
            "riskClass",
            "actor_id",
            "actorId",
            "prompt_id",
            "promptId",
            "request_id",
            "requestId",
            "source_root",
            "sourceRoot",
            "plugin_source_root",
            "pluginSourceRoot",
            "localStorage",
            "sessionStorage",
            "indexedDB",
            "document.cookie",
            "window.location.hash",
            "branespace_handoff",
            "/api/v1/capability-invocations",
            "retry",
            "replay",
        )
        self.assertEqual(
            [symbol for symbol in forbidden_symbols if symbol in client_source],
            [],
        )

    def test_web_shell_permission_audit_panel_is_read_only(self) -> None:
        sources = shell_web_source_map()
        shell_root_source = shell_web_required_source(sources, "host/ShellRoot.tsx")
        panel_source = shell_web_required_source(
            sources,
            "host/PermissionGrantAuditPanel.tsx",
        )
        style_source = shell_web_required_source(sources, "styles/layout.css")
        audit_sources = (
            shell_web_required_source(sources, "bridge/permissionGrantAuditClient.ts")
            + shell_web_required_source(sources, "contracts/permissionGrantAudit.ts")
            + panel_source
        )

        self.assertIn("PermissionGrantAuditPanel", shell_root_source)
        self.assertIn("fetchPermissionGrantAudit", panel_source)
        self.assertIn("Permission audit", panel_source)
        self.assertIn("Refresh", panel_source)
        self.assertIn("permission-audit-panel", style_source)
        self.assertIn("permission-audit-entry", style_source)

        forbidden_symbols = (
            "Authorization",
            "Idempotency-Key",
            "getCommandAuthorityToken",
            "bootstrapShellAuthorityFromLocation",
            "generateCapabilityInvocationIdempotencyKey",
            "invokeSystemProviderProbe",
            "preflightSystemProviderProbe",
            "postJson",
            "permission-grants grant",
            "permission-grants revoke",
            "grantPermission",
            "revokePermission",
            "Grant permission",
            "Revoke permission",
            "Approve",
            "Prompt",
            "Provider selector",
            "payload editor",
            "Command history",
            "Replay",
            "plugin_source_root",
            "plugin_source_roots",
            "source_root",
            "source_roots",
            "localStorage",
            "sessionStorage",
            "indexedDB",
            "document.cookie",
            "window.location.hash",
            "branespace_handoff",
        )
        offenders = [symbol for symbol in forbidden_symbols if symbol in audit_sources]

        self.assertEqual(offenders, [])

    def test_web_shell_permission_decision_panel_is_read_only(self) -> None:
        sources = shell_web_source_map()
        shell_root_source = shell_web_required_source(sources, "host/ShellRoot.tsx")
        panel_source = shell_web_required_source(
            sources,
            "host/PermissionDecisionPanel.tsx",
        )
        style_source = shell_web_required_source(sources, "styles/layout.css")
        decision_sources = (
            shell_web_required_source(sources, "bridge/permissionDecisionClient.ts")
            + shell_web_required_source(sources, "contracts/permissionDecision.ts")
            + panel_source
        )

        self.assertIn("PermissionDecisionPanel", shell_root_source)
        self.assertIn("fetchPermissionDecision", panel_source)
        self.assertIn("Permission decision", panel_source)
        self.assertIn("Refresh", panel_source)
        self.assertIn("permission-decision-panel", style_source)
        self.assertIn("permission-decision-result", style_source)

        forbidden_symbols = (
            "<form",
            "<input",
            "<textarea",
            "<select",
            "contenteditable",
            "contentEditable",
            "Authorization",
            "Idempotency-Key",
            "getCommandAuthorityToken",
            "bootstrapShellAuthorityFromLocation",
            "generateCapabilityInvocationIdempotencyKey",
            "invokeSystemProviderProbe",
            "preflightSystemProviderProbe",
            "postJson",
            "permission-grants grant",
            "permission-grants revoke",
            "grantPermission",
            "revokePermission",
            "Grant permission",
            "Revoke permission",
            "Approve",
            "Prompt",
            "Provider selector",
            "payload editor",
            "Command history",
            "Replay",
            "plugin_source_root",
            "plugin_source_roots",
            "source_root",
            "source_roots",
            "localStorage",
            "sessionStorage",
            "indexedDB",
            "document.cookie",
            "window.location.hash",
            "branespace_handoff",
        )
        offenders = [symbol for symbol in forbidden_symbols if symbol in decision_sources]

        self.assertEqual(offenders, [])

    def test_web_shell_permission_audit_contract_is_bounded(self) -> None:
        sources = shell_web_source_map()
        contract_source = shell_web_required_source(
            sources,
            "contracts/permissionGrantAudit.ts",
        )
        response_interface_match = re.search(
            r"export interface PermissionGrantAuditResponse \{(?P<body>.*?)\n\}",
            contract_source,
            flags=re.DOTALL,
        )
        entry_interface_match = re.search(
            r"export interface PermissionGrantAuditEntry \{(?P<body>.*?)\n\}",
            contract_source,
            flags=re.DOTALL,
        )
        invalid_entry_interface_match = re.search(
            r"export interface InvalidPermissionGrantAuditEntry \{(?P<body>.*?)\n\}",
            contract_source,
            flags=re.DOTALL,
        )

        self.assertIsNotNone(response_interface_match)
        self.assertIsNotNone(entry_interface_match)
        self.assertIsNotNone(invalid_entry_interface_match)
        assert response_interface_match is not None
        assert entry_interface_match is not None
        assert invalid_entry_interface_match is not None

        def fields(body: str) -> dict[str, str]:
            return {
                match.group("name"): match.group("type").strip()
                for match in re.finditer(
                    r"^\s*(?P<name>[A-Za-z][A-Za-z0-9]*)\s*:\s*(?P<type>[^;]+);",
                    body,
                    flags=re.MULTILINE,
                )
            }

        def function_source(function_name: str, next_function_name: str) -> str:
            export_marker = f"export function {function_name}("
            function_marker = f"function {function_name}("
            if export_marker in contract_source:
                start = contract_source.index(export_marker)
            else:
                start = contract_source.index(function_marker)
            end = contract_source.index(f"\n}}\n\nfunction {next_function_name}", start) + 3
            return contract_source[start:end]

        def assert_snippets(source: str, snippets: Mapping[str, str]) -> None:
            for field_name, snippet in snippets.items():
                with self.subTest(field_name=field_name):
                    self.assertIn(snippet, source)

        self.assertEqual(
            fields(response_interface_match.group("body")),
            {
                "appHome": "string",
                "databaseError": "string | null",
                "afterSequence": "number",
                "limit": "number",
                "callerPluginId": "string | null",
                "capabilityName": "string | null",
                "returnedCount": "number",
                "invalidEntryCount": "number",
                "entries": "PermissionGrantAuditEntry[]",
                "invalidEntries": "InvalidPermissionGrantAuditEntry[]",
            },
        )
        self.assertEqual(
            fields(entry_interface_match.group("body")),
            {
                "sequence": "number",
                "eventId": "string",
                "actorId": "string | null",
                "source": "string",
                "createdAt": "string",
                "action": "string",
                "callerPluginId": "string",
                "capabilityName": "string",
                "riskClass": "string",
            },
        )
        self.assertEqual(
            fields(invalid_entry_interface_match.group("body")),
            {
                "sequence": "number",
                "eventId": "string",
                "createdAt": "string",
                "eventType": "string",
                "error": "string",
            },
        )
        self.assertIn("export function parsePermissionGrantAuditResponse(", contract_source)
        response_parser_source = function_source(
            "parsePermissionGrantAuditResponse",
            "parsePermissionGrantAuditEntry",
        )
        entry_parser_source = function_source(
            "parsePermissionGrantAuditEntry",
            "parseInvalidPermissionGrantAuditEntry",
        )
        invalid_entry_parser_source = function_source(
            "parseInvalidPermissionGrantAuditEntry",
            "requireRecord",
        )
        assert_snippets(
            response_parser_source,
            {
                "appHome": "appHome: requireString(record.app_home,",
                "databaseError": "databaseError: requireNullableString(record.database_error,",
                "afterSequence": "afterSequence: requireNumber(record.after_sequence,",
                "limit": "limit: requireNumber(record.limit,",
                "callerPluginId": "callerPluginId: requireNullableString(\n      record.caller_plugin_id,",
                "capabilityName": "capabilityName: requireNullableString(\n      record.capability_name,",
                "returnedCount": "returnedCount: requireNumber(record.returned_count,",
                "invalidEntryCount": (
                    "invalidEntryCount: requireNumber(\n      record.invalid_entry_count,"
                ),
                "entries": "entries: requireArray(record.entries,",
                "invalidEntries": "invalidEntries: requireArray(record.invalid_entries,",
            },
        )
        assert_snippets(
            entry_parser_source,
            {
                "sequence": "sequence: requireNumber(record.sequence,",
                "eventId": "eventId: requireString(record.event_id,",
                "actorId": "actorId: requireNullableString(record.actor_id,",
                "source": "source: requireString(record.source,",
                "createdAt": "createdAt: requireString(record.created_at,",
                "action": "action: requireString(record.action,",
                "callerPluginId": "callerPluginId: requireString(\n      record.caller_plugin_id,",
                "capabilityName": "capabilityName: requireString(\n      record.capability_name,",
                "riskClass": "riskClass: requireString(record.risk_class,",
            },
        )
        assert_snippets(
            invalid_entry_parser_source,
            {
                "sequence": "sequence: requireNumber(record.sequence,",
                "eventId": "eventId: requireString(record.event_id,",
                "createdAt": "createdAt: requireString(record.created_at,",
                "eventType": "eventType: requireString(record.event_type,",
                "error": "error: requireString(record.error,",
            },
        )
        self.assertNotIn("value === null || value === undefined", contract_source)
        self.assertRegex(
            contract_source,
            r"if\s*\(\s*value\s*===\s*null\s*\)\s*\{\s*return null;\s*\}",
        )
        forbidden_symbols = (
            "raw_payload",
            "payload_json",
            "headers",
            "Authorization",
            "Idempotency-Key",
            "request_envelope",
            "response_envelope",
            "handler",
            "module",
            "source_root",
            "plugin_source_root",
            "Traceback",
        )
        offenders = [symbol for symbol in forbidden_symbols if symbol in contract_source]

        self.assertEqual(offenders, [])

    def test_web_shell_permission_recovery_contract_is_bounded(self) -> None:
        sources = shell_web_source_map()
        contract_source = shell_web_required_source(
            sources,
            "contracts/permissionRecovery.ts",
        )
        response_interface_match = re.search(
            r"export interface PermissionRecoveryResponse \{(?P<body>.*?)\n\}",
            contract_source,
            flags=re.DOTALL,
        )
        self.assertIsNotNone(response_interface_match)
        assert response_interface_match is not None

        fields = {
            match.group("name"): match.group("type").strip()
            for match in re.finditer(
                r"^\s*(?P<name>[A-Za-z][A-Za-z0-9]*)\s*:\s*(?P<type>[^;]+);",
                response_interface_match.group("body"),
                flags=re.MULTILINE,
            )
        }
        self.assertEqual(
            fields,
            {
                "recoveryState": "string",
                "recoveryReason": "string",
                "callerPluginId": "string",
                "capabilityName": "string",
                "selectedProviderId": "string | null",
                "selectedRiskClass": "string | null",
                "promptability": "string",
                "promptabilityReason": "string",
                "effectiveGrantStateBefore": "string",
                "grantStatus": "string | null",
                "grantedBy": "string | null",
                "grantedAt": "string | null",
                "alreadyGranted": "boolean",
                "reactivated": "boolean",
            },
        )
        self.assertIn("export function parsePermissionRecoveryResponse(", contract_source)
        export_marker = "export function parsePermissionRecoveryResponse("
        function_marker = "function parsePermissionRecoveryResponse("
        if export_marker in contract_source:
            parser_start = contract_source.index(export_marker)
        else:
            parser_start = contract_source.index(function_marker)
        parser_end_match = re.search(
            r"\n\}\n\n(?:export\s+)?function ",
            contract_source[parser_start:],
        )
        self.assertIsNotNone(parser_end_match)
        assert parser_end_match is not None
        parser_source = contract_source[parser_start : parser_start + parser_end_match.start() + 3]
        parser_snippets = {
            "recoveryState": "recoveryState: requireString(record.recovery_state,",
            "recoveryReason": "recoveryReason: requireString(record.recovery_reason,",
            "callerPluginId": "callerPluginId: requireString(\n      record.caller_plugin_id,",
            "capabilityName": "capabilityName: requireString(\n      record.capability_name,",
            "selectedProviderId": (
                "selectedProviderId: requireNullableString(\n      record.selected_provider_id,"
            ),
            "selectedRiskClass": (
                "selectedRiskClass: requireNullableString(\n      record.selected_risk_class,"
            ),
            "promptability": "promptability: requireString(record.promptability,",
            "promptabilityReason": (
                "promptabilityReason: requireString(\n      record.promptability_reason,"
            ),
            "effectiveGrantStateBefore": (
                "effectiveGrantStateBefore: requireString(\n"
                "      record.effective_grant_state_before,"
            ),
            "grantStatus": "grantStatus: requireNullableString(record.grant_status,",
            "grantedBy": "grantedBy: requireNullableString(record.granted_by,",
            "grantedAt": "grantedAt: requireNullableString(record.granted_at,",
            "alreadyGranted": "alreadyGranted: requireBoolean(record.already_granted,",
            "reactivated": "reactivated: requireBoolean(record.reactivated,",
        }
        for field_name, snippet in parser_snippets.items():
            with self.subTest(field_name=field_name):
                self.assertIn(snippet, parser_source)
        forbidden_symbols = (
            "appHome",
            "app_home",
            "commandName",
            "command_name",
            "commandOrigin",
            "command_origin",
            "headers",
            "Authorization",
            "Content-Type",
            "Idempotency-Key",
            "promptId",
            "prompt_id",
            "requestId",
            "request_id",
            "sourceRoot",
            "source_root",
            "pluginSourceRoot",
            "plugin_source_root",
            "raw",
            "Traceback",
            "traceback",
            "secret",
            "token",
        )
        self.assertEqual(
            [symbol for symbol in forbidden_symbols if symbol in contract_source],
            [],
        )
        payload_guard_source = contract_source.replace(
            "parsePermissionRecoveryResponse(\n  payload: unknown,\n)",
            "parsePermissionRecoveryResponse(\n  __allowed_parser_parameter__: unknown,\n)",
            1,
        ).replace(
            "requireRecord(payload, ",
            "requireRecord(__allowed_parser_parameter__, ",
            1,
        )
        payload_symbols = re.findall(
            r"\b[A-Za-z0-9_]*[Pp]ayload[A-Za-z0-9_]*\b",
            payload_guard_source,
        )
        self.assertEqual(payload_symbols, [])

    def test_web_shell_permission_promptability_contract_is_bounded(self) -> None:
        sources = shell_web_source_map()
        contract_source = shell_web_required_source(
            sources,
            "contracts/permissionPromptability.ts",
        )
        response_interface_match = re.search(
            r"export interface PermissionPromptabilityResponse \{(?P<body>.*?)\n\}",
            contract_source,
            flags=re.DOTALL,
        )

        self.assertIsNotNone(response_interface_match)
        assert response_interface_match is not None

        def fields(body: str) -> dict[str, str]:
            return {
                match.group("name"): match.group("type").strip()
                for match in re.finditer(
                    r"^\s*(?P<name>[A-Za-z][A-Za-z0-9]*)\s*:\s*(?P<type>[^;]+);",
                    body,
                    flags=re.MULTILINE,
                )
            }

        def function_source(function_name: str, next_function_name: str) -> str:
            export_marker = f"export function {function_name}("
            function_marker = f"function {function_name}("
            if export_marker in contract_source:
                start = contract_source.index(export_marker)
            else:
                start = contract_source.index(function_marker)
            end = contract_source.index(f"\n}}\n\nfunction {next_function_name}", start) + 3
            return contract_source[start:end]

        def assert_snippets(source: str, snippets: Mapping[str, str]) -> None:
            for field_name, snippet in snippets.items():
                with self.subTest(field_name=field_name):
                    self.assertIn(snippet, source)

        self.assertEqual(
            fields(response_interface_match.group("body")),
            {
                "appHome": "string | null",
                "sourceSurface": "string",
                "diagnosticSource": "string",
                "callerPluginId": "string",
                "capabilityName": "string",
                "requestedProviderId": "string | null",
                "selectedProviderId": "string | null",
                "selectedProviderPluginId": "string | null",
                "selectedCapabilityName": "string | null",
                "selectedRiskClass": "string | null",
                "preflightState": "string",
                "preflightReason": "string",
                "admissionState": "string | null",
                "admissionReason": "string | null",
                "permissionAllowed": "boolean | null",
                "permissionReason": "string | null",
                "callerActive": "boolean",
                "callerDeclaresCapability": "boolean",
                "handlerReady": "boolean | null",
                "effectiveGrantState": "string",
                "promptability": "string",
                "promptabilityReason": "string",
                "missingSubjectFacts": "string[]",
                "databaseError": "string | null",
                "grantReadError": "string | null",
                "runtimeLifecycleError": "string | null",
                "runtimeActivationError": "string | null",
                "runtimeFailedImportCount": "number",
                "runtimeFailedEntrypointCount": "number",
                "runtimeFailedProviderValidationCount": "number",
                "sourceErrorCount": "number",
                "sourceConflictCount": "number",
            },
        )
        self.assertIn(
            "export function parsePermissionPromptabilityResponse(",
            contract_source,
        )
        response_parser_source = function_source(
            "parsePermissionPromptabilityResponse",
            "requireRecord",
        )
        assert_snippets(
            response_parser_source,
            {
                "appHome": "appHome: requireNullableString(record.app_home,",
                "sourceSurface": "sourceSurface: requireString(record.source_surface,",
                "diagnosticSource": ("diagnosticSource: requireString(record.diagnostic_source,"),
                "callerPluginId": "callerPluginId: requireString(\n      record.caller_plugin_id,",
                "capabilityName": "capabilityName: requireString(\n      record.capability_name,",
                "requestedProviderId": (
                    "requestedProviderId: requireNullableString(\n"
                    "      record.requested_provider_id,"
                ),
                "selectedProviderId": (
                    "selectedProviderId: requireNullableString(\n      record.selected_provider_id,"
                ),
                "selectedProviderPluginId": (
                    "selectedProviderPluginId: requireNullableString(\n"
                    "      record.selected_provider_plugin_id,"
                ),
                "selectedCapabilityName": (
                    "selectedCapabilityName: requireNullableString(\n"
                    "      record.selected_capability_name,"
                ),
                "selectedRiskClass": (
                    "selectedRiskClass: requireNullableString(\n      record.selected_risk_class,"
                ),
                "preflightState": "preflightState: requireString(record.preflight_state,",
                "preflightReason": "preflightReason: requireString(record.preflight_reason,",
                "admissionState": ("admissionState: requireNullableString(record.admission_state,"),
                "admissionReason": (
                    "admissionReason: requireNullableString(record.admission_reason,"
                ),
                "permissionAllowed": (
                    "permissionAllowed: requireNullableBoolean(\n      record.permission_allowed,"
                ),
                "permissionReason": (
                    "permissionReason: requireNullableString(record.permission_reason,"
                ),
                "callerActive": "callerActive: requireBoolean(record.caller_active,",
                "callerDeclaresCapability": (
                    "callerDeclaresCapability: requireBoolean(\n"
                    "      record.caller_declares_capability,"
                ),
                "handlerReady": "handlerReady: requireNullableBoolean(record.handler_ready,",
                "effectiveGrantState": (
                    "effectiveGrantState: requireString(\n      record.effective_grant_state,"
                ),
                "promptability": "promptability: requireString(record.promptability,",
                "promptabilityReason": (
                    "promptabilityReason: requireString(record.promptability_reason,"
                ),
                "missingSubjectFacts": (
                    "missingSubjectFacts: requireArray(\n      record.missing_subject_facts,"
                ),
                "databaseError": "databaseError: requireNullableString(record.database_error,",
                "grantReadError": (
                    "grantReadError: requireNullableString(record.grant_read_error,"
                ),
                "runtimeLifecycleError": (
                    "runtimeLifecycleError: requireNullableString(\n"
                    "      record.runtime_lifecycle_error,"
                ),
                "runtimeActivationError": (
                    "runtimeActivationError: requireNullableString(\n"
                    "      record.runtime_activation_error,"
                ),
                "runtimeFailedImportCount": (
                    "runtimeFailedImportCount: requireNumber(\n"
                    "      record.runtime_failed_import_count,"
                ),
                "runtimeFailedEntrypointCount": (
                    "runtimeFailedEntrypointCount: requireNumber(\n"
                    "      record.runtime_failed_entrypoint_count,"
                ),
                "runtimeFailedProviderValidationCount": (
                    "runtimeFailedProviderValidationCount: requireNumber(\n"
                    "      record.runtime_failed_provider_validation_count,"
                ),
                "sourceErrorCount": "sourceErrorCount: requireNumber(record.source_error_count,",
                "sourceConflictCount": (
                    "sourceConflictCount: requireNumber(record.source_conflict_count,"
                ),
            },
        )
        self.assertIn(
            ').map((fact) => requireString(fact, "missing_subject_facts"))',
            response_parser_source,
        )
        self.assertNotIn("value === null || value === undefined", contract_source)
        self.assertNotIn("value == null", contract_source)
        self.assertNotIn("value === undefined", contract_source)
        self.assertNotIn('typeof value === "undefined"', contract_source)
        self.assertNotIn("typeof value === 'undefined'", contract_source)
        self.assertRegex(
            contract_source,
            r"if\s*\(\s*value\s*===\s*null\s*\)\s*\{\s*return null;\s*\}",
        )
        forbidden_symbols = (
            "raw_payload",
            "payload_json",
            "headers",
            "Authorization",
            "Idempotency-Key",
            "request_envelope",
            "response_envelope",
            "handler_name",
            "module_name",
            "source_root",
            "plugin_source_root",
            "Traceback",
            "traceback",
            "secret",
            "token",
        )
        offenders = [symbol for symbol in forbidden_symbols if symbol in contract_source]

        self.assertEqual(offenders, [])

    def test_web_shell_permission_decision_contract_is_bounded(self) -> None:
        sources = shell_web_source_map()
        contract_source = shell_web_required_source(
            sources,
            "contracts/permissionDecision.ts",
        )
        response_interface_match = re.search(
            r"export interface PermissionDecisionResponse \{(?P<body>.*?)\n\}",
            contract_source,
            flags=re.DOTALL,
        )

        self.assertIsNotNone(response_interface_match)
        assert response_interface_match is not None

        def fields(body: str) -> dict[str, str]:
            return {
                match.group("name"): match.group("type").strip()
                for match in re.finditer(
                    r"^\s*(?P<name>[A-Za-z][A-Za-z0-9]*)\s*:\s*(?P<type>[^;]+);",
                    body,
                    flags=re.MULTILINE,
                )
            }

        def function_source(function_name: str, next_function_name: str) -> str:
            export_marker = f"export function {function_name}("
            function_marker = f"function {function_name}("
            if export_marker in contract_source:
                start = contract_source.index(export_marker)
            else:
                start = contract_source.index(function_marker)
            end = contract_source.index(f"\n}}\n\nfunction {next_function_name}", start) + 3
            return contract_source[start:end]

        def assert_snippets(source: str, snippets: Mapping[str, str]) -> None:
            for field_name, snippet in snippets.items():
                with self.subTest(field_name=field_name):
                    self.assertIn(snippet, source)

        self.assertEqual(
            fields(response_interface_match.group("body")),
            {
                "appHome": "string",
                "databaseError": "string | null",
                "runtimeLifecycleError": "string | null",
                "runtimeActivationError": "string | null",
                "runtimeFailedImportCount": "number",
                "runtimeFailedEntrypointCount": "number",
                "runtimeFailedProviderValidationCount": "number",
                "sourceErrorCount": "number",
                "sourceConflictCount": "number",
                "callerPluginId": "string",
                "capabilityName": "string",
                "decisionAvailable": "boolean",
                "allowed": "boolean | null",
                "reason": "string | null",
                "providerStatus": "string",
                "providerCount": "number",
                "providerId": "string | null",
                "providerPluginId": "string | null",
                "riskClass": "string | null",
                "callerActive": "boolean",
                "callerDeclaresCapability": "boolean",
            },
        )
        self.assertIn("export function parsePermissionDecisionResponse(", contract_source)
        response_parser_source = function_source(
            "parsePermissionDecisionResponse",
            "requireRecord",
        )
        assert_snippets(
            response_parser_source,
            {
                "appHome": "appHome: requireString(record.app_home,",
                "databaseError": "databaseError: requireNullableString(record.database_error,",
                "runtimeLifecycleError": (
                    "runtimeLifecycleError: requireNullableString(\n"
                    "      record.runtime_lifecycle_error,"
                ),
                "runtimeActivationError": (
                    "runtimeActivationError: requireNullableString(\n"
                    "      record.runtime_activation_error,"
                ),
                "runtimeFailedImportCount": (
                    "runtimeFailedImportCount: requireNumber(\n"
                    "      record.runtime_failed_import_count,"
                ),
                "runtimeFailedEntrypointCount": (
                    "runtimeFailedEntrypointCount: requireNumber(\n"
                    "      record.runtime_failed_entrypoint_count,"
                ),
                "runtimeFailedProviderValidationCount": (
                    "runtimeFailedProviderValidationCount: requireNumber(\n"
                    "      record.runtime_failed_provider_validation_count,"
                ),
                "sourceErrorCount": "sourceErrorCount: requireNumber(record.source_error_count,",
                "sourceConflictCount": (
                    "sourceConflictCount: requireNumber(record.source_conflict_count,"
                ),
                "callerPluginId": "callerPluginId: requireString(\n      record.caller_plugin_id,",
                "capabilityName": "capabilityName: requireString(\n      record.capability_name,",
                "decisionAvailable": (
                    "decisionAvailable: requireBoolean(record.decision_available,"
                ),
                "allowed": "allowed: requireNullableBoolean(record.allowed,",
                "reason": "reason: requireNullableString(record.reason,",
                "providerStatus": "providerStatus: requireString(record.provider_status,",
                "providerCount": "providerCount: requireNumber(record.provider_count,",
                "providerId": "providerId: requireNullableString(record.provider_id,",
                "providerPluginId": (
                    "providerPluginId: requireNullableString(record.provider_plugin_id,"
                ),
                "riskClass": "riskClass: requireNullableString(record.risk_class,",
                "callerActive": "callerActive: requireBoolean(record.caller_active,",
                "callerDeclaresCapability": (
                    "callerDeclaresCapability: requireBoolean(\n"
                    "      record.caller_declares_capability,"
                ),
            },
        )
        self.assertNotIn("value === null || value === undefined", contract_source)
        self.assertNotIn("value == null", contract_source)
        self.assertNotIn("value === undefined", contract_source)
        self.assertNotIn('typeof value === "undefined"', contract_source)
        self.assertNotIn("typeof value === 'undefined'", contract_source)
        self.assertRegex(
            contract_source,
            r"if\s*\(\s*value\s*===\s*null\s*\)\s*\{\s*return null;\s*\}",
        )
        forbidden_symbols = (
            "raw_payload",
            "payload_json",
            "headers",
            "Authorization",
            "Idempotency-Key",
            "request_envelope",
            "response_envelope",
            "handler",
            "module",
            "source_root",
            "plugin_source_root",
            "Traceback",
        )
        offenders = [symbol for symbol in forbidden_symbols if symbol in contract_source]

        self.assertEqual(offenders, [])

    def test_capability_invocation_http_route_remains_thin(self) -> None:
        route_path = PACKAGE_ROOT / "surfaces" / "http" / "routes" / "capability_invocations.py"
        forbidden_prefixes = (
            "branespace.app",
            "branespace.data_layer",
            "branespace.kernel.services.commands",
            "branespace.app.services.plugin_runtime",
        )
        offenders = []
        for reference in import_references(route_path):
            if imports_forbidden_prefix(reference.module_name, forbidden_prefixes):
                offenders.append(
                    f"{route_path.relative_to(PACKAGE_ROOT)} imports "
                    f"{reference.module_name} on line {reference.lineno}"
                )

        self.assertEqual(offenders, [])

    def test_http_routes_do_not_import_command_policy_internals(self) -> None:
        forbidden_prefixes = (
            "branespace.kernel.domain.commands",
            "branespace.kernel.services.commands",
            "branespace.app.services.plugins.commands",
            "branespace.app.services.permissions.commands",
        )
        offenders = []
        for path in (PACKAGE_ROOT / "surfaces" / "http" / "routes").rglob("*.py"):
            for imported_name in imported_module_names(path):
                if imports_forbidden_prefix(imported_name, forbidden_prefixes):
                    offenders.append(f"{path.relative_to(PACKAGE_ROOT)} imports {imported_name}")

        self.assertEqual(offenders, [])

    def test_http_surface_root_contains_only_package_marker_files(self) -> None:
        http_surface_path = PACKAGE_ROOT / "surfaces" / "http"
        root_files = sorted(
            path.name
            for path in http_surface_path.iterdir()
            if path.is_file() and "__pycache__" not in path.parts
        )

        self.assertEqual(root_files, ["__init__.py"])

    def test_uvicorn_imports_are_confined_to_app_server(self) -> None:
        offenders = []
        for path in python_source_files():
            relative_path = path.relative_to(PACKAGE_ROOT)
            if relative_path.parts[:2] == ("app", "server"):
                continue
            for imported_name in imported_module_names(path):
                if imported_name == "uvicorn" or imported_name.startswith("uvicorn."):
                    offenders.append(f"{relative_path} imports {imported_name}")

        self.assertEqual(offenders, [])

    def test_http_framework_imports_are_confined_to_surfaces_or_app_server(self) -> None:
        offenders = []
        for path in python_source_files():
            relative_path = path.relative_to(PACKAGE_ROOT)
            if relative_path.parts[:2] in {("app", "server"), ("surfaces", "http")}:
                continue
            for imported_name in imported_module_names(path):
                if imported_name in {"fastapi", "starlette", "uvicorn"} or imported_name.startswith(
                    ("fastapi.", "starlette.", "uvicorn.")
                ):
                    offenders.append(f"{relative_path} imports {imported_name}")

        self.assertEqual(offenders, [])


class ModelInferenceArchitectureTests(unittest.TestCase):
    def test_model_inference_first_slice_uses_no_provider_sdk_or_network_clients(
        self,
    ) -> None:
        forbidden_import_prefixes = (
            "openai",
            "anthropic",
            "google.genai",
            "google.generativeai",
            "google.cloud.aiplatform",
            "requests",
            "httpx",
            "aiohttp",
            "vertexai",
        )
        forbidden_dependency_names = frozenset(
            {
                "openai",
                "anthropic",
                "google-genai",
                "google-generativeai",
                "google-cloud-aiplatform",
                "requests",
                "httpx",
                "aiohttp",
            }
        )
        offenders = []

        for path in python_source_files():
            relative_path = path.relative_to(PACKAGE_ROOT)
            for imported_name in imported_module_names(path):
                if imports_forbidden_prefix(imported_name, forbidden_import_prefixes):
                    offenders.append(f"{relative_path} imports {imported_name}")

        pyproject = tomllib.loads((PROJECT_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
        dependencies = list(pyproject["project"].get("dependencies", ()))
        for group_dependencies in pyproject["project"].get("optional-dependencies", {}).values():
            dependencies.extend(group_dependencies)

        for dependency in dependencies:
            dependency_name = normalized_dependency_name(dependency)
            if dependency_name in forbidden_dependency_names:
                offenders.append(f"pyproject.toml declares dependency {dependency_name}")

        self.assertEqual(offenders, [])


class OfficialModelProviderRuntimeArchitectureTests(unittest.TestCase):
    def test_openai_runtime_does_not_import_provider_sdks_or_third_party_http_clients(
        self,
    ) -> None:
        runtime_path = PROJECT_ROOT / "plugins" / "provider.openai" / "openai_provider.py"
        forbidden_prefixes = (
            "openai",
            "anthropic",
            "google.genai",
            "google.generativeai",
            "google.cloud.aiplatform",
            "requests",
            "httpx",
            "aiohttp",
            "vertexai",
        )
        offenders = [
            imported_name
            for imported_name in imported_module_names(runtime_path)
            if imports_forbidden_prefix(imported_name, forbidden_prefixes)
        ]

        self.assertEqual(offenders, [])

    def test_openai_protocol_code_stays_in_openai_plugin_runtime(self) -> None:
        allowed = Path("plugins/provider.openai/openai_provider.py")
        endpoint_literal = "api." + "openai.com/v1/responses"
        constant_literal = "OPENAI_" + "RESPONSES_URL"
        skipped_path_parts = frozenset(
            {
                "__pycache__",
                ".venv",
                "build",
                "dist",
                "generated",
                "node_modules",
                "tests",
                "venv",
            }
        )
        offenders = []
        for root in (PACKAGE_ROOT, PROJECT_ROOT / "plugins"):
            if not root.exists():
                continue
            for path in sorted(root.rglob("*.py")):
                relative = path.relative_to(PROJECT_ROOT)
                if relative == allowed:
                    continue
                if any(
                    part in skipped_path_parts or part.startswith(".") for part in relative.parts
                ):
                    continue
                text = path.read_text(encoding="utf-8", errors="ignore")
                if endpoint_literal in text or constant_literal in text:
                    offenders.append(str(relative))

        self.assertEqual(offenders, [])

    def test_openai_runtime_does_not_use_custom_base_url_setting(self) -> None:
        runtime_path = PROJECT_ROOT / "plugins" / "provider.openai" / "openai_provider.py"
        text = runtime_path.read_text(encoding="utf-8")

        self.assertNotIn("base_url", text)

    def test_openai_runtime_does_not_add_http_or_web_shell_model_surface(self) -> None:
        route_terms = (
            "model-infer",
            "model_infer",
            "model/infer",
            "model-inference",
            "model_inference",
            "model/inference",
        )
        web_shell_terms = (
            *route_terms,
            "invokeModelInference",
            "invokeModelInfer",
            "ModelInference",
            "ModelInfer",
            "modelInference",
            "modelInfer",
        )
        offenders = []
        http_root = PACKAGE_ROOT / "surfaces" / "http"
        if http_root.exists():
            for path in sorted(http_root.rglob("*.py")):
                if "__pycache__" in path.parts:
                    continue
                for route_path, method in sorted(registered_http_route_path_methods(path)):
                    normalized_route_path = route_path.casefold()
                    has_forbidden_route_term = any(
                        term in normalized_route_path for term in route_terms
                    )
                    has_openai_model_infer_route = (
                        "openai" in normalized_route_path
                        and "model" in normalized_route_path
                        and "infer" in normalized_route_path
                    )
                    if has_forbidden_route_term or has_openai_model_infer_route:
                        offenders.append(
                            f"{path.relative_to(PROJECT_ROOT)} registers {method} {route_path}"
                        )

        for relative_path, source in shell_web_source_map(include_tests=False).items():
            if "generated" in Path(relative_path).parts:
                continue
            normalized_source = source.casefold()
            if any(term.casefold() in normalized_source for term in web_shell_terms):
                offenders.append(str(Path("shell") / "web" / "src" / relative_path))

        self.assertEqual(offenders, [])


class OllamaProviderArchitectureTests(unittest.TestCase):
    def test_ollama_provider_runtime_stays_provider_local_and_local_only(self) -> None:
        plugin_dir = PROJECT_ROOT / "plugins" / "provider.ollama"
        manifest_path = plugin_dir / "plugin.json"
        runtime_path = plugin_dir / "ollama_provider.py"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        runtime_source = runtime_path.read_text(encoding="utf-8")
        all_plugin_files = sorted(path for path in plugin_dir.rglob("*") if path.is_file())
        source_plugin_files = sorted(
            str(path.relative_to(plugin_dir))
            for path in all_plugin_files
            if "__pycache__" not in path.parts
        )
        cache_plugin_files = tuple(
            path.relative_to(plugin_dir) for path in all_plugin_files if "__pycache__" in path.parts
        )
        invalid_cache_files = [
            str(path)
            for path in cache_plugin_files
            if path.parts[0] != "__pycache__" or path.suffix != ".pyc"
        ]

        self.assertEqual(source_plugin_files, ["ollama_provider.py", "plugin.json"])
        self.assertEqual(invalid_cache_files, [])
        self.assertEqual(manifest["id"], "ai.branespace.provider.ollama")
        self.assertEqual(manifest["entrypoints"], {"python": "ollama_provider:register"})
        self.assertEqual(
            manifest["capabilities"],
            {
                "provides": [
                    {
                        "name": "model.infer",
                        "risk_class": "high",
                        "contract_references": [
                            {
                                "steward_plugin_id": "ai.branespace.core.models",
                                "contract_id": "model.infer.v1",
                                "contract_digest": (
                                    "sha256:1ca2594b0557448aaaf948b2eda8f6a0c1e38de6"
                                    "715c4a36d4fbb58cf9118391"
                                ),
                            }
                        ],
                    },
                    {
                        "name": "model.embed",
                        "risk_class": "high",
                        "contract_references": [
                            {
                                "steward_plugin_id": "ai.branespace.core.models",
                                "contract_id": "model.embed.v1",
                                "contract_digest": (
                                    "sha256:1d47e3947e2c1b0e077af3d49fd68eb038c8cfc"
                                    "cf9ec02b948c89a9776a1cc33"
                                ),
                            }
                        ],
                    },
                ],
                "requires": [],
            },
        )
        self.assertEqual(manifest["settings_schema"], {})
        self.assertEqual(len(manifest["connection_types"]), 1)

        connection_type = manifest["connection_types"][0]
        self.assertEqual(
            connection_type["id"],
            "ai.branespace.provider.ollama.connection.runtime",
        )
        self.assertEqual(connection_type["secret_requirements"], {})
        self.assertEqual(connection_type["advertised_roles"], ["model.infer"])
        self.assertEqual(
            connection_type["settings_schema"],
            {
                "type": "object",
                "additionalProperties": False,
                "properties": {
                    "base_url": {"type": "string"},
                    "temperature": {"type": "number"},
                    "top_p": {"type": "number"},
                },
                "required": [],
            },
        )

        forbidden_terms = (
            "import requests",
            "import httpx",
            "import ollama",
            "from requests",
            "from httpx",
            "from ollama",
            "ollama.Client",
            "ollama.AsyncClient",
            "subprocess",
            "OLLAMA_HOST",
            "OLLAMA_API_KEY",
            "os.environ",
            "os.getenv",
            "getenv(",
            "https://ollama.com",
            "0.0.0.0",
            "192.168.",
            "http://10.",
        )
        for term in forbidden_terms:
            with self.subTest(term=term):
                self.assertNotIn(term, runtime_source)

        self.assertIn("http://localhost:11434/api", runtime_source)
        self.assertIn("local_process", runtime_source)
        self.assertIn("local_runtime", runtime_source)

    def test_ollama_runtime_identity_stays_out_of_kernel_data_http_and_shell(self) -> None:
        forbidden_terms = (
            "ai.branespace.provider.ollama.local",
            "ai.branespace.provider.ollama.embedding",
            "ai.branespace.provider.ollama.connection.runtime",
        )
        scanned_roots = (
            PACKAGE_ROOT / "kernel",
            PACKAGE_ROOT / "data_layer",
            PACKAGE_ROOT / "surfaces" / "http",
        )
        scanned_suffixes = {".py", ".json", ".md", ".ts", ".tsx", ".js"}
        offenders = []

        for root in scanned_roots:
            if not root.exists():
                continue
            for path in sorted(root.rglob("*")):
                if not path.is_file() or "__pycache__" in path.parts:
                    continue
                if path.suffix not in scanned_suffixes:
                    continue
                source = path.read_text(encoding="utf-8", errors="ignore")
                for term in forbidden_terms:
                    if term in source:
                        offenders.append(f"{path.relative_to(PROJECT_ROOT)} contains {term}")

        for relative_path, source in shell_web_source_map(include_tests=False).items():
            if "generated" in Path(relative_path).parts:
                continue
            for term in forbidden_terms:
                if term in source:
                    offenders.append(
                        f"{Path('shell') / 'web' / 'src' / relative_path} contains {term}"
                    )

        self.assertEqual(offenders, [])

    def test_ollama_smoke_path_uses_real_local_model_caller_and_connection_onboarding(
        self,
    ) -> None:
        source = (PROJECT_ROOT / "tests" / "test_ollama_provider_runtime.py").read_text(
            encoding="utf-8"
        )

        required_terms = (
            "LOCAL_MODEL_CALLER_PLUGIN_ID",
            "onboard_connection",
            "grant_model_inference_authority",
            "invoke_local_model_inference",
        )
        for term in required_terms:
            with self.subTest(term=term):
                self.assertIn(term, source)

        forbidden_terms = (
            "write_ollama_caller_fixture",
            "OLLAMA_CALLER_PLUGIN_ID",
            "invoke_model_inference_with_trace",
        )
        for term in forbidden_terms:
            with self.subTest(term=term):
                self.assertNotIn(term, source)


class TrustedLocalModelInvocationArchitectureTests(unittest.TestCase):
    def test_model_inference_cli_does_not_accept_raw_payload_or_defaults(self) -> None:
        cli_path = PACKAGE_ROOT / "app" / "cli" / "main.py"
        source = cli_path.read_text(encoding="utf-8")
        command_start = source.index(
            'model_inference_parser = subcommands.add_parser(\n        "model-inference",'
        )
        command_end = source.index(
            "capability_invocations_parser = subcommands.add_parser(",
            command_start,
        )
        command_block = source[command_start:command_end]
        forbidden_terms = (
            "--payload-json",
            "--provider-default",
            "--model-default",
            "--model-alias",
            "--connection-id",
        )

        offenders = [term for term in forbidden_terms if term in command_block]

        self.assertEqual(offenders, [])
        self.assertIn("--caller-plugin-id", command_block)
        self.assertIn("--provider-id", command_block)
        self.assertIn("--model-id", command_block)

    def test_trusted_local_model_invocation_adds_no_assistant_or_synthetic_caller(
        self,
    ) -> None:
        forbidden_terms = (
            "ai.branespace.core.local_assistant",
            "ai.branespace.core.assistant",
            "ai.branespace.host.local_cli",
            "synthetic_model_caller",
        )
        checked_roots = (
            PACKAGE_ROOT,
            PROJECT_ROOT / "plugins",
        )
        offenders = []

        for root in checked_roots:
            if not root.exists():
                continue
            for path in sorted(root.rglob("*")):
                if not path.is_file() or "__pycache__" in path.parts:
                    continue
                if path.suffix not in {".py", ".json", ".js", ".ts", ".tsx", ".md"}:
                    continue
                if "generated" in path.parts:
                    continue
                text = path.read_text(encoding="utf-8", errors="ignore")
                for term in forbidden_terms:
                    if term in text:
                        offenders.append(f"{path.relative_to(PROJECT_ROOT)} contains {term}")

        for relative_path, source in shell_web_source_map(include_tests=False).items():
            if "generated" in Path(relative_path).parts:
                continue
            for term in forbidden_terms:
                if term in source:
                    offenders.append(
                        f"{Path('shell') / 'web' / 'src' / relative_path} contains {term}"
                    )

        self.assertEqual(offenders, [])

    def test_trusted_local_model_invocation_adds_no_model_specific_http_or_web_shell_route(
        self,
    ) -> None:
        route_terms = (
            "model-inference",
            "model_inference",
            "model/inference",
            "model-infer",
            "model_infer",
            "model/infer",
        )
        web_shell_terms = (
            *route_terms,
            "invokeModelInference",
            "ModelInference",
            "modelInference",
        )
        offenders = []

        http_root = PACKAGE_ROOT / "surfaces" / "http"
        if http_root.exists():
            for path in sorted(http_root.rglob("*.py")):
                if "__pycache__" in path.parts:
                    continue
                for route_path, method in sorted(registered_http_route_path_methods(path)):
                    normalized_route_path = route_path.casefold()
                    if any(term in normalized_route_path for term in route_terms):
                        offenders.append(
                            f"{path.relative_to(PROJECT_ROOT)} registers {method} {route_path}"
                        )

        for relative_path, source in shell_web_source_map(include_tests=False).items():
            if "generated" in Path(relative_path).parts:
                continue
            normalized_source = source.casefold()
            if any(term.casefold() in normalized_source for term in web_shell_terms):
                offenders.append(str(Path("shell") / "web" / "src" / relative_path))

        self.assertEqual(offenders, [])

    def test_trusted_local_model_invocation_adds_no_model_catalog_defaults_or_content_store(
        self,
    ) -> None:
        forbidden_terms = (
            "model_catalog",
            "model catalog",
            "default_model_id",
            "default provider",
            "default_provider_id",
            "provider_default",
            "prompt_store",
            "output_store",
            "conversation_id",
            "message_id",
        )
        checked_roots = (
            (PACKAGE_ROOT, {".py"}),
            (PROJECT_ROOT / "plugins", {".py", ".json"}),
        )
        offenders = []

        for root, suffixes in checked_roots:
            if not root.exists():
                continue
            for path in sorted(root.rglob("*")):
                if not path.is_file() or path.suffix not in suffixes:
                    continue
                if "__pycache__" in path.parts:
                    continue
                if "generated" in path.parts:
                    continue
                relative = path.relative_to(PROJECT_ROOT)
                source = path.read_text(encoding="utf-8", errors="ignore")
                if relative == Path("branespace") / "app" / "cli" / "main.py":
                    source = source_without_trusted_local_conversation_cli_blocks(source)
                text = source.casefold()
                for term in forbidden_terms:
                    if term in {"conversation_id", "message_id"} and (
                        relative.parts[:4]
                        == (
                            "branespace",
                            "app",
                            "services",
                            "conversations",
                        )
                    ):
                        continue
                    if term in text:
                        offenders.append(f"{relative} contains {term}")

        self.assertEqual(offenders, [])


class LocalModelCallerArchitectureTests(unittest.TestCase):
    def test_local_model_caller_manifest_remains_source_only(self) -> None:
        plugin_dir = PROJECT_ROOT / "plugins" / "core.local_model_caller"
        manifest_path = plugin_dir / "plugin.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))

        self.assertEqual(sorted(path.name for path in plugin_dir.iterdir()), ["plugin.json"])
        self.assertEqual(manifest["id"], "ai.branespace.core.local_model_caller")
        self.assertEqual(manifest["entrypoints"], {})
        self.assertEqual(manifest["capabilities"]["provides"], [])
        self.assertEqual(manifest["capabilities"]["requires"], ["model.infer"])
        self.assertNotIn("connection_types", manifest)
        self.assertEqual(manifest["settings_schema"], {})
        self.assertEqual(manifest["migrations"], [])
        self.assertEqual(manifest["brane_types"], [])
        self.assertEqual(manifest["relation_types"], [])
        self.assertEqual(manifest["event_types"], [])
        self.assertEqual(manifest["projections"], [])
        self.assertEqual(manifest["streams"], [])

    def test_local_model_caller_identity_stays_out_of_kernel_data_http_shell_and_providers(
        self,
    ) -> None:
        forbidden_roots = (
            PACKAGE_ROOT / "kernel",
            PACKAGE_ROOT / "data_layer",
            PACKAGE_ROOT / "surfaces" / "http",
            PROJECT_ROOT / "shell" / "web",
            *sorted((PROJECT_ROOT / "plugins").glob("provider.*")),
        )
        forbidden_terms = (
            "ai.branespace.core.local_model_caller",
            "core.local_model_caller",
            "LOCAL_MODEL_CALLER_PLUGIN_ID",
        )
        offenders = []

        for root in forbidden_roots:
            if not root.exists():
                continue
            for path in sorted(root.rglob("*")):
                if not path.is_file() or "__pycache__" in path.parts:
                    continue
                if path.suffix not in {".py", ".json", ".ts", ".tsx", ".js", ".jsx", ".css"}:
                    continue
                source = path.read_text(encoding="utf-8", errors="ignore")
                for term in forbidden_terms:
                    if term in source:
                        offenders.append(f"{path.relative_to(PROJECT_ROOT)} contains {term}")

        self.assertEqual(offenders, [])

    def test_runtime_loading_keeps_source_only_callers_separate_from_runtime_outputs(
        self,
    ) -> None:
        source = (PACKAGE_ROOT / "app" / "services" / "plugin_runtime" / "commands.py").read_text(
            encoding="utf-8"
        )

        self.assertIn("active_plugin_descriptor_from_activated_manifest", source)
        self.assertIn("activated.manifest.capabilities.requires", source)
        self.assertIn("PluginRuntimeLoadState.SKIPPED_NO_RUNTIME_ENTRYPOINT", source)
        self.assertNotIn("core.local_model_caller", source)
        self.assertNotIn("ai.branespace.core.local_model_caller", source)

    def test_model_commands_still_require_explicit_caller_id(self) -> None:
        source = (PACKAGE_ROOT / "app" / "cli" / "main.py").read_text(encoding="utf-8")
        model_start = source.index(
            'model_inference_parser = subcommands.add_parser(\n        "model-inference",'
        )
        model_end = source.index(
            "capability_invocations_parser = subcommands.add_parser(",
            model_start,
        )
        model_block = source[model_start:model_end]
        forbidden_terms = (
            "default_caller",
            "local_model_caller_default",
            "ai.branespace.core.local_model_caller",
            "core.local_model_caller",
        )

        self.assertEqual([term for term in forbidden_terms if term in model_block], [])
        parser_names = (
            "model_inference_invoke_parser",
            "model_inference_authority_grant_parser",
            "model_inference_authority_revoke_parser",
        )
        missing_required_caller_id = [
            parser_name
            for parser_name in parser_names
            if "--caller-plugin-id"
            not in required_parser_options(model_block, parser_name=parser_name)
        ]

        self.assertEqual(missing_required_caller_id, [])

    def test_openai_smoke_path_uses_real_local_model_caller_not_fixture_runtime(
        self,
    ) -> None:
        source = (PROJECT_ROOT / "tests" / "test_openai_provider_runtime.py").read_text(
            encoding="utf-8"
        )
        smoke_start = source.index(
            "def test_local_model_caller_openai_smoke_path_uses_connections_authority_and_events"
        )
        smoke_end = source.index(
            "def test_openai_runtime_records_started_before_http_and_completed_after_success",
            smoke_start,
        )
        smoke_block = source[smoke_start:smoke_end]

        required_terms = (
            "LOCAL_MODEL_CALLER_PLUGIN_ID",
            "activate_local_model_caller(app_home)",
            "onboard_connection(",
            "grant_model_inference_authority(",
            "invoke_local_model_inference(",
        )
        forbidden_terms = (
            "OPENAI_CALLER_PLUGIN_ID",
            "write_openai_caller_fixture",
            "activate_openai_caller_fixture",
            "invoke_model_inference_with_trace(",
        )

        self.assertEqual([term for term in required_terms if term not in smoke_block], [])
        self.assertEqual([term for term in forbidden_terms if term in smoke_block], [])


class TrustedLocalModelAuthorityArchitectureTests(unittest.TestCase):
    def test_model_authority_command_does_not_accept_raw_scope_or_derived_fields(
        self,
    ) -> None:
        cli_path = PACKAGE_ROOT / "app" / "cli" / "main.py"
        source = cli_path.read_text(encoding="utf-8")
        authority_start = source.index(
            "model_inference_authority_parser = model_inference_subcommands.add_parser("
        )
        authority_end = source.index(
            "capability_invocations_parser = subcommands.add_parser(",
            authority_start,
        )
        authority_block = source[authority_start:authority_end]
        grant_start = source.index(
            "model_inference_authority_grant_parser =",
            authority_start,
        )
        revoke_start = source.index(
            "model_inference_authority_revoke_parser =",
            grant_start,
        )
        grant_block = source[grant_start:revoke_start]
        revoke_block = source[revoke_start:authority_end]
        forbidden_authority_terms = (
            "grant-scoped",
            "authority-scope-json",
            "authority_scope_json",
            "authority-scope-digest",
            "authority_scope_digest_argument",
            "--authority-json",
            "--scope-json",
            "--scope-digest",
            "--provider-plugin-id",
            "--provider-class",
            "--data-egress-class",
            "--connection-type-id",
            "--risk-class",
            "--connection-id",
            "--secret-ref",
            "--prompt-text",
            "--prompt-json",
            "--payload",
            "--payload-json",
            "--input",
            "--input-json",
            "--input-text",
            "--input-file",
            "--model-input",
            "--model-input-json",
        )
        required_options = frozenset(("--caller-plugin-id", "--provider-id", "--model-id"))

        authority_offenders = [
            term for term in forbidden_authority_terms if term in authority_block
        ]
        grant_required_options = required_parser_options(
            grant_block,
            parser_name="model_inference_authority_grant_parser",
        )
        revoke_required_options = required_parser_options(
            revoke_block,
            parser_name="model_inference_authority_revoke_parser",
        )

        self.assertEqual(authority_offenders, [])
        self.assertEqual(required_options - grant_required_options, frozenset())
        self.assertEqual(required_options - revoke_required_options, frozenset())

    def test_model_authority_service_does_not_execute_providers_or_resolve_secrets(
        self,
    ) -> None:
        service_path = (
            PACKAGE_ROOT / "app" / "services" / "model_inference" / "authority_commands.py"
        )
        source = service_path.read_text(encoding="utf-8")
        forbidden_terms = (
            "invoke_model_inference",
            "invoke_local_model_inference",
            "invoke_capability_provider",
            "invoke_prepared_model_inference_provider",
            "_invoke_untyped_prepared_capability_provider",
            "_prepare_untyped_capability_provider_invocation",
            "ProviderInvocationContext",
            "ProviderRuntimeConnectionContext",
            "runtime_connection_context",
            "resolve_global_default_connection",
            "require_default_connection",
            "require_secret",
            ".reveal(",
            "SecretValue",
            "SecretVault",
            "vault",
            "handler(",
        )

        offenders = [term for term in forbidden_terms if term in source]

        self.assertEqual(offenders, [])

    def test_model_authority_adds_no_http_or_web_shell_mutation_surface(
        self,
    ) -> None:
        route_terms = (
            "model-inference-authority",
            "model_authority",
            "model-authority",
            "authority/grant",
            "authority/revoke",
            "grant-model-authority",
            "revoke-model-authority",
        )
        offenders = []

        for path in sorted((PACKAGE_ROOT / "surfaces" / "http").rglob("*.py")):
            if "__pycache__" in path.parts:
                continue
            for route_path, method in sorted(registered_http_mutating_route_path_methods(path)):
                normalized_route_path = route_path.casefold()
                if any(term in normalized_route_path for term in route_terms):
                    offenders.append(
                        f"{path.relative_to(PROJECT_ROOT)} registers {method} {route_path}"
                    )

        for relative_path, source in shell_web_source_map(include_tests=False).items():
            if "generated" in Path(relative_path).parts:
                continue
            normalized_source = source.casefold()
            if any(term in normalized_source for term in route_terms):
                offenders.append(str(Path("shell") / "web" / "src" / relative_path))

        self.assertEqual(offenders, [])

    def test_model_authority_adds_no_assistant_defaults_catalogs_or_prompt_output_store(
        self,
    ) -> None:
        forbidden_terms = (
            "assistant_caller",
            "assistant caller",
            "default_caller",
            "default_provider_id",
            "provider_default",
            "default_model_id",
            "model_catalog",
            "model catalog",
            "prompt_store",
            "output_store",
            "conversation_id",
            "message_id",
        )
        checked_roots = (
            (PACKAGE_ROOT, {".py"}),
            (PROJECT_ROOT / "plugins", {".py", ".json"}),
        )
        offenders = []

        for root, suffixes in checked_roots:
            if not root.exists():
                continue
            for path in sorted(root.rglob("*")):
                if not path.is_file() or path.suffix not in suffixes:
                    continue
                if "__pycache__" in path.parts:
                    continue
                if "generated" in path.parts:
                    continue
                relative = path.relative_to(PROJECT_ROOT)
                source = path.read_text(encoding="utf-8", errors="ignore")
                if relative == Path("branespace") / "app" / "cli" / "main.py":
                    source = source_without_trusted_local_conversation_cli_blocks(source)
                text = source.casefold()
                for term in forbidden_terms:
                    if term in {"conversation_id", "message_id"} and (
                        relative.parts[:4]
                        == (
                            "branespace",
                            "app",
                            "services",
                            "conversations",
                        )
                    ):
                        continue
                    if term in text:
                        offenders.append(f"{relative} contains {term}")

        self.assertEqual(offenders, [])


class ModelInferenceDownstreamBindingArchitectureTests(unittest.TestCase):
    def _provider_context_symbol_references(
        self,
        *,
        service_path: Path,
        source: str,
        forbidden_symbols: Iterable[str],
    ) -> tuple[str, ...]:
        allowed_model_inference_identifiers = frozenset(
            {
                "_bound_model_inference_invoker",
                "bound_model_inference_invoker",
                "invoke_bound_model_inference",
            }
        )
        identifier_pattern = re.compile(r"\b[A-Za-z_][A-Za-z0-9_]*\b")
        offenders = []

        for lineno, line in enumerate(source.splitlines(), start=1):
            for forbidden_symbol in sorted(forbidden_symbols):
                if forbidden_symbol not in line:
                    continue
                if forbidden_symbol == "model_inference":
                    model_inference_identifiers = tuple(
                        match.group(0)
                        for match in identifier_pattern.finditer(line)
                        if "model_inference" in match.group(0)
                    )
                    if model_inference_identifiers and all(
                        identifier in allowed_model_inference_identifiers
                        for identifier in model_inference_identifiers
                    ):
                        continue
                offenders.append(
                    f"{display_path(service_path)} references {forbidden_symbol} on line {lineno}"
                )

        return tuple(offenders)

    def _delegated_model_invocation_ast_references(self, path: Path) -> tuple[str, ...]:
        tree = ast.parse(path.read_text(encoding="utf-8"))
        display = relative_display_path(path, PROJECT_ROOT)
        forbidden_model_invocation_callees = {
            "invoke_model_inference",
            "invoke_model_inference_with_trace",
        }
        forbidden_local_call_names = {
            callee: callee for callee in forbidden_model_invocation_callees
        }
        forbidden_attribute_call_names: dict[str, str] = {}
        offenders = []

        for node in ast.walk(tree):
            if not isinstance(node, ast.ImportFrom):
                continue
            for alias in node.names:
                if alias.name in forbidden_model_invocation_callees:
                    forbidden_local_call_names[alias.asname or alias.name] = alias.name

        assignment_nodes = tuple(
            node for node in ast.walk(tree) if isinstance(node, ast.Assign | ast.AnnAssign)
        )
        changed = True
        while changed:
            changed = False
            for node in assignment_nodes:
                targets = node.targets if isinstance(node, ast.Assign) else (node.target,)
                if isinstance(node.value, ast.Name):
                    assigned_origin = forbidden_local_call_names.get(node.value.id)
                elif isinstance(node.value, ast.Attribute):
                    assigned_origin = forbidden_local_call_names.get(
                        node.value.attr
                    ) or forbidden_attribute_call_names.get(node.value.attr)
                else:
                    continue
                if assigned_origin is None:
                    continue
                for target in targets:
                    if isinstance(target, ast.Name) and target.id not in forbidden_local_call_names:
                        forbidden_local_call_names[target.id] = assigned_origin
                        changed = True
                    if (
                        isinstance(target, ast.Attribute)
                        and target.attr not in forbidden_attribute_call_names
                    ):
                        forbidden_attribute_call_names[target.attr] = assigned_origin
                        changed = True

        for node in ast.walk(tree):
            if (
                isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef)
                and node.name == "bound_model_inference_invoker_from_prepared"
            ):
                offenders.append(
                    f"{display} defines bound_model_inference_invoker_from_prepared "
                    f"on line {node.lineno}"
                )
                continue
            if not isinstance(node, ast.Call):
                continue

            callee_name = _call_callee_name(node)
            forbidden_origin = (
                forbidden_attribute_call_names.get(node.func.attr)
                if isinstance(node.func, ast.Attribute)
                else None
            ) or forbidden_local_call_names.get(callee_name)
            if forbidden_origin is not None:
                offenders.append(
                    f"{display} calls forbidden delegated model invocation "
                    f"{forbidden_origin} via {callee_name} on line {node.lineno}"
                )

            if forbidden_origin is None:
                continue

            for keyword in node.keywords:
                if (
                    keyword.arg == "caller_plugin_id"
                    and isinstance(keyword.value, ast.Attribute)
                    and keyword.value.attr == "provider_plugin_id"
                ):
                    offenders.append(
                        f"{display} passes caller_plugin_id from provider_plugin_id "
                        f"on line {keyword.value.lineno}"
                    )
                if (
                    keyword.arg == "downstream_provider_id"
                    and isinstance(keyword.value, ast.Constant)
                    and keyword.value.value is None
                ):
                    offenders.append(
                        f"{display} passes downstream_provider_id=None "
                        f"on line {keyword.value.lineno}"
                    )

        return tuple(offenders)

    def test_adr_112_provider_binding_context_runtime_wiring_stays_bounded(
        self,
    ) -> None:
        allowed_paths = {
            Path("app") / "services" / "model_inference" / "__init__.py",
            Path("app") / "services" / "model_inference" / "binding_inspection.py",
            Path("app") / "services" / "model_inference" / "bindings.py",
            Path("app") / "services" / "model_inference" / "bound_invocations.py",
            Path("app") / "services" / "model_inference" / "commands.py",
            Path("app") / "services" / "capability_invocations" / "queries.py",
            Path("app") / "services" / "memory_operations" / "bindings.py",
            Path("app") / "services" / "memory_operations" / "plans.py",
            # Configured Memory retention uses the same narrow provider binding context.
            Path("app") / "services" / "memory_operations" / "retention_dependencies.py",
        }
        forbidden_symbols = (
            "ModelInferenceProviderBindingContext",
            "ModelInferenceProviderBindingContextBinding",
            "model_inference_provider_binding_context_from_plan",
        )
        offenders = []

        for path in python_source_files():
            relative_path = path.relative_to(PACKAGE_ROOT)
            if relative_path in allowed_paths:
                continue
            offenders.extend(text_symbol_references(path, forbidden_symbols))

        self.assertEqual(offenders, [])

    def test_adr_112_provider_invocation_context_exposes_only_binding_data(
        self,
    ) -> None:
        service_path = (
            PACKAGE_ROOT / "app" / "services" / "runtime_connection_context" / "queries.py"
        )
        source = service_path.read_text(encoding="utf-8")
        forbidden_import_prefixes = (
            "branespace.app.services.capability_invocations",
            "branespace.app.services.model_inference",
            "branespace.app.services.plugin_runtime",
            "branespace.data_layer",
            "branespace.kernel.services.capabilities",
            "branespace.kernel.services.events",
        )
        forbidden_subsystem_symbols = (
            "ModelInference",
            "model_inference",
            "CapabilityProviderTracedInvocationResult",
            "invoke_capability_provider",
            "invoke_prepared_model_inference_provider",
            "load_plugin_runtime_providers",
            "ActiveCapabilityRegistry",
            "ProviderHandlerReference",
            "SQLiteEventStore",
            "active_capabilities",
            "provider_handlers",
            "append_event",
            "trace_capability",
            "database_path",
            "connect_database",
        )
        forbidden_exact_symbols = (
            "invoke_capability_provider",
            "invoke_model_inference",
            "invoke_prepared_model_inference_provider",
        )
        import_offenders = []

        for reference in import_references_with_package_context(service_path, PACKAGE_ROOT):
            if imports_forbidden_prefix(reference.module_name, forbidden_import_prefixes):
                import_offenders.append(
                    f"{service_path.relative_to(PACKAGE_ROOT)} imports "
                    f"{reference.module_name} on line {reference.lineno}"
                )

        self.assertIn("operation_binding_context", source)
        self.assertIn("invoke_bound_model_inference", source)
        self.assertIn("_bound_model_inference_invoker", source)
        self.assertEqual(import_offenders, [])
        self.assertEqual(
            self._provider_context_symbol_references(
                service_path=service_path,
                source=source,
                forbidden_symbols=forbidden_subsystem_symbols,
            ),
            (),
        )
        self.assertEqual(exact_symbol_references(service_path, forbidden_exact_symbols), ())

    def test_adr_115_bound_model_context_api_stays_model_agnostic(self) -> None:
        service_path = (
            PACKAGE_ROOT / "app" / "services" / "runtime_connection_context" / "queries.py"
        )
        source = service_path.read_text(encoding="utf-8")
        forbidden_symbols = (
            "ModelInference",
            "model_inference",
            "invoke_capability_provider",
            "invoke_model_inference",
            "invoke_prepared_model_inference_provider",
            "CapabilityProviderTracedInvocationResult",
            "load_plugin_runtime_providers",
            "ActiveCapabilityRegistry",
            "provider_handlers",
            "ProviderHandlerReference",
            "SQLiteEventStore",
            "append_event",
            "trace_capability",
            "database_path",
            "connect_database",
        )

        self.assertIn("invoke_bound_model_inference", source)
        self.assertIn("bound model inference unavailable", source)
        self.assertNotIn("invoke_capability(", source)
        self.assertEqual(
            self._provider_context_symbol_references(
                service_path=service_path,
                source=source,
                forbidden_symbols=forbidden_symbols,
            ),
            (),
        )

    def test_adr_115_provider_invocation_context_api_surface_stays_narrow(
        self,
    ) -> None:
        service_path = (
            PACKAGE_ROOT / "app" / "services" / "runtime_connection_context" / "queries.py"
        )
        source = service_path.read_text(encoding="utf-8")
        tree = ast.parse(source)
        context_class = next(
            (
                node
                for node in tree.body
                if isinstance(node, ast.ClassDef) and node.name == "ProviderInvocationContext"
            ),
            None,
        )
        if context_class is None:
            self.fail("ProviderInvocationContext is not defined")
        self.assertEqual(context_class.bases, [])
        self.assertEqual(context_class.keywords, [])

        expected_slots = (
            "_bound_model_inference_invoker",
            "_operation_binding_context",
            "_require_default_connection_by_type",
        )
        slots = None
        public_methods = []
        direct_methods = {}

        for statement in context_class.body:
            if isinstance(statement, ast.Assign) and any(
                isinstance(target, ast.Name) and target.id == "__slots__"
                for target in statement.targets
            ):
                slots = _literal_string_sequence(statement.value)
                continue
            if isinstance(statement, ast.FunctionDef | ast.AsyncFunctionDef):
                direct_methods[statement.name] = statement
                if statement.name == "__init__" or not statement.name.startswith("_"):
                    public_methods.append(statement.name)

        self.assertEqual(slots, expected_slots)
        self.assertEqual(
            tuple(public_methods),
            (
                "__init__",
                "operation_binding_context",
                "require_default_connection",
                "invoke_bound_model_inference",
            ),
        )

        invoke_method = direct_methods["invoke_bound_model_inference"]
        self.assertEqual(invoke_method.args.posonlyargs, [])
        self.assertEqual(
            tuple(parameter.arg for parameter in invoke_method.args.args),
            ("self", "payload"),
        )
        self.assertEqual(invoke_method.args.defaults, [])
        self.assertIsNone(invoke_method.args.vararg)
        self.assertEqual(invoke_method.args.kwonlyargs, [])
        self.assertEqual(invoke_method.args.kw_defaults, [])
        self.assertIsNone(invoke_method.args.kwarg)
        raise_node = next(
            (node for node in ast.walk(invoke_method) if isinstance(node, ast.Raise)),
            None,
        )
        if raise_node is None:
            self.fail("invoke_bound_model_inference does not raise unavailable errors")
        self.assertIsInstance(raise_node.exc, ast.Call)
        assert isinstance(raise_node.exc, ast.Call)
        self.assertEqual(
            _call_callee_name(raise_node.exc),
            "RuntimeConnectionResolutionError",
        )
        self.assertEqual(len(raise_node.exc.args), 1)
        self.assertIsInstance(raise_node.exc.args[0], ast.Constant)
        assert isinstance(raise_node.exc.args[0], ast.Constant)
        self.assertEqual(raise_node.exc.args[0].value, "bound model inference unavailable")
        self.assertIsInstance(raise_node.cause, ast.Constant)
        assert isinstance(raise_node.cause, ast.Constant)
        self.assertIsNone(raise_node.cause.value)

        init_method = direct_methods["__init__"]
        self.assertEqual(init_method.args.posonlyargs, [])
        self.assertEqual(
            tuple(parameter.arg for parameter in init_method.args.args),
            ("self",),
        )
        self.assertEqual(init_method.args.defaults, [])
        self.assertEqual(
            tuple(parameter.arg for parameter in init_method.args.kwonlyargs),
            (
                "app_home",
                "plugin_source_roots",
                "selected_provider_plugin_id",
                "vault",
                "secret_value_recorder",
                "operation_binding_context",
                "bound_model_inference_invoker",
                "enforce_bound_connection_type",
                "bound_connection_type_id",
            ),
        )
        self.assertEqual(
            tuple(
                _keyword_only_default_marker(default) for default in init_method.args.kw_defaults
            ),
            (
                REQUIRED_KEYWORD_ONLY_DEFAULT,
                REQUIRED_KEYWORD_ONLY_DEFAULT,
                REQUIRED_KEYWORD_ONLY_DEFAULT,
                REQUIRED_KEYWORD_ONLY_DEFAULT,
                None,
                None,
                None,
                False,
                None,
            ),
        )
        self.assertIsNone(init_method.args.vararg)
        self.assertIsNone(init_method.args.kwarg)

    def test_adr_115_bound_model_result_surface_stays_sanitized(self) -> None:
        dto_path = PACKAGE_ROOT / "app" / "services" / "model_inference" / "dtos.py"
        dto_tree = ast.parse(dto_path.read_text(encoding="utf-8"))
        result_class = next(
            (
                node
                for node in dto_tree.body
                if isinstance(node, ast.ClassDef)
                and node.name == "BoundModelInferenceInvocationResult"
            ),
            None,
        )
        if result_class is None:
            self.fail("BoundModelInferenceInvocationResult is not defined")

        result_fields = tuple(
            statement.target.id
            for statement in result_class.body
            if isinstance(statement, ast.AnnAssign) and isinstance(statement.target, ast.Name)
        )
        self.assertEqual(
            result_fields,
            (
                "invocation_state",
                "invocation_reason",
                "response_envelope",
                "provider_error_type",
                "provider_error_reason",
                "response_error",
                "trace_state",
                "trace_reason",
                "trace_event_id",
                "trace_event_sequence",
            ),
        )
        self.assertFalse(
            {
                "invocation_result",
                "preparation",
                "request_envelope",
                "preflight",
                "providers",
                "app_home",
                "plugin_source_roots",
            }.intersection(result_fields)
        )

    def test_adr_115_delegated_model_invocation_stays_in_model_app_service(
        self,
    ) -> None:
        allowed_package_paths = {
            Path("app") / "services" / "model_inference" / "commands.py",
        }
        plugin_root = PROJECT_ROOT / "plugins"
        plugin_python_files = (
            tuple(
                sorted(
                    path
                    for path in plugin_root.rglob("*.py")
                    if path.is_file() and "__pycache__" not in path.parts
                )
            )
            if plugin_root.exists()
            else ()
        )
        forbidden_symbols = ("bound_model_inference_invoker_from_prepared",)
        offenders = []

        for path in (*python_source_files(), *plugin_python_files):
            if path.is_relative_to(PACKAGE_ROOT) and (
                path.relative_to(PACKAGE_ROOT) in allowed_package_paths
            ):
                continue
            offenders.extend(text_symbol_references(path, forbidden_symbols))
            offenders.extend(self._delegated_model_invocation_ast_references(path))

        self.assertEqual(offenders, [])

    def test_adr_115_delegated_relation_is_durable_and_inspectable(self) -> None:
        source = (
            PROJECT_ROOT
            / "docs"
            / "adr"
            / "ADR-115-composite-model-provider-safety-and-agent-runtime-separation-boundary.md"
        ).read_text(encoding="utf-8")
        normalized_source = re.sub(r"\s+", " ", source)
        required_contract_terms = (
            "core.model_invocation.delegated_model_inference",
            "exact parent terminal model event",
            "child capability trace event",
            "delegation-intent event",
            "terminal relation failure prevents parent success",
            "inspectable",
        )

        self.assertIn("## Status\n\nAccepted", source)
        for term in required_contract_terms:
            with self.subTest(term=term):
                self.assertIn(term, normalized_source)

    def test_adr_115_composite_binding_contract_does_not_depend_on_runtime_loader(
        self,
    ) -> None:
        service_path = PACKAGE_ROOT / "app" / "services" / "model_inference" / "bindings.py"
        forbidden_import_prefixes = (
            "branespace.app.cli",
            "branespace.app.server",
            "branespace.app.services.capability_invocation_traces",
            "branespace.app.services.capability_invocations",
            "branespace.app.services.plugin_runtime",
            "branespace.app.services.plugins",
            "branespace.data_layer",
            "branespace.kernel.services.plugins",
            "branespace.surfaces",
            "fastapi",
            "starlette",
            "uvicorn",
        )
        forbidden_symbols = (
            "APIRouter",
            "HTTPException",
            "ProviderHandler",
            "ProviderInvocationContext",
            "ProviderRuntimeConnectionContext",
            "activate_plugin(",
            "add_parser",
            "append_event",
            "argparse",
            "connect_database",
            "entrypoints",
            "handler(",
            "initialize_database",
            "install_plugin(",
            "load_plugin_runtime_providers",
            "manifest",
            "migrations",
            "plugin.json",
            "provider_handlers",
            "settings_schema",
            "trace_event",
        )
        import_offenders = []

        for reference in import_references_with_package_context(service_path, PACKAGE_ROOT):
            if imports_forbidden_prefix(reference.module_name, forbidden_import_prefixes):
                import_offenders.append(
                    f"{service_path.relative_to(PACKAGE_ROOT)} imports "
                    f"{reference.module_name} on line {reference.lineno}"
                )

        self.assertEqual(import_offenders, [])
        self.assertEqual(text_symbol_references(service_path, forbidden_symbols), ())

    def test_adr_115_composite_model_runtime_has_no_agent_runtime_mutation_power(
        self,
    ) -> None:
        service_paths = (
            PACKAGE_ROOT / "app" / "services" / "model_inference" / "commands.py",
            PACKAGE_ROOT / "app" / "services" / "model_inference" / "delegation_runtime.py",
        )
        forbidden_import_prefixes = (
            "branespace.kernel.domain.runtime",
            "branespace.kernel.services.runtime",
            "branespace.data_layer.sqlite.runtime",
        )
        forbidden_symbols = (
            "create_job(",
            "transition_job(",
            "create_run(",
            "transition_run(",
            "create_move(",
            "transition_move(",
        )
        offenders = []
        for service_path in service_paths:
            for imported_name in imported_module_names(service_path):
                if imports_forbidden_prefix(imported_name, forbidden_import_prefixes):
                    offenders.append(
                        f"{service_path.relative_to(PACKAGE_ROOT)} imports {imported_name}"
                    )
            offenders.extend(text_symbol_references(service_path, forbidden_symbols))

        self.assertEqual(offenders, [])

    def test_adr_112_downstream_binding_inspection_stays_read_only_app_service(
        self,
    ) -> None:
        service_path = (
            PACKAGE_ROOT / "app" / "services" / "model_inference" / "binding_inspection.py"
        )
        allowed_data_layer_member_imports = (
            "branespace.data_layer.sqlite.database.manager.database_path",
        )
        forbidden_import_prefixes = (
            "branespace.app.cli",
            "branespace.app.server",
            "branespace.app.services.capability_invocation_traces",
            "branespace.app.services.capability_invocations",
            "branespace.app.services.plugins.commands",
            "branespace.data_layer.sqlite.capability_invocation_traces",
            "branespace.data_layer.sqlite.events",
            "branespace.data_layer.sqlite.plugins",
            "branespace.surfaces",
            "fastapi",
            "starlette",
            "uvicorn",
        )
        forbidden_symbols = (
            "APIRouter",
            "HTTPException",
            "ProviderHandler",
            "ProviderInvocationContext",
            "ProviderRuntimeConnectionContext",
            "SQLiteEventStore",
            "SQLitePluginLifecycleStore",
            "activate_plugin(",
            "add_parser",
            "append_event",
            "argparse",
            "brane_types",
            "capability_invocation_trace",
            "connection_types",
            "connect_database",
            "deactivate_plugin(",
            "enable_plugin(",
            "event_types",
            "handler(",
            "initialize_database",
            "install_plugin(",
            "invoke_capability_provider",
            "invoke_local_model_inference",
            "invoke_model_inference",
            "invoke_prepared_model_inference_provider",
            "migrations",
            "plugin.json",
            "provider_handlers",
            "relation_types",
            "settings_schema",
            "trace_event",
            "trace_id",
        )
        import_offenders = []
        source = service_path.read_text(encoding="utf-8")

        data_layer_member_imports = tuple(
            reference.module_name for reference in data_layer_import_member_references(service_path)
        )
        for reference in broad_data_layer_import_references(service_path):
            import_offenders.append(
                f"{service_path.relative_to(PACKAGE_ROOT)} imports "
                f"{reference.module_name} on line {reference.lineno}"
            )
        for reference in import_references_with_package_context(service_path, PACKAGE_ROOT):
            if imports_forbidden_prefix(reference.module_name, forbidden_import_prefixes):
                import_offenders.append(
                    f"{service_path.relative_to(PACKAGE_ROOT)} imports "
                    f"{reference.module_name} on line {reference.lineno}"
                )

        self.assertEqual(data_layer_member_imports, allowed_data_layer_member_imports)
        self.assertEqual(import_offenders, [])
        self.assertIn("plan_model_inference_provider_bindings(", source)
        self.assertNotIn("plan_model_inference_downstream_binding(", source)
        self.assertEqual(text_symbol_references(service_path, forbidden_symbols), ())


class DurableModelInvocationFactsArchitectureTests(unittest.TestCase):
    def _string_literal_values(self, path: Path) -> tuple[str, ...]:
        tree = ast.parse(path.read_text(encoding="utf-8"))
        return tuple(
            node.value
            for node in ast.walk(tree)
            if isinstance(node, ast.Constant) and isinstance(node.value, str)
        )

    def test_adr_080_adds_no_model_invocation_projection_or_migration(self) -> None:
        offenders = []
        for path in sorted((PACKAGE_ROOT / "data_layer" / "sqlite").rglob("*")):
            if "__pycache__" in path.parts or not path.is_file():
                continue
            relative_path = path.relative_to(PACKAGE_ROOT)
            text = path.read_text(encoding="utf-8", errors="ignore").lower()
            if "model_invocation" in text or "model invocation" in text:
                offenders.append(str(relative_path))

        self.assertEqual(offenders, [])

    def test_adr_080_adds_no_http_model_invocation_routes(self) -> None:
        route_terms = ("model-invocation", "model_invocation", "model/invocation")
        offenders = []
        for path in sorted((PACKAGE_ROOT / "surfaces" / "http" / "routes").rglob("*.py")):
            for route_path, method in sorted(registered_http_route_path_methods(path)):
                if any(term in route_path for term in route_terms):
                    offenders.append(
                        f"{path.relative_to(PACKAGE_ROOT)} registers {method} {route_path}"
                    )

        self.assertEqual(offenders, [])

    def test_adr_080_model_invocation_event_code_has_no_content_persistence_terms(
        self,
    ) -> None:
        checked_paths = (
            PACKAGE_ROOT / "kernel" / "domain" / "model_invocations.py",
            PACKAGE_ROOT / "app" / "services" / "model_inference" / "invocation_events.py",
        )
        forbidden_terms = (
            "prompt",
            "output",
            "output_text",
            "model_output",
            "completion",
            "input_blocks",
            "output_blocks",
            "secret_ref",
            "api_key",
            "raw_secret",
            "provider_request",
            "provider_response",
            "response_body",
            "request_body",
            "headers",
            "credential_path",
            "file_path",
            "object_payload",
            "object_path",
            "object_location",
        )
        offenders = []
        for path in checked_paths:
            # Scan string literals only so defensive validator identifiers stay allowed.
            literal_values = self._string_literal_values(path)
            for term in forbidden_terms:
                if any(term in literal_value for literal_value in literal_values):
                    offenders.append(f"{path.relative_to(PACKAGE_ROOT)} contains {term}")

        self.assertEqual(offenders, [])


class MountedComputerResourcesArchitectureTests(unittest.TestCase):
    def test_verified_snapshot_importer_is_runtime_owned_and_feature_neutral(self) -> None:
        importer_path = PACKAGE_ROOT / "app" / "runtime" / "plugin_runtime_snapshot_imports.py"
        branespace_imports = {
            reference.module_name
            for reference in import_references_with_package_context(importer_path, PACKAGE_ROOT)
            if reference.module_name.startswith("branespace.")
        }

        self.assertTrue(branespace_imports)
        self.assertTrue(
            all(
                imported == "branespace.app.runtime.plugin_runtime_artifacts"
                or imported.startswith("branespace.app.runtime.plugin_runtime_artifacts.")
                for imported in branespace_imports
            )
        )
        source = importer_path.read_text(encoding="utf-8")
        for forbidden in (
            "computer.execute",
            "ComputerSupervisor",
            "RuntimeRegistrationContext",
            "subprocess",
            "multiprocessing",
        ):
            with self.subTest(forbidden=forbidden):
                self.assertNotIn(forbidden, source)

    def test_computer_supervisor_recipe_is_primitive_and_service_neutral(self) -> None:
        recipe_path = PACKAGE_ROOT / "app" / "runtime" / "computer_supervisor_recipe.py"
        branespace_imports = {
            reference.module_name
            for reference in import_references_with_package_context(recipe_path, PACKAGE_ROOT)
            if reference.module_name.startswith("branespace.")
        }

        self.assertTrue(branespace_imports)
        self.assertTrue(
            all(imported.startswith("branespace.kernel.domain.") for imported in branespace_imports)
        )
        source = recipe_path.read_text(encoding="utf-8")
        for forbidden in (
            "ProviderContractSidecarResult",
            "ProviderHandlerReference",
            "RuntimeRegistrationContext",
            "subprocess",
            "multiprocessing",
            "socket",
        ):
            with self.subTest(forbidden=forbidden):
                self.assertNotIn(forbidden, source)

    def test_trusted_computer_host_adapter_is_plugin_and_persistence_neutral(self) -> None:
        host_path = PACKAGE_ROOT / "app" / "runtime" / "computer_host.py"
        branespace_imports = {
            reference.module_name
            for reference in import_references_with_package_context(host_path, PACKAGE_ROOT)
            if reference.module_name.startswith("branespace.")
        }

        self.assertEqual(
            {
                imported
                for imported in branespace_imports
                if not imported.startswith("branespace.kernel.domain.computer_resource_bindings")
            },
            set(),
        )
        source = host_path.read_text(encoding="utf-8")
        for forbidden in (
            "plugin_runtime",
            "branespace.data_layer",
            "branespace.surfaces",
            "branespace.app.server",
            "subprocess",
            "os.environ",
            "getenv",
        ):
            with self.subTest(forbidden=forbidden):
                self.assertNotIn(forbidden, source)

    def test_computer_mount_uses_only_the_exact_facet_and_host_scope(self) -> None:
        mount_path = PACKAGE_ROOT / "app" / "services" / "plugin_runtime" / "computer_mounts.py"
        allowed_prefixes = (
            "branespace.app.runtime.computer_host",
            "branespace.app.runtime.computer_supervisor",
            "branespace.app.services.plugin_runtime.computer_facets",
            "branespace.app.services.plugin_runtime.scopes",
            "branespace.kernel.domain.computer_resource_bindings",
            "branespace.kernel.domain.computer_resources",
        )
        branespace_imports = {
            reference.module_name
            for reference in import_references_with_package_context(mount_path, PACKAGE_ROOT)
            if reference.module_name.startswith("branespace.")
        }

        self.assertEqual(
            {
                imported
                for imported in branespace_imports
                if not any(
                    imported == prefix or imported.startswith(f"{prefix}.")
                    for prefix in allowed_prefixes
                )
            },
            set(),
        )
        source = mount_path.read_text(encoding="utf-8")
        for forbidden in (
            "load_plugin_runtime_providers",
            "PluginRuntimeLoadingResult",
            "provider_handlers",
            "ProviderHandlerReference",
            "supervisor_readiness_resolver",
            "ComputerSupervisorReadinessEvidence",
            "mark_supervisor",
            "dispatch",
        ):
            with self.subTest(forbidden=forbidden):
                self.assertNotIn(forbidden, source)

        tree = ast.parse(mount_path.read_text(encoding="utf-8"))
        supervisor_imports = {
            alias.name
            for node in ast.walk(tree)
            if isinstance(node, ast.ImportFrom)
            and node.module == "branespace.app.runtime.computer_supervisor"
            for alias in node.names
        }
        self.assertEqual(
            supervisor_imports,
            {
                "ComputerProviderSupervisorLease",
                "ComputerProviderSupervisorManager",
                "ComputerProviderSupervisorProxy",
                "ComputerProviderSupervisorUnavailableError",
            },
        )

    def test_raw_host_principal_revision_stays_in_immediate_binding_composition(
        self,
    ) -> None:
        allowed_paths = {
            Path("app/runtime/computer_host.py"),
            Path("app/services/plugin_runtime/computer_mounts.py"),
        }
        offenders = []
        for path in (PACKAGE_ROOT / "app").rglob("*.py"):
            relative_path = path.relative_to(PACKAGE_ROOT)
            if relative_path in allowed_paths:
                continue
            if "host_principal_revision" in path.read_text(encoding="utf-8"):
                offenders.append(str(relative_path))

        self.assertEqual(offenders, [])

    def test_computer_facet_and_mount_capsule_are_not_package_root_exports(self) -> None:
        package_source = (
            PACKAGE_ROOT / "app" / "services" / "plugin_runtime" / "__init__.py"
        ).read_text(encoding="utf-8")
        runtime_package_source = (PACKAGE_ROOT / "app" / "runtime" / "__init__.py").read_text(
            encoding="utf-8"
        )

        for forbidden in (
            "ComputerResourceOperationHandoff",
            "ComputerResourceOperationOutcomeUnknown",
            "ComputerResourcePreparationIdentity",
            "ComputerProviderRuntimeFacet",
            "ComputerResourceResolverReference",
            "ComputerSupervisorLaunchRecipe",
            "MountedComputerResourceCatalog",
            "MountedComputerResourceIdentityDrift",
            "MountedComputerResourceIdentityDriftCode",
            "PreparedComputerResource",
            "mount_computer_resources",
        ):
            with self.subTest(forbidden=forbidden):
                self.assertNotIn(forbidden, package_source)
                self.assertNotIn(forbidden, runtime_package_source)


class DirectSupervisedComputerExecutionPacketArchitectureTests(unittest.TestCase):
    def test_shared_packet_verifier_has_only_pure_domain_dependencies(self) -> None:
        path = PACKAGE_ROOT / "app" / "services" / "computer_executions" / "challenge_packets.py"
        branespace_imports = {
            reference.module_name
            for reference in import_references(path)
            if reference.module_name.startswith("branespace.")
        }

        allowed_roots = (
            "branespace.kernel.domain.computer_execution_supervision",
            "branespace.kernel.domain.computer_resources",
        )
        self.assertTrue(set(allowed_roots) <= branespace_imports)
        self.assertEqual(
            {
                imported
                for imported in branespace_imports
                if not any(
                    imported == root or imported.startswith(f"{root}.") for root in allowed_roots
                )
            },
            set(),
        )
        source = path.read_text(encoding="utf-8")
        for forbidden in (
            "branespace.data_layer",
            "plugin_runtime",
            "MountedComputerResource",
            "PreparedComputerResource",
            "ProviderContext",
            "local.cli",
            "local.http",
            "ExecuteSupervisedComputerCommand",
        ):
            with self.subTest(forbidden=forbidden):
                self.assertNotIn(forbidden, source)

    def test_direct_service_delegates_packet_proof_to_shared_verifier(self) -> None:
        path = PACKAGE_ROOT / "app" / "services" / "computer_executions" / "commands.py"
        source = path.read_text(encoding="utf-8")
        tree = ast.parse(source)
        execute_method = next(
            node
            for node in ast.walk(tree)
            if isinstance(node, ast.FunctionDef) and node.name == "_execute_supervised"
        )
        execute_source = ast.get_source_segment(source, execute_method)
        self.assertIsNotNone(execute_source)
        assert execute_source is not None

        self.assertIn(
            "parse_unique_computer_execution_challenge_packet",
            execute_source,
        )
        self.assertIn(
            "verify_computer_execution_challenge_packet",
            execute_source,
        )
        for forbidden in (
            "parse_computer_execution_challenge_packet",
            "computer_execution_plan_commitment_matches",
            "ComputerExecutionPlan(",
        ):
            with self.subTest(forbidden=forbidden):
                self.assertNotIn(forbidden, execute_source)


class DirectSupervisedComputerExecutionPresenterArchitectureTests(unittest.TestCase):
    def test_presenter_uses_only_terminal_packet_persistence_and_pure_domain_boundaries(
        self,
    ) -> None:
        path = PACKAGE_ROOT / "app" / "services" / "computer_executions" / "presenter.py"
        branespace_imports = {
            reference.module_name
            for reference in import_references(path)
            if reference.module_name.startswith("branespace.")
        }

        allowed_roots = (
            "branespace.app.runtime.computer_execution_terminal",
            "branespace.kernel.domain.capability_contracts",
            "branespace.kernel.domain.computer_execution_supervision",
            "branespace.kernel.domain.json_values",
        )
        self.assertTrue(set(allowed_roots) <= branespace_imports)
        self.assertEqual(
            {
                imported
                for imported in branespace_imports
                if not any(
                    imported == root or imported.startswith(f"{root}.") for root in allowed_roots
                )
            },
            set(),
        )
        source = path.read_text(encoding="utf-8")
        for forbidden in (
            "branespace.data_layer",
            "branespace.surfaces",
            "computer_supervisor",
            "MountedComputerResource",
            "ComputerProvider",
            "process_gates",
            "plugin_runtime",
            "provider_context",
        ):
            with self.subTest(forbidden=forbidden):
                self.assertNotIn(forbidden, source)

    def test_controlling_terminal_runtime_has_no_branespace_or_provider_dependency(
        self,
    ) -> None:
        path = PACKAGE_ROOT / "app" / "runtime" / "computer_execution_terminal.py"
        branespace_imports = {
            reference.module_name
            for reference in import_references(path)
            if reference.module_name.startswith("branespace.")
        }

        self.assertEqual(branespace_imports, set())
        source = path.read_text(encoding="utf-8")
        for forbidden in (
            "subprocess",
            "os.environ",
            "os.getenv",
            "plugin_runtime",
            "provider",
        ):
            with self.subTest(forbidden=forbidden):
                self.assertNotIn(forbidden, source)


class DirectSupervisedComputerExecutionPersistenceArchitectureTests(unittest.TestCase):
    def test_persistence_port_accepts_only_closed_durable_record_types(self) -> None:
        port_path = PACKAGE_ROOT / "kernel" / "ports" / "computer_executions.py"
        tree = ast.parse(port_path.read_text(encoding="utf-8"))
        imported_names = {
            alias.name
            for node in ast.walk(tree)
            if isinstance(node, ast.ImportFrom)
            and node.module == "branespace.kernel.domain.computer_execution_supervision"
            for alias in node.names
        }

        self.assertEqual(
            imported_names,
            {
                "ComputerExecutionOperationInspection",
                "ComputerExecutionOperationRecord",
                "ComputerSupervisedAuthority",
                "ComputerSupervisedChallenge",
            },
        )
        allowed_roots = (
            "branespace.kernel.domain.computer_execution_supervision",
            "branespace.kernel.ports.transactions",
        )
        branespace_imports = {
            reference.module_name
            for reference in import_references(port_path)
            if reference.module_name.startswith("branespace.")
        }
        self.assertTrue(set(allowed_roots) <= branespace_imports)
        self.assertEqual(
            {
                imported
                for imported in branespace_imports
                if not any(
                    imported == root or imported.startswith(f"{root}.") for root in allowed_roots
                )
            },
            set(),
        )

    def test_sqlite_adapter_has_no_content_runtime_or_binding_import(self) -> None:
        store_path = PACKAGE_ROOT / "data_layer" / "sqlite" / "computer_executions" / "store.py"
        tree = ast.parse(store_path.read_text(encoding="utf-8"))
        branespace_imports = {
            reference.module_name
            for reference in import_references(store_path)
            if reference.module_name.startswith("branespace.")
        }
        allowed_modules = {
            "branespace.data_layer.sqlite.events.store",
            "branespace.data_layer.sqlite.serialization.json_codec",
            "branespace.data_layer.sqlite.transactions.unit_of_work",
            "branespace.kernel.domain.computer_execution_facts",
            "branespace.kernel.domain.computer_execution_supervision",
            "branespace.kernel.domain.events",
            "branespace.kernel.ports.computer_executions",
            "branespace.kernel.ports.transactions",
        }
        self.assertTrue(allowed_modules <= branespace_imports)
        self.assertEqual(
            {
                imported
                for imported in branespace_imports
                if not any(
                    imported == module or imported.startswith(f"{module}.")
                    for module in allowed_modules
                )
            },
            set(),
        )
        fact_imports = {
            alias.name
            for node in ast.walk(tree)
            if isinstance(node, ast.ImportFrom)
            and node.module == "branespace.kernel.domain.computer_execution_facts"
            for alias in node.names
        }
        self.assertEqual(
            fact_imports,
            {
                "COMPUTER_EXECUTION_EVENT_SOURCE",
                "COMPUTER_EXECUTION_INTENT_RECORDED_EVENT_TYPE",
                "COMPUTER_EXECUTION_TERMINAL_RECORDED_EVENT_TYPE",
                "ComputerExecutionFactValidationError",
                "ComputerExecutionIntentFact",
                "ComputerExecutionTerminalFact",
                "parse_computer_execution_intent_fact",
                "parse_computer_execution_terminal_fact",
                "validate_computer_execution_intent_operation",
                "validate_computer_execution_terminal_operation",
            },
        )
        source = store_path.read_text(encoding="utf-8")
        self.assertNotIn("UNIQUE constraint failed", source)
        self.assertNotIn("SELECT *", source.upper())
        for forbidden in (
            "ComputerExecutionRequest",
            "ComputerExecutionResponse",
            "computer_resource_bindings",
            "plugin_runtime",
        ):
            with self.subTest(forbidden=forbidden):
                self.assertNotIn(forbidden, source)

    def test_migration_allocates_only_the_three_accepted_scalar_tables(self) -> None:
        migration_path = (
            PACKAGE_ROOT / "data_layer" / "sqlite" / "migrations" / "0011_computer_execution.sql"
        )
        source = migration_path.read_text(encoding="utf-8")
        table_names = {
            match.group("name")
            for match in re.finditer(
                r"\bCREATE\s+TABLE\s+(?P<name>[a-z][a-z0-9_]*)",
                source,
                flags=re.IGNORECASE,
            )
        }

        self.assertEqual(
            table_names,
            {
                "computer_supervised_challenges",
                "computer_supervised_authorities",
                "computer_execution_operations",
            },
        )
        for forbidden in (
            "computer_execution_bindings",
            "computer_execution_quarantines",
            "challenge_token",
            "token_hash",
            "request_json",
            "response_json",
            "binding_json",
            "stdout_bytes",
            "stderr_bytes",
            "exception_text",
        ):
            with self.subTest(forbidden=forbidden):
                self.assertNotIn(forbidden, source)


def python_source_files() -> tuple[Path, ...]:
    return tuple(path for path in PACKAGE_ROOT.rglob("*.py") if "__pycache__" not in path.parts)


def executable_plugin_source_files() -> tuple[Path, ...]:
    plugin_root = PROJECT_ROOT / "plugins"
    if not plugin_root.exists():
        return ()
    return tuple(
        sorted(
            path
            for path in plugin_root.rglob("*.py")
            if path.is_file() and "__pycache__" not in path.parts
        )
    )


def runtime_context_assembly_role_claim_offenders(
    root: Path,
) -> tuple[str, ...]:
    offenders: list[str] = []

    for manifest_path in sorted(root.rglob("plugin.json")):
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        context_role_names = tuple(
            sorted(
                set(manifest_provided_capability_names(manifest))
                & CONTEXT_ASSEMBLY_ROLE_CAPABILITY_NAMES
            )
        )
        if not context_role_names:
            continue

        relative_manifest_path = relative_display_path(manifest_path, root)
        entrypoints = manifest.get("entrypoints")
        if entrypoints != {}:
            offenders.append(
                f"{relative_manifest_path} declares runtime entrypoints for "
                "context assembly roles: "
                f"{', '.join(context_role_names)}"
            )
            continue
        offenders.append(
            f"{relative_manifest_path} declares context assembly roles outside "
            "the accepted source contract: "
            f"{', '.join(context_role_names)}"
        )

    for source_path in sorted(root.rglob("*.py")):
        if "__pycache__" in source_path.parts:
            continue
        source = source_path.read_text(encoding="utf-8", errors="ignore")
        for context_role_name in sorted(CONTEXT_ASSEMBLY_ROLE_CAPABILITY_NAMES):
            if context_role_name in source:
                offenders.append(
                    f"{relative_display_path(source_path, root)} references "
                    f"context assembly role {context_role_name}"
                )

    return tuple(offenders)


def manifest_provided_capability_names(manifest: Mapping[str, object]) -> tuple[str, ...]:
    capabilities = manifest.get("capabilities")
    if not isinstance(capabilities, Mapping):
        return ()
    provides = capabilities.get("provides")
    if not isinstance(provides, list):
        return ()

    names: list[str] = []
    for capability in provides:
        if isinstance(capability, str):
            names.append(capability)
            continue
        if not isinstance(capability, Mapping):
            continue
        name = capability.get("name")
        if isinstance(name, str):
            names.append(name)
    return tuple(names)


def relative_display_path(path: Path, root: Path) -> str:
    try:
        return str(path.relative_to(root))
    except ValueError:
        return display_path(path)


@dataclass(frozen=True)
class ImportReference:
    module_name: str
    lineno: int


def permission_broker_decide_references(path: Path) -> tuple[str, ...]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    permission_broker_aliases: set[str] = set()
    permission_broker_module_aliases: set[str] = set()
    broker_variables: set[str] = set()

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            permission_broker_module_aliases.update(
                alias.asname or "branespace"
                for alias in node.names
                if alias.name == "branespace.kernel.services.permissions.broker"
            )
        if (
            isinstance(node, ast.ImportFrom)
            and node.module == "branespace.kernel.services.permissions.broker"
        ):
            permission_broker_aliases.update(
                alias.asname or alias.name
                for alias in node.names
                if alias.name == "PermissionBroker"
            )
        if (
            isinstance(node, ast.ImportFrom)
            and node.module == "branespace.kernel.services.permissions"
        ):
            permission_broker_module_aliases.update(
                alias.asname or alias.name for alias in node.names if alias.name == "broker"
            )

    def is_permission_broker_constructor(node: ast.AST) -> bool:
        if isinstance(node, ast.Name):
            return node.id in permission_broker_aliases
        if not isinstance(node, ast.Attribute):
            return False
        dotted_name = attribute_dotted_name(node)
        return dotted_name.endswith(".services.permissions.broker.PermissionBroker") or (
            node.attr == "PermissionBroker"
            and attribute_root_name(node) in permission_broker_module_aliases
        )

    for node in ast.walk(tree):
        value: ast.AST | None = None
        targets: tuple[ast.AST, ...] = ()
        if isinstance(node, ast.Assign):
            value = node.value
            targets = tuple(node.targets)
        elif isinstance(node, ast.AnnAssign):
            value = node.value
            targets = (node.target,)
        if not isinstance(value, ast.Call) or not is_permission_broker_constructor(value.func):
            continue
        broker_variables.update(target.id for target in targets if isinstance(target, ast.Name))

    offenders = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Attribute):
            continue
        if node.func.attr != "decide":
            continue
        receiver = node.func.value
        inline_constructor = isinstance(receiver, ast.Call) and is_permission_broker_constructor(
            receiver.func
        )
        retained_broker = isinstance(receiver, ast.Name) and receiver.id in broker_variables
        if inline_constructor or retained_broker:
            offenders.append(
                f"{display_path(path)} calls PermissionBroker.decide on line {node.lineno}"
            )
    return tuple(sorted(set(offenders)))


def attribute_dotted_name(node: ast.Attribute) -> str:
    parts = [node.attr]
    value: ast.AST = node.value
    while isinstance(value, ast.Attribute):
        parts.append(value.attr)
        value = value.value
    if isinstance(value, ast.Name):
        parts.append(value.id)
    return ".".join(reversed(parts))


def plugin_sibling_import_offenders(root: Path) -> tuple[str, ...]:
    root = root.resolve()
    entrypoint_owners: dict[str, set[Path]] = {}
    plugin_dirs: set[Path] = set()
    for manifest_path in sorted(root.rglob("plugin.json")):
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        entrypoints = manifest.get("entrypoints")
        if not isinstance(entrypoints, Mapping):
            continue
        python_entrypoint = entrypoints.get("python")
        if not isinstance(python_entrypoint, str):
            continue
        module_name, separator, _attribute_name = python_entrypoint.partition(":")
        if separator != ":" or not module_name:
            continue
        module_root = module_name.partition(".")[0]
        plugin_dir = manifest_path.parent.resolve()
        plugin_dirs.add(plugin_dir)
        entrypoint_owners.setdefault(module_root, set()).add(plugin_dir)

    offenders = []
    for plugin_dir in sorted(plugin_dirs):
        for source_path in sorted(plugin_dir.rglob("*.py")):
            if "__pycache__" in source_path.parts:
                continue
            for reference in import_references(source_path):
                module_root = reference.module_name.partition(".")[0]
                sibling_owners = entrypoint_owners.get(module_root, set()) - {plugin_dir}
                if sibling_owners:
                    offenders.append(
                        f"{relative_display_path(source_path, root)} imports sibling "
                        f"entrypoint module {reference.module_name} on line {reference.lineno}"
                    )
    return tuple(offenders)


def runtime_loading_symbol_references(path: Path) -> tuple[str, ...]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    importlib_module_aliases: set[str] = set()
    import_module_aliases: set[str] = set()
    runtime_process_aliases: dict[str, str] = {}
    offenders: list[str] = []

    def add_offender(message: str) -> None:
        if message not in offenders:
            offenders.append(message)

    def runtime_process_reference_message(alias: str, lineno: int) -> str:
        module_name = runtime_process_aliases[alias]
        if alias == module_name:
            return f"{display_path(path)} references {module_name} on line {lineno}"
        return f"{display_path(path)} references {module_name} via {alias} on line {lineno}"

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                imported_root = alias.name.partition(".")[0]
                local_name = alias.asname or imported_root
                if imported_root == "importlib":
                    importlib_module_aliases.add(local_name)
                if imported_root in {"runpy", "subprocess"}:
                    runtime_process_aliases[local_name] = imported_root
                    add_offender(
                        f"{display_path(path)} imports {imported_root} on line {node.lineno}"
                    )
            continue

        if isinstance(node, ast.ImportFrom) and node.module is not None:
            imported_root = node.module.partition(".")[0]
            if node.module == "importlib":
                import_module_aliases.update(
                    alias.asname or alias.name
                    for alias in node.names
                    if alias.name == "import_module"
                )
            if imported_root in {"runpy", "subprocess"}:
                add_offender(
                    f"{display_path(path)} imports from {node.module} on line {node.lineno}"
                )
                runtime_process_aliases.update(
                    (alias.asname or alias.name, imported_root) for alias in node.names
                )

    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue

        if isinstance(node.func, ast.Name):
            if node.func.id == "__import__":
                add_offender(f"{display_path(path)} calls __import__ on line {node.lineno}")
                continue
            if node.func.id in import_module_aliases:
                add_offender(
                    f"{display_path(path)} calls importlib.import_module "
                    f"via {node.func.id} on line {node.lineno}"
                )
                continue
            if node.func.id in runtime_process_aliases:
                add_offender(runtime_process_reference_message(node.func.id, node.lineno))
                continue

        if isinstance(node.func, ast.Attribute):
            root_name = attribute_root_name(node.func)
            if root_name in importlib_module_aliases and node.func.attr == "import_module":
                add_offender(
                    f"{display_path(path)} calls importlib.import_module "
                    f"via {root_name}.import_module on line {node.lineno}"
                )
                continue
            if root_name in runtime_process_aliases:
                add_offender(runtime_process_reference_message(root_name, node.lineno))

    for node in ast.walk(tree):
        if (
            isinstance(node, ast.Name)
            and isinstance(node.ctx, ast.Load)
            and node.id in runtime_process_aliases
        ):
            add_offender(runtime_process_reference_message(node.id, node.lineno))

    return tuple(offenders)


def attribute_root_name(node: ast.Attribute) -> str | None:
    value: ast.AST = node
    while isinstance(value, ast.Attribute):
        value = value.value
    if isinstance(value, ast.Name):
        return value.id
    return None


def shell_authority_handoff_route_offenders(
    route_path: Path,
    *,
    package_root: Path = PACKAGE_ROOT,
) -> list[str]:
    forbidden_prefixes = (
        "branespace.app",
        "branespace.data_layer",
        "branespace.kernel.ports",
        "branespace.kernel.services",
        "branespace.app.services.plugin_runtime",
        "plugins",
    )
    forbidden_symbols = (
        "SQLite",
        "connect_database",
        "database_path",
        "initialize_database",
        "append_event",
        "PermissionGrantStore",
        "EventStore",
        "EventLedger",
        "CommandIdempotencyStore",
        "CapabilityProviderInvocation",
        "CapabilityInvocationRequestEnvelope",
        "CapabilityInvocationResponseEnvelope",
        "CommandAdmission",
        "CommandPolicy",
        "invoke_capability_provider",
        "load_and_mount_plugin_runtime",
        "record_plugin_runtime_observation",
    )
    offenders = []
    for reference in import_references_with_package_context(route_path, package_root):
        if imports_forbidden_prefix(reference.module_name, forbidden_prefixes):
            offenders.append(
                f"{display_path(route_path)} imports "
                f"{reference.module_name} on line {reference.lineno}"
            )
    offenders.extend(text_symbol_references(route_path, forbidden_symbols))
    offenders.extend(
        disallowed_services_attribute_references(
            route_path,
            allowed_attributes={"shell_authority_handoff_command"},
        )
    )
    return offenders


def shell_authority_handoff_service_offenders(
    handoff_paths: tuple[Path, ...],
    *,
    package_root: Path = PACKAGE_ROOT,
) -> list[str]:
    forbidden_import_roots = (
        "branespace.data_layer",
        "branespace.surfaces",
        "branespace.app.server",
        "branespace.app.services",
        "branespace.kernel.domain",
        "branespace.kernel.ports",
        "branespace.kernel.services",
        "sqlite3",
        "plugins",
        "shelve",
        "dbm",
        "pickle",
        "tempfile",
        "pathlib",
        "os",
    )
    allowed_import_roots = ("branespace.app.services.shell_authority_handoff",)
    forbidden_symbols = (
        "database_path",
        "connect_database",
        "initialize_database",
        "SQLite",
        "append_event",
        "EventAppender",
        "PluginLifecycleStore",
        "PermissionGrantService",
        "CommandIdempotency",
        "CommandIdempotencyStore",
        "Idempotency",
        "LocalHttpCapabilityInvocation",
        "CapabilityRoutePolicy",
        "CapabilityRouteRequest",
        "CapabilityAdmissionInspectionResult",
        "CapabilityInvocationRequestEnvelope",
        "CapabilityInvocationResponseEnvelope",
        "RuntimeJobService",
        "RuntimeRunService",
        "RuntimeMoveService",
        "ObjectStore",
        "SecretVault",
        "BraneStore",
        "RelationStore",
        "TransactionManager",
        "UnitOfWork",
        "SettingStore",
        "EventStore",
        "EventLedger",
        "invoke_capability_provider",
        "install_plugin",
        "enable_plugin",
        "disable_plugin",
        "load_plugin_runtime_providers",
        "load_and_mount_plugin_runtime",
        "record_plugin_runtime_observation",
        "localStorage",
        "sessionStorage",
        "indexedDB",
        "document.cookie",
        "open(",
        ".write_text(",
        ".write_bytes(",
        ".touch(",
        "NamedTemporaryFile",
        "TemporaryDirectory",
        "shelve.",
        "dbm.",
        "pickle.",
    )
    offenders = []

    for path in handoff_paths:
        for reference in import_references_with_package_context(path, package_root):
            if imports_forbidden_prefix_unless_allowed(
                reference.module_name,
                forbidden_import_roots,
                allowed_import_roots,
            ):
                offenders.append(
                    f"{display_path(path)} imports "
                    f"{reference.module_name} on line {reference.lineno}"
                )
        offenders.extend(text_symbol_references(path, forbidden_symbols))

    return offenders


def trace_storage_and_mutation_import_offenders(
    trace_paths: tuple[Path, ...],
    *,
    trace_root: Path,
) -> list[str]:
    allowed_data_layer_members_by_trace_path = {
        Path("commands.py"): {
            "branespace.data_layer.sqlite.database.manager.connect_existing_database",
            "branespace.data_layer.sqlite.database.manager.database_path",
            "branespace.data_layer.sqlite.database.manager.inspect_database",
            "branespace.data_layer.sqlite.events.store.SQLiteEventStore",
        },
        Path("queries.py"): {
            "branespace.data_layer.sqlite.database.manager.database_path",
            "branespace.data_layer.sqlite.events.store.EventReadError",
            "branespace.data_layer.sqlite.events.store.EventReadResult",
            "branespace.data_layer.sqlite.events.store.read_event_results_by_type_after",
        },
    }
    forbidden_import_roots = (
        "branespace.app.server",
        "branespace.app.services.permissions.commands",
        "branespace.app.services.plugins.commands",
        "branespace.kernel.ports.events",
        "branespace.kernel.ports.permissions",
        "branespace.kernel.services.events",
        "branespace.kernel.services.permissions.grants",
        "branespace.kernel.services.runtime",
        "branespace.surfaces.http",
        "plugins",
    )
    forbidden_symbols = (
        "EventAppender",
        "EventBus",
        "EventPublisher",
        "InMemoryEventBus",
        "PermissionGrantService",
        "PermissionGrantStore",
        "PublishingEventAppender",
        "PublishingTransactionManager",
        "SQLitePermissionGrantStore",
        "SQLitePluginLifecycleStore",
        "SQLiteRuntimeStore",
        "RuntimeService",
        "activate_plugin",
        "append_event",
        "create_job",
        "create_run",
        "create_move",
        "disable_plugin",
        "enable_plugin",
        "grant_permission",
        "install_plugin",
        "record_plugin_runtime_observation",
    )
    query_forbidden_symbols = {
        "SQLiteEventStore",
        "connect_database",
        "connect_existing_database",
        "initialize_database",
        "invoke_capability_provider",
        "invoke_capability_provider_with_trace",
        "load_plugin_runtime",
        "load_plugin_runtime_providers",
        "deliver_app_lifecycle_signal",
    }
    offenders = []

    for path in trace_paths:
        trace_path = path.relative_to(trace_root)
        display = trace_path.as_posix()
        allowed_data_layer_members = allowed_data_layer_members_by_trace_path.get(
            trace_path,
            set(),
        )
        for reference in data_layer_import_member_references(path):
            if reference.module_name not in allowed_data_layer_members:
                offenders.append(
                    f"{display} imports {reference.module_name} on line {reference.lineno}"
                )
        for reference in broad_data_layer_import_references(path):
            offenders.append(
                f"{display} imports {reference.module_name} on line {reference.lineno}"
            )
        for reference in import_references(path):
            if imports_forbidden_prefix(reference.module_name, forbidden_import_roots):
                offenders.append(
                    f"{display} imports {reference.module_name} on line {reference.lineno}"
                )
        offenders.extend(text_symbol_references(path, forbidden_symbols))
        if trace_path == Path("queries.py"):
            offenders.extend(text_symbol_references(path, query_forbidden_symbols))

    return offenders


def text_symbol_references(path: Path, forbidden_symbols: Iterable[str]) -> tuple[str, ...]:
    offenders = []
    for lineno, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        for forbidden_symbol in sorted(forbidden_symbols):
            if forbidden_symbol in line:
                offenders.append(
                    f"{display_path(path)} references {forbidden_symbol} on line {lineno}"
                )
    return tuple(offenders)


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


def exact_symbol_references(path: Path, forbidden_symbols: Iterable[str]) -> tuple[str, ...]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    forbidden_symbol_set = set(forbidden_symbols)
    offender_references: set[tuple[int, str]] = set()

    def add_offender(symbol: str, lineno: int) -> None:
        offender_references.add((lineno, symbol))

    for node in ast.walk(tree):
        if isinstance(node, ast.Name) and node.id in forbidden_symbol_set:
            add_offender(node.id, node.lineno)
            continue
        if isinstance(node, ast.Attribute) and node.attr in forbidden_symbol_set:
            add_offender(node.attr, node.lineno)
            continue
        if (
            isinstance(node, ast.Constant)
            and isinstance(node.value, str)
            and node.value in forbidden_symbol_set
        ):
            add_offender(node.value, node.lineno)
            continue
        if isinstance(node, ast.keyword) and node.arg in forbidden_symbol_set:
            add_offender(node.arg, node.lineno)

    return tuple(
        f"{display_path(path)} references {symbol} on line {lineno}"
        for lineno, symbol in sorted(offender_references)
    )


def disallowed_services_attribute_references(
    path: Path,
    *,
    allowed_attributes: set[str],
) -> tuple[str, ...]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    offender_references: set[tuple[int, str]] = set()
    for node in ast.walk(tree):
        if (
            isinstance(node, ast.Attribute)
            and isinstance(node.value, ast.Name)
            and node.value.id == "services"
            and node.attr not in allowed_attributes
        ):
            offender_references.add((node.lineno, node.attr))

    return tuple(
        f"{display_path(path)} accesses services.{attribute} on line {lineno}"
        for lineno, attribute in sorted(offender_references)
    )


def function_text_symbol_references(
    path: Path,
    *,
    function_name: str,
    forbidden_symbols: Iterable[str],
) -> tuple[str, ...]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if not isinstance(node, ast.FunctionDef) or node.name != function_name:
            continue
        lines = path.read_text(encoding="utf-8").splitlines()
        end_lineno = node.end_lineno or node.lineno
        offenders = []
        for lineno in range(node.lineno, end_lineno + 1):
            line = lines[lineno - 1]
            for forbidden_symbol in sorted(forbidden_symbols):
                if forbidden_symbol in line:
                    offenders.append(
                        f"{display_path(path)} function {function_name} references "
                        f"{forbidden_symbol} on line {lineno}"
                    )
        return tuple(offenders)
    return (f"{display_path(path)} does not define function {function_name}",)


def display_path(path: Path) -> str:
    try:
        return str(path.relative_to(PACKAGE_ROOT))
    except ValueError:
        return path.name


def write_temporary_source(source: str) -> Path:
    path = Path(tempfile.gettempdir()) / "architecture_helper_fixture.py"
    path.write_text(source, encoding="utf-8")
    return path


def imported_module_names(path: Path, package_root: Path = PACKAGE_ROOT) -> tuple[str, ...]:
    if path_is_relative_to(path, package_root):
        references = import_references_with_package_context(path, package_root)
    else:
        references = import_references(path)
    return tuple(reference.module_name for reference in references)


def path_is_relative_to(path: Path, root: Path) -> bool:
    try:
        path.relative_to(root)
    except ValueError:
        return False
    return True


def sqlite_boundary_reasons(source: str) -> tuple[str, ...]:
    reasons = []
    if "import sqlite3" in source or "from sqlite3" in source:
        reasons.append("sqlite3 import")
    if any(marker in source for marker in SQLITE_DATABASE_CALL_MARKERS):
        reasons.append("SQLite execution call")
    if sqlite_sql_literal_lines(source):
        reasons.append("SQL literal")
    return tuple(dict.fromkeys(reasons))


def sqlite_sql_literal_lines(source: str) -> tuple[int, ...]:
    tree = ast.parse(source)
    lines = []
    for node in ast.walk(tree):
        value = None
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            value = node.value
        elif isinstance(node, ast.JoinedStr):
            value = "".join(part.value for part in node.values if isinstance(part, ast.Constant))
        if value is None:
            continue
        if SQLITE_SQL_LITERAL_PATTERN.search(value):
            lines.append(getattr(node, "lineno", 0))
    return tuple(lines)


def normalized_dependency_name(dependency: str) -> str:
    normalized = dependency
    for separator in ("@", "[", "<", ">", "=", "~", "!", ";"):
        normalized = normalized.split(separator, 1)[0]
    return re.sub(r"[-_.]+", "-", normalized.strip().casefold())


def import_references(path: Path) -> tuple[ImportReference, ...]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    references = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            references.extend(
                ImportReference(module_name=alias.name, lineno=node.lineno) for alias in node.names
            )
            continue
        if isinstance(node, ast.ImportFrom) and node.module is not None:
            references.append(ImportReference(module_name=node.module, lineno=node.lineno))
            references.extend(
                ImportReference(
                    module_name=f"{node.module}.{alias.name}",
                    lineno=node.lineno,
                )
                for alias in node.names
                if alias.name != "*"
            )
    return tuple(references)


def import_references_with_package_context(
    path: Path,
    package_root: Path,
) -> tuple[ImportReference, ...]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    references = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            references.extend(
                ImportReference(module_name=alias.name, lineno=node.lineno) for alias in node.names
            )
            continue
        if not isinstance(node, ast.ImportFrom):
            continue

        module_name = import_from_module_name_with_package_context(
            node,
            path=path,
            package_root=package_root,
        )
        if module_name is None:
            continue
        references.append(ImportReference(module_name=module_name, lineno=node.lineno))
        references.extend(
            ImportReference(
                module_name=f"{module_name}.{alias.name}",
                lineno=node.lineno,
            )
            for alias in node.names
            if alias.name != "*"
        )
    return tuple(references)


def import_from_module_name_with_package_context(
    node: ast.ImportFrom,
    *,
    path: Path,
    package_root: Path,
) -> str | None:
    if node.level == 0:
        return node.module

    current_package_parts = current_package_name_parts(path, package_root=package_root)
    keep_count = len(current_package_parts) - (node.level - 1)
    if keep_count <= 0:
        return None

    module_parts = list(current_package_parts[:keep_count])
    if node.module is not None:
        module_parts.extend(node.module.split("."))
    return ".".join(module_parts)


def current_package_name_parts(path: Path, *, package_root: Path) -> tuple[str, ...]:
    relative_path = path.relative_to(package_root)
    return (package_root.name, *relative_path.parent.parts)


def data_layer_import_member_references(path: Path) -> tuple[ImportReference, ...]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    references = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.ImportFrom) or node.module is None:
            continue
        if not node.module.startswith("branespace.data_layer"):
            continue
        references.extend(
            ImportReference(
                module_name=f"{node.module}.{alias.name}",
                lineno=node.lineno,
            )
            for alias in node.names
        )
    return tuple(references)


def broad_data_layer_import_references(path: Path) -> tuple[ImportReference, ...]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    references = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            references.extend(
                ImportReference(module_name=alias.name, lineno=node.lineno)
                for alias in node.names
                if alias.name.startswith("branespace.data_layer")
            )
            continue
        if isinstance(node, ast.ImportFrom) and node.module == "branespace":
            references.extend(
                ImportReference(module_name=f"{node.module}.{alias.name}", lineno=node.lineno)
                for alias in node.names
                if alias.name == "data_layer"
            )
    return tuple(references)


def imported_symbol_names(path: Path) -> tuple[str, ...]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    names = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.extend(alias.asname or alias.name.partition(".")[0] for alias in node.names)
            continue
        if isinstance(node, ast.ImportFrom):
            names.extend(alias.asname or alias.name for alias in node.names)
    return tuple(names)


def forbidden_call_references(
    path: Path,
    *,
    forbidden_calls: tuple[str, ...],
    forbidden_methods: tuple[str, ...],
) -> list[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    offenders = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        if isinstance(node.func, ast.Name) and node.func.id in forbidden_calls:
            offenders.append(
                f"{path.relative_to(PACKAGE_ROOT)} calls {node.func.id} on line {node.lineno}"
            )
            continue
        if isinstance(node.func, ast.Attribute) and node.func.attr in forbidden_methods:
            offenders.append(
                f"{path.relative_to(PACKAGE_ROOT)} calls {node.func.attr} on line {node.lineno}"
            )
    return offenders


def imports_forbidden_prefix(imported_name: str, forbidden_prefixes: tuple[str, ...]) -> bool:
    return any(
        imported_name == prefix or imported_name.startswith(f"{prefix}.")
        for prefix in forbidden_prefixes
    )


def imports_forbidden_prefix_unless_allowed(
    imported_name: str,
    forbidden_prefixes: tuple[str, ...],
    allowed_prefixes: tuple[str, ...],
) -> bool:
    return imports_forbidden_prefix(
        imported_name,
        forbidden_prefixes,
    ) and not imports_forbidden_prefix(imported_name, allowed_prefixes)


if __name__ == "__main__":
    unittest.main()
