from __future__ import annotations

import ast
import unittest

from tests.support.architecture.paths import (
    HTTP_APPLICATION_ROOT,
    PACKAGE_ROOT,
)
from tests.support.architecture.python_ast import (
    find_function_definition,
)


class StartupSecretIsolationArchitectureTests(unittest.TestCase):
    def test_create_server_app_accepts_only_non_secret_handoff_configuration(self) -> None:
        source = (PACKAGE_ROOT / "app/server/application/main.py").read_text()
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
        self.assertNotIn("local_http_command_authority_factory", function_source)
        self.assertNotIn("local_shell_authority_handoff_factory", function_source)

    def test_asgi_lifespan_accepts_startup_service_not_http_services(self) -> None:
        tree = ast.parse((HTTP_APPLICATION_ROOT / "asgi.py").read_text())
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
