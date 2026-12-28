"""Real presenter and runtime gates, with bounded cleanup of the old lock cycle."""

import unittest
from concurrent.futures import ThreadPoolExecutor

from branespace.app.runtime.plugins import snapshot_imports
from tests.integration.agents.function_tool_approval.review import test_remote_review as fixture


class FunctionToolPresenterLockOrderTests(unittest.TestCase):
    setUp = fixture.setup_remote_review

    def test_ordinary_launch_read_is_available_during_unrelated_runtime_callback(self):
        parent = self.f.parent
        with (
            ThreadPoolExecutor(max_workers=1) as pool,
            snapshot_imports.plugin_runtime_callback_gate(),
        ):
            future = pool.submit(
                self.f.registry.launch_session_is_active,
                presenter_session_id=parent.presenter_session_id,
                shell_origin=parent.shell_origin,
                actor_id=parent.actor_id,
                authority_scope=parent.authority_scope,
                host_generation_id=parent.host_generation_id,
            )
            self.assertTrue(future.result(timeout=1))
