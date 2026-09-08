from __future__ import annotations

import unittest

from tests.support.architecture.http_policy import (
    PERMISSION_DECISION_ROUTE,
    PERMISSION_GRANT_AUDIT_ROUTE,
    mutating_route_path_offenders,
    mutation_route_registration_count,
    nonliteral_registered_route_method_lines,
    nonliteral_registered_route_path_lines,
    permission_audit_mutation_route_registration_count,
    permission_audit_route_method_count,
    registered_route_paths_containing,
    route_method_count,
)
from tests.support.architecture.http_routes import (
    nonstandard_route_receiver_lines,
    registered_http_route_path_methods,
)
from tests.support.architecture.paths import (
    python_source,
    write_temporary_source,
)


class FastApiRouteGuardPatternTests(unittest.TestCase):
    def test_mapping_reads_are_not_routes_but_dynamic_get_registrations_reject(self):
        source = python_source(
            "def inspect(value, fields, reasons, code):",
            "    selected = tuple(value.get(field) for field in fields)",
            "    return selected, reasons.get(code, 'unavailable')",
        )
        self.assertEqual(
            registered_http_route_path_methods(write_temporary_source(source)), frozenset()
        )
        self.assertEqual(nonstandard_route_receiver_lines(source), ())
        for source in (
            "@unknown.get(PATH)\ndef handler():\n    pass\n",
            "unknown.get(PATH)(handler)\n",
            "unknown.get(path=PATH)\n",
            "unknown.get('/actual-path')\n",
            "router = APIRouter()\n@router.get(PATH)\ndef handler():\n    pass\n",
            "router = APIRouter()\nrouter.add_api_route(PATH, handler)\n",
        ):
            with self.subTest(source=source), self.assertRaises(ValueError):
                registered_http_route_path_methods(write_temporary_source(source))
            if "router = APIRouter" not in source:
                self.assertTrue(nonstandard_route_receiver_lines(source))

    def test_registered_route_paths_containing_matches_positional_and_path_keyword_routes(
        self,
    ) -> None:
        source = python_source(
            "router = APIRouter()",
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
        self.assertEqual(
            registered_route_paths_containing(source, "promptability"),
            ("/promptability", "/permissions/promptability"),
        )
        named_router_source = python_source(
            'first_router = APIRouter(prefix="/first")',
            "second_router = APIRouter()",
            '@first_router.get("/item")',
            "def first() -> None:",
            "    pass",
            '@second_router.post("")',
            "def second() -> None:",
            "    pass",
        )
        self.assertEqual(
            registered_http_route_path_methods(write_temporary_source(named_router_source)),
            frozenset(
                {
                    ("/first/item", "get"),
                    ("", "post"),
                }
            ),
        )

    def test_permission_audit_get_route_count_accepts_positional_and_path_keyword(
        self,
    ) -> None:
        source = python_source(
            "router = APIRouter()",
            '@router.get("/permission-grants/audit")',
            "def positional() -> None:",
            "    pass",
            "@router.get(",
            '    path="/permission-grants/audit",',
            ")",
            "def keyword() -> None:",
            "    pass",
        )
        self.assertEqual(permission_audit_route_method_count(source, "get"), 2)

    def test_nonliteral_registered_route_path_lines_flags_constant_route_paths(
        self,
    ) -> None:
        source = python_source(
            "router = APIRouter()",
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
        self.assertEqual(nonliteral_registered_route_path_lines(source), (3, 6))
        with self.assertRaisesRegex(ValueError, "nonliteral route path"):
            registered_http_route_path_methods(write_temporary_source(source))

    def test_nonliteral_registered_route_method_lines_flags_dynamic_methods(
        self,
    ) -> None:
        source = python_source(
            "router = APIRouter()",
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
        self.assertEqual(nonliteral_registered_route_method_lines(source), (3, 6))
        with self.assertRaisesRegex(ValueError, "nonliteral route methods"):
            registered_http_route_path_methods(write_temporary_source(source))

    def test_nonstandard_route_receiver_lines_flags_route_receiver_aliases(
        self,
    ) -> None:
        source = python_source(
            "router = APIRouter()",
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
        self.assertEqual(nonstandard_route_receiver_lines(source), (3, 4, 5))
        invalid_router_sources = (
            python_source(
                "router = APIRouter(prefix=PREFIX)",
                '@router.get("/dynamic-prefix")',
                "def dynamic_prefix() -> None:",
                "    pass",
            ),
            python_source(
                "router = APIRouter(**OPTIONS)",
                '@router.get("/expanded-options")',
                "def expanded_options() -> None:",
                "    pass",
            ),
            python_source(
                "router = APIRouter()",
                "alias = router",
                '@alias.get("/alias")',
                "def alias_route() -> None:",
                "    pass",
            ),
            python_source(
                "router = APIRouter()",
                "router = replacement",
                '@router.get("/rebound")',
                "def rebound() -> None:",
                "    pass",
            ),
            python_source(
                "router = APIRouter()",
                '@router.api_route("/mixed", methods=["GET", dynamic_method])',
                "def mixed_methods() -> None:",
                "    pass",
            ),
            python_source(
                "router = APIRouter()",
                '@router.route("/lower-level")',
                "def lower_level() -> None:",
                "    pass",
            ),
        )
        for invalid_source in invalid_router_sources:
            with (
                self.subTest(invalid_source=invalid_source),
                self.assertRaises(ValueError),
            ):
                registered_http_route_path_methods(write_temporary_source(invalid_source))

    def test_permission_audit_mutation_routes_include_path_keyword_forms(
        self,
    ) -> None:
        source = "\n".join(
            (
                "router = APIRouter()",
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
                "router = APIRouter()",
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
                "router = APIRouter()",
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
                "router = APIRouter()",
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
                "router = APIRouter()",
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
                "router = APIRouter()",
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
                "router = APIRouter()",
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
                "router = APIRouter()",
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
                "router = APIRouter()",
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
                "router = APIRouter()",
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
