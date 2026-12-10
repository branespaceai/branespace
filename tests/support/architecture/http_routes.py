"""Static FastAPI router inspection for repository architecture tests."""

from __future__ import annotations

import ast
from collections.abc import Mapping
from pathlib import Path

from tests.support.architecture.paths import (
    cached_python_ast_and_walk,
    cached_source_text,
    digest_lru_cache,
)

MUTATING_HTTP_METHODS = ("post", "put", "patch", "delete")
_ROUTE_METHOD_NAMES = {
    "get",
    *MUTATING_HTTP_METHODS,
    "api_route",
    "add_api_route",
}


def route_call_has_standard_receiver(
    node: ast.Call,
    *,
    router_names: frozenset[str],
) -> bool:
    if not isinstance(node.func, ast.Attribute):
        return False
    if node.func.attr.casefold() not in _ROUTE_METHOD_NAMES:
        return False
    return isinstance(node.func.value, ast.Name) and node.func.value.id in router_names


def route_call_has_nonliteral_methods(node: ast.Call) -> bool:
    if not isinstance(node.func, ast.Attribute):
        return False
    if node.func.attr.casefold() not in {"api_route", "add_api_route"}:
        return False
    return any(
        keyword.arg == "methods" and not _route_methods_are_literal(keyword.value)
        for keyword in node.keywords
    )


def _route_methods_are_literal(node: ast.AST) -> bool:
    if _literal_string(node) is not None:
        return True
    if not isinstance(node, ast.List | ast.Tuple | ast.Set):
        return False
    return all(_literal_string(element) is not None for element in node.elts)


def nonstandard_route_receiver_lines(source: str) -> tuple[int, ...]:
    tree, nodes = cached_python_ast_and_walk(source)
    router_names = source_http_router_names(tree)
    decorators = _decorator_call_ids(tree)
    return tuple(
        node.lineno
        for node in nodes
        if isinstance(node, ast.Call)
        if _route_call_uses_nonstandard_receiver(node, router_names=router_names)
        if not _ordinary_mapping_get(node, decorators)
    )


def lower_level_router_route_lines(source: str) -> tuple[int, ...]:
    tree, nodes = cached_python_ast_and_walk(source)
    router_names = source_http_router_names(tree)
    return tuple(
        node.lineno
        for node in nodes
        if isinstance(node, ast.Call)
        if isinstance(node.func, ast.Attribute)
        if node.func.attr == "route"
        if isinstance(node.func.value, ast.Name)
        if node.func.value.id in router_names
        if route_call_has_route_path_argument(node)
    )


def _route_call_uses_nonstandard_receiver(
    node: ast.Call,
    *,
    router_names: frozenset[str],
) -> bool:
    if not isinstance(node.func, ast.Attribute):
        return False
    if node.func.attr.casefold() not in _ROUTE_METHOD_NAMES:
        return False
    if not isinstance(node.func.value, ast.Name):
        return False
    if node.func.value.id in router_names:
        return False
    return route_call_has_route_path_argument(node)


def route_call_has_route_path_argument(node: ast.Call) -> bool:
    if node.args:
        return _route_argument_is_route_path(node.args[0])
    return any(
        keyword.arg == "path" and _route_argument_is_route_path(keyword.value)
        for keyword in node.keywords
    )


def _route_argument_is_route_path(node: ast.AST) -> bool:
    route_path = _literal_string(node)
    if route_path is None:
        return True
    return route_path.startswith("/")


def route_call_path(node: ast.Call) -> str | None:
    if node.args:
        positional_path = _literal_string(node.args[0])
        if positional_path is not None:
            return positional_path

    for keyword in node.keywords:
        if keyword.arg == "path":
            return _literal_string(keyword.value)

    return None


def router_call_methods(
    node: ast.Call,
    *,
    router_names: frozenset[str],
) -> frozenset[str]:
    if not isinstance(node.func, ast.Attribute):
        return frozenset()
    if not isinstance(node.func.value, ast.Name) or node.func.value.id not in router_names:
        return frozenset()

    method = node.func.attr.casefold()
    if method in {"get", *MUTATING_HTTP_METHODS}:
        return frozenset((method,))
    if method in {"api_route", "add_api_route"}:
        return _api_route_methods(node)
    return frozenset()


def _api_route_methods(node: ast.Call) -> frozenset[str]:
    for keyword in node.keywords:
        if keyword.arg == "methods":
            return _literal_method_values(keyword.value)
    return frozenset(("get",))


def _literal_method_values(node: ast.AST) -> frozenset[str]:
    method = _literal_string(node)
    if method is not None:
        return frozenset((method.casefold(),))
    if not isinstance(node, ast.List | ast.Tuple | ast.Set):
        return frozenset()
    return frozenset(
        method.casefold()
        for element in node.elts
        if (method := _literal_string(element)) is not None
    )


def _literal_string(node: ast.AST) -> str | None:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    return None


def _called_function_name(node: ast.Call) -> str | None:
    if isinstance(node.func, ast.Name):
        return node.func.id
    if isinstance(node.func, ast.Attribute):
        return node.func.attr
    return None


def _assigned_name_targets(node: ast.AST) -> tuple[str, ...]:
    if isinstance(node, ast.Name):
        return (node.id,)
    if isinstance(node, ast.Tuple | ast.List):
        return tuple(name for element in node.elts for name in _assigned_name_targets(element))
    return ()


