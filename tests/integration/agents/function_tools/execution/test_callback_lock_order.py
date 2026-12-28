"""Function-tool currentness takes the callback lane before host writer locks."""

from __future__ import annotations

import ast
import unittest

from tools.repository.repository_paths import REPOSITORY_ROOT


class FunctionToolCallbackLockOrderTests(unittest.TestCase):
    def test_delivery_gate_precedes_the_cancellation_lock(self):
        path = REPOSITORY_ROOT / (
            "branespace/app/services/agents/runs/function_tools/execution/host_session.py"
        )
        method = next(
            node
            for node in ast.walk(ast.parse(path.read_text()))
            if isinstance(node, ast.FunctionDef) and node.name == "callback_delivery_window"
        )
        boundary = next(node for node in method.body if isinstance(node, ast.With))
        self.assertEqual(
            [ast.unparse(item.context_expr) for item in boundary.items],
            ["plugin_runtime_callback_gate()", "self._lock"],
        )
