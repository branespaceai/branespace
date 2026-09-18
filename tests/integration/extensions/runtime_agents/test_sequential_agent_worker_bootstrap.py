from __future__ import annotations

import os
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import UUID

from branespace.app.runtime.agent_worker.recipe import (
    AgentRunSequentialWorkerLaunchRecipe,
)
from branespace.app.runtime.agent_worker.session import (
    AgentRunSequentialWorkerUnavailableError,
    launch_agent_run_sequential_worker,
)
from branespace.app.runtime.plugins.artifacts import (
    stage_plugin_runtime_artifacts,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_requirements import (
    AGENT_RUN_SEQUENTIAL_CONTEXTUAL_CONTRACT_DIGEST,
    AGENT_RUN_SEQUENTIAL_CONTEXTUAL_TRUSTED_HOST_EXECUTION_PROFILE,
    AGENT_RUN_SEQUENTIAL_CONTRACT_DIGEST,
    AGENT_RUN_SEQUENTIAL_CONTRACT_STEWARD_PLUGIN_ID,
    AGENT_RUN_SEQUENTIAL_TRUSTED_HOST_EXECUTION_PROFILE,
    AGENT_RUN_SEQUENTIAL_WORKER_HANDLER_FACET_ID,
)

PLUGIN_ID = "ai.example.sequential_worker"
PROVIDER_ID = "ai.example.sequential_worker.agent_run"
MANIFEST_DIGEST = "sha256:" + "a" * 64


class SequentialAgentWorkerBootstrapTests(unittest.TestCase):
    def test_clean_child_preserves_contextual_profile_identity(self) -> None:
        with TemporaryDirectory() as temporary:
            app_home, recipe = stage_recipe(
                Path(temporary),
                {"sequential.py": "def handle(request, context):\n    return None\n"},
                execution_profile=(AGENT_RUN_SEQUENTIAL_CONTEXTUAL_TRUSTED_HOST_EXECUTION_PROFILE),
            )

            session = launch_agent_run_sequential_worker(
                app_home=app_home,
                recipe=recipe,
            )

            self.assertTrue(session.is_ready)
            self.assertEqual(
                session.launch_identity[2:6],
                (
                    AGENT_RUN_SEQUENTIAL_CONTRACT_STEWARD_PLUGIN_ID,
                    AGENT_RUN_SEQUENTIAL_CONTEXTUAL_TRUSTED_HOST_EXECUTION_PROFILE,
                    AGENT_RUN_SEQUENTIAL_CONTEXTUAL_CONTRACT_DIGEST,
                    AGENT_RUN_SEQUENTIAL_CONTEXTUAL_TRUSTED_HOST_EXECUTION_PROFILE,
                ),
            )
            session.close()

    def test_clean_child_proves_exact_identity_without_invoking_or_importing_in_parent(
        self,
    ) -> None:
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            app_home, recipe = stage_recipe(
                root,
                {
                    "sequential.py": (
                        "from worker_helpers import stable_value\n\n"
                        "def handle(request, context):\n"
                        "    raise AssertionError(stable_value)\n"
                    ),
                    "worker_helpers.py": "stable_value = 'handler was invoked'\n",
                },
            )
            before = set(sys.modules)

            session = launch_agent_run_sequential_worker(
                app_home=app_home,
                recipe=recipe,
            )

            self.assertTrue(session.is_ready)
            self.assertNotEqual(session.exact_pid, os.getpid())
            self.assertEqual(session.provider_identity, (PROVIDER_ID, PLUGIN_ID))
            self.assertEqual(UUID(session.worker_generation_id).version, 4)
            self.assertEqual(
                session.launch_identity[2:9],
                (
                    AGENT_RUN_SEQUENTIAL_CONTRACT_STEWARD_PLUGIN_ID,
                    AGENT_RUN_SEQUENTIAL_TRUSTED_HOST_EXECUTION_PROFILE,
                    AGENT_RUN_SEQUENTIAL_CONTRACT_DIGEST,
                    AGENT_RUN_SEQUENTIAL_TRUSTED_HOST_EXECUTION_PROFILE,
                    AGENT_RUN_SEQUENTIAL_WORKER_HANDLER_FACET_ID,
                    "sequential",
                    "handle",
                ),
            )
            self.assertEqual(set(sys.modules), before)
            self.assertNotIn("sequential", sys.modules)
            self.assertNotIn("worker_helpers", sys.modules)

            session.close()
            session.close()
            self.assertFalse(session.is_ready)

    def test_missing_module_handler_and_forbidden_imports_fail_closed(self) -> None:
        cases = (
            (
                "missing module",
                {"sequential.py": "def handle(request, context):\n    return None\n"},
                "absent",
                "handle",
            ),
            (
                "missing handler",
                {"sequential.py": "value = 1\n"},
                "sequential",
                "handle",
            ),
            (
                "core import",
                {
                    "sequential.py": "import branespace\ndef handle(request, context):\n    return None\n"
                },
                "sequential",
                "handle",
            ),
            (
                "third party import",
                {
                    "sequential.py": "import pydantic\ndef handle(request, context):\n    return None\n"
                },
                "sequential",
                "handle",
            ),
            (
                "rebound helper",
                {
                    "sequential.py": "from helper import handle\n",
                    "helper.py": "def handle(request, context):\n    return None\n",
                },
                "sequential",
                "handle",
            ),
        )
        for label, sources, module_name, handler_name in cases:
            with self.subTest(case=label), TemporaryDirectory() as temporary:
                app_home, recipe = stage_recipe(
                    Path(temporary),
                    sources,
                    module_name=module_name,
                    handler_name=handler_name,
                )
                with self.assertRaises(AgentRunSequentialWorkerUnavailableError):
                    launch_agent_run_sequential_worker(
                        app_home=app_home,
                        recipe=recipe,
                    )
                self.assertNotIn("sequential", sys.modules)
                self.assertNotIn("helper", sys.modules)

    def test_every_forbidden_handler_shape_fails_before_readiness(self) -> None:
        invalid_sources = {
            "wrong names": "def handle(value, context):\n    return None\n",
            "default": "def handle(request, context=None):\n    return None\n",
            "keyword only": "def handle(request, *, context):\n    return None\n",
            "varargs": "def handle(request, context, *values):\n    return None\n",
            "coroutine": "async def handle(request, context):\n    return None\n",
            "generator": "def handle(request, context):\n    yield None\n",
            "callable object": (
                "class Handler:\n"
                "    def __call__(self, request, context):\n"
                "        return None\n"
                "handle = Handler()\n"
            ),
            "synthetic signature": (
                "import inspect\n"
                "def handle(request, context):\n"
                "    return None\n"
                "handle.__signature__ = inspect.Signature()\n"
            ),
        }
        for label, source in invalid_sources.items():
            with self.subTest(case=label), TemporaryDirectory() as temporary:
                app_home, recipe = stage_recipe(
                    Path(temporary),
                    {"sequential.py": source},
                )
                with self.assertRaises(AgentRunSequentialWorkerUnavailableError):
                    launch_agent_run_sequential_worker(
                        app_home=app_home,
                        recipe=recipe,
                    )

    def test_parent_liveness_loss_terminates_and_reaps_the_exact_child(self) -> None:
        with TemporaryDirectory() as temporary:
            app_home, recipe = stage_recipe(
                Path(temporary),
                {"sequential.py": "def handle(request, context):\n    return None\n"},
            )
            session = launch_agent_run_sequential_worker(
                app_home=app_home,
                recipe=recipe,
            )
            process = object.__getattribute__(session, "_process")
            liveness = object.__getattribute__(session, "_liveness")

            liveness.close()

            self.assertEqual(process.wait(timeout=2.0), 72)
            with self.assertRaises(AgentRunSequentialWorkerUnavailableError):
                session.close()
            self.assertIsNotNone(process.returncode)


def stage_recipe(
    root: Path,
    sources: dict[str, str],
    *,
    module_name: str = "sequential",
    handler_name: str = "handle",
    execution_profile: str = AGENT_RUN_SEQUENTIAL_TRUSTED_HOST_EXECUTION_PROFILE,
) -> tuple[Path, AgentRunSequentialWorkerLaunchRecipe]:
    source_root = root / "source"
    source_root.mkdir()
    for relative_path, content in sources.items():
        path = source_root / relative_path
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
    app_home = root / "home"
    app_home.mkdir()
    artifact_paths = tuple(sorted(sources))
    staged = stage_plugin_runtime_artifacts(
        app_home=app_home,
        plugin_id=PLUGIN_ID,
        source_root=source_root,
        artifact_paths=artifact_paths,
    )
    recipe = AgentRunSequentialWorkerLaunchRecipe(
        provider_id=PROVIDER_ID,
        provider_plugin_id=PLUGIN_ID,
        activated_manifest_digest=MANIFEST_DIGEST,
        runtime_artifact_revision=staged.runtime_artifact_revision,
        runtime_artifact_paths=artifact_paths,
        staged_module_name=module_name,
        handler_name=handler_name,
        execution_profile=execution_profile,
    )
    return app_home, recipe
