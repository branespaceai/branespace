from __future__ import annotations

import ast
import inspect
import unittest

from branespace.app.services.governance.secrets import (
    delete_secret,
    store_secret,
    update_secret,
)


class SecretCommandTests(unittest.TestCase):
    def test_secret_commands_require_storage_and_vault_interfaces(self):
        from branespace.app.services.governance.secrets import commands

        for command in (store_secret, update_secret, delete_secret):
            for dependency in ("storage_provider", "vault"):
                self.assertIs(
                    inspect.signature(command).parameters[dependency].default,
                    inspect.Parameter.empty,
                )
        for node in ast.walk(ast.parse(inspect.getsource(commands))):
            imports = (
                (node.module,)
                if isinstance(node, ast.ImportFrom)
                else tuple(alias.name for alias in node.names)
                if isinstance(node, ast.Import)
                else ()
            )
            self.assertFalse(
                any(
                    name
                    and name.startswith(
                        (
                            "branespace.data_layer",
                            "branespace.app.runtime.storage",
                            "branespace.bootstrap.adapters",
                        )
                    )
                    for name in imports
                )
            )


if __name__ == "__main__":
    unittest.main()
