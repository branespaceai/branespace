from __future__ import annotations

from pathlib import Path

from branespace.app.runtime.agent_worker.recipe import (
    AgentRunSequentialWorkerLaunchRecipe,
)
from branespace.app.runtime.plugins.artifacts import (
    stage_plugin_runtime_artifacts,
)
from branespace.kernel.domain.agents.sequential.contracts.sequential_requirements import (
    AGENT_RUN_SEQUENTIAL_TRUSTED_HOST_EXECUTION_PROFILE,
)

PLUGIN_ID = "ai.example.sequential_worker"
PROVIDER_ID = "ai.example.sequential_worker.agent_run"
MANIFEST_DIGEST = "sha256:" + "a" * 64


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