def _router_binding_records(
    tree: ast.AST,
) -> tuple[tuple[str | None, str | None, bool], ...]:
    if not isinstance(tree, ast.Module):
        return ()
    records = []
    for node in tree.body:
        if not isinstance(node, ast.Assign) or not isinstance(node.value, ast.Call):
            continue
        if _called_function_name(node.value) != "APIRouter":
            continue
        name = (
            node.targets[0].id
            if len(node.targets) == 1 and isinstance(node.targets[0], ast.Name)
            else None
        )
        valid = name is not None and not node.value.args
        prefix: str | None = ""
        for keyword in node.value.keywords:
            if keyword.arg is None:
                valid = False
                continue
            if keyword.arg != "prefix":
                continue
            prefix = _literal_string(keyword.value)
            if prefix is None:
                valid = False
            break
        records.append((name, prefix, valid))
    return tuple(records)


def _direct_module_binding_names(node: ast.stmt) -> tuple[str, ...]:
    if isinstance(node, ast.Assign):
        return tuple(name for target in node.targets for name in _assigned_name_targets(target))
    if isinstance(node, ast.AnnAssign | ast.AugAssign):
        return _assigned_name_targets(node.target)
    if isinstance(node, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef):
        return (node.name,)
    if isinstance(node, ast.Import):
        return tuple(alias.asname or alias.name.partition(".")[0] for alias in node.names)
    if isinstance(node, ast.ImportFrom):
        return tuple(alias.asname or alias.name for alias in node.names if alias.name != "*")
    return ()


def _static_router_bindings(tree: ast.AST) -> Mapping[str, str]:
    if not isinstance(tree, ast.Module):
        return {}
    records = _router_binding_records(tree)
    binding_counts: dict[str, int] = {}
    for node in tree.body:
        for name in _direct_module_binding_names(node):
            binding_counts[name] = binding_counts.get(name, 0) + 1
    return {
        name: prefix
        for name, prefix, valid in records
        if name is not None and prefix is not None and valid and binding_counts.get(name) == 1
    }


def source_http_router_names(tree: ast.AST) -> frozenset[str]:
    return frozenset(_static_router_bindings(tree))


def _decorator_call_ids(tree: ast.AST) -> set[int]:
    # A nonliteral .get(key) on an unbound receiver is also an ordinary mapping
    # read. In a decorator or immediate decorator application it is a possible
    # registration and must still fail closed, as must explicit route paths.
    decorator_calls = {
        id(call)
        for definition in ast.walk(tree)
        if isinstance(definition, ast.FunctionDef | ast.AsyncFunctionDef | ast.ClassDef)
        for decorator in definition.decorator_list
        for call in ast.walk(decorator)
        if isinstance(call, ast.Call)
    }
    decorator_calls.update(
        id(node.func)
        for node in ast.walk(tree)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Call)
    )
    return decorator_calls


def _ordinary_mapping_get(node: ast.Call, decorator_calls: set[int]) -> bool:
    return (
        isinstance(node.func, ast.Attribute)
        and node.func.attr.casefold() == "get"
        and route_call_path(node) is None
        and id(node) not in decorator_calls
        and not any(keyword.arg == "path" for keyword in node.keywords)
    )


@digest_lru_cache(maxsize=2048)
def _registered_http_routes_from_source(
    source: str,
) -> tuple[str | None, int | None, frozenset[tuple[str, str]]]:
    tree, nodes = cached_python_ast_and_walk(source)
    binding_records = _router_binding_records(tree)
    router_bindings = _static_router_bindings(tree)
    if len(binding_records) != len(router_bindings):
        return ("has ambiguous or nonliteral APIRouter bindings", None, frozenset())
    router_names = frozenset(router_bindings)
    route_methods: set[tuple[str, str]] = set()
    decorator_calls = _decorator_call_ids(tree)

    for node in nodes:
        if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Attribute):
            continue
        method_name = node.func.attr.casefold()
        if method_name not in {*_ROUTE_METHOD_NAMES, "route"}:
            continue
        receiver = node.func.value.id if isinstance(node.func.value, ast.Name) else None
        if receiver not in router_bindings:
            if _ordinary_mapping_get(node, decorator_calls):
                continue
            if receiver is not None and route_call_has_route_path_argument(node):
                return ("registers a route on an unbound receiver", node.lineno, frozenset())
            continue
        if method_name == "route":
            return ("uses lower-level APIRouter.route registration", node.lineno, frozenset())
        route_path = route_call_path(node)
        if route_path is None:
            return ("uses a nonliteral route path", node.lineno, frozenset())
        if route_call_has_nonliteral_methods(node):
            return ("uses nonliteral route methods", node.lineno, frozenset())
        methods = router_call_methods(node, router_names=router_names)
        if not methods:
            return ("uses nonliteral route methods", node.lineno, frozenset())
        full_route_path = f"{router_bindings[receiver]}{route_path}"
        route_methods.update((full_route_path, method) for method in methods)

    return (None, None, frozenset(route_methods))


def registered_http_route_path_methods(path: Path) -> frozenset[tuple[str, str]]:
    error, lineno, route_methods = _registered_http_routes_from_source(cached_source_text(path))
    if error is not None:
        prefix = f"{path}" if lineno is None else f"{path}:{lineno}"
        raise ValueError(f"{prefix} {error}")
    return route_methods


def registered_http_mutating_route_path_methods(path: Path) -> frozenset[tuple[str, str]]:
    return frozenset(
        (route_path, method)
        for route_path, method in registered_http_route_path_methods(path)
        if method in MUTATING_HTTP_METHODS
    )
