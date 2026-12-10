from __future__ import annotations

import ast
from collections.abc import Iterable
from pathlib import Path

from tests.support.architecture.http_routes import (
    MUTATING_HTTP_METHODS,
    route_call_has_nonliteral_methods,
    route_call_has_route_path_argument,
    route_call_has_standard_receiver,
    route_call_path,
    router_call_methods,
    source_http_router_names,
)
from tests.support.architecture.paths import (
    cached_python_ast_and_walk,
    display_path,
)

PERMISSION_GRANT_AUDIT_ROUTE = "/permission-grants/audit"

PERMISSION_DECISION_ROUTE = "/permission-decisions/inspect"

PERMISSION_PROMPTABILITY_ROUTE = "/permission-promptability/system-gate"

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
        ("/connections/default-credential", "put"),
    }
)

ADR_074_LOCAL_HTTP_MUTATION_ROUTE_METHODS = frozenset(
    (f"/api/v1{route_path}", method)
    for route_path, method in (
        ADR_074_CONNECTION_MUTATION_ROUTE_METHODS | ADR_074_SECRET_ONBOARDING_MUTATION_ROUTE_METHODS
    )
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
    tree, nodes = cached_python_ast_and_walk(source)
    router_names = source_http_router_names(tree)
    return tuple(
        methods
        for node in nodes
        if isinstance(node, ast.Call)
        if route_call_path(node) == route_path
        if (methods := router_call_methods(node, router_names=router_names))
    )


def registered_route_paths_containing(source: str, route_path_substring: str) -> tuple[str, ...]:
    tree, nodes = cached_python_ast_and_walk(source)
    router_names = source_http_router_names(tree)
    return tuple(
        route_path
        for node in nodes
        if isinstance(node, ast.Call)
        if router_call_methods(node, router_names=router_names)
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
    tree, nodes = cached_python_ast_and_walk(source)
    router_names = source_http_router_names(tree)
    return tuple(
        node.lineno
        for node in nodes
        if isinstance(node, ast.Call)
        if router_call_methods(node, router_names=router_names)
        if route_call_path(node) is None
    )


def nonliteral_registered_route_method_lines(source: str) -> tuple[int, ...]:
    tree, nodes = cached_python_ast_and_walk(source)
    router_names = source_http_router_names(tree)
    return tuple(
        node.lineno
        for node in nodes
        if isinstance(node, ast.Call)
        if route_call_has_standard_receiver(node, router_names=router_names)
        if route_call_has_route_path_argument(node)
        if route_call_has_nonliteral_methods(node)
    )
