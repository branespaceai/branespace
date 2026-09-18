"""Private host-authored launch identity for one sequential agent worker."""

from __future__ import annotations

import keyword
from typing import Any, NoReturn, final

from branespace.kernel.domain.agents.sequential.contracts.sequential_requirements import (
    AGENT_RUN_CONTRACT_SEQUENTIAL_EXECUTION_PROFILES,
    AGENT_RUN_FUNCTION_TOOL_EXECUTION_PROFILES,
    AGENT_RUN_FUNCTION_TOOLS_WORKER_HANDLER_FACET_ID,
    AGENT_RUN_SEQUENTIAL_CONTRACT_STEWARD_PLUGIN_ID,
    AGENT_RUN_SEQUENTIAL_TRUSTED_HOST_EXECUTION_PROFILE,
    AGENT_RUN_SEQUENTIAL_WORKER_HANDLER_FACET_ID,
    agent_run_sequential_contract_digest,
)
from branespace.kernel.domain.extensions.runtime_artifacts import (
    validate_runtime_artifact_digest,
    validate_runtime_artifact_paths,
)

__all__: tuple[str, ...] = ()


@final
class AgentRunSequentialWorkerLaunchRecipe:
    """Exact process-local recipe; it intentionally contains no callable."""

    __slots__ = (
        "_activated_manifest_digest",
        "_execution_profile",
        "_handler_name",
        "_provider_id",
        "_provider_plugin_id",
        "_runtime_artifact_paths",
        "_runtime_artifact_revision",
        "_staged_module_name",
    )

    def __init__(
        self,
        *,
        provider_id: str,
        provider_plugin_id: str,
        activated_manifest_digest: str,
        runtime_artifact_revision: str,
        runtime_artifact_paths: tuple[str, ...],
        staged_module_name: str,
        handler_name: str,
        execution_profile: str = AGENT_RUN_SEQUENTIAL_TRUSTED_HOST_EXECUTION_PROFILE,
    ) -> None:
        object.__setattr__(self, "_provider_id", _require_non_empty("provider_id", provider_id))
        object.__setattr__(
            self,
            "_provider_plugin_id",
            _require_non_empty("provider_plugin_id", provider_plugin_id),
        )
        object.__setattr__(
            self,
            "_activated_manifest_digest",
            validate_runtime_artifact_digest(activated_manifest_digest),
        )
        object.__setattr__(
            self,
            "_runtime_artifact_revision",
            validate_runtime_artifact_digest(runtime_artifact_revision),
        )
        artifact_paths = validate_runtime_artifact_paths(runtime_artifact_paths)
        if not artifact_paths:
            raise ValueError("sequential agent worker requires runtime artifacts.")
        object.__setattr__(self, "_runtime_artifact_paths", artifact_paths)
        object.__setattr__(
            self,
            "_staged_module_name",
            _validate_staged_module_name(staged_module_name),
        )
        object.__setattr__(self, "_handler_name", _validate_handler_name(handler_name))
        if execution_profile not in AGENT_RUN_CONTRACT_SEQUENTIAL_EXECUTION_PROFILES:
            raise ValueError("sequential agent execution profile is unsupported.")
        object.__setattr__(self, "_execution_profile", execution_profile)

    @property
    def provider_id(self) -> str:
        return self._provider_id

    @property
    def provider_plugin_id(self) -> str:
        return self._provider_plugin_id

    @property
    def execution_profile(self) -> str:
        return self._execution_profile

    @property
    def facet_id(self) -> str:
        return (
            AGENT_RUN_FUNCTION_TOOLS_WORKER_HANDLER_FACET_ID
            if self.execution_profile in AGENT_RUN_FUNCTION_TOOL_EXECUTION_PROFILES
            else AGENT_RUN_SEQUENTIAL_WORKER_HANDLER_FACET_ID
        )

    @property
    def activated_manifest_digest(self) -> str:
        return self._activated_manifest_digest

    @property
    def runtime_artifact_revision(self) -> str:
        return self._runtime_artifact_revision

    @property
    def runtime_artifact_paths(self) -> tuple[str, ...]:
        return self._runtime_artifact_paths

    @property
    def staged_module_name(self) -> str:
        return self._staged_module_name

    @property
    def handler_name(self) -> str:
        return self._handler_name

    @property
    def contract_sidecar_identity(self) -> tuple[str, str, str]:
        return (
            AGENT_RUN_SEQUENTIAL_CONTRACT_STEWARD_PLUGIN_ID,
            self.execution_profile,
            agent_run_sequential_contract_digest(self.execution_profile),
        )

    @property
    def runtime_artifact_snapshot_identity(self) -> tuple[str, str, tuple[str, ...]]:
        return (
            self.provider_plugin_id,
            self.runtime_artifact_revision,
            self.runtime_artifact_paths,
        )

    def __repr__(self) -> str:
        return "<sequential agent worker launch recipe>"

    def __setattr__(self, name: str, value: Any) -> NoReturn:
        del name, value
        raise AttributeError("sequential agent worker launch recipes are immutable.")

    def __reduce__(self) -> NoReturn:
        raise TypeError("sequential agent worker launch recipes are process-local.")

    def __copy__(self) -> NoReturn:
        raise TypeError("sequential agent worker launch recipes are process-local.")

    def __deepcopy__(self, memo: dict[int, Any]) -> NoReturn:
        del memo
        raise TypeError("sequential agent worker launch recipes are process-local.")


def rematerialize_agent_run_sequential_worker_launch_recipe(
    recipe: AgentRunSequentialWorkerLaunchRecipe,
) -> AgentRunSequentialWorkerLaunchRecipe:
    if type(recipe) is not AgentRunSequentialWorkerLaunchRecipe:
        raise TypeError("sequential worker launch recipe is malformed.")
    return AgentRunSequentialWorkerLaunchRecipe(
        provider_id=object.__getattribute__(recipe, "provider_id"),
        provider_plugin_id=object.__getattribute__(recipe, "provider_plugin_id"),
        activated_manifest_digest=object.__getattribute__(recipe, "activated_manifest_digest"),
        runtime_artifact_revision=object.__getattribute__(recipe, "runtime_artifact_revision"),
        runtime_artifact_paths=object.__getattribute__(recipe, "runtime_artifact_paths"),
        staged_module_name=object.__getattribute__(recipe, "staged_module_name"),
        handler_name=object.__getattribute__(recipe, "handler_name"),
        execution_profile=object.__getattribute__(recipe, "execution_profile"),
    )


def _require_non_empty(field_name: str, value: Any) -> str:
    if type(value) is not str or value != value.strip() or not value:
        raise ValueError(f"{field_name} must be an exact non-empty string.")
    return value


def _validate_staged_module_name(value: Any) -> str:
    module_name = _require_non_empty("staged_module_name", value)
    parts = module_name.split(".")
    if any(not part.isidentifier() or keyword.iskeyword(part) for part in parts):
        raise ValueError("staged_module_name must be an exact dotted Python module name.")
    return module_name


def _validate_handler_name(value: Any) -> str:
    handler_name = _require_non_empty("handler_name", value)
    if not handler_name.isidentifier() or keyword.iskeyword(handler_name):
        raise ValueError("handler_name must be an exact Python function name.")
    return handler_name
